# CDP 浏览器 Network 监控工具 Spec

## Why
开发与测试过程中经常需要抓取浏览器实际发起的网络请求（XHR/Fetch/Doc 等）用于分析接口、复现问题、提取数据。直接使用 Chrome DevTools Protocol（CDP）连接已运行的浏览器，比抓包工具更轻量、比 Selenium 更贴近真实用户会话，可在用户需要时按需读取。

## What Changes
- 新增 Python 工具包 `cdp_network_monitor`，可连接到已开启远程调试端口的 Chromium/Chrome/Edge 浏览器。
- 通过 CDP `Network` 域订阅事件，在内存中缓存请求/响应元数据与响应体。
- 提供命令行入口与可编程 API，支持启动监控、列出已捕获请求、按条件筛选、读取响应体、导出为 JSON/HAR-like 文件。
- 提供基础过滤（URL 正则、资源类型、状态码）以避免内存膨胀。

## Impact
- 受影响能力：浏览器流量观测、接口数据提取。
- 受影响代码：新增目录 `cdp_network_monitor/`、入口 `cdp_network_monitor/__main__.py`、依赖声明 `requirements.txt`。
- 运行环境：用户需以 `--remote-debugging-port=9222` 启动浏览器。

## ADDED Requirements

### Requirement: 连接到浏览器
系统 SHALL 通过 CDP 远程调试端口连接到正在运行的浏览器，并自动发现可用 target（page）。

#### Scenario: 成功连接
- **WHEN** 用户指定 host/port 且浏览器已开启远程调试
- **THEN** 工具列出当前可用 page target 并允许选择附加

#### Scenario: 连接失败
- **WHEN** 端口不可达或无 page target
- **THEN** 工具输出明确错误信息并以非零状态退出

### Requirement: 监控 Network 事件
系统 SHALL 订阅 `Network.requestWillBeSent` / `Network.responseReceived` / `Network.loadingFinished` / `Network.loadingFailed` 事件，并在内存中维护以 `requestId` 为主键的记录。

#### Scenario: 捕获完整请求
- **WHEN** 页面发起 HTTP/HTTPS 请求并完成
- **THEN** 记录中包含 method、url、status、resourceType、requestHeaders、responseHeaders、timing 与 size

### Requirement: 按需读取响应体
系统 SHALL 提供按 `requestId` 或 URL 匹配读取响应体的接口；响应体仅在用户请求时通过 `Network.getResponseBody` 拉取（不预先全部下载）。

#### Scenario: 读取 JSON 响应
- **WHEN** 用户对某条请求调用读取响应体
- **THEN** 返回字符串形式的 body 与 `base64Encoded` 标志，对 JSON 内容尝试解析后回显

### Requirement: 过滤与查询
系统 SHALL 支持按 URL 正则、resourceType、HTTP method、status 范围对捕获记录进行过滤与列出。

#### Scenario: 过滤 XHR
- **WHEN** 用户指定 `--type XHR,Fetch`
- **THEN** 仅展示对应类型的请求

### Requirement: 命令行交互
系统 SHALL 提供 CLI 子命令：`list-targets`、`watch`、`list`、`get-body`、`export`。

#### Scenario: 交互式监控
- **WHEN** 用户运行 `watch`
- **THEN** 实时打印新捕获请求摘要，并支持 Ctrl+C 优雅退出

### Requirement: 导出捕获结果
系统 SHALL 支持将当前内存中的记录（含或不含响应体）导出为 JSON 文件。

#### Scenario: 导出全部
- **WHEN** 用户调用 `export --output traffic.json --with-body`
- **THEN** 生成包含所有记录与响应体的 JSON 文件
