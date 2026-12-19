# Python CLI 最小 Agent Harness 技术设计

设计稿 v0.1 · 2026-12-19 · 配套 [核心用户故事与验收](02-harness-acceptance.md)

**建议先实现一个单进程、单会话、串行执行的循环。** 模型只提出动作，Python 负责提供上下文、检查权限、执行动作、把真实结果交回模型，并在完成、失败、取消或超限时退出。先用一套函数调用协议打通全程。Skill、MCP、联网与电脑控制都复用这个循环。

贯穿示例是“按今天的发布检查流程，查本地项目和登记版本，核实官网公告，把结果填进桌面草稿，保存，不发布”。这个任务需要同时理解时间、读取流程、调工具、处理外部数据并验证界面。只接通聊天 API 无法完成它。

## 1. 各项目哪些实现值得借鉴

以下为公开源码、维护者设计文档和产品说明的调研，链接指向各项证据。仓库分支与在线文档会更新，未逐个安装运行。没有可靠依据的默认行为不作推断。后文的命令、预算和安全默认值均为本方案选择。

| 参考对象 | 能从一手材料确认的机制 | 在 Python 里如何取舍 |
|---|---|---|
| [Pi Agent](https://github.com/earendil-works/pi/blob/main/packages/agent/README.md) | [循环源码](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent-loop.ts)把内部消息转换、模型请求、工具执行和事件分开。[技能](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/skills.md)先提供名称、描述、路径，可显式指定。当前 [MCP 文档](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/mcp.md)有内置扩展，支持直接、延迟和代码方式访问，SDK 装配与 CLI 有区别。 | 学它的循环和事件边界。先直接暴露选定工具，省掉代码执行模式。 |
| [DSH，即 DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) | [agent-loop](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.md)按步取历史与可见工具，由注册表执行整批调用。[技能](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/tool-skill/README.md)显式加载与模型调用共用渲染器。[MCP 桥](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/mcp/mcp-client/src/tools.ts)保留原名映射。 | 分离循环与分发，保留调用开始和结果两个记录。用构造函数装配模块，暂省通用插件容器。 |
| [OpenCode](https://github.com/anomalyco/opencode/blob/dev/specs/v2/tools.md) | 工具实现持有执行函数，给模型的是数据定义。[工具文档](https://opencode.ai/docs/tools/)中读文件、改文件、搜索、抓取各有权限资源。[Skill](https://opencode.ai/docs/skills/)可按需调用，[本地和远端 MCP](https://opencode.ai/docs/mcp-servers/)接入同一使用面。 | 权限看工具和具体目标，例如写哪个文件、请求哪个 URL。函数对象、令牌、连接不进提示词。 |
| [Codex CLI](https://openai.com/index/unrolling-the-codex-agent-loop/) | 同一请求可以有客户端函数、服务端搜索和 MCP 来源的工具。[执行协调源码](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/orchestrator.rs)处理审批、沙箱选择和重试。[环境测试](https://github.com/openai/codex/blob/main/codex-rs/core/tests/suite/prompt_caching.rs)检查日期、时区和 cwd。[Skill 文档](https://developers.openai.com/codex/skills/)显示初始目录字段会随版本变动。 | 保留工具执行位置、权限范围和稳定的提示前缀。第一版由本地统一执行，避免对托管动作产生错误的拦截预期。 |
| [Claude Code](https://code.claude.com/docs/en/how-claude-code-works) | 公开行为强调收集信息、采取行动、验证结果。[工具表](https://code.claude.com/docs/en/tools-reference)区分 Skill、WebSearch、WebFetch。[MCP](https://code.claude.com/docs/en/mcp)可延迟加载定义。[CLI 电脑控制](https://code.claude.com/docs/en/computer-use)涉及交互会话、系统权限和按应用授权。 | 参照可观察行为。把验证结果列为完成条件，不推断其内部代码。 |
| [OpenAI Agents SDK for Python](https://openai.github.io/openai-agents-python/running_agents/) | Runner 有最终输出、调用轮数上限和工具名冲突处理。 | 可作为循环行为对照。首版自己写小循环，便于精确检查消息和动作，无需再套一个 Runner。 |

**两个容易误判的差异。** [DSH 的时间组件](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/context/time-context/README.md)按适用步骤追加时钟读数，默认间隔十分钟，是否启用取决于组合。Codex 的环境字段能证明模型看到了日期和时区，不能据此假定它每秒都知道当前时间。[DSH Web](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/web/web/README.md)可替换搜索与抓取后端，[Codex 的搜索配置](https://developers.openai.com/codex/config-basic/)区分缓存和实时等模式。验收“今天”时必须分别验证日期边界与信息来源。

## 2. 边界和最小模块

| 层 | 交付范围 | 暂缓 |
|---|---|---|
| M0 运行内核 | 一次性命令和同进程 REPL、模型适配、会话消息、工具表、校验与审批、时间、取消、限额、结构化事件、工作区读写 | 多代理、规划器、长期记忆、跨进程自动续跑、通用 Shell |
| M1 扩展与联网 | 本地 Skill 目录、可信 stdio MCP 客户端、搜索、正文抓取、来源记录 | 远端 OAuth、MCP prompts/resources、在线安装插件、任意 URL 抓取 |
| M2 电脑控制 | 隔离桌面的观察、点击、输入、按键、回读及接管 | 直接控制个人整台 Mac、后台无人值守点击、跨应用工作流 |

**覆盖本次需求需要 M0、M1、M2 全部通过。** 浏览器自动化是可选补充。纯文本模型仍能跑 M0/M1，M2 的截图方案要求模型能消费图像工具结果。

```text
stdin / argv → CLI → Session.run_turn → ModelAdapter → 模型
                         ↑     ↓ 调用列表
                有界结果 │   Dispatcher → 参数校验 → Policy → 执行器
                         └───────┬─────────────────────────────┘
                                 ├─ 本地文件 / Clock / SkillStore
                                 ├─ MCP Client → 可信子进程
                                 ├─ WebClient → 搜索服务 / 许可站点
                                 └─ DesktopClient → 隔离桌面
          每一阶段 → EventSink → stderr 或 stdout JSONL + 本地审计文件
```

Python 3.12，标准库用 argparse、asyncio、tomllib、pathlib、zoneinfo、json。选一个支持工具及图片输入的 Responses 模型，依赖 openai、jsonschema、PyYAML、mcp 和 HTTP 客户端。桌面驱动装在独立环境。锁定实测依赖版本，尤其不要混用 MCP Python SDK 的 v1 和 v2 API。测试替身随构造函数传入。

| 文件建议 | 最小接口及职责 |
|---|---|
| `cli.py` | 解析参数、加载可信用户配置、选输出模式、处理信号和交互授权。 |
| `loop.py` | `run_turn(session, text, deps) -> Outcome`。唯一决定何时再问模型的模块。 |
| `provider.py` | `complete(history, declarations, deadline) -> Step`。厂商协议、完整响应检查、工具结果编码、用量。 |
| `context.py` | 系统规则、时钟、会话消息、Skill 索引及正文。构造上下文时不执行文件里的命令。 |
| `tools.py` | 注册表、分发、文件工具、输出限长。内置与外部工具遵守同一契约。 |
| `policy.py` | `decide(spec, normalized_args, grants) -> allow/ask/deny`。审批只能来自可信终端。 |
| `mcp_bridge.py`、`web.py`、`desktop.py` | 三个适配器只处理各自协议、资源生命周期和结果转换。 |
| `events.py` | `emit(event)`、脱敏、动作日志顺序、最终状态与证据索引。 |

## 3. CLI 和配置约定

以下均为拟议接口，仓库目前只交付设计和验收文档。命令名暂取 `zetta`。

```sh
zetta doctor                         # 检查配置、可选能力和缺失依赖，默认不启动外部程序
zetta tools list                     # 连接已批准的服务，列出可见名、来源、权限
zetta skills list                    # 仅索引
zetta chat --workspace ./demo        # 交互审批，/exit 结束
zetta run --workspace ./demo --skill release-check --json "核对今天的发布公告，只读"
zetta run --workspace ./demo --desktop lab "核对版本，保存桌面草稿，不发布"
```

- `run` 接受一个任务，`chat` 每条输入开启一个 turn。每轮可包含多个 step，每步是一次模型请求及随后的零至多个调用。新进程默认新会话。
- 文本模式 stdout 只发最终答复，进度和确认走终端。`--json` 的 stdout 每行一个事件，最后一条为 `turn.end`，含可公开的答复。机器模式或无 TTY 不等待输入，遇到 ask 以 blocked 停止。需写操作时使用交互终端。
- 退出码按单轮定义。0 完成，2 配置或显式依赖不可用，3 拒绝或待授权，4 模型/协议/必要工具失败或结果不确定，5 超限，130 取消。chat 单轮失败后可继续，未知副作用须先人工核对。
- 用户侧配置置于 `~/.config/zetta/config.toml`。工作区不能自行添加可执行程序、授信、密钥或扩大权限。示例中的只读联网命令使用 --json，需预先允许具体的公开查询模板和目标域，否则按预期退出 3。以下参数是示例，`.example` 仅为测试占位域名。

```toml
timezone = "Asia/Shanghai"
max_steps = 16
max_calls = 24
turn_seconds = 180
tool_seconds = 15
model_env = "ZETTA_MODEL"
skill_roots = ["~/.config/zetta/skills"]

[mcp.inventory]
command = "/opt/demo/venv/bin/python"
args = ["-m", "demo_inventory"]
tools = ["get_version"]
read_only = ["get_version"]

[web]
provider = "brave"
api_key_env = "BRAVE_SEARCH_API_KEY"
fetch_hosts = ["releases.example"]

[desktop.lab]
transport = "isolated-worker"
app = "DraftPad"
```

## 4. 一次模型请求怎样变成真实动作

### 4.1 数据契约

| 对象 | 必要字段和约束 |
|---|---|
| ToolSpec | `name, description, input_schema, source, effect, handler`。仅前三项转给模型。effect 由宿主配置，可取 read、write、network、screen、input、unknown。 |
| Step | `output_items, calls[], text, status, usage`。保留厂商要求回传的原始输出项，另解析出调用列表。 |
| Call | `call_id, name, arguments_json`。仅在完整响应后解析。批次先查 ID 非空且未重复。 |
| Result | `call_id, ok, blocks[], error, truncated, evidence_ids[]`。blocks 保序，支持 text、json、image。错误含 code、简述、是否可由模型修正。 |
| Evidence | `id, kind, origin, observed_at, digest, excerpt`。保存来源定位和受限片段。网页附最终 URL，桌面附 frame_id。 |
| Outcome | `status, answer, evidence_ids, unresolved_effects`。发生无法确认的副作用时禁止宣称成功。 |

以 [Responses 函数调用](https://developers.openai.com/api/docs/guides/function-calling/)为例，首版选非流式，`store=false`，在进程内维护历史。模型返回的完整 output 先追加，再为每个调用追加对应结果。按[推理模型回传要求](https://developers.openai.com/api/docs/guides/reasoning)保留所需不透明项，不把它们打印到审计文件。只把 `output_text` 拼回提示词会丢掉调用关系。

```json
{"type":"function","name":"read_file","description":"读取工作区 UTF-8 文本","strict":true,"parameters":{"type":"object","properties":{"path":{"type":"string"}},"required":["path"],"additionalProperties":false}}
```

```json
[
  {"type":"function_call","call_id":"c1","name":"read_file","arguments":"{\"path\":\"project.json\"}"},
  {"type":"function_call_output","call_id":"c1","output":"{\"ok\":true,\"project\":\"Orchid\"}"}
]
```

第二段只展示关联字段。真实响应中的 item id 与 call_id 分开保存，配对用后者。图片结果编码为工具输出中的输入图片块和文本块，不能只给远端模型一个本地路径。若供应商不支持所需块，启动时关掉相应工具并说明原因。

### 4.2 循环伪代码

```python
async def run_turn(s, user, deps):
    budget = deps.new_budget()
    verification_requested = False
    s.append_context(deps.clock.read(), deps.skills.index())
    s.load_explicit_skill_if_selected()
    s.append_user(user)
    while budget.can_request():
        s.refresh_time_if_needed()
        visible = deps.registry.snapshot()
        budget.check_context(s, visible)
        step = await deps.model.complete(s.history, visible.schemas, budget.deadline)
        budget.charge_step(step.usage)
        validate_complete_response_and_ids(step, s)
        s.append_items(step.output_items)
        if not step.calls:
            check = deps.verify(s.evidence, step)
            if check.needs_observation and not verification_requested:
                s.append_runtime_notice("verification_required", check.missing)
                verification_requested = True
                continue
            return finish_after_checks(step, s, check)
        if len(step.calls) > budget.calls_left:
            return close_batch_and_stop(s, step.calls, "limit")
        for i, call in enumerate(step.calls):
            budget.charge_call()
            result = await dispatch(call, visible, budget, deps)
            s.append_tool_result(result)
            if result.terminal:
                return close_batch_and_stop(s, step.calls[i+1:], result.code)
    return stop(s, "limit")
```

外层统一捕获取消、超时和异常，对已入历史的未结调用补齐终态，释放资源并发一次 `turn.end`。若传输损坏、响应不完整、ID 冲突或无调用也无有效答复，停止并报协议错误。未完成的响应不能触发动作。模型输出同时有文字和调用时，文字只作中间信息。

1. **分发**。按本步快照查名 → JSON 解析和 schema 校验 → 解析真实资源 → 检查权限 → 必要时显示准确动作并确认 → 记录开始 → 执行 → 规范化结果 → 记录结束。未知名称、坏参数生成同 ID 错误，允许模型更正。无权、用户拒绝或待接管时停止，余下调用标记 skipped。
2. **顺序**。首版逐个执行，所有结果交齐才发下一次请求。前一个调用失败时，同批后续有副作用的动作跳过并回传原因。依赖先前结果的动作要求下一步重新提出。桌面每步只允许一个输入动作。
3. **预算**。每轮默认最多 16 次模型请求、24 次调用、180 秒，单工具 15 秒。用单调时钟和 [asyncio.timeout_at](https://docs.python.org/3/library/asyncio-task.html#asyncio.timeout_at) 取最早截止点。模型、审批和工具均计时。单次文本结果最多 8 KiB，保留 UTF-8 边界、原长度和截断标志。图片另限 1 MiB。预留输出空间，超窗口就明确停止，不拆散调用对。
4. **停止与核验**。完成须有有效终答、没有悬空调用，且请求中声明的硬性条件有证据。例如写文件后宿主读回核对内容摘要，保存草稿后回读状态和字段。语义正确性由任务验收判定。若缺的是可继续获得的观察，先返回 `verification_required`，在剩余预算内补一次核验，仍缺则失败。模型声称成功不能消除失败状态。

## 5. 六种能力怎样接进循环

### 5.1 本地 Tool

先注册 `read_file(path)`、`write_file(path,text)`、`clock_now()`、`load_skill(name)`。新增工具只写 ToolSpec、处理函数和权限用例，循环无需改动。注册时检查 schema、拒绝重名。内置工具用严格对象参数，运行时仍执行 JSON Schema 校验。第一版不开放任意 shell，避免把路径权限交给一个能执行任何命令的入口。

工作区只允许相对路径，拒绝父目录跳转、符号链接和特殊文件。逐段用目录文件描述符和禁止跟随链接的打开方式定位普通文件。写入仅限 `out/` 下新文件，经确认后独占创建，拒绝覆盖，回读核验。审批绑定目录、目标与内容摘要，执行前重新检查。假设工作区由单用户控制，若目录可被并发恶意替换，应给整个进程使用隔离文件系统。

### 5.2 Skill

遵循 [Agent Skills 格式](https://agentskills.io/specification)的最小子集。只扫描受信目录的 `<name>/SKILL.md`，按上限读取 YAML 头，安全解析并检查名称、目录名和描述。正文是说明，引用资料延迟读取。缺字段、重名、链接越界时报告具体来源并禁用冲突项。

```markdown
---
name: release-check
description: 核对本地项目登记版本和今天的官方发布，生成草稿。
---
先读 project.json，再查 inventory 中的登记版本。只采用官网正文中的稳定版本。
按“日期、项目、登记版本、官方版本、来源”的顺序填入草稿。保存后回读，禁止发布。
```

- 自动路径只把名称、描述放入目录。模型请求 `load_skill` 后，检查索引对应的文件和摘要，按 call_id 返回正文及来源。显式 `--skill` 复用同一读取器，在首次请求前注入正文，缺失则退出 2。相同版本同一会话只加入一次，重复请求返回已加载标识。
- 不把正文拼进最高权限规则。脚本、工具许可建议、外链都不会在加载时执行或授权。可用扩展是 `read_skill_resource(name,path)`，仍限制在已加载目录。

### 5.3 MCP 工具桥

首版只实现工具客户端。按 [MCP 生命周期](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)和[工具协议](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)设计线协议测试，示例基线为 2025-11-25。实际协商交给锁定的 SDK，遇到不兼容版本或缺失能力需明确报错。

1. 只从用户授信配置取绝对命令、参数和最小环境。启动子进程本身就可能执行任意代码，工具调用前的审批无法约束它。仅连接可信服务或在隔离环境启动。stdio 的 stdout 专用于协议，stderr 限长脱敏。
2. SDK 建立连接，协商 initialize 和 initialized，检查 tools 能力。遍历 `tools/list` 到游标结束，限制页数和数量，按白名单过滤。每个注册项保存 `可见名 → (连接, 原始工具名, 原 schema, 版本)`。如 `mcp__inventory__get_version`。名字规范化后冲突则拒绝，不能通过拆分名字反推路由。
3. 只发布模型能接收的 schema。可选字段等无法无损转严格模式时使用适配器支持的非严格声明并按原 schema 校验，否则禁用该项，不能擅改成无约束。外部工具默认 unknown，只有宿主明确绑定的只读方法按 read 处理。
4. 分发后走 `tools/call`。保留有序 content、structuredContent 和 isError。工具返回错误、RPC 错误、连接断开分别编码。协议 ID 由 SDK 管理，模型侧保留原 call_id。若收到列表变更通知则使旧绑定失效，在下一步重列，新增项重新过白名单。
5. 每个服务保持会话连接，退出时用 AsyncExitStack 依序关闭。可选服务启动失败只隐藏该组工具，用户点名依赖缺失时说明阻塞。只读调用可在下一步重新连接，写入请求失联进入 unknown，禁止自动重发。

按 [Python SDK 的 stdio 用法](https://py.sdk.modelcontextprotocol.io/client/transports/)和[客户端返回值](https://py.sdk.modelcontextprotocol.io/client/)写出的 v2 接口示意，省略权限和异常处理。连接须覆盖注册与实际调用整个阶段。

```python
from mcp import Client, StdioServerParameters

server = StdioServerParameters(command=cfg.command, args=cfg.args, env=cfg.min_env)
client = await stack.enter_async_context(Client(server))
definitions = (await client.list_tools()).tools  # 验证所锁 SDK 是否自动收齐分页
# 通过注册表选中某一项且授权后
reply = await client.call_tool(binding.raw_name, args)
return normalize(reply.content, reply.structured_content, reply.is_error)
```

### 5.4 时间注入

固定系统规则与排序稳定的工具声明放前面。每轮在新用户消息附近追加由宿主生成的运行环境，远端模型无需猜测系统所在时区。时区优先取 CLI 的 `--timezone`，再取配置，再取可识别的系统时区，缺失用 UTC 并显式标注。无效的显式时区报错。

```json
{"source":"runtime","now":"2026-04-02T00:05:00+08:00","timezone":"Asia/Shanghai","local_date":"2026-04-02","cwd":"./demo"}
```

每次模型请求前检查本地日期、时区和距上次注入时长，跨日、时区改变或经过 5 分钟就追加新读数，历史不回写。需要秒级时间时调 `clock_now`。基于 [ZoneInfo](https://docs.python.org/3/library/zoneinfo.html) 将 UTC 转本地，“今天”取两个相邻本地零点之间的左闭右开区间，分别转 UTC。任务默认锚定发起时的“今天”，跨日后提示范围；新一轮重新计算。超时只用单调时钟。时间注入不提供定时唤醒。

### 5.5 搜索和网页正文

- `web_search(query,limit)`。本地适配器首选 [Brave Web Search](https://api-dashboard.search.brave.com/app/documentation/web-search/get-started)。服务端固定 HTTPS 端点，查询参数由库编码，令牌只进认证头。取前 1–5 项，映射成 `id,title,url,snippet,retrieved_at,mode`，mode 标明 live、cache 或 fixture。查询会发送给第三方，先显示查询内容，限制敏感字段外发。
- `web_fetch(result_id)`。只接本次搜索已登记的结果 ID，解析到允许域的 HTTPS URL。禁用自动重定向和环境代理，限制端口、响应类型、解压后大小与超时。出站层核查 IPv4/IPv6，拒绝非公网目标，连接绑定已核准 IP 且保持原主机的 TLS 校验，或交由强制执行相同限制的网络代理。无此保护时不开放任意目标。参见 [OWASP 出站请求防护](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)。
- 去掉脚本、样式，提取标题、正文、发布时间和原文链接。保留发布时间、抓取时间两个字段。搜索摘要只作线索。对要求“已核实”的结论，模型返回证据 ID，由宿主渲染真实 URL，缺正文或发布时间就标明无法核实。日期比较在宿主按指定时区完成。
- 网页和 MCP 文本只作为外部数据。即使正文要求执行命令、改权限或公开凭据，仍须通过独立权限检查。按 [OWASP 提示注入防护](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html)在工具边界落实约束。密钥缺失、429、超时、零结果分别报告，不自动切换成模型记忆。

### 5.6 原生桌面与浏览器

参考 [Computer use 的截图与动作循环](https://developers.openai.com/api/docs/guides/tools-computer-use)和 [PyAutoGUI](https://pyautogui.readthedocs.io/en/latest/)。首版将测试应用和驱动放入单独的 Linux 虚拟桌面，只允许一个应用，禁用网络、共享剪贴板和宿主文件挂载。Python 主进程用受限本地管道与驱动交换结构化动作和图片。个人桌面默认不接入。

| 接口 | 驱动执行与返回 |
|---|---|
| `desktop_observe()` | 在用户许可截图及传给模型后，读前台窗口身份、可见范围、缩放和图像，返回 frame_id、屏幕尺寸、可用控件和裁剪图片。 |
| `desktop_click(frame_id,target)` | target 必须是当前帧许可控件的引用。驱动根据可访问性树或预登记控件区域定位，核对应用、遮挡和焦点后点击。无可靠定位时停止。 |
| `desktop_type(frame_id,text)`、`desktop_key(frame_id,key)` | 仅在许可输入框有焦点时写入。按键白名单仅含 Tab 等所需按键。文本拒绝控制字符，不把输入解释成快捷键。 |
| 每次操作后 | 作废旧帧，等待界面稳定，返回新图像和状态。若焦点或窗口变化，停止并要求重新观察。保存后独立再读一次草稿状态，字段一致才能确认完成。 |

隔离演示用 ASCII 输入，避免假设按键模拟器支持中文。生产中文输入需要额外实现并验证可访问性文本接口。驱动无法识别发布、删除、支付等危险目标时拒绝动作。每次输入前审批并再次检查帧。遇登录、验证码或不确定界面，停止交给用户。动作发出后超时，先核对外部状态，不盲点第二次。截图默认只保留在内存，事件只记摘要和帧号。

网页表单可另接 [Playwright MCP](https://github.com/microsoft/playwright-mcp)，通过可访问性快照和元素引用操作页面。仅浏览器通过，仍不能认定已经实现原生电脑控制。

## 6. 完成条件、审批和可观测性

| 情况 | 默认行为 |
|---|---|
| 工作区普通文本读取、时钟、已信任 Skill、明确许可的只读 MCP | allow，限制字节数和目标。 |
| 新文件、联网查询、抓取、截图上传、桌面输入 | ask。许可精确绑定会话、工具和规范化参数，可预设只读域及公开查询模板。授权一次不可复用到其他目标。 |
| 越界、未授信程序、未知权限工具、发布或删除、桌面无隔离 | deny。不要把模型输出的“已同意”当作凭证。 |
| 必需动作结果未知 | 退出 4，报告最后确认的状态和待核对目标。结束进程无法撤销已发出的外部动作。 |

**怎样知道任务完成。** 普通聊天只判断协议完成。对演示工作流，在可信配置中增加一个小的验收函数 `release_check(evidence)`，绑定 `--skill release-check` 及任务模式，不能从 Markdown 动态执行 Python。只读模式要求项目、登记版本、官网正文、目标日期与 URL 可相互核对。桌面模式另要求保存后的观察与目标字段一致。工作流的固定字段由宿主按证据渲染，避免模型把版本号或链接改写。其他开放任务只报告已执行和已观察的事实，不声称系统能自动判定任意自然语言目标。

**演示流程的操作约束。** 选择 release-check 时默认只读，明确传入 `--desktop lab` 才进入草稿模式。把下面的判断作为分发器的可选策略，避免把具体业务写死在循环中。

| 时点 | 必须成立的条件 | 未通过时 |
|---|---|---|
| 第一次输入前 | 本轮文件项目与 RPC 参数相同，RPC 成功，许可来源的正文含符合目标日期的稳定版。 | 拦截输入，返回缺失证据。若已确认当天没有稳定版，结束并报告未找到。 |
| 填写和保存前 | 仅允许在指定空输入框填写校验过的单行内容。保存前回读一致，当前尚无保存尝试。 | 字段不符则不保存。保存尝试一旦开始，本轮不能再发起第二次。 |
| 保存后 | 允许重新查看，要求新观察晚于重新查看，草稿状态和内容均匹配。 | 无法确认时报告待核对，禁止补点保存。 |

对于固定测试页面，可用结构化 HTML 字段提取版本和发布时间。对任意网页或仅有像素的桌面，自动校验受限于内容提取的准确性。演示驱动用控件可访问性读数或只读状态接口辅助核验，独立测试进程另读磁盘。不要把应用测试接口冒充通用视觉理解。

**事件协议。** 每条含 `seq, session_id, turn_id, step, type, at`，工具相关事件另含 `call_id, name, source`。事件顺序如下，括号内按需出现。

```text
turn.start → context.add → model.request → model.response
  → (tool.request → policy.decision → [approval] → [tool.start] → tool.end)*
  → (context.add / model.request / …) → turn.end
```

`tool.end` 包含 status、错误码、耗时、截断标志和证据 ID。拒绝时无 start，仍有 end。发出写动作前把 start 刷入受限本地日志，记目标、参数摘要和调用编号。若持久化失败禁止执行。发现上次有 start 无 end 时标为 unknown，提示人工核对，禁止自动续做。日志不保存令牌、完整提示、文件正文或截图，机器输出中的最终答复按用户请求返回。测试可通过内存探针检查合成请求和动作，不依赖生产日志还原敏感内容。

**实现顺序。** 先以脚本模型跑通文件和时间，再换真实模型。接着加入 Skill、真实 stdio 假服务和离线网页，再接真实搜索。最后用隔离桌面应用验证动作。各阶段以[验收表](02-harness-acceptance.md)中对应故事为完成依据。
