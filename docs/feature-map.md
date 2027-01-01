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
| 处理审批 | 看清路径、参数和影响，Y 仅本次，N、Enter 或 Esc 拒绝 | 仅在允许复用时，T 授权同一任务、A 授权本会话相同命令。拒绝后检查没有落盘或发出动作 |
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
| UI-01 工作台 | `/help`、`/status`、进度、审批、中断、滚动 | terminal、terminal_keys、terminal_events、view、commands、panels · [原生复核向导](testing.md#terminalapp-手工复核) · [只读面板](history/26-tui.md) · [xterm.js 视觉实测](history/27-p0.md) · [历史测试](history/terminal-qa.md) | 中文草稿切模式，缩窄窗口，看遮挡、残留色块、Esc 后恢复 |
| UI-02 设置 | `/settings` 管详情、自动压缩、权限及路由；save 按工作区与配置保存 | workbench · [测试](history/provider-qa.md) | 重开原目录恢复，另一目录不继承；显式 CLI 参数优先 |
| MOD-01 模型连接 | `/provider`、`/provider help`，支持 Responses、Chat Completions、独立本地端点、ChatGPT 和可选 Codex CLI | runtime、providers、auth、codex · [局部](providers.md) | 用随机文件验证真实工具回填，断连时不偷偷切换计费方 |
| MOD-02 选择模型 | `/provider models`、`/model`、`/model 服务商 模型`、`/provider check`。换路由新建对话 | provider_admin、commands · [实测](history/13-provider-workbench.md) | 列表可选不等于可推理。换后发任务，核对旧历史没转发；无效配置保留原会话 |
| MOD-03 思考强度 | `/effort low`、`/effort default` 或 `--effort`，范围由服务商配置决定 | effort、providers · [同进程 low → high](history/25-rsi.md) · [历史实测](history/13-provider-workbench.md) | 调整后追问上一轮；测试端核对请求字段，default 省略。无法推断模型内部耗算 |
| CORE-01 执行循环 | 自然语言任务，自动提供时间、工具目录，调用与结果按 ID 回填；`clock_now`、`--timezone` | core、instructions、tools · [局部](history/04-blueprint-stories.md) | 读取随机文件再结合本地日期作答，核对时区、结果和调用顺序 |
| CTX-01 压缩 | `/context`、`/compact`、`/settings auto`；默认估算 75% 尝试压缩，目标 40% | context · [测试](context.md) | 将早期约束与近期工具结果分开设题，确认真的发生压缩后再追问 |
| CTX-02 续聊 | `yoke chat --session NAME` 同目录同路由恢复，存档为本机明文。临时对话可用 `/new` | sessions、workbench · [测试](context.md) | 退出重启读回旧标记，历史写操作不得重放；命名会话限制切换 |
| POL-01 模式与沙箱 | `/mode` 与 `/permissions` 叠加，`/plugins` 切内置组，`/tools` 看结果 | policy、tools · [测试](terminal-policy.md) | 切 Plan、read-only、strict 后分别发写请求，外部确认零写入 |
| FILE-01 文件 | `read_file` 读工作区普通文件；`write_file` 只在已有 out/ 新建，禁止覆盖 | local · [局部](history/06-default.md) | 拒绝、批准、同名重试，确认内容与时间戳；链接与私有凭据不能读 |
| SH-01 开发与测试 | macOS Seatbelt `shell`，默认前台 120 秒；Git 查询、项目解释器、逐次、任务与会话批准 | shell、sandbox、git_read · [性能基线](history/29-guardrails.md) · [局部](history/12-project-stories.md) | 临时项目先红后绿，查 git diff、退出码、越界拒绝和 .git/.venv 保护 |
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
| CTX-03 项目指令与记忆 | AGENTS.md、AGENTS.override.md、`/memory`、`/memory add 内容`、`/memory clear`、`/memory stats`、`/memory propose`、`/memory confirm`、`/memory capture`、list、search、forget、recall、`/memory audit`，文件来源复核，关闭召回覆盖笔记和经验 | [记忆保护](usage.md#项目记忆的检查与来源) · project、experience · [跨对话实测](history/25-rsi.md) | 嵌套规则、重启和压缩后追问，跨目录不串记忆  [eea8045 · 父子指令与记忆已实测](history/14-live.md) |
| CTX-04 分支 | `/fork 名称`，再用 chat --session 恢复 | context、workflow_commands | 原会话保持不变，同名冲突不覆盖  [eea8045 · 压缩后分支和重启已实测](history/14-live.md) |
| AGT-01 并行只读任务 | 用户明确要求委派时用 `parallel_agents`，支持 explorer、reviewer、tester | agents、roles · [角色与失败汇总](history/25-rsi.md) | 两份随机文件分别取证，核对执行重叠、单支失败和取消；禁止递归和写入  [eea8045 · 两个只读任务重叠已实测](history/14-live.md) |
| EXT-01 生命周期 | 用户配置 plugins 表，`/hooks` 切换 | hooks | 检查启动、工具前后、错误、结束；拒绝和超时不落盘  [eea8045 · 前置拒绝与生命周期已实测](history/14-live.md) |
| MAC-03 已退役 | YokeControl 与 YokeControl2 已移除 | [历史验收](history/15-live.md) | 默认路径见 MAC-04。 |
| MAC-04 桌面 MCP | `/computer`、`/computer revoke`、`/mcp`、`/plugins` | desktop_mcp、desktop_review · [实测](history/17-desktop-recovery.md) | macOS 默认发现受限 Cua，显式白名单逐次审批，多窗操作和新观察核对通过。 |
| MAC-05 动态授权 | `desktop_find`、`desktop_request`、`desktop_launch`、`/computer mode`、`/computer permissions`、`/computer apps`、`/computer stop` | desktop_policy、desktop_apps、desktop_access · [验收](history/18-desktop-grants.md) | 默认 task，观察 90 秒过期，按应用联合审批，动态写入需复核。解锁后两轮真实联合审批与精确写入通过，拒绝后零驱动调用。 |
| MAC-06 操作与接管 | Ctrl+G、`/computer takeover`、`/computer resume`、纯截图、滚动、拖拽、菜单、剪贴板 | desktop_mcp、policy · [实测](history/19-qa.md)和[手势](history/19-gestures.md) | 授权后十轮跨应用读写、拒绝后无动作。滚动和拖选复试通过，菜单、剪贴板、多显示器待真机。 |
| CTX-05 长任务 | `/task`、`task_step`、verify、model | tasks、sessions、retry · [实测](history/20-qa.md) | 强杀后验证落盘再解锁，30 分钟周期任务四次主动压缩后 11 个编号匹配。 |
| SH-04 后台作业 | `/jobs`、`process_serve`、`process_list`、`process_logs`、`process_wait` | runner、process、loopback · [实测](history/21-qa.md) | WSGI 仅回环，浏览器读随机码，stop 后查端口。 |
| AGT-02 隔离开发 | `/worktree` start、check、diff、apply、undo、discard | [验证与单次修复](history/25-rsi.md)、worktrees · [实测](history/22-qa.md) | 双代理分权，人工摘要批准，冲突不覆盖。 |

### GPT 上下文开发版

| ID | 入口与行为 | 结果与边界 |
|---|---|---|
| CX4 · 工具发现 | `/tools` 保留本地目录。压缩后按实际发送的目录记录工具数。默认 auto，按体积或数量启用 `search_tools` 或 GPT 客户端搜索，支持中英文预选与精确检索 | 32 工具真实 MCP 和订阅通过，撤权及目录变更已回归。本轮可视验证 27 项 MCP 搜索和回填，盲测存在无关预选 |
| CX6 · 大结果和压缩 | `read_result` 按范围读取、`/compact` 同模型摘要，或配置 GPT 原生压缩。关自动后保留已返回标记，过期引用标失效 | 真实回读、摘要、原生续问通过。后台并发和失效回读仅自动化 |

## 排障与缺口

| 现象 | 先检查 | 导出的下一条验收任务 |
|---|---|---|
| 入口存在但工具消失 | `/status` → `/permissions` → `/plugins` → `/mcp` → `/tools` | 对比普通启动、独立模式、显式配置及切换后的实际调用 |
| 模型能回答但任务未完成 | 看工具回填、退出码和实际副作用 | 换随机数据重跑，记录是否需要点名工具，区分模型决策与工具失败 |
| 桌面工具未出现 | 查看 /computer、驱动安装位置和窗口授权 | 指定 --config 时显式写入 [computer] driver="cua"，用独立窗口核验。 |
| 长任务遗忘、重复操作 | 看 `/context`、压缩事件和恢复前后的约束 | 设计跨压缩和重启的多步任务，核查关键约束与重复副作用 |
| 原生 Terminal.app 可视验收持续受阻 | 这不是 Yoke 的缺陷：macOS Computer Use 拒绝授权访问 Terminal.app 本身（见各轮"可视终端受阻"记录），不是功能未实现或测试未写。真实 PTY、xterm.js 和离线向导已覆盖逻辑正确性 | 等 Computer Use 对 Terminal.app 放开授权，或改用其他可被授权的终端模拟器复验系统输入法、字体、焦点与缩放这四项仍缺失的视觉项 |

## 验收记录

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
