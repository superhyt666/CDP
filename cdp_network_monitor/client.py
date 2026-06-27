"""CDP 连接层：HTTP 列出 target + WebSocket 客户端。"""
from __future__ import annotations

import asyncio
import itertools
import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional

import requests
import websockets


@dataclass
class Target:
    id: str
    type: str
    title: str
    url: str
    web_socket_debugger_url: str


# 需要排除的内部 URL scheme
_INTERNAL_URL_SCHEMES = ("devtools://", "chrome://", "chrome-extension://", "edge://", "about:")


def list_targets(
    host: str = "127.0.0.1",
    port: int = 9222,
    exclude_internal: bool = True,
) -> List[Target]:
    """通过 CDP HTTP 端点列出可用 target。

    仅返回 type == 'page' 的 target，便于附加监控。
    若 IPv4 失败，会自动尝试 IPv6 ([::1])。

    Args:
        host: CDP HTTP 端点地址，默认 127.0.0.1
        port: CDP 端口，默认 9222
        exclude_internal: 是否排除 devtools://、chrome:// 等内部页面（默认 True）
    """
    # 先尝试用户指定的 host
    urls_to_try = [f"http://{host}:{port}/json"]

    # 如果 host 是 127.0.0.1，额外尝试 IPv6
    if host == "127.0.0.1":
        urls_to_try.append(f"http://[::1]:{port}/json")

    last_exc = None
    resp = None
    for url in urls_to_try:
        try:
            resp = requests.get(url, timeout=5)
            resp.raise_for_status()
            break  # 成功则跳出
        except requests.RequestException as exc:
            last_exc = exc
            continue

    if resp is None:
        raise ConnectionError(
            f"无法访问 CDP 端点: {last_exc}. 请确认浏览器已使用 --remote-debugging-port={port} 启动。"
        ) from last_exc

    targets: List[Target] = []
    for item in resp.json():
        if item.get("type") != "page":
            continue
        url = item.get("url", "")
        # 排除内部页面（devtools://、chrome:// 等）
        if exclude_internal and url.startswith(_INTERNAL_URL_SCHEMES):
            continue
        ws = item.get("webSocketDebuggerUrl")
        if not ws:
            continue
        targets.append(
            Target(
                id=item.get("id", ""),
                type=item.get("type", ""),
                title=item.get("title", ""),
                url=url,
                web_socket_debugger_url=ws,
            )
        )
    return targets


EventCallback = Callable[[str, Dict[str, Any]], Awaitable[None]]


class CDPClient:
    """基于 websockets 的最小 CDP 客户端。

    - send(method, params): 发送命令并等待响应
    - on(event, cb): 注册事件回调
    - run(): 后台读循环（在 connect 后自动启动）
    """

    def __init__(self, ws_url: str):
        self._ws_url = ws_url
        self._ws: Optional[websockets.WebSocketClientProtocol] = None
        self._id_iter = itertools.count(1)
        self._pending: Dict[int, asyncio.Future] = {}
        self._listeners: Dict[str, List[EventCallback]] = {}
        self._reader_task: Optional[asyncio.Task] = None
        self._closed = asyncio.Event()

    async def connect(self) -> None:
        self._ws = await websockets.connect(
            self._ws_url, max_size=None, ping_interval=20, ping_timeout=20
        )
        self._reader_task = asyncio.create_task(self._reader())

    async def close(self) -> None:
        self._closed.set()
        if self._ws is not None:
            await self._ws.close()
        if self._reader_task is not None:
            try:
                await self._reader_task
            except Exception:
                pass

    def on(self, event: str, callback: EventCallback) -> None:
        self._listeners.setdefault(event, []).append(callback)

    async def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("CDPClient 未连接")
        msg_id = next(self._id_iter)
        payload = {"id": msg_id, "method": method, "params": params or {}}
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[msg_id] = fut
        await self._ws.send(json.dumps(payload))
        return await fut

    async def _reader(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if "id" in msg and msg["id"] in self._pending:
                    fut = self._pending.pop(msg["id"])
                    if "error" in msg:
                        fut.set_exception(RuntimeError(msg["error"]))
                    else:
                        fut.set_result(msg.get("result", {}))
                elif "method" in msg:
                    method = msg["method"]
                    params = msg.get("params", {})
                    for cb in self._listeners.get(method, []):
                        try:
                            await cb(method, params)
                        except Exception as exc:
                            # 回调异常不应中断读循环
                            print(f"[CDPClient] listener error on {method}: {exc}")
        except websockets.ConnectionClosed:
            pass
        finally:
            # 唤醒所有未完成 future
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(ConnectionError("CDP 连接已关闭"))
            self._pending.clear()
