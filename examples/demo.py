"""演示：附加到当前浏览器，监控 30 秒，列出 XHR/WebSocket 请求并读取响应体。

运行前请用以下命令启动 Chrome/Edge：
    chrome --remote-debugging-port=9222
然后访问任意页面再运行：
    python examples/demo.py
"""
from __future__ import annotations

import asyncio
import json

from cdp_network_monitor import CDPClient, NetworkMonitor, list_targets


async def main() -> None:
    # 列出 target（默认排除 devtools://、chrome:// 等内部页面）
    targets = list_targets("127.0.0.1", 9222)
    if not targets:
        print("没有可用 page target，请先在浏览器中打开一个页面。")
        return

    # 选择第一个业务页面
    target = targets[0]
    print(f"附加到: {target.title} ({target.url})")

    client = CDPClient(target.web_socket_debugger_url)
    await client.connect()

    # 创建 monitor（启用自动获取响应体，限制最大 10MB）
    monitor = NetworkMonitor(client, auto_fetch_body=True, body_max_size=10 * 1024 * 1024)
    await monitor.start()

    # WebSocket 帧实时回调（可选）
    def on_ws_frame(frame, ws_rec):
        direction = "←" if frame.direction == "received" else "→" if frame.direction == "sent" else "⚠"
        payload_preview = frame.payload[:100] if len(frame.payload) > 100 else frame.payload
        print(f"[WS {direction}] {payload_preview}")

    monitor.on_ws_frame(on_ws_frame)

    try:
        print("监控 30 秒，请在浏览器中操作...")
        await asyncio.sleep(30)

        # HTTP/XHR/Fetch 请求
        xhrs = monitor.list(resource_types=["XHR", "Fetch"])
        print(f"\n抓到 {len(xhrs)} 条 XHR/Fetch 请求:")
        for rec in xhrs[:10]:
            print(f"  {rec.method} {rec.status} {rec.url}")
            if rec.body:
                preview = rec.body[:200] if not rec.body_base64 else "<base64>"
                print(f"    body: {preview}...")

        # WebSocket 连接
        ws_records = monitor.list_websockets()
        print(f"\n抓到 {len(ws_records)} 条 WebSocket 连接:")
        for ws in ws_records:
            print(f"  {ws.url} (frames: {len(ws.frames)})")
            # 显示最近 5 帧
            for frame in ws.frames[-5:]:
                direction = "←" if frame.direction == "received" else "→" if frame.direction == "sent" else "⚠"
                payload_preview = frame.payload[:100] if len(frame.payload) > 100 else frame.payload
                print(f"    [{direction}] {payload_preview}")

    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
