# Tasks

- [x] Task 1: 初始化项目骨架
  - [x] SubTask 1.1: 创建 `cdp_network_monitor/` 包目录与 `__init__.py`
  - [x] SubTask 1.2: 写 `requirements.txt`，声明 `websockets`、`requests` 依赖
  - [ ] SubTask 1.3: 在 `README.md` 简要说明浏览器启动参数 `--remote-debugging-port=9222`（仅在用户后续要求时再写）

- [x] Task 2: 实现 CDP 连接层
  - [x] SubTask 2.1: 通过 HTTP `http://host:port/json` 列出 target
  - [x] SubTask 2.2: 封装基于 `websockets` 的 CDP 客户端，支持 `send(method, params)` 与事件回调注册
  - [x] SubTask 2.3: 支持选择 target 并附加（attach）

- [x] Task 3: 实现 Network 监控器
  - [x] SubTask 3.1: 启用 `Network.enable`，订阅四类事件
  - [x] SubTask 3.2: 维护 `requestId -> record` 字典，合并 request/response/finish/fail
  - [x] SubTask 3.3: 提供 `get_body(request_id)` 异步方法，按需调用 `Network.getResponseBody`

- [x] Task 4: 过滤与查询 API
  - [x] SubTask 4.1: 支持 URL 正则、resourceType、method、status 过滤
  - [x] SubTask 4.2: 提供 `list()` / `find()` 编程接口

- [x] Task 5: 实现 CLI 入口
  - [x] SubTask 5.1: `argparse` 子命令 `list-targets` / `watch` / `list` / `get-body` / `export`
  - [x] SubTask 5.2: `watch` 子命令实时打印请求摘要（method status url）
  - [x] SubTask 5.3: `export` 支持 `--with-body` 选项

- [x] Task 6: 基础校验
  - [x] SubTask 6.1: 编写一个 `examples/demo.py` 演示编程方式使用
  - [x] SubTask 6.2: 手动运行验证：`list-targets` 已能列出当前浏览器 page target；`--help` 正常输出；语法检查通过

# Task Dependencies
- Task 3 依赖 Task 2
- Task 4、Task 5 依赖 Task 3
- Task 6 依赖 Task 5
