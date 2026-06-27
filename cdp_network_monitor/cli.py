"""CLI 入口：python -m cdp_network_monitor <subcommand> ..."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, Dict, List, Optional, Tuple

from .client import CDPClient, Target, list_targets
from .monitor import NetworkMonitor, RequestRecord
from .replay import load_targets, run_replay


def _parse_status_range(value: Optional[str]) -> Optional[Tuple[int, int]]:
    if not value:
        return None
    if "-" in value:
        lo, hi = value.split("-", 1)
        return int(lo), int(hi)
    code = int(value)
    return code, code


def _split_csv(value: Optional[str]) -> Optional[List[str]]:
    if not value:
        return None
    return [v.strip() for v in value.split(",") if v.strip()]


def _pick_target(host: str, port: int, target_id: Optional[str]) -> Target:
    targets = list_targets(host, port)
    if not targets:
        raise SystemExit("未发现可用 page target，请确认浏览器中已打开至少一个页面。")
    if target_id:
        for t in targets:
            if t.id == target_id:
                return t
        raise SystemExit(f"未找到 target id={target_id}")
    return targets[0]


# -------- 子命令实现 --------
def cmd_list_targets(args: argparse.Namespace) -> int:
    targets = list_targets(args.host, args.port)
    if not targets:
        print("(无 page target)")
        return 0
    for t in targets:
        print(f"{t.id}\t{t.title}\t{t.url}")
    return 0


async def _run_watch(args: argparse.Namespace) -> int:
    target = _pick_target(args.host, args.port, args.target)
    client = CDPClient(target.web_socket_debugger_url)
    await client.connect()
    monitor = NetworkMonitor(client)

    def on_new(rec: RequestRecord) -> None:
        # 在事件链上仅展示初次出现的请求摘要
        method = rec.method or "?"
        url = rec.url or "?"
        print(f"[NEW] {method:6s} {url}")

    monitor.on_new_record(on_new)
    await monitor.start()

    print(f"已附加到 target: {target.title} ({target.url})", file=sys.stderr)
    print("按 Ctrl+C 退出。", file=sys.stderr)
    try:
        # 阻塞直到取消
        while True:
            await asyncio.sleep(1)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await client.close()
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_run_watch(args))
    except KeyboardInterrupt:
        return 0


async def _capture_once(args: argparse.Namespace, duration: float) -> List[RequestRecord]:
    target = _pick_target(args.host, args.port, args.target)
    client = CDPClient(target.web_socket_debugger_url)
    await client.connect()
    monitor = NetworkMonitor(client)
    await monitor.start()
    try:
        await asyncio.sleep(duration)
    finally:
        resource_types = _split_csv(getattr(args, "type", None))
        slim = getattr(args, "slim", False)
        if slim and not resource_types:
            resource_types = ["XHR", "Fetch"]
        records = monitor.list(
            url_regex=getattr(args, "url", None),
            resource_types=resource_types,
            methods=_split_csv(getattr(args, "method", None)),
            status_range=_parse_status_range(getattr(args, "status", None)),
        )
        # 如需 body，按需读取
        if getattr(args, "with_body", False):
            for rec in records:
                if rec.failed or rec.status is None:
                    continue
                try:
                    await monitor.get_body(rec.request_id)
                except Exception:
                    # 某些请求无 body 或已被释放
                    pass
        await client.close()
    return records


def _print_records(records: List[RequestRecord]) -> None:
    for rec in records:
        status = rec.status if rec.status is not None else ("ERR" if rec.failed else "-")
        print(
            f"{rec.request_id}\t{rec.method or '?':6s}\t{status}\t"
            f"{rec.resource_type or '-':8s}\t{rec.url}"
        )


def cmd_list(args: argparse.Namespace) -> int:
    records = asyncio.run(_capture_once(args, args.duration))
    _print_records(records)
    return 0


async def _run_get_body(args: argparse.Namespace) -> int:
    target = _pick_target(args.host, args.port, args.target)
    client = CDPClient(target.web_socket_debugger_url)
    await client.connect()
    monitor = NetworkMonitor(client)
    await monitor.start()
    try:
        await asyncio.sleep(args.duration)
        target_record: Optional[RequestRecord] = None
        if args.request_id:
            target_record = monitor.find(args.request_id)
        elif args.url:
            matches = monitor.find_by_url(args.url)
            if matches:
                target_record = matches[-1]
        if target_record is None:
            print("未找到匹配的请求。", file=sys.stderr)
            return 2
        body, b64 = await monitor.get_body(target_record.request_id)
        out = {
            "requestId": target_record.request_id,
            "url": target_record.url,
            "status": target_record.status,
            "base64Encoded": b64,
            "body": body,
        }
        if not b64 and target_record.mime_type and "json" in target_record.mime_type:
            try:
                out["json"] = json.loads(body)
            except json.JSONDecodeError:
                pass
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    finally:
        await client.close()


def cmd_get_body(args: argparse.Namespace) -> int:
    return asyncio.run(_run_get_body(args))


def cmd_export(args: argparse.Namespace) -> int:
    records = asyncio.run(_capture_once(args, args.duration))
    slim = getattr(args, "slim", False)
    if slim:
        payload = [_slim_record(r) for r in records]
        payload = [p for p in payload if p is not None]
    else:
        payload = [rec.to_dict() for rec in records]
    with open(args.output, "w", encoding="utf-8") as fp:
        json.dump(payload, fp, ensure_ascii=False, indent=2)
    print(f"已导出 {len(payload)} 条记录到 {args.output}")
    return 0


def _is_meaningful_body(body_obj: Any) -> bool:
    """判断响应体是否含有实际业务数据（空数组、空对象、null、全空分页都不算）。"""
    if body_obj is None:
        return False
    if isinstance(body_obj, list):
        return len(body_obj) > 0
    if isinstance(body_obj, dict):
        if not body_obj:
            return False
        total_rows = body_obj.get("totalRows")
        result_list = body_obj.get("resultList")
        if total_rows == 0 and result_list is not None:
            return False
        non_null_values = [v for v in body_obj.values() if v is not None]
        if not non_null_values:
            return False
        all_list_null = all(
            isinstance(v, list) and len(v) == 0 for v in non_null_values
        )
        all_scalar_null = all(v is None for v in non_null_values)
        if all_list_null or all_scalar_null:
            return False
        return True
    if isinstance(body_obj, str):
        return len(body_obj.strip()) > 0
    return True


_STATIC_URL_HINTS = (
    ".json",
    "/connect/info",
    "/sockjs-node/",
    "/ws-stomp",
)


def _looks_like_static_or_technical(url: str) -> bool:
    """判断 URL 是否像静态资源或技术心跳接口（slim 模式下可跳过）。"""
    if not url:
        return False
    lower = url.lower()
    path = lower.split("?")[0]
    if path.endswith((".json", ".geojson")):
        return True
    if "/connect/info" in path:
        return True
    if "/sockjs-node/" in path or "/ws-stomp" in path:
        return True
    return False


def _slim_body_value(body_obj: Any) -> Any:
    """对已解析的 body 做二次精简：去掉明显的技术字段，保留业务数据。"""
    return body_obj


def _slim_record(rec: RequestRecord) -> Optional[Dict[str, object]]:
    """精简记录：只保留核心字段；JSON 响应体解析为对象避免双重转义。
    空数据也保留（body 写为 null/[]/{} 等真实值），确保调用记录完整。
    返回 None 表示应跳过（仅静态/技术接口等明确无价值的情况）。
    """
    if _looks_like_static_or_technical(rec.url):
        return None
    body_obj: Any = None
    if rec.body and not rec.body_base64:
        mime = (rec.mime_type or "").lower()
        if "json" in mime:
            try:
                body_obj = json.loads(rec.body)
            except json.JSONDecodeError:
                body_obj = rec.body
        else:
            body_obj = rec.body
    out: Dict[str, object] = {
        "url": rec.url,
        "method": rec.method,
        "status": rec.status,
    }
    if rec.post_data:
        out["post_data"] = rec.post_data
    out["body"] = _slim_body_value(body_obj)
    return out


async def _run_save(args: argparse.Namespace) -> int:
    """持续监控并增量保存到 JSONL 文件。"""
    target = _pick_target(args.host, args.port, args.target)
    client = CDPClient(target.web_socket_debugger_url)
    await client.connect()
    monitor = NetworkMonitor(client)
    await monitor.start()

    output_path = args.output
    interval = args.interval
    with_body = args.with_body
    slim = getattr(args, "slim", False)

    # 过滤参数
    url_regex = getattr(args, "url", None)
    resource_types = _split_csv(getattr(args, "type", None))
    methods = _split_csv(getattr(args, "method", None))
    status_range = _parse_status_range(getattr(args, "status", None))

    if slim and not resource_types:
        resource_types = ["XHR", "Fetch"]

    # 已保存的 request_id 集合
    saved_ids: set = set()

    # 初始化文件（追加模式）
    fp = open(output_path, "a", encoding="utf-8")

    async def flush_new_records() -> int:
        """将未保存的新记录写入文件，返回本次写入数量。"""
        new_records = monitor.list(
            url_regex=url_regex,
            resource_types=resource_types,
            methods=methods,
            status_range=status_range,
        )
        count = 0
        for rec in new_records:
            if rec.request_id in saved_ids:
                continue
            # 跳过尚未完成的请求（无 status 且未失败）
            if rec.status is None and not rec.failed:
                continue
            saved_ids.add(rec.request_id)
            # 如果需要响应体，按需读取
            if with_body and not rec.failed and rec.status is not None:
                try:
                    await monitor.get_body(rec.request_id)
                except Exception:
                    pass
            payload = _slim_record(rec) if slim else rec.to_dict()
            if payload is None:
                continue
            fp.write(json.dumps(payload, ensure_ascii=False) + "\n")
            count += 1
        if count > 0:
            fp.flush()
        return count

    print(f"已附加到 target: {target.title} ({target.url})", file=sys.stderr)
    print(f"持续监控中，每 {interval} 秒增量保存到 {output_path}", file=sys.stderr)
    print("按 Ctrl+C 退出。", file=sys.stderr)

    try:
        while True:
            await asyncio.sleep(interval)
            count = await flush_new_records()
            if count > 0:
                print(f"[SAVE] {count} 条新记录", file=sys.stderr)
    except (KeyboardInterrupt, asyncio.CancelledError):
        # 退出前再 flush 一次
        final_count = await flush_new_records()
        if final_count > 0:
            print(f"[SAVE] 退出前写入 {final_count} 条", file=sys.stderr)
    finally:
        fp.close()
        await client.close()
    print(f"总计保存 {len(saved_ids)} 条记录到 {output_path}", file=sys.stderr)
    return 0


def cmd_save(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_run_save(args))
    except KeyboardInterrupt:
        return 0


async def _run_serve(args: argparse.Namespace) -> int:
    """常驻监控浏览器流量，按文件信号或键盘输入触发 replay。"""
    import os

    target = _pick_target(args.host, args.port, args.target)
    client = CDPClient(target.web_socket_debugger_url)
    await client.connect()
    monitor = NetworkMonitor(client)
    await monitor.start()

    targets_cfg = load_targets(args.config)
    flag_path = args.trigger_file
    output_dir = args.output_dir
    os.makedirs(output_dir, exist_ok=True)

    print(f"已附加到 target: {target.title} ({target.url})", file=sys.stderr)
    print(f"目标接口数: {len(targets_cfg)}, 配置: {args.config}", file=sys.stderr)
    print(f"结果目录: {output_dir}", file=sys.stderr)
    print(f"触发方式: 创建文件 {flag_path}  (或 Ctrl+C 退出)", file=sys.stderr)

    loop = asyncio.get_running_loop()

    def _get_headers_sync(url: str) -> Dict[str, str]:
        """同步包装：在线程池中调用异步的 build_headers_for_url。"""
        fut = asyncio.run_coroutine_threadsafe(
            monitor.build_headers_for_url(url), loop
        )
        try:
            return fut.result(timeout=10)
        except Exception:
            return {}

    def do_replay() -> None:
        run_dir = run_replay(
            targets_cfg,
            headers_provider=_get_headers_sync,
            output_dir=output_dir,
        )
        print(f"[DONE] 结果写入: {run_dir}", file=sys.stderr)

    try:
        while True:
            await asyncio.sleep(args.poll_interval)
            if os.path.exists(flag_path):
                try:
                    os.remove(flag_path)
                except OSError:
                    pass
                print("[TRIGGER] 检测到信号文件，开始 replay...", file=sys.stderr)
                # 把同步的 requests 调用放到线程池，避免阻塞事件循环
                await loop.run_in_executor(None, do_replay)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await client.close()
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    try:
        return asyncio.run(_run_serve(args))
    except KeyboardInterrupt:
        return 0


def cmd_trigger(args: argparse.Namespace) -> int:
    """简单创建一个信号文件触发 serve 进程跑 replay。"""
    import os

    open(args.trigger_file, "w").close()
    print(f"已创建触发文件: {os.path.abspath(args.trigger_file)}")
    return 0


# -------- 解析器 --------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cdp_network_monitor",
        description="通过 CDP 监控浏览器 Network 流量",
    )
    parser.add_argument("--host", default="127.0.0.1", help="CDP 主机，默认 127.0.0.1")
    parser.add_argument("--port", type=int, default=9222, help="CDP 端口，默认 9222")
    parser.add_argument("--target", default=None, help="指定要附加的 target id；缺省取第一个 page")

    sub = parser.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("list-targets", help="列出可用 page targets")
    sp.set_defaults(func=cmd_list_targets)

    sp = sub.add_parser("watch", help="实时打印新捕获请求摘要")
    sp.set_defaults(func=cmd_watch)

    sp = sub.add_parser("list", help="抓取一段时间后列出请求")
    sp.add_argument("--duration", type=float, default=10.0, help="抓取秒数，默认 10s")
    sp.add_argument("--url", default=None, help="URL 正则过滤")
    sp.add_argument("--type", default=None, help="resourceType 过滤，逗号分隔，如 XHR,Fetch")
    sp.add_argument("--method", default=None, help="HTTP method 过滤，逗号分隔")
    sp.add_argument("--status", default=None, help="状态码或范围，如 200 或 200-299")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("get-body", help="抓取一段时间后读取匹配请求的响应体")
    sp.add_argument("--duration", type=float, default=10.0, help="抓取秒数，默认 10s")
    grp = sp.add_mutually_exclusive_group(required=True)
    grp.add_argument("--request-id", default=None, help="精确 requestId")
    grp.add_argument("--url", default=None, help="URL 正则匹配（取最后一条）")
    sp.set_defaults(func=cmd_get_body)

    sp = sub.add_parser("export", help="将记录导出为 JSON")
    sp.add_argument("--duration", type=float, default=10.0, help="抓取秒数，默认 10s")
    sp.add_argument("--output", required=True, help="输出文件路径")
    sp.add_argument("--with-body", action="store_true", help="同时拉取响应体")
    sp.add_argument("--slim", action="store_true",
                    help="精简输出：仅 XHR/Fetch；核心字段；排除静态/技术接口")
    sp.add_argument("--url", default=None, help="URL 正则过滤")
    sp.add_argument("--type", default=None, help="resourceType 过滤")
    sp.add_argument("--method", default=None, help="HTTP method 过滤")
    sp.add_argument("--status", default=None, help="状态码或范围")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("save", help="持续监控并增量保存到 JSONL 文件")
    sp.add_argument("--output", required=True, help="输出文件路径（JSONL 格式，追加模式）")
    sp.add_argument("--interval", type=float, default=5.0, help="保存间隔秒数，默认 5s")
    sp.add_argument("--with-body", action="store_true", help="是否同时拉取响应体（按需调用）")
    sp.add_argument("--slim", action="store_true",
                    help="精简输出：仅 XHR/Fetch；核心字段；排除静态/技术接口")
    sp.add_argument("--url", default=None, help="URL 正则过滤")
    sp.add_argument("--type", default=None, help="resourceType 过滤，逗号分隔")
    sp.add_argument("--method", default=None, help="HTTP method 过滤，逗号分隔")
    sp.add_argument("--status", default=None, help="状态码或范围，如 200 或 200-299")
    sp.set_defaults(func=cmd_save)

    sp = sub.add_parser("serve", help="常驻监控浏览器，按触发文件 replay 目标接口")
    sp.add_argument("--config", default="targets.json", help="目标接口配置文件路径")
    sp.add_argument("--output-dir", default="runs", help="结果根目录，默认 ./runs")
    sp.add_argument("--trigger-file", default="trigger.flag",
                    help="触发文件路径，出现即执行一次 replay 后删除")
    sp.add_argument("--poll-interval", type=float, default=1.0,
                    help="触发文件轮询间隔秒数，默认 1s")
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("trigger", help="创建触发文件，让 serve 进程跑一次 replay")
    sp.add_argument("--trigger-file", default="trigger.flag", help="触发文件路径")
    sp.set_defaults(func=cmd_trigger)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ConnectionError as exc:
        print(f"连接错误: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
