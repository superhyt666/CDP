# Checklist

- [x] 能够通过 `http://host:port/json` 成功列出浏览器 page targets
- [x] CDP WebSocket 客户端能正常 send 命令并接收事件
- [x] `Network.enable` 后能持续捕获 requestWillBeSent / responseReceived / loadingFinished / loadingFailed
- [x] 内存中按 `requestId` 合并出完整记录（含 url/method/status/resourceType/headers/timing）
- [x] `get-body` 能按需返回响应体，并正确处理 `base64Encoded`
- [x] 过滤参数（URL 正则、type、method、status 范围）行为符合预期
- [x] CLI 子命令 `list-targets` / `watch` / `list` / `get-body` / `export` 可用
- [x] `watch` 支持 Ctrl+C 优雅退出，不抛未捕获异常
- [x] `export --with-body` 生成的 JSON 可被再次加载并包含全部记录
- [x] 连接失败时给出明确错误信息并以非零状态退出
