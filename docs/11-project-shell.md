# Python 项目开发沙箱设计

基线 1d0e166。沿用 macOS Seatbelt 和普通工具调用，独立模型与订阅模型共用。参考 [Codex 执行器](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/unified_exec.rs)、[Claude 沙箱](https://code.claude.com/docs/en/sandbox-reference)、[OpenCode 命令](https://opencode.ai/docs/tools/)。

1. 识别项目 .venv，普通 Shell 只读和执行，保护凭据和元数据。对精确的 git status、diff、log 提供受控只读路径，支持 linked worktree，禁止写索引、配置、执行外部扩展。普通命令不直接开放 .git。
2. 审批分 allow、ask、deny。默认对严格匹配的 Git 查询自动放行，测试和写入可明确按会话授权。其他命令逐次批准，不能从前缀推导复合命令权限。模式、插件和未确认操作检查优先。网络、安装与后台输入需要独立授权。
3. 命令默认 120 秒，整轮 1800 秒，拆分工具超时。提供后台启动、增量轮询、输入、停止及退出清理。进程归当前会话，沿用环境白名单、输出上限和进程组清理。
4. 默认离线。普通网络命令通过本机代理按域名或特定回环端口授权，拒绝直连及私网跳转。依赖安装通过受限 pip 入口，仅允许批准的包写入项目虚拟环境。绝不回退到无隔离执行。真实验证联网与拒绝。
5. 原生沙箱仅覆盖受管子进程。项目代码、依赖和现有虚拟环境必须可信。保留人工审批，避免给模型任意配置策略的能力。

## 实现边界

- `shell.py` 组装工具，`policy.py` 决定是否询问，`tools.py` 在审批前校验并在审批后复查目标。`runner.py` 管理进程，`sandbox.py` 构造 Seatbelt 参数。模型只提交工具参数，无权改变策略。顶层 `turn_seconds` 默认 1800，仍是单轮上限。
- `[shell].approval` 的 `always` 对每条前台 Shell 命令询问。`on-request` 自动执行 `git_read.py` 枚举的查询，限制 Git 子进程、锁和外部扩展。`auto` 另允许 `pytest`、`pytest -q`、`python -m pytest`、`python -m pytest -q` 和 `ruff check .`。测试可能执行项目代码，只对可信项目使用。会话批准按完整文本匹配，不固定文件版本。
- 普通命令只读已有 `.venv`，不负责初建。若硬链接预检失败，使用独立副本，例如以 `uv --link-mode copy` 安装依赖。需修改 Git 或新建环境时由用户在外部终端操作。
- `shell_network` 由宿主先发一次审批过的 GET。HTTPS 限精确域名和 443 端口，解析后拒绝非公网 IP 并固定连接地址。HTTP 仅允许列出的 `127.0.0.1` 端口。不跟随重定向。响应上限 1 MB，公网仅支持未压缩的 HTML、纯文本和 JSON。命令通过 `$YOKE_URL` 读取临时回环服务里的这一份响应，无通用代理、POST 或自由联网。需注意 GET 本身可能产生副作用，审批前检查地址和查询参数。
- `pip_install` 单独批准精确包名与版本及其依赖。宿主使用独立临时目录、最小环境和 Python 自带的 pip 下载 PyPI wheel，下载进程不在 Seatbelt 内。项目解释器仅在断网沙箱内安装，可写临时目录和 `.venv`。依赖树没有逐项锁定，仅支持与宿主兼容的 wheel。新依赖将影响后续代码执行。
- `process_start` 返回当前会话的随机 ID，`process_poll` 取增量并回收最终状态，`process_write` 发送输入，空串关闭 stdin，`process_stop` 终止进程组。除轮询外都要审批。每会话最多 8 个未回收任务。切换权限或退出回收原进程组，主动另建进程组的后代不保证回收。
