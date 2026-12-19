# Yoke 样板工程设计

目标是让读者能沿一条 Python 调用链追踪一次对话，替换模型、接入工具、复现长任务。保留上一版的独立 ChatGPT 授权、旧 API 和显式 Codex 兼容入口。所有新权限由用户配置，安装或读取偏好不会自动执行第三方程序。

## 调研和取舍

| 问题 | 可核对的做法 | Yoke 的选择 |
|---|---|---|
| 谁负责执行 | [DSH 主循环](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.md)驱动步骤，将工具执行交给注册表。[Claude Code 工作方式](https://code.claude.com/docs/en/how-claude-code-works)描述收集上下文、执行、验证的迭代 | 循环只管观察、决策和回填。串行调度，保留批次 ID、审批和中途失败的结算。避免实现通用插件容器。 |
| 接入外部能力 | [Codex MCP](https://developers.openai.com/codex/mcp/)支持 stdio、HTTP 和按服务筛选工具。[DSH MCP](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/README.md)在进程层筛选环境，区分远端传输和本机命令。[Claude Code MCP](https://code.claude.com/docs/en/mcp)按作用域配置，支持延迟加载和限制大结果 | 仅读用户指定的本地配置来源。选择服务后仍需工具白名单。保留原工具名映射。用 SDK 管传输生命周期。先筛选工具再测算上下文，保留现有输出上限。 |
| 长任务 | [Codex 压缩源码](https://github.com/openai/codex/blob/main/codex-rs/core/src/compact.rs)将摘要与保留项重新装配。[DSH 基础压缩](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md)支持预压缩、错误恢复、按模型预算和手动命令 | 消息与工具定义一起估算，保留任务和近期完整调用。自动或手动压缩，真实溢出最多恢复一次。可选私有会话存档，保存前后分离。 |
| 模型差异 | [Codex 提供方配置](https://developers.openai.com/codex/config-reference/)分离地址、凭据和协议。[DeepSeek Responses 兼容表](https://api-docs.deepseek.com/zh-cn/guides/responses_api/)明确 include、加密推理和 developer 角色存在差异 | 同一模型函数签名，路由层选择 ChatGPT、OpenAI、DeepSeek 或自定义兼容端点。通过适配器处理角色、工具、推理历史。切换服务需明确选择，避免静默转发历史或换计费账户。 |
| 桌面与浏览器 | [Claude Code 电脑控制](https://code.claude.com/docs/en/computer-use)按应用授权，限制可见内容。[Playwright MCP](https://github.com/microsoft/playwright-mcp)支持隔离配置 | 浏览器用独立临时配置。桌面按应用授权，观察与动作单独确认，拒绝过期目标。宿主内置插件不能当成可移植的 MCP 配置。 |

Claude Code 部分依据公开产品文档。Codex 和 DSH 同时参照开源实现。上表是工程取舍，具体支持边界由验收记录说明。
