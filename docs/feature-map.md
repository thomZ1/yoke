# Yoke 功能地图

**先找入口，再看证据。** 需求按编号找用户目标和限制，开发按模块定位，验收按最后一列准备任务。详见[架构](architecture.md)与[双路搜索与终端验收](history/27-p0.md)。

[一分钟上手](#一分钟上手) · [主干能力](#主干能力) · [工作流与扩展](#工作流与扩展) · [排障与缺口](#排障与缺口) · [验收记录](#验收记录) · [项目验收 Skill](../.agents/skills/yoke-acceptance/SKILL.md)

二期见[开发和真实验收](history/25-rsi.md)，包含按地图分组的覆盖范围与受阻项。一期收敛前基准为 `08ed172`，架构里程碑合入 `40d4de2`。参阅[开发轨迹与源码导读](development-guide.md)。[二期路线图](roadmap.md)与[实战任务](history/rsi-lab.md)保留原始规划。

## 一分钟上手

在一个可信的临时项目目录准备含随机编号的 `sample.txt`，启动 `yoke`。需要已配置的模型。按下面的顺序能快速判断当前终端能做什么。

| 想做什么 | 操作 | 应看到的变化 |
|---|---|---|
| 确认环境 | `/status`，再看 `/tools` | 工作区、模型、强度、权限、MCP 和技能数量。工具菜单展示当前允许的工具，选中查看参数 |
| 找一个功能 | 输入 `/` 后继续输入关键词，或 Ctrl+P。↑↓ 选择，Tab 补全，Enter 执行，Esc 返回 | 可查 `/help`。正文 ↑↓ 浏览历史，Ctrl+J 换行，PgUp/PgDn 回看 |
| 调配置 | `/effort` 选择可用档位，再进 `/settings` 切工具详情 | 底栏显示新强度；保留当前对话。仅在需要持久化时选 `/settings save` |
| 测真实任务 | 输入“读一下 sample.txt，只回答里面的编号” | 看到模型请求、工具、耗时、完成状态；在终端外核对编号 |
| 验证权限 | 空闲时在输入区按 Tab 切 Plan，查看工具，再按 Tab 回 Build | 文件写入和 Shell 等工具随策略消失、恢复。菜单中 Tab 只补全 |
| 处理审批 | 全屏终端用 ←→ 选择，Enter 确认。默认拒绝，N 或 Esc 直接拒绝 | 先核对目标和参数。仅可复用的命令会有「本任务同命令」「本会话同命令」。Y/T/A 不再授权，打字、粘贴和编辑键恢复拒绝 |
| 中断与退出 | 执行时 Esc 或 Ctrl+C，空闲用 `/exit` 或 Ctrl+D | 中断后可继续输入，退出恢复原终端。Ctrl+D 在审批或忙碌时先取消 |

别名为 `/models` → `/model`、`/sandbox` → `/permissions`、`/plugin` → `/plugins`、`/clear` → `/new`、`/quit` → `/exit`。

### 不同启动方式

| 入口 | 适用场景和边界 |
|---|---|
| `yoke` 或 `yoke chat --workspace DIR` | 交互终端使用全屏 TUI；`yoke chat --plain` 为精简行模式，命令子集不同 |
| `yoke run --workspace DIR --json '任务'` | 单轮、机器可读事件。无交互终端或 JSON 路径遇到必须审批的动作会拒绝 |
| `yoke --standalone` | 排除订阅及 Codex 自动发现，保留显式 API、本地服务、技能和 MCP，仍可能联网 |
| `yoke chat --config PATH` | 以可信 TOML 替换默认 `~/.config/yoke/config.toml`，不自动加载项目配置。[模板](../examples/yoke.toml) |
| `yoke doctor`、`yoke skills list`、`yoke tools list` | 依次检查配置/权限、技能索引、工具注册。最后一条会实际启动配置的 MCP；会话内再查 `/tools` 和真实调用 |
| `yoke login`、`yoke auth status`、`yoke auth logout` | 管理可选的 ChatGPT 登录。自定义 API 独立使用，验收不登出用户账户 |
| `yoke models`、`yoke provider import NAME`、`yoke provider add`、`yoke provider edit`、`yoke provider check` | 管理 API。参数见 `yoke provider --help`。首次导入、编辑会写用户配置，check 会产生两次模型请求 |

## 主干能力

**证据标记**　“实测”指链接中曾完成对应真实任务；“局部”说明只覆盖部分环境或步骤；“测试”指有自动化或模拟证据；“实现”指有代码但此处未确认端到端证据。均不代表当前机器已获权限或当前版本重新通过。源码路径相对 `yoke/` 包目录。

| 编号与目标 | 用户入口与边界 | 模块与证据 | 验收时独立核对 |
|---|---|---|---|
| CI-01 自动回归 | push、PR、手动触发，main 强制 Yoke regression | [节点报告与保留期](testing.md#github-主分支检查) | 核对提交、节点增删、未选、跳过和失败状态 |
| UI-01 工作台 | `/help`、`/status`、进度、审批、中断、滚动 | terminal、terminal_keys、terminal_events、view、commands、panels · [原生复核向导](testing.md#terminalapp-手工复核) · [只读面板](history/26-tui.md) · [xterm.js 视觉实测](history/27-p0.md) · [历史测试](history/terminal-qa.md) | 中文草稿切模式，缩窄窗口，看遮挡、残留色块、Esc 后恢复。切换中连续输入见[分条确认](#权限切换与隔离修复)。 [7569d4e 复验](history/38-memory-acceptance.md) · 审批框优先处理按键。左右选项、回车确认、PgUp/PgDn 翻页。 [d16876e 复验](history/39-memory-acceptance.md) · 空输入框按 Esc 后立刻输入斜杠命令仍在本地执行。 [合入前复验](history/40-tui-merge-acceptance.md) · Esc 快输本地命令、审批中打字复位拒绝。 |
| UI-02 设置 | `/settings` 管详情、自动压缩、权限及路由；save 按工作区与配置保存 | workbench · [测试](history/provider-qa.md) | 重开原目录恢复，另一目录不继承；显式 CLI 参数优先 [合入前复验](history/40-tui-merge-acceptance.md) · 合入候选保存 strict，重启恢复，另一目录不继承。 |
| MOD-01 模型连接 | `/provider`、`/provider help`，支持 Responses、Chat Completions、独立本地端点、ChatGPT 和可选 Codex CLI | runtime、providers、auth、codex · [局部](providers.md) | 用随机文件验证真实工具回填，断连时不偷偷切换计费方 |
| MOD-02 选择模型 | `/provider models`、`/model`、`/model 服务商 模型`、`/provider check`。换路由新建对话 | provider_admin、commands · [实测](history/13-provider-workbench.md) · [三项修复复验](#权限切换与隔离修复) | 列表可选不等于可推理。换后发任务，核对旧历史没转发。无效配置保留原会话。新会话接管后旧连接清理失败时显示警告，继续使用新会话。切换期间输入的多条内容按回车分开保留，需逐条确认。 |
| MOD-03 思考强度 | `/effort low`、`/effort default` 或 `--effort`，范围由服务商配置决定 | effort、providers · [同进程 low → high](history/25-rsi.md) · [历史实测](history/13-provider-workbench.md) | 调整后追问上一轮；测试端核对请求字段，default 省略。无法推断模型内部耗算 |
| CORE-01 执行循环 | 自然语言任务，自动提供时间、工具目录，调用与结果按 ID 回填；`clock_now`、`--timezone` | core、instructions、tools · [局部](history/04-blueprint-stories.md) | 读取随机文件再结合本地日期作答，核对时区、结果和调用顺序 |
| CTX-01 压缩 | `/context`、`/compact`、`/settings auto`；默认估算 75% 尝试压缩，目标 40% | context · [测试](context.md) | 将早期约束与近期工具结果分开设题，确认真的发生压缩后再追问 [合入前复验](history/40-tui-merge-acceptance.md) · 压缩后仍答对随机码及早期约束。 |
| CTX-02 续聊 | `yoke chat --session NAME` 同目录同路由恢复，存档为本机明文。临时对话可用 `/new` | sessions、workbench · [测试](context.md) | 退出重启读回旧标记，历史写操作不得重放；命名会话限制切换 [7569d4e 复验](history/38-memory-acceptance.md) · /new 与 /clear 切换期间暂存一条已提交的普通追问。取消、失败或范围变化时保留草稿，跨服务不自动提交。 [d16876e 复验](history/39-memory-acceptance.md) · 暂存追问沿用按下回车时的采集依据，首问可读取等待时完成的新约定。 [合入前复验](history/40-tui-merge-acceptance.md) · 提炼中取消留稿，切换成功只发一次。 [按会话提炼](history/42-delayed-acceptance.md) · 恢复原命名会话重新计时，直接读回历史。 [主干复验](history/43-premerge-memory.md) · 提前重开与到期后重开分别检查请求。 |
| POL-01 模式与沙箱 | `/mode` 与 `/permissions` 叠加，`/plugins` 切内置组，`/tools` 看结果 | policy、tools · [测试](terminal-policy.md) · [三项修复复验](#权限切换与隔离修复) | 切 Plan、read-only、strict 后分别发写请求，外部确认零写入。输错或重选同一值保留作业和授权。无效插件或 MCP 名称不清空结果引用。 [1f837f9](history/37-memory-acceptance.md) · 审批中更换测试约定后按 Y，阻止旧动作，重选后另批。[7569d4e 复验](history/38-memory-acceptance.md) · 全屏切换为方向键选项，普通输入不能授权。 [d16876e 复验](history/39-memory-acceptance.md) · 批准后核对动作依据，失效不执行、不追加可复用授权。 [合入前复验](history/40-tui-merge-acceptance.md) · 干净候选 strict 仅 3 工具，实际读对编号且未写入。 |
| FILE-01 文件 | `read_file` 读工作区普通文件；`write_file` 只在已有 out/ 新建，禁止覆盖 | local · [局部](history/06-default.md) | 拒绝、批准、同名重试，确认内容与时间戳；链接与私有凭据不能读 |
| SH-01 开发与测试 | macOS Seatbelt `shell`，默认前台 120 秒；Git 查询、项目解释器、逐次、任务与会话批准 | shell、sandbox、git_read · [性能基线](history/29-guardrails.md) · [局部](history/12-project-stories.md) | 临时项目先红后绿，查 git diff、退出码、越界拒绝和 .git/.venv 保护 [d16876e 复验](history/39-memory-acceptance.md) · 按约定测试收到批准后、工具启动前复核命令依据。用回显命令文本与实际运行做对照。 [合入前复验](history/40-tui-merge-acceptance.md) · 改口或撤销阻止旧命令，同文重申后仅执行一次。显示耗时含审批。 |
| SH-02 后台进程 | `process_start`、`process_poll`、`process_write`、`process_stop` | runner、process、loopback · [进程回收与强杀](history/19-jobs.md) | 轮询增量、输入、终止，切权限或退出后查进程是否回收 |
| SH-03 依赖与网络 | 普通 Shell 离线，`pip_install` 装固定版本，`shell_network` 经批准获取允许地址 | install、network · [局部](history/12-project-stories.md) | 临时环境独立读回版本；核对服务端请求、拒绝重定向和名单外地址 |
| SK-01 技能 | `/skills` 指定下一轮，`--skill` 固定；`load_skill` 按需载入，通常先发索引 | local、imports · [局部](mcp.md) | 正文放随机规则，区分索引可见、自动选中、显式加载和禁用 |
| MCP-01 外部工具 | `/mcp` 切已连接服务，支持 stdio、Streamable HTTP、Codex 自动发现、显式 mcp_servers 和旧式 mcp 表 | imports、mcp_bridge · [实测](history/13-provider-workbench.md) | 从配置、目录、审批到调用逐步验；先拒绝，再让 Node 算随机乘积，核对结果 |
| WEB-01 搜索与取页 | `web_search` 后用结果 ID 调 `web_fetch`，分别审批。`web.provider="auto"` 随订阅或 Responses API 切换，支持固定后端 | runtime、web、chatgpt · [同进程切换](history/27-p0.md) | 核对目标、来源和页面事实。托管取页返回模型摘要，不能当原始 HTML |
| WEB-02 浏览器 | Playwright MCP 隔离 Chrome，可导航、快照、点击与输入，工具名单依配置 | imports、mcp_bridge · [实测](history/13-provider-workbench.md) | 临时网页标题藏随机码，只给 URL，检查导航后是否自行读到页面 |
| MAC-01/02、LAB-01 已退役 | 旧 AX、直接输入和 Docker 桌面已经移除 | [迁移](macos.md) | 默认使用 MAC-04 至 MAC-06，保留离线模拟夹具。 |
| VERIFY-01 结果验证 | `--skill release-check` 组合项目、inventory MCP、日期和可信原文 | release · [测试](../tests/test_release_evidence.py) | 缺任一来源不得通过，专用于示例协议 |
| OBS-01 事件与退出 | `--json` 或 `~/.local/state/yoke/events.jsonl`，按会话与调用 ID 查状态 | cli、cli_args、events、core · [测试](history/terminal-qa.md) | 对照屏幕、事件、磁盘与退出码。0 完成、2 配置、3 权限、4 执行/核验、5 预算、130 取消 |

**权限速查**　Build + workspace 根据策略审批。Plan + workspace 可读及逐次审批内置搜索，不可写。read-only 只读，明确授权的只读 MCP 仍可能联网。strict 仅内置文件读取、时钟与技能。关闭工具不会关闭模型网络或隔离 MCP 进程。Shell 的系统级限制单独生效。

## 工作流与扩展

| ID | 使用入口 | 模块 | 验收时独立核对 |
|---|---|---|---|
| FILE-02 原生编辑 | `edit_file`、`apply_patch`、`file_diff`、`rollback_file` | edit | 真实修复，审阅补丁，外部复测，再逐字节还原。仅覆盖本会话原生修改  [eea8045 · 补丁修复、拒绝和回滚已实测](history/14-live.md) |
| CTX-03 项目指令与记忆 | AGENTS.md、AGENTS.override.md、`/memory`、`/memory add 内容`、`/memory clear`、`/memory stats`、`/memory propose`、`/memory confirm`、`/memory capture`、list、search、forget、recall、`/memory audit`，文件来源复核，关闭召回覆盖笔记和经验 | [记忆保护](usage.md#项目记忆的检查与来源) · project、experience · [跨对话实测](history/25-rsi.md) · [三项修复复验](#权限切换与隔离修复) | 嵌套规则、重启和压缩后追问，跨目录不串记忆  [eea8045 · 父子指令与记忆已实测](history/14-live.md)。只有首次失败、改动后复测通过并应用的提案可捕获修复经验。重试无改动或撤销后不可捕获。 [按会话提炼](history/42-delayed-acceptance.md) · 手工笔记立即生效，普通声明等待后续启动处理。 |
| CTX-04 分支 | `/fork 名称`，再用 chat --session 恢复 | context、workflow_commands | 原会话保持不变，同名冲突不覆盖  [eea8045 · 压缩后分支和重启已实测](history/14-live.md) [按会话提炼](history/42-delayed-acceptance.md) · 分支沿用历史，新增证据按会话分开。 [主干复验](history/43-premerge-memory.md) · 恢复原会话后按原历史追问。 |
| AGT-01 并行只读任务 | 用户明确要求委派时用 `parallel_agents`，支持 explorer、reviewer、tester | agents、roles · [角色与失败汇总](history/25-rsi.md) | 两份随机文件分别取证，核对执行重叠、单支失败和取消；禁止递归和写入  [eea8045 · 两个只读任务重叠已实测](history/14-live.md) |
| EXT-01 生命周期 | 用户配置 plugins 表，`/hooks` 切换 | hooks | 检查启动、工具前后、错误、结束；拒绝和超时不落盘  [eea8045 · 前置拒绝与生命周期已实测](history/14-live.md) |
| MAC-03 已退役 | YokeControl 与 YokeControl2 已移除 | [历史验收](history/15-live.md) | 默认路径见 MAC-04。 |
| MAC-04 桌面 MCP | `/computer`、`/computer revoke`、`/mcp`、`/plugins` | desktop_mcp、desktop_review · [实测](history/17-desktop-recovery.md) | macOS 默认发现受限 Cua，显式白名单逐次审批，多窗操作和新观察核对通过。 |
| MAC-05 动态授权 | `desktop_find`、`desktop_request`、`desktop_launch`、`/computer mode`、`/computer permissions`、`/computer apps`、`/computer stop` | desktop_policy、desktop_apps、desktop_access · [验收](history/18-desktop-grants.md) | 默认 task，观察 90 秒过期，按应用联合审批，动态写入需复核。解锁后两轮真实联合审批与精确写入通过，拒绝后零驱动调用。 |
| MAC-06 操作与接管 | Ctrl+G、`/computer takeover`、`/computer resume`、纯截图、滚动、拖拽、菜单、剪贴板 | desktop_mcp、policy · [实测](history/19-qa.md)和[手势](history/19-gestures.md) | 授权后十轮跨应用读写、拒绝后无动作。滚动和拖选复试通过，菜单、剪贴板、多显示器待真机。 |
| CTX-05 长任务 | `/task`、`task_step`、verify、model | tasks、sessions、retry · [实测](history/20-qa.md) | 强杀后验证落盘再解锁，30 分钟周期任务四次主动压缩后 11 个编号匹配。[efd1af4 复验](history/35-memory-acceptance.md) · /task 的进度独立保存。仅原分支的有效待办跟进新进度。已撤下或旧快照缺少归属时不会补写。 [b1158a9](history/36-memory-acceptance.md) · 续做前核对命名快照。不可展示的下一步暂停原待办。进度不符、未决或旧库缺核验信息时回原会话核对。 [按会话提炼](history/42-delayed-acceptance.md) · 显式命名任务仍立即同步进度。 |
| SH-04 后台作业 | `/jobs`、`process_serve`、`process_list`、`process_logs`、`process_wait` | runner、process、loopback · [实测](history/21-qa.md) · [三项修复复验](#权限切换与隔离修复) | WSGI 仅回环，浏览器读随机码，stop 后查端口。实际变更模式或沙箱、禁用 Shell 和显式撤权会回收作业。输入错误或重复当前设置不会中断作业。 |
| AGT-02 隔离开发 | `/worktree` start、check、diff、apply、undo、discard | [验证与单次修复](history/25-rsi.md)、worktrees · [实测](history/22-qa.md) · [三项修复复验](#权限切换与隔离修复) | 双代理分权，人工摘要批准，冲突不覆盖。区分首轮通过、无改动重试通过和修复后通过。只有最后一种生成已验证的修复提案。 |

### GPT 上下文开发版

[冷启动验收](history/31-cold-start.md) 以 `4e5bdf3` 为基线。CX2–CX4 在同一 128K 窗口、27 个 MCP 工具、43 项技能下，按完整待发请求估算空会话占用目标 3%～5%。小目录不补量。用新会话和同组随机数据，比较真实 GPT 的首轮输入、累计输入、工具命中和最终完成数。漏选、撤权后仍可用、错误动作或任务完成数下降须复查。

[体验配置](../examples/gpt-context-dev.toml) · [使用与限制](context.md) · [逐项验收与复现](history/29-gpt-context.md) · 隔离分支 `dev/gpt-context`，代码 `d367477`，基线 `46c542f`。以下状态只描述开发版。

| ID | 入口与行为 | 结果与边界 |
|---|---|---|
| CX1 · 恢复与终答 | `/compact`、`/effort high` 和命名会话恢复。保留用户原话、时间、cwd、可验证 Skill。仅进度时最多续问两次 | 实机续接通过。Skill 变更、重复压缩、进度帧仅离线验证 |
| CX2 · 预算与用量 | `/context` 查看估算窗口来源、各 MCP 定义数与字节、按用途分组的实测和尝试次数。备用模型重新计量，超限停发 | 订阅实机通过。API Key 和兼容流仅模拟 |
| CX3 · 提示分块 | `/context` 查看身份、权限、技能目录、项目约定和召回分量。技能默认保留名称，按预算附说明，缺省说明可按意图补充。项目登记查询与公共版本搜索分开提示。预览重读规则、保留召回状态 | 面板和真实缓存计数已见。规则热更新、跨日与前缀稳定有自动化证据 |
| CX4 · 工具发现 | `/tools` 保留本地目录。压缩后按实际发送的目录记录工具数。默认 auto，按体积或数量启用 `search_tools` 或 GPT 客户端搜索，支持中英文预选与精确检索 | 32 工具真实 MCP 和订阅通过，撤权及目录变更已回归。本轮可视验证 27 项 MCP 搜索和回填，盲测存在无关预选 |
| CX5 · 连续召回 | 继续、下一步、`/memory recall off`。成功请求才登记召回。任务、分支、来源和有效期复核 | 实机连续命中同一 ID。[e900901 发送复验](history/34-memory-acceptance.md) · 登录等待、503 重试和回包后失效均用模拟传输核对。普通对话上一轮关联仅在当前会话实例内有效。跨会话待办另见 MEM-01。[efd1af4](history/35-memory-acceptance.md) · 审批后、同批下一项开始前复核所依赖的待办。已开始的动作不会撤回。 [b1158a9](history/36-memory-acceptance.md) · 已选目标按编号与版本续做，撤下或换版须重选。未指定且多项时不发请求。 [1f837f9](history/37-memory-acceptance.md) · 只有待办当前步骤实际依赖并已送达的约定才做动作前复核。同句无关约定可参与排序。 [d16876e 复验](history/39-memory-acceptance.md) · 普通提问也会在工具启动前复核已送达且匹配命令的测试约定。 [合入前复验](history/40-tui-merge-acceptance.md) · 两终端实测普通任务和继续 T1 的失效拦截。 [按会话提炼](history/42-delayed-acceptance.md) · 提炼前后用相同问题核对实际注入。 [主干复验](history/43-premerge-memory.md) · 压缩后核对随机码，新会话检查请求里没有旧码。 |
| CX6 · 大结果和压缩 | `read_result` 按范围读取、`/compact` 同模型摘要，或配置 GPT 原生压缩。关自动后保留已返回标记，过期引用标失效，输错插件或服务名不作废当前结果 | 真实回读、摘要、原生续问通过。后台并发和失效回读仅自动化 |
| CX7 · 经验沉淀 | `/memory auto on`、`/memory confirm`、`/memory feedback`、`/memory audit`。仅评价本轮成功送达的经验。明确偏好和已验证、已应用的修复可生成候选 | 实机偏好确认、召回、纠错通过。修复提炼仅自动化，默认关闭 |
| MEM-01 · 自动续做 | `/memory learn on`、`/memory tasks`、继续。自然语言待办延迟提炼，显式命名任务即时同步，限定工作区、分支及服务地址 | [7938da6 复验](history/32-memory-acceptance.md) · 重启续做与空泛待办负例。多项只列标题，允许“继续 T2”。[e900901](history/34-memory-acceptance.md) · 关闭召回点名时本地提示，跨服务地址无法续做。[efd1af4](history/35-memory-acceptance.md) · 多项时说“已完成”在本地提示点名。唯一目标按输入时的编号与版本复核。命名任务见 CTX-05。 [六项复验](history/36-memory-acceptance.md) · 唯一项自动选定，多项先在本地列出标题。显式命令和区分大小写的参数参与去重。重复 learn on 不打断在途采集。 [1f837f9](history/37-memory-acceptance.md) · 遗忘命名和普通待办后，已在途的同名旧声明不重新建项。命令参数保留大小写。 [d16876e 复验](history/39-memory-acceptance.md) · 暂存“已完成”不另选后来新增或替换的目标。 [合入前复验](history/40-tui-merge-acceptance.md) · 多项继续只列标题。测试执行成功后用 /memory done T1 明确结束。 [按会话提炼](history/42-delayed-acceptance.md) · 普通待办延后，同会话取消不再发布。 [主干复验](history/43-premerge-memory.md) · 条件式回复不建待办，询问工时仍可续做。 |
| MEM-02 · 自动提炼 | 普通轮次只暂存。其他主会话启动时检查空闲 6 小时至 10 天的历史，每次最多两个会话。`/memory share on` 另开个人偏好 | [7938da6 复验](history/32-memory-acceptance.md) · 真实无工具调用，翻译例句回归。开启可能增加模型用量。[68d8ed0 后台进度复验](history/33-memory-acceptance.md#进度提示增量复验) · [e900901](history/34-memory-acceptance.md) 按输入时刻比较新旧，失效文件只淘汰依赖它的证据，临时切走分支释放租约。[efd1af4](history/35-memory-acceptance.md) · 同一范围和主题先处理改口或歧义，再分流到本地与后台。跨项目偏好要求从输入到写入持续开启共享。 [b1158a9](history/36-memory-acceptance.md) · 个人库只接受范围明确的语言、格式和详略，旧库不合格项隔离后仍可遗忘。先停用明确改口的旧约定，再按每批最多六句提炼，可能有多批。 [1f837f9](history/37-memory-acceptance.md) · 未确认项目候选不阻止明确全局偏好更新。项目例外确认后优先。[7569d4e 复验](history/38-memory-acceptance.md) · /new 等待原会话正在进行的提炼。成功后首问可收到新值，失败不会补写。 [d16876e 复验](history/39-memory-acceptance.md) · 先提交项目库。项目失败不写个人库，个人库失败明确提示，保留项目与待办。 [合入前复验](history/40-tui-merge-acceptance.md) · 可视实测项目失败不尝试共享、个人库失败保留项目和待办。 [按会话提炼](history/42-delayed-acceptance.md) · 空闲计时、启动限额、跨轮改口和旧队列迁移。 [主干复验](history/43-premerge-memory.md) · 三轮声明各一次前台请求，合格后再合并提炼一次。 |
| MEM-03 · 长期管理 | `/memory search`、audit、forget、feedback，全文索引与来源版本复核 | [7938da6 检索与撤回](history/32-memory-acceptance.md) · SQLite FTS5，可降级。手工、自动与个人偏好分库存放 [d16876e 复验](history/39-memory-acceptance.md) · 分别注入项目与个人库写入故障，按 /memory list 和另一项目首问核对结果。 [合入前复验](history/40-tui-merge-acceptance.md) · 另一项目开启共享只收到全局语言。 [按会话提炼](history/42-delayed-acceptance.md) · 到期后仅共享明确的跨项目偏好。 [主干复验](history/43-premerge-memory.md) · 跨工作区只分享主动开启的偏好。 |
| MEM-04 · 短号和待发证据 | 手工 1、项目 A1、个人 G1、任务 T1，均可带 #。个人命令兼容纯数字，反馈限已送达经验。删除时撤销待发证据，重试和回写复核 | [2aca36d 独立复验](history/33-memory-acceptance.md) · 同号并存、跨页点名、真实后台只发剩余约定。已发请求无法撤回。[e900901 独立复验](history/34-memory-acceptance.md) · 已发后删旧约定，迟到纯文本不复活旧记录，同批独立部署保留。竞态由模拟模型控制 [六项复验](history/36-memory-acceptance.md) · 第七项纠正也会撤销同主题旧队列。延期沿用原采集时间。 [1f837f9](history/37-memory-acceptance.md) · 同批重建和重试共用发送次数与截止时间，无关语言变化不增加部署提炼次数。 [7569d4e 复验](history/38-memory-acceptance.md) · 重复切换与中断未增加提炼的重试额度。 [d16876e 复验](history/39-memory-acceptance.md) · 按回车后发生的遗忘、改口、开关代次和绑定变化同样约束暂存追问。 [合入前复验](history/40-tui-merge-acceptance.md) · 暂存后另一终端遗忘，新会话未重建旧值。 [按会话提炼](history/42-delayed-acceptance.md) · 遗忘项目自动经验时清理同主题暂存，保留其他主题。 [主干复验](history/43-premerge-memory.md) · 混合证据遗忘后，提炼保留独立的构建约定。 |
| MEM-05 · 关联约定 | “继续 #T1”按范围直查。有效关联约定优先，余项共同排序，总计最多 3 条、2,048 字节 | [2aca36d 独立复验](history/33-memory-acceptance.md) · 101 条待办，重启后关联新版。已取消或不存在给出原因。[e900901](history/34-memory-acceptance.md) · 手工同主题偏好无需命中关键词即可阻止自动冲突项 [b1158a9](history/36-memory-acceptance.md) · 泛指按项目约定测试时跟随新值，识别出的显式命令冲突先要求核对。普通提问优先匹配所问主题，仍限三条。 [1f837f9](history/37-memory-acceptance.md) · 单测与单元测试对齐，集成测试、文档格式和回答格式分别管理。本轮改口先排除冲突自动约定，临时覆盖不改默认。 [d16876e 复验](history/39-memory-acceptance.md) · 批准期间同文同绑定重申不误停续做。普通测试复核匹配的命令，含 pnpm run test 同义形式，不保证任意脚本等价。 [合入前复验](history/40-tui-merge-acceptance.md) · 撤销关联测试约定最后来源，阻断 T1 旧动作。 [按会话提炼](history/42-delayed-acceptance.md) · 到期后的相关提问核对三条项目约定。 [主干复验](history/43-premerge-memory.md) · 同时有两项待办时，继续仅列目标，不发请求。 |
| MEM-06 · 来源与替代 | `/memory show ID`、`preview ID…`、`forget ID…`、`preview-source ID S编号`、`forget-source ID S编号`。按 show 的来源号移除，最后来源会撤销整条 | [2aca36d 独立复验](history/33-memory-acceptance.md) · 旧号只提示替代关系，批量中有无效目标时拒绝，原会话保留。[e900901](history/34-memory-acceptance.md) · 混合预览列出分库命令，跨库删除拒绝。手工、项目含待办、个人分开操作。写锁等待后复核范围 [d16876e 复验](history/39-memory-acceptance.md) · 明确同文重申续期，删除来源后按剩余来源回算。仅送达或标有用不续期。 [合入前复验](history/40-tui-merge-acceptance.md) · 同号续期，移除新来源后到期回算。 [按会话提炼](history/42-delayed-acceptance.md) · 合并多轮后仍保留各自的原始采集时间。 [主干复验](history/43-premerge-memory.md) · 跨库删除拒绝后原记录保留。 |

## 排障与缺口

| 现象 | 先检查 | 导出的下一条验收任务 |
|---|---|---|
| 入口存在但工具消失 | `/status` → `/permissions` → `/plugins` → `/mcp` → `/tools` | 对比普通启动、独立模式、显式配置及切换后的实际调用 |
| 模型能回答但任务未完成 | 看工具回填、退出码和实际副作用 | 换随机数据重跑，记录是否需要点名工具，区分模型决策与工具失败 |
| 桌面工具未出现 | 查看 /computer、驱动安装位置和窗口授权 | 指定 --config 时显式写入 [computer] driver="cua"，用独立窗口核验。 |
| 长任务遗忘、重复操作 | 看 `/context`、压缩事件和恢复前后的约束 | 设计跨压缩和重启的多步任务，核查关键约束与重复副作用 |
| 原生 Terminal.app 可视验收持续受阻 | 这不是 Yoke 的缺陷：macOS Computer Use 拒绝授权访问 Terminal.app 本身（见各轮"可视终端受阻"记录），不是功能未实现或测试未写。真实 PTY、xterm.js 和离线向导已覆盖逻辑正确性 | 等 Computer Use 对 Terminal.app 放开授权，或改用其他可被授权的终端模拟器复验系统输入法、字体、焦点与缩放这四项仍缺失的视觉项 |
| 审批弹出与键入重叠，P1 已修 | [旧故障](history/37-memory-acceptance.md#时序与交互缺口) · [复验](history/38-memory-acceptance.md) · 连续打字、粘贴、选定后按退格、Tab 或上下键均未误批 | 重测任务与会话授权的有效范围。全屏窗口翻页保留选择，回车前核对高亮。 |
| 提炼中 /new 后首次追问漏掉新约定，P1 已修 | [旧故障](history/37-memory-acceptance.md#时序与交互缺口) · [复验](history/38-memory-acceptance.md) · 提炼成功后新会话首问答对，原批次仅一次请求 | 复测等待中取消、提炼超时与连接失败。只暂存一条普通追问，斜杠命令留在草稿。 |
| 空闲 Esc 后快速输入斜杠命令，P1 已修 | [d16876e 复验](history/39-memory-acceptance.md) · 旧版 /memory share on 可能作为普通提问发给模型。终版按 Esc 后七组延时均保留本地命令，无模型请求 | 同测空输入、非空组合键、菜单返回和审批拒绝。未验原生 Terminal 的键盘时序。 |

## 验收记录

### 权限切换与隔离修复

2027-01-02 · 本地主干基线 `02ae971`，首版 `4ae8bba`，复验代码 `bfacfd0`。独立验收在临时 HOME 和测试项目内操作可视 PTY，对照模型请求、实际进程、Git 差异及测试结果。

| 范围 | 复现与修复 | 独立核对 |
|---|---|---|
| POL-01、SH-04、CX6 | 旧版重复选择 Build 会误停后台作业。首版输错插件或 MCP 名称仍会清掉长结果引用 | 真实心跳进程在无效命令与同值设置后仍存活，改为 `strict` 后终止。修订版输错后能读回同一随机码，切换为 Plan 再切回时旧引用失效 |
| UI-01、MOD-02、MOD-03 | 切换中连续输入强度和任务曾拼为一行。切换失败沿用原会话，新会话接管后旧连接清理失败只提示警告 | 两次回车分别确认设置和任务。只在第二次发送，切换成功后新请求不带旧历史。菜单切换保留草稿光标，逐条放弃没有发送。服务切换的请求字段用回环核对，旧连接清理异常由故障注入覆盖 |
| AGT-02、CTX-03 | 旧版把无改动重试通过误报为原本通过。现在提示排查测试稳定性，无提案也不能捕获经验 | 真实模型在临时 Git 项目完成拒绝、批准、隔离修复、复测和审查。应用前原项目仍红，应用后绿，撤销后恢复原文件并阻止再次捕获。无改动重试使用受控回复与真实沙箱测试 |

[进程](../tests/test_processes.py)、[结果回读](../tests/test_prompt_results.py)、[切换](../tests/test_structure.py)、[终端](../tests/test_terminal_acceptance.py)和[工作树](../tests/test_worktrees.py)共新增 17 项，连续三轮通过。最终本地回归 1,140 项和 42 项子测试通过，无删除或改选。浏览器联调和 PyPI 安装两项跳过，7 项远程用例未选。未验证原生 Terminal 的输入法和配色。

### 历次验收记录

- 2027-01-02 · [延迟记忆合入前独立 TUI 验收](history/43-premerge-memory.md)。主干基线 `8f5e459`，首版 `fe808bc`，终版 `971be31`。UI-01、FILE-01、MOD-02、03、CTX-01～05、MEM-01～06、CX5。可视 PTY 和真实订阅核对未到期、到期后的同题回答和来源隔离。首版把“说确认时”记成待办，第一次修复误拦“问客户预计工时”。最终版本分别复测新输入与原有暂存。受控时钟推进，未测原生 Terminal。窄屏下待办编号仍可能分行。

- 2027-01-02 · `dev/gpt-context`，基线 `ed0956b`，首版 `c3bcf47`，修订版 `4ca3e61`。[按会话延迟提炼独立验收](history/42-delayed-acceptance.md) · UI-01、CTX-01～05、CX5、MEM-01～06、FILE-01、MOD-02、03。可视 PTY 与真实订阅核对提炼前后同题回答、分支和即时手工笔记。六小时边界、十天窗口、启动限额用受控时钟。首版纯文本升级提示缺失、遗忘后暂存仍有原话，修订版均已复验。项目事务回滚不报成功由故障注入验证。[测试设计和开发回归](history/41-session-memory-design.md#开发验证记录) · 1,132 项与 42 项子测试通过。

- 2027-01-01 · [合入前独立 TUI 验收](history/40-tui-merge-acceptance.md)。开发版 `57e1b7f` 和干净候选 `823a5c5` 分开导出。UI-01、02、CTX-01～03、MEM-01～06、CX5、CX7、POL-01、SH-01、FILE-01、MOD-02、03。真实订阅核对双终端审批、暂存与撤销、分库故障和来源回算。一次非 Git 项目续做被拒，原话重试进入审批。干净候选另测 strict、真实只读任务与 /new 首问。回环仅查路由和强度，原生 Terminal 未测。
- 2027-01-01 · `dev/gpt-context`，基线 `bf159da`，首版 `ad2eb11`，复修 `fa81b7d`，终版 `d16876e`。[提交时点、审批依据、分库写入与续期](history/39-memory-acceptance.md)。UI-01、CTX-02、CX5、MEM-01～06、POL-01、SH-01。隔离可视 PTY 和真实订阅核对首问、改口审批及磁盘结果，另用受控时序核对并发和到期。首版同义命令漏拦、回显命令误拦已复测修复，未验原生 Terminal。 [开发回归](automatic-memory.md#提交与来源开发回归)。
- 2027-01-01 · `dev/gpt-context`，基线 `26644fb`，首版 `0c5af69`，复修 `7569d4e`。[审批输入与新会话独立验收](history/38-memory-acceptance.md)。UI-01、POL-01、SH-01、MEM-02、04、CTX-01～03、CX5、CX7、MOD-02、03、FILE-01。真实订阅与隔离可视 PTY 核对编辑键复位、拒绝和明确批准、在途提炼与首问。原生 Terminal 未测。[开发回归](automatic-memory.md#全屏审批与新会话开发回归)。

- 2027-01-01 · `dev/gpt-context`，基线 `c993e0c`，首版 `ad97069`，复修 `1f837f9`。[记忆一致性六项独立验收](history/37-memory-acceptance.md)。MEM-01～05、CTX-01、03、05、CX5、CX7、UI-01、POL-01、SH-01、CORE-01、FILE-01、MOD-02、03。两真实会话验证先排除旧值、审批中改口后零测试启动、新批准仅跑一次。受控重试与 11 份旧库复测通过。审批误触、提炼未完成时首问漏召回仍有风险。原生 Terminal 受阻。

- 2027-01-01 · `dev/gpt-context`，基线 `efb6cbe`，候选 `e0b3f2b`，召回复修 `b1158a9`。[记忆六项修订的独立验收](history/36-memory-acceptance.md)。MEM-01～05、CTX-01、03、05、CX5、CX7、UI-01、CORE-01、POL-01、FILE-01、MOD-02、03。真实订阅和隔离可视 PTY 复验跨项目共享、续做选择与撤销、显式命令、分批改口、重复开启学习。首版漏召回项目测试命令，复修换数据重问，双语和多主题首答正确。原生 Terminal 受阻。[开发回归](automatic-memory.md#六项修复的开发回归)。

- 2027-01-01 · `dev/gpt-context`，基线 `7d6d24c`，候选 `efd1af4`。[命名任务、同轮纠正与撤销时点](history/35-memory-acceptance.md)。CTX-05、MEM-01、02、04、05、CX5、CX7、CORE-01、FILE-01、POL-01、UI-01、CTX-01、03、MOD-02、03。真实订阅与隔离可视 PTY 验证遗忘后重启、歧义本地阻止、审批中取消后按 Y 零写入、重新请求后拒绝和批准、压缩追问与混合改口提炼。69 组受控检查，另用 8 份旧快照复验。原生终端受阻，第二路服务及 high 字段仅用回环。[开发回归](automatic-memory.md#五项修复的开发回归) 923 项及 42 项子测试通过，跳过 2 项，未选 7 项。

- 2027-01-01 · `dev/gpt-context`，基线 `d6c79af`，候选 `e900901`。[记忆失效与发送时机](history/34-memory-acceptance.md)。MEM-01～06、CX5、CX7、UI-01、CTX-01、03、MOD-02、03。真实订阅与隔离可视 PTY 验证随机文件、本地压缩后首次追问、续做、同批失效构建不影响有效部署。切换至回环服务再返回，双向核对历史隔离。高档字段仅走回环，原生终端受阻。另有 44 项受控检查及旧库升级复验。登录等待、重试、迟到输入和写锁竞态已复现并复测，未注入真实在线故障。

- 2027-01-01 · `dev/gpt-context`，基线 `e4f4ab1`，候选 `d5a6ef3`、`2aca36d`，底栏修复 `68d8ed0`。[短号、任务关联与按来源遗忘](history/33-memory-acceptance.md)。MEM-01～06、CX5、CX7、CTX-01、UI-01、MOD-03。订阅模型与隔离可视 PTY。删除后两个请求均无旧命令，额外查找缺失报告被阻止，随后正常读取随机文件。未覆盖原生终端及其他真实服务商。[开发回归](automatic-memory.md) 814 项通过，2 项跳过，7 项未选。新增 46 项均通过。

- 2027-01-01 · 开发版 `dev/gpt-context`，基线 `7d08850`，实现 `7938da6`。[自动记忆与回归](automatic-memory.md) · [产品独立验收与缺陷复测](history/32-memory-acceptance.md)。MEM-01～03、CTX-03、CX5、CX7。自动学习默认关闭，原有候选模式保留。768 项通过，2 项跳过，7 项未选，新增 88 项。

- 2026-12-29 · [空会话和真实 GPT 对照](history/31-cold-start.md) · `d327b44`，CX2–CX4。真实目录 13.52% → 3.86%。修复首次发现的精确点名、大小边界与窄屏问题。GPT 成对任务均完成 7/7，终端检索、压缩、拒绝后续答通过。盲测 1/4 无关问法多选工具，后续跟踪描述浏览器功能但只需读文件的任务。

- 2026-12-29 · [GPT 上下文第二轮](history/30-context-validation.md) · `aad3c85`、`eed9929`，CX1–CX7。覆盖备用预算、反馈范围、压缩、回读和用量。18 项独立离线验收和真实终端压缩续答通过。登记查询曾误触网页搜索，限定提示范围后原配置复测通过。

- 2026-12-29 · [GPT 上下文初版](history/29-gpt-context.md) · CX1–CX7。订阅实操、合成 MCP、三路协议和全量回归分列。新探针曾暴露撤权回读、共享压缩配置、工具定义、Skill 误判、预览过时五项问题，均已复测。未合入主干。

2026-12-21 · `807154c` 加本地改动 · 权限、隔离修复和模型切换实测。OpenAI 订阅 Astra high，xterm.js 真实 PTY 验收通过。Terminal.app 原生可视验收受阻，当时模型切换期间快速输入可能合并，后续见[分条确认复验](#权限切换与隔离修复)。

每轮先执行 `python3 .agents/skills/yoke-acceptance/scripts/check_map.py`，再对照真实 TUI 和变更。将遗漏纳入上表。若能力下线，标记移除版本并保留历史证据。运行时 MCP 目录、配置语义、可用性和用户体验需人工核验。

| 已测版本 / 环境 | ID | 首试与复试、独立证据 | 结论和后续 |
|---|---|---|---|
| e421423 所收录的历史记录，macOS / Astra | MOD-02、MOD-03、MCP-01、WEB-01、WEB-02 | [真实任务记录](history/13-provider-workbench.md)；浏览器仅导航时缺标题，补充快照引导后自然语言复测读回随机码 | 上述任务历史通过，宿主电脑控制受阻。尚未按新版可视验收流程重跑 |

| eea8045 / macOS / Astra low | UI-01、MOD-03、POL-01、FILE-02、CTX-03/04、AGT-01、EXT-01、MAC-03、WEB-01 | [实测与清理](history/14-live.md)，386 通过，16 跳过 | 可视验收受阻。P0 在 Finder 新建后切换焦点再改名会遇到旧帧，保留拒绝并复测。P1 重测系统设置启动与文本显式保存 |

| 143e285 / macOS / Astra low | LAB-01、MAC-03、UI-01、MOD-03、POL-01 | [真实 GUI 和磁盘验收](history/15-live.md) · [独立验收](history/15-qa.md) | 隔离回归 408 通过、13 跳过。原生草稿 3 项、TextEdit 原件重开、Finder 新建及混合改名通过。纯键盘改名不稳定，可视终端受阻。下一轮做跨桌面编辑框失焦复测。 |

| e4e70d5 → e97aac7 / macOS / Astra low | MCP-01、WEB-01 | [显式 API 冒烟](../tests/api_configured.py) 2 项通过，42.33 秒。自动 Skill、文件、随机版本与 MCP 请求日志匹配，官网搜索命中并取页复核。 | [默认过滤](../tests/conftest.py) 实测 414/421，逐项开关各恢复 1 项，全部打开 421。七项仅检查收集，未实际计费调用。 |

| f908e0b / macOS 27 / Astra low | MAC-03/04、LAB-01、MCP-01、UI-01、MOD-03、POL-01 | [真实桌面测试](history/16-desktop-mcp.md) · [对照](history/16-qa.md) | 受限 Cua 双窗、草稿、连续输入及拒绝实测。P1 重跑新建改名及原件重开全程。可视终端受阻。干净工作树 402 通过、6 跳过、7 未选。 |
| bfdd372 干净工作树 / macOS / Astra low | MAC-03/04、MCP-01、UI-01、MOD-03、POL-01 | [首试、复试与清理](history/17-desktop-recovery.md) · [独立验收](history/17-qa.md) | 访达新建改名和文本原件重开通过。398 通过、6 跳过、7 未选。可视终端受限，待补视觉验收。 |
| 7887d53 / macOS 27 / Astra low | MAC-04/05、MCP-01、UI-01、MOD-03、POL-01 | [方案与日志](history/18-desktop-grants.md) · [独立验收](history/18-qa.md) | 默认启动和单次授权启动计算器通过。可视终端受限。首次双应用回读异常，锁屏阻断复测。 |
| be8b181 / macOS 27 / Astra low | MAC-05、POL-01、UI-01、MCP-01 | [解锁后复验](history/18-qa.md) · [驱动对照](history/18-desktop-grants.md) | 两轮各一次审批，5 和 6 次工具调用。拒绝后零动作，原始编号和随机码均匹配。5 组驱动对照通过，421 项回归、58 项桌面测试。已清理，可视 Terminal 受限。 |
| 333d62a、65d2052 / macOS / Astra low | MAC-06、POL-01、UI-01 | [首试丢末字，复试一次授权 40 动作，纯像素通过](history/19-qa.md) | 测试窗口清理。可视终端受限，继续追踪输入问题。 |
| e22e8b7 / macOS / Astra low | CTX-05、POL-01、SH-01 | [首次强杀恢复保留单行，预算停止](history/20-qa.md) | 测试快照已清，跨进程告警随后修正。可视终端受限。 |
| a95c171 / macOS / Astra low | SH-01/02/03/04、FILE-02、WEB-02、UI-01 | [首试两任务完成，PyPI 安装、测试修复和服务关闭](history/21-qa.md) | 目录和进程已清，真实 PTY，可视终端受限。 |
| 25b2fcd / macOS / Astra low | AGT-02、FILE-02、UI-01 | [首试自身功能开发及审查，应用、冲突、撤销](history/22-qa.md) | 副本清理。可视终端受限。 |
| 8b388cb / macOS / Astra low | MAC-06、CTX-05 | [首次连续截图触发过早压缩，修复后滚动和拖选均完成](history/19-gestures.md) | 测试窗口、Cua 服务清理，可视终端受限。 |
| e22e8b7 / Astra low | CTX-05、MOD-03 | [1826.1 秒，四次压缩、强杀恢复，首试 11/11](history/23-benchmark.md) | 快照已清。夹具周期投放，非持续单轮推理。 |
| f383b69 / macOS 27 / Astra low | UI-01、MOD-02/03、WEB-01/02、SH-04、MAC-06、AGT-02 | [14 项基准与最终回归](history/23-benchmark.md)，464 通过、5 跳过、7 未选。首次 DNS 拒绝，浏览器复测原文一致。 | 临时 Qwen 已停，测试窗口、工作树和服务已清理。可视终端、实体多屏和未配置供应商仍待验。 |
| 0496a9d / macOS 干净树 | MAC-04、LAB-01、MOD-02 | 退出 S1–S5 自动化专项。启用沙箱、安装、回环、浏览器，464 通过、0 跳过、7 未选，42 子测试通过，122.93 秒。 | 无产品行为改动。未启用付费服务、Docker、本地模型和可视终端，回归目录已清理。 |
| e6837f7 / macOS 27 / Astra low | CORE-01、UI-01、MOD-03、POL-01、FILE-02、SH-01、MCP-01、SK-01、MAC-04/05/06 | [v1 验收与首试修复](history/24-results.md)。真实 Skill、MCP、修复、窗口观察和拒绝核验通过。首次长目录名折行，修复后 100 列验收通过。 | 475 通过、0 跳过、7 未选，63 静态入口。测试工作树和服务已清，外部可视终端和多屏未核验。 |

新增一行时写明测试版本和是否有未提交内容、环境与模型、功能 ID、首次结果、修复后复测、脱敏证据链接、跳过或受阻原因、下一步和清理结果。正文只保留最新行为，详细过程放当轮报告。

二期 0b2c4c4 · macOS · chatgpt / gpt-6.3-astra low 和 high。CTX-03、AGT-01/02、UI-01/02、POL-01、SH-01、MOD-03 完成 PTY 实操与独立核对，Terminal.app 可视验收受阻，原 Responses 搜索路由不兼容订阅，见[逐项记录与复测](history/25-rsi.md)。

界面候选 b7ad84a、01d149c · 74×22 与 116×28 复测帮助、状态、Esc、冲突保护与中文草稿。合并轮常规 501 通过、7 未选，后续新增断言随视图套件 45 项通过。见[复测说明](history/26-tui.md)。

be28b94 · macOS · gpt-6.3-astra high · WEB-01、MOD-03、UI-01/02。修复默认 Responses 地址识别，订阅与原 API 同进程搜索、读回和拒绝后继续通过。xterm.js 连接真实 PTY 完成宽窄屏视觉验收。513 通过、7 未选。[首试、复测、环境限制与清理](history/27-p0.md)。

0bffaa2 · macOS · Astra high · FILE-02、POL-01、MOD-03。[本机公开任务](history/28-bench.md)中 Terminal-Bench 2.0 适配题 2/2，Aider Python 5/5，独立判分通过。另测 HumanEval 5/5。仅 CLI，未跑官方全量与 TUI，临时环境已清理。后续见[第三期计划](phase3.md)。

FILE-02、POL-01 · [文件读写教学实验](history/harness-lab.md)在离线模式与 Astra high 下分别验证批准和拒绝。错误值与虚假完成均未通过判分。示例、编辑、文件和权限回归 52 通过，另有 18 个子测试通过。仅验证教学 CLI，未改动工作台。

### 工程加固 · fcd6310 起，PR #1

CTX-03、AGT-02、SH-01、CI-01、UI-01/02 · [首试与复核](history/29-guardrails.md)。敏感笔记拒写、旧数据隔离、来源失效停用和真实订阅 PTY 通过。恢复召回时模型曾沿用旧答案，补充当前笔记说明后两次原题复验通过。GitHub 首轮 3 项失败，改用 Homebrew 后通过并启用主分支检查。原生 Terminal.app 可视验收受阻，待补系统输入法、字体、焦点和缩放。

### 终端与进程拆分 · 7c54ae6

UI-01、MOD-02/03、FILE-02、SH-01/02、OBS-01 · [界面、审批与后台任务验收](history/30-structure.md)。订阅 Astra low 实测模型切换、窄屏草稿、拒绝后读写、Shell 与后台任务。修复主动停止误报及快速 Esc 后丢失斜杠，两项均用新会话复验。540 项、42 个子测试通过，7 项外部服务专项未选。使用 xterm.js 和独立配置，原生终端与无参自动导入未覆盖。
