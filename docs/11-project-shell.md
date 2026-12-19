# Python 项目开发沙箱设计

基线 1d0e166。沿用 macOS Seatbelt 和普通工具调用，独立模型与订阅模型共用。参考 [Codex 执行器](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/unified_exec.rs)、[Claude 沙箱](https://code.claude.com/docs/en/sandbox-reference)、[OpenCode 命令](https://opencode.ai/docs/tools/)。

1. 识别项目 .venv，普通 Shell 只读和执行，保护凭据和元数据。对精确的 git status、diff、log 提供受控只读路径，支持 linked worktree，禁止写索引、配置、执行外部扩展。普通命令不直接开放 .git。
2. 审批分 allow、ask、deny。默认对严格匹配的 Git 查询自动放行，测试和写入可明确按会话授权。其他命令逐次批准，不能从前缀推导复合命令权限。模式、插件和未确认操作检查优先。网络、安装与后台输入需要独立授权。
3. 命令默认 120 秒，整轮 1800 秒，拆分工具超时。提供后台启动、增量轮询、输入、停止及退出清理。进程归当前会话，沿用环境白名单、输出上限和进程组清理。
4. 默认离线。普通网络命令通过本机代理按域名或特定回环端口授权，拒绝直连及私网跳转。依赖安装通过受限 pip 入口，仅允许批准的包写入项目虚拟环境。绝不回退到无隔离执行。真实验证联网与拒绝。
5. 原生沙箱仅覆盖受管子进程。项目代码、依赖和现有虚拟环境必须可信。保留人工审批，避免给模型任意配置策略的能力。
