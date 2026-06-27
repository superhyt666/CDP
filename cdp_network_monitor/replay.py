"""Replay 模块：基于监控到的最新 headers，对目标接口发包并落盘。"""
from __future__ import annotations

import copy
import datetime as _dt
import itertools
import json
import os
from typing import Any, Dict, Iterable, List, Optional
from urllib.parse import urlparse

import requests


# 不应该原样复制到 replay 请求中的伪头/连接头
_BLOCKED_HEADERS = {
    "host",
    "content-length",
    "connection",
    "accept-encoding",  # requests 自动处理
}


def _filter_headers(headers: Dict[str, str]) -> Dict[str, str]:
    """剔除会破坏 requests 行为的 hop-by-hop / 伪头。"""
    out: Dict[str, str] = {}
    for k, v in headers.items():
        if not k:
            continue
        if k.startswith(":"):  # HTTP/2 伪头
            continue
        if k.lower() in _BLOCKED_HEADERS:
            continue
        out[k] = v
    return out


def _expand_iterations(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把 iterate 字段展开为参数组合列表。"""
    iterate = spec.get("iterate") or {}
    if not iterate:
        return [{}]
    keys = list(iterate.keys())
    values = [iterate[k] for k in keys]
    return [dict(zip(keys, combo)) for combo in itertools.product(*values)]


def _render(obj: Any, ctx: Dict[str, Any]) -> Any:
    """把 body_template 中的 {var} 占位符替换为 ctx 中的值。
    如果整个字符串就是一个 {var}，保持变量的原始类型（数字还是数字）。
    """
    if isinstance(obj, str):
        if obj.startswith("{") and obj.endswith("}") and obj.count("{") == 1 and obj.count("}") == 1:
            key = obj[1:-1]
            if key in ctx:
                return ctx[key]
        try:
            return obj.format(**ctx)
        except (KeyError, IndexError):
            return obj
    if isinstance(obj, dict):
        return {k: _render(v, ctx) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_render(v, ctx) for v in obj]
    return obj


def _build_body(spec: Dict[str, Any], ctx: Dict[str, Any]) -> Any:
    if "body_raw" in spec:
        return _render(spec["body_raw"], ctx)
    if "body_template" in spec:
        return _render(copy.deepcopy(spec["body_template"]), ctx)
    return None


def _resolve_value(data: Any, path: str) -> Any:
    """按点分隔路径从数据中取值。数组取第一条后再深入。
    例：path="pjSupplierId", data=[{...},{...}] -> 取每个元素的 pjSupplierId -> [id1, id2, ...]
    """
    if data is None:
        return None
    if isinstance(data, list):
        return [_resolve_one(item, path) for item in data]
    return _resolve_one(data, path)


def _resolve_one(data: Any, path: str) -> Any:
    cur = data
    for key in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(key)
        else:
            return None
        if cur is None:
            return None
    return cur


def _extract_dep_values(dep_result: List[Dict[str, Any]], extract: str) -> List[Any]:
    """从上游接口的结果记录中提取依赖变量值列表。"""
    values: List[Any] = []
    seen = set()
    for rec in dep_result:
        body = rec.get("body")
        if body is None:
            continue
        extracted = _resolve_value(body, extract)
        if extracted is None:
            continue
        if isinstance(extracted, list):
            for v in extracted:
                key = json.dumps(v, sort_keys=True, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
                if v is not None and key not in seen:
                    seen.add(key)
                    values.append(v)
        else:
            key = json.dumps(extracted, sort_keys=True, ensure_ascii=False) if isinstance(extracted, (dict, list)) else str(extracted)
            if key not in seen:
                seen.add(key)
                values.append(extracted)
    return values


def _read_results(run_dir: str, name: str) -> List[Dict[str, Any]]:
    """读取已完成接口的结果 JSONL。"""
    path = os.path.join(run_dir, f"{name}.jsonl")
    if not os.path.exists(path):
        return []
    records: List[Dict[str, Any]] = []
    with open(path, encoding="utf-8") as fp:
        for line in fp:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def _run_one_spec(
    spec: Dict[str, Any],
    run_dir: str,
    target_map: Dict[str, Dict[str, Any]],
    headers_provider,
    timeout: float,
    completed: Dict[str, bool],
) -> Optional[str]:
    """执行单个接口配置。返回输出文件路径，失败返回 None。"""
    name = spec.get("name") or "untitled"
    if name in completed:
        return os.path.join(run_dir, f"{name}.jsonl")

    depends = spec.get("depends_on")
    if depends:
        dep_name = depends["name"]
        dep_spec = target_map.get(dep_name)
        if dep_spec:
            _run_one_spec(dep_spec, run_dir, target_map, headers_provider, timeout, completed)
        dep_results = _read_results(run_dir, dep_name)
        if not dep_results:
            print(f"[WARN] {name}: 依赖接口 {dep_name} 无数据，跳过")
            return None
        extract_path = depends["extract"]
        dep_var = depends.get("var") or extract_path.split(".")[-1]
        dep_values = _extract_dep_values(dep_results, extract_path)
        if not dep_values:
            print(f"[WARN] {name}: 从 {dep_name} 提取 {extract_path} 为空，跳过")
            return None
        merged_spec = copy.deepcopy(spec)
        iterate = merged_spec.get("iterate") or {}
        iterate[dep_var] = dep_values
        merged_spec["iterate"] = iterate
    else:
        merged_spec = spec

    url = merged_spec["url"]
    method = (merged_spec.get("method") or "POST").upper()
    host = urlparse(url).netloc

    raw_headers = headers_provider(url) or {}
    headers = _filter_headers(raw_headers)
    if not headers or "cookie" not in {k.lower() for k in headers}:
        print(f"[WARN] {name}: 无可用 Cookie/请求头（{host}），跳过")
        return None

    out_path = os.path.join(run_dir, f"{name}.jsonl")
    count = 0
    with open(out_path, "w", encoding="utf-8") as fp:
        for ctx in _expand_iterations(merged_spec):
            body = _build_body(merged_spec, ctx)
            try:
                if isinstance(body, (dict, list)):
                    resp = requests.request(
                        method, url, headers=headers, json=body, timeout=timeout
                    )
                elif body is None:
                    resp = requests.request(
                        method, url, headers=headers, timeout=timeout
                    )
                else:
                    hdrs = dict(headers)
                    hdrs.setdefault("Content-Type", "application/json")
                    resp = requests.request(
                        method,
                        url,
                        headers=hdrs,
                        data=str(body),
                        timeout=timeout,
                    )
                try:
                    body_obj: Any = resp.json()
                except ValueError:
                    body_obj = resp.text
                record = {
                    "name": name,
                    "url": url,
                    "params": ctx,
                    "post_data": body,
                    "status": resp.status_code,
                    "body": body_obj,
                }
            except Exception as exc:
                record = {
                    "name": name,
                    "url": url,
                    "params": ctx,
                    "post_data": body,
                    "error": str(exc),
                }
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1

    completed[name] = True
    print(f"[OK] {name} ({count}次) -> {out_path}")
    return out_path


def run_replay(
    targets: List[Dict[str, Any]],
    headers_provider,
    output_dir: str,
    timeout: float = 15.0,
) -> str:
    """执行一次完整的 replay，自动处理 depends_on 依赖。

    Args:
        targets: 目标接口配置列表
        headers_provider: 回调，签名 (url:str)->Dict[str,str]，返回该 URL 可用的请求头
        output_dir: 结果根目录
        timeout: 单个请求超时秒数

    Returns:
        本次 run 的子目录绝对路径。
    """
    ts = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = os.path.join(output_dir, ts)
    os.makedirs(run_dir, exist_ok=True)

    target_map: Dict[str, Dict[str, Any]] = {}
    for spec in targets:
        n = spec.get("name")
        if n:
            target_map[n] = spec

    summary: List[Dict[str, Any]] = []
    completed: Dict[str, bool] = {}

    for spec in targets:
        name = spec.get("name") or "untitled"
        url = spec["url"]
        out_path = _run_one_spec(
            spec, run_dir, target_map, headers_provider, timeout, completed
        )
        if out_path:
            summary.append({"name": name, "url": url, "file": out_path})
        else:
            summary.append({"name": name, "url": url, "skipped": True})

    with open(os.path.join(run_dir, "_summary.json"), "w", encoding="utf-8") as fp:
        json.dump(summary, fp, ensure_ascii=False, indent=2)

    return run_dir


def load_targets(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as fp:
        data = json.load(fp)
    if not isinstance(data, list):
        raise ValueError(f"{path} 顶层必须是 JSON 数组")
    return data
