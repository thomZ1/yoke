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

## 从一次请求看实现

入口是 [cli.start](../../yoke/cli.py)。[runtime.configure](../../yoke/runtime.py) 合并可信 TOML、显式参数和本机偏好，[connect](../../yoke/runtime.py) 选择模型。模型、HTTP 客户端、MCP 服务由同一个 AsyncExitStack 管理。退出或切换提供方先释放本轮资源。未命名会话切换时重建上下文，命名会话拒绝切换。

```text
CLI → Session.turn → Session.loop
                        ├─ begin / clock          注入当前任务、时区和工作区
                        ├─ catalog                刷新目录，排除重名
                        ├─ Context.request        预算检查 → 必要时压缩 → 调用模型
                        ├─ record                 校验整批调用 ID 后写入历史
                        ├─ run_tools              每个 call_id 各有一个结果
                        │    └─ authorize → 记录意图 → handler → 结果回填 → 下一步
                        └─ finish                 提取答复或等待补证
```

阅读时先看 [Session.loop](../../yoke/core.py)，再看 [authorize 和 dispatch](../../yoke/tools.py)。运行 [离线样板](../../examples/minimal.py) 时，第一次模型决策请求 inventory，第二次读取回填的版本，两个请求共用一份历史。要替换规则模型，只需实现异步函数 `model(history, specs) -> list[dict]`。它返回 message、reasoning 或带唯一 call_id 的 function_call 项。只有工具分发器能执行动作。样板没有自定义模型基类、依赖注入容器和额外事件总线。

### 哪些内容进入模型

1. 首条 developer 消息包含通用规则和 Skill 索引。正文由 load_skill 按需读取，显式 --skill 则在开始时注入。时钟在每轮和满五分钟、跨日或时区变化时更新。
2. 每步提供可见工具的结构定义。MCP 使用标准工具协议，服务名与工具名合成 Yoke 名称，执行仍使用原名。浏览器通过同一机制注册，托管检索由 web_search 和 web_fetch 并行于 MCP 注册。
3. 模型输入与工具 Schema 一起估算开销。工具输出先限制大小再入历史。历史整理使用确定性摘录，不额外发起摘要推理。保留头部规则、原始目标、新任务和近期成组结果。存档另含被替换的内容，适合本机复盘。详见[上下文与会话](../context.md)。
4. 只有已确认的完整回复可调度。非交互终端需要审批时直接拒绝。批内动作失败后跳过后续非读操作。写入或输入失联会标记结果未知，禁止后续写操作。正常退出、异常和取消均为尚未执行的调用补齐结果。进程被强杀时只依靠事件日志提示人工核查，不承诺自动补偿。

### 外部接入路线

| 能力 | 对应配置或入口 | 选择依据与边界 |
|---|---|---|
| 模型和传输 | [提供方配置](../providers.md) | 规范化协议差异，保留 ChatGPT 的直接流式路径。自定义协议只覆盖函数调用需要的字段。 |
| 本机 MCP 和 Skill | [导入规则](../mcp.md) | 用户选择可信声明。源端禁用优先，额外授权留在 Yoke。不会从当前工作区自动发现可执行配置。 |
| 应用控制 | [Mac 单窗口](../macos.md)和[浏览器配置](../mcp.md#隔离浏览器) | 操作前重新核对，操作后重新观察。浏览器与 Mac 的权限边界不同。 |
| 资源上限 | [上下文参数](../context.md) | 可以按提供方覆盖 window_tokens。估算不等于账单。过大模板、单条超长输入和图片仍可能需要调用者缩减。 |

### 为什么保留这些边界

- [Claude Code 权限规则](https://code.claude.com/docs/en/permissions)与[工具发现机制](https://code.claude.com/docs/en/mcp)将能看见工具和能执行工具分开处理。Yoke 在构造目录时缩小可见面，在每次调用时再检查 Schema、权限、目标。单纯允许进程启动并不能隔离该进程，stdio 只应接可信程序。
- [DSH 工具结果剪裁](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md)与整体压缩解决不同问题。前者限制一次异常输出，后者控制长期累加。Yoke 采用便于断言的本地摘录，代价是可能漏掉早期细节。涉及批准状态和重复调用的事实保存在程序状态中。
- Codex 的插件宿主、ChatGPT 的托管搜索和通用 MCP 分属三条路径。自动复制插件条目不能建立宿主能力。默认只注册已能直接访问的检索工具，网络动作仍要确认。可移植的是显式服务声明，授权缓存不随之复制。

## 重点对照：一次超长会话如何继续

| 实现 | 触发和历史重组 | 给样板的启发 |
|---|---|---|
| [Codex 本地压缩路径](https://github.com/openai/codex/blob/main/codex-rs/core/src/compact.rs) | 生成带前缀的摘要，用 build_compacted_history 构造替代历史。对待处理输入与初始上下文的插入位置有专门逻辑 | 历史重写只能发生在安全边界。Yoke 有待结算调用时禁止压缩，模型尚未确认的调用不执行。 |
| [DSH compaction-basic](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md) | 依据目标模型的容量决定是否提前压缩，也能在提供方识别到明确超窗时缩减后重试。摘要推理本身增加一次请求 | 统一映射错误，避免把普通 400、额度耗尽或断流误认为超窗。自动恢复只重发推理，绝不重跑已完成工具。 |
| [Claude Code 上下文窗口](https://code.claude.com/docs/en/how-claude-code-works) | 自动摘要，也可通过 /context 查看占用，通过 /compact 指明摘要重点。早期细节可能遗失，长期规则另存 | 操作权限、未确认写入和已使用的调用 ID 都保留在程序状态。Yoke 的 /compact 没有自然语言重点参数，固定规则由程序重新注入。 |

举例，模型一轮内连续发出 A、B 两个函数调用时，历史中含有 A、B、结果 A、结果 B。即使超窗也不能只留下结果 B。Yoke 在整批结果之后选择切点，可将整组压为不可执行的文本摘录，保留原 ID 集合拦截重复请求。对尚无历史可压缩的单条巨大输入直接报告上限。相关反例见[上下文测试](../../tests/test_context.py)。
