"""Network 监控器：基于 CDPClient 订阅 Network.* 事件，维护记录。"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from .client import CDPClient


@dataclass
class RequestRecord:
    request_id: str
    url: str = ""
    method: str = ""
    resource_type: str = ""
    request_headers: Dict[str, str] = field(default_factory=dict)
    post_data: Optional[str] = None

    status: Optional[int] = None
    status_text: Optional[str] = None
    response_headers: Dict[str, str] = field(default_factory=dict)
    mime_type: Optional[str] = None
    remote_ip: Optional[str] = None

    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    encoded_data_length: Optional[float] = None
    failed: bool = False
    error_text: Optional[str] = None

    body: Optional[str] = None
    body_base64: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class WebSocketFrame:
    """WebSocket 帧记录。"""
    request_id: str
    timestamp: float
    opcode: int  # 1=text, 2=binary
    payload: str
    mask: bool = False
    direction: str = "received"  # "received" 或 "sent"


@dataclass
class WebSocketRecord:
    """WebSocket 连接记录。"""
    request_id: str
    url: str = ""
    initiator_origin: str = ""
    protocols: List[str] = field(default_factory=list)

    # 握手响应
    status: Optional[int] = None
    status_text: Optional[str] = None
    response_headers: Dict[str, str] = field(default_factory=dict)

    # 时间
    created_at: Optional[float] = None
    closed_at: Optional[float] = None

    # 帧
    frames: List[WebSocketFrame] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class NetworkMonitor:
    """订阅 CDP Network 事件并在内存中维护 RequestRecord 与 WebSocketRecord。"""

    def __init__(
        self,
        client: CDPClient,
        auto_fetch_body: bool = False,
        body_max_size: Optional[int] = None,
    ):
        """
        Args:
            client: CDP WebSocket 客户端
            auto_fetch_body: 是否在 loadingFinished 时自动获取响应体
            body_max_size: 自动获取 body 的最大字节数（None 表示不限制，建议设置如 10MB）
        """
        self._client = client
        self._records: Dict[str, RequestRecord] = {}
        self._order: List[str] = []
        self._ws_records: Dict[str, WebSocketRecord] = {}  # WebSocket 连接记录
        self._ws_order: List[str] = []
        self._lock = asyncio.Lock()
        self._on_request: List[Callable[[RequestRecord], None]] = []
        self._on_ws_frame: List[Callable[[WebSocketFrame, WebSocketRecord], None]] = []

        # body 自动获取配置
        self._auto_fetch_body = auto_fetch_body
        self._body_max_size = body_max_size  # None 或字节上限

        # 每个 host 最近一次 XHR/Fetch 请求头快照，供 Replay 使用
        self._latest_headers: Dict[str, Dict[str, str]] = {}

    # -------- 生命周期 --------
    async def start(self) -> None:
        # HTTP/WebSocket 请求
        self._client.on("Network.requestWillBeSent", self._on_request_will_be_sent)
        self._client.on("Network.requestWillBeSentExtraInfo", self._on_request_extra_info)
        self._client.on("Network.responseReceived", self._on_response_received)
        self._client.on("Network.loadingFinished", self._on_loading_finished)
        self._client.on("Network.loadingFailed", self._on_loading_failed)

        # WebSocket 专用事件
        self._client.on("Network.webSocketCreated", self._on_ws_created)
        self._client.on("Network.webSocketHandshakeResponseReceived", self._on_ws_handshake_response)
        self._client.on("Network.webSocketFrameReceived", self._on_ws_frame_received)
        self._client.on("Network.webSocketFrameSent", self._on_ws_frame_sent)
        self._client.on("Network.webSocketFrameError", self._on_ws_frame_error)
        self._client.on("Network.webSocketClosed", self._on_ws_closed)

        await self._client.send("Network.enable")
        await self._client.send("Page.enable")

    def on_new_record(self, cb: Callable[[RequestRecord], None]) -> None:
        self._on_request.append(cb)

    def on_ws_frame(self, cb: Callable[[WebSocketFrame, WebSocketRecord], None]) -> None:
        """注册 WebSocket 帧回调。"""
        self._on_ws_frame.append(cb)

    # -------- 事件处理 --------
    async def _on_request_will_be_sent(self, _method: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        if not request_id:
            return
        req = params.get("request", {})
        async with self._lock:
            rec = self._records.get(request_id)
            if rec is None:
                rec = RequestRecord(request_id=request_id)
                self._records[request_id] = rec
                self._order.append(request_id)
                new_rec = True
            else:
                new_rec = False
            rec.url = req.get("url", rec.url)
            rec.method = req.get("method", rec.method)
            rec.request_headers = dict(req.get("headers", {})) or rec.request_headers
            rec.post_data = req.get("postData", rec.post_data)
            rec.resource_type = params.get("type", rec.resource_type)
            ts = params.get("timestamp")
            if ts is not None and rec.started_at is None:
                rec.started_at = ts
            # 刷新该 host 的请求头快照（只关心 XHR/Fetch，否则会被 favicon、图片污染）
            rtype = (rec.resource_type or "").lower()
            if rtype in ("xhr", "fetch") and rec.request_headers and rec.url:
                try:
                    from urllib.parse import urlparse
                    host = urlparse(rec.url).netloc
                    if host:
                        self._latest_headers[host] = dict(rec.request_headers)
                except Exception:
                    pass
        if new_rec:
            for cb in list(self._on_request):
                try:
                    cb(rec)
                except Exception:
                    pass

    async def _on_request_extra_info(self, _method: str, params: Dict[str, Any]) -> None:
        """补充 requestWillBeSent 中被剥离的敏感头（Cookie 等）。"""
        request_id = params.get("requestId", "")
        extra = params.get("headers", {}) or {}
        if not request_id or not extra:
            return
        async with self._lock:
            rec = self._records.get(request_id)
            if rec is None:
                return
            # extra 中的同名头覆盖原 headers
            merged = dict(rec.request_headers)
            merged.update(extra)
            rec.request_headers = merged
            # 同步刷新 host 快照
            rtype = (rec.resource_type or "").lower()
            if rtype in ("xhr", "fetch") and rec.url:
                try:
                    from urllib.parse import urlparse
                    host = urlparse(rec.url).netloc
                    if host:
                        self._latest_headers[host] = dict(merged)
                except Exception:
                    pass

    async def _on_response_received(self, _method: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        resp = params.get("response", {})
        async with self._lock:
            rec = self._records.get(request_id)
            if rec is None:
                rec = RequestRecord(request_id=request_id)
                self._records[request_id] = rec
                self._order.append(request_id)
            rec.status = resp.get("status", rec.status)
            rec.status_text = resp.get("statusText", rec.status_text)
            rec.response_headers = dict(resp.get("headers", {})) or rec.response_headers
            rec.mime_type = resp.get("mimeType", rec.mime_type)
            rec.remote_ip = resp.get("remoteIPAddress", rec.remote_ip)
            if not rec.resource_type:
                rec.resource_type = params.get("type", "")

    async def _on_loading_finished(self, _method: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        async with self._lock:
            rec = self._records.get(request_id)
            if rec is None:
                return
            rec.finished_at = params.get("timestamp")
            rec.encoded_data_length = params.get("encodedDataLength")

        # 自动获取响应体（如果启用）
        if self._auto_fetch_body and rec is not None:
            # 检查大小限制
            size = rec.encoded_data_length or 0
            if self._body_max_size is None or size <= self._body_max_size:
                # 跳过 data: URL（encoded_data_length 通常为 0 且无实际网络传输）
                if not rec.url.startswith("data:"):
                    try:
                        await self.get_body(request_id)
                    except Exception:
                        # 获取失败不影响主流程
                        pass

    async def _on_loading_failed(self, _method: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        async with self._lock:
            rec = self._records.get(request_id)
            if rec is None:
                return
            rec.failed = True
            rec.error_text = params.get("errorText")
            rec.finished_at = params.get("timestamp")

    # -------- WebSocket 事件处理 --------
    async def _on_ws_created(self, _method: str, params: Dict[str, Any]) -> None:
        """WebSocket 连接创建。"""
        request_id = params.get("requestId", "")
        async with self._lock:
            rec = self._ws_records.get(request_id)
            if rec is None:
                rec = WebSocketRecord(request_id=request_id)
                self._ws_records[request_id] = rec
                self._ws_order.append(request_id)
            rec.url = params.get("url", rec.url)
            rec.initiator_origin = params.get("initiatorOrigin", rec.initiator_origin)
            rec.protocols = params.get("protocols", rec.protocols) or []
            rec.created_at = params.get("timestamp", rec.created_at)

    async def _on_ws_handshake_response(self, _method: str, params: Dict[str, Any]) -> None:
        """WebSocket 握手响应。"""
        request_id = params.get("requestId", "")
        resp = params.get("response", {})
        async with self._lock:
            rec = self._ws_records.get(request_id)
            if rec is None:
                rec = WebSocketRecord(request_id=request_id)
                self._ws_records[request_id] = rec
                self._ws_order.append(request_id)
            rec.status = resp.get("status", rec.status)
            rec.status_text = resp.get("statusText", rec.status_text)
            rec.response_headers = dict(resp.get("headers", {})) or rec.response_headers

    async def _on_ws_frame_received(self, _method: str, params: Dict[str, Any]) -> None:
        """WebSocket 接收帧。"""
        request_id = params.get("requestId", "")
        frame_data = params.get("frame", {})
        async with self._lock:
            rec = self._ws_records.get(request_id)
            if rec is None:
                return
            frame = WebSocketFrame(
                request_id=request_id,
                timestamp=params.get("timestamp", 0),
                opcode=frame_data.get("opcode", 1),
                payload=frame_data.get("payload", ""),
                mask=bool(frame_data.get("mask", False)),
                direction="received",
            )
            rec.frames.append(frame)
        # 回调
        for cb in list(self._on_ws_frame):
            try:
                cb(frame, rec)
            except Exception:
                pass

    async def _on_ws_frame_sent(self, _method: str, params: Dict[str, Any]) -> None:
        """WebSocket 发送帧。"""
        request_id = params.get("requestId", "")
        frame_data = params.get("frame", {})
        async with self._lock:
            rec = self._ws_records.get(request_id)
            if rec is None:
                return
            frame = WebSocketFrame(
                request_id=request_id,
                timestamp=params.get("timestamp", 0),
                opcode=frame_data.get("opcode", 1),
                payload=frame_data.get("payload", ""),
                mask=bool(frame_data.get("mask", False)),
                direction="sent",
            )
            rec.frames.append(frame)
        # 回调
        for cb in list(self._on_ws_frame):
            try:
                cb(frame, rec)
            except Exception:
                pass

    async def _on_ws_frame_error(self, _method: str, params: Dict[str, Any]) -> None:
        """WebSocket 帧错误。"""
        request_id = params.get("requestId", "")
        async with self._lock:
            rec = self._ws_records.get(request_id)
            if rec is None:
                return
            frame_data = params.get("frame", {})
            frame = WebSocketFrame(
                request_id=request_id,
                timestamp=params.get("timestamp", 0),
                opcode=frame_data.get("opcode", 1),
                payload=f"[ERROR: {params.get('errorMessage', '')}]",
                mask=bool(frame_data.get("mask", False)),
                direction="error",
            )
            rec.frames.append(frame)

    async def _on_ws_closed(self, _method: str, params: Dict[str, Any]) -> None:
        """WebSocket 连接关闭。"""
        request_id = params.get("requestId", "")
        async with self._lock:
            rec = self._ws_records.get(request_id)
            if rec is None:
                return
            rec.closed_at = params.get("timestamp")

    # -------- 查询 --------
    def list(
        self,
        url_regex: Optional[str] = None,
        resource_types: Optional[Iterable[str]] = None,
        methods: Optional[Iterable[str]] = None,
        status_range: Optional[Tuple[int, int]] = None,
    ) -> List[RequestRecord]:
        pat = re.compile(url_regex) if url_regex else None
        types = {t.lower() for t in resource_types} if resource_types else None
        mset = {m.upper() for m in methods} if methods else None
        results: List[RequestRecord] = []
        for rid in self._order:
            rec = self._records[rid]
            if pat and not pat.search(rec.url or ""):
                continue
            if types and (rec.resource_type or "").lower() not in types:
                continue
            if mset and (rec.method or "").upper() not in mset:
                continue
            if status_range is not None:
                lo, hi = status_range
                if rec.status is None or not (lo <= rec.status <= hi):
                    continue
            results.append(rec)
        return results

    def find(self, request_id: str) -> Optional[RequestRecord]:
        return self._records.get(request_id)

    def find_by_url(self, url_regex: str) -> List[RequestRecord]:
        return self.list(url_regex=url_regex)

    # -------- 响应体 --------
    async def get_body(self, request_id: str) -> Tuple[str, bool]:
        """按需读取响应体。返回 (body, base64Encoded)。"""
        result = await self._client.send(
            "Network.getResponseBody", {"requestId": request_id}
        )
        body = result.get("body", "")
        b64 = bool(result.get("base64Encoded", False))
        rec = self._records.get(request_id)
        if rec is not None:
            rec.body = body
            rec.body_base64 = b64
        return body, b64

    def all_records(self) -> List[RequestRecord]:
        return [self._records[rid] for rid in self._order]

    def get_latest_headers(self, host: str) -> Dict[str, str]:
        """返回指定 host 最近一次 XHR/Fetch 请求头快照（含 Cookie 等）。"""
        return dict(self._latest_headers.get(host, {}))

    async def get_cookies(self) -> List[Dict[str, Any]]:
        """通过 CDP Network.getAllCookies 获取浏览器当前所有 Cookie。"""
        result = await self._client.send("Network.getAllCookies")
        return result.get("cookies", [])

    async def build_headers_for_url(self, url: str) -> Dict[str, str]:
        """为指定 URL 构建可用的请求头。
        优先用 XHR 捕获到的完整快照，没有就用 CDP 拿 Cookie 拼一个基础头。
        """
        from urllib.parse import urlparse
        host = urlparse(url).netloc
        # 优先：已有完整快照
        snap = self._latest_headers.get(host)
        if snap:
            return dict(snap)
        # 兜底：从浏览器拿 cookie + 构造基础头
        cookies = await self.get_cookies()
        cookie_str = self._format_cookies_for_url(cookies, url)
        headers: Dict[str, str] = {
            "Cookie": cookie_str,
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "X-Requested-With": "XMLHttpRequest",
            "Referer": url,
            "User-Agent": "Mozilla/5.0",
        }
        if not cookie_str:
            headers.pop("Cookie", None)
        return headers

    @staticmethod
    def _format_cookies_for_url(cookies: List[Dict[str, Any]], url: str) -> str:
        """从全部 cookies 中筛选匹配 url 的，并拼成 Cookie 请求头字符串。"""
        from urllib.parse import urlparse
        parsed = urlparse(url)
        host = parsed.hostname or ""
        path = parsed.path or "/"
        matched: Dict[str, str] = {}
        for c in cookies:
            domain = c.get("domain", "")
            cpath = c.get("path", "/")
            name = c.get("name", "")
            value = c.get("value", "")
            if not name:
                continue
            # 简单的域名匹配
            if host and not (host == domain or host.endswith(domain.lstrip(".")) or domain.startswith(".") and host.endswith(domain)):
                continue
            # 简单的路径匹配
            if not path.startswith(cpath.rstrip("/") or "/"):
                continue
            matched[name] = value
        return "; ".join(f"{k}={v}" for k, v in matched.items())

    # -------- WebSocket 查询 --------
    def list_websockets(self, url_regex: Optional[str] = None) -> List[WebSocketRecord]:
        """列出 WebSocket 连接记录。"""
        pat = re.compile(url_regex) if url_regex else None
        results: List[WebSocketRecord] = []
        for rid in self._ws_order:
            rec = self._ws_records[rid]
            if pat and not pat.search(rec.url or ""):
                continue
            results.append(rec)
        return results

    def find_websocket(self, request_id: str) -> Optional[WebSocketRecord]:
        """按 request_id 查找 WebSocket 记录。"""
        return self._ws_records.get(request_id)

    def all_websocket_records(self) -> List[WebSocketRecord]:
        """返回所有 WebSocket 记录（按创建顺序）。"""
        return [self._ws_records[rid] for rid in self._ws_order]
