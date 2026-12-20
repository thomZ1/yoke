# 终端工作台设计与验收约定

## 调研到实现

| 对照 | 值得采用的行为 | Yoke |
|---|---|---|
| [OpenCode 终端](https://opencode.ai/docs/cli/tui/)和[主代理](https://opencode.ai/docs/agents/) | 输入斜线筛选命令，Enter 执行，命令面板汇集常用动作，区分 Build 和 Plan | / 与 Ctrl+P 打开可筛选列表，方向键选择，Tab 补全选项。正文里 Tab 切换 Build 与 Plan。 |
| [Claude Code 交互](https://code.claude.com/docs/en/interactive-mode)和[命令](https://code.claude.com/docs/en/commands) | 结合焦点处理键盘，在权限框、插件菜单和编辑区提供不同操作 | 审批独占输入，展示目标与参数，默认拒绝。插件与 MCP 单独管理。Esc 关闭菜单或取消运行。 |
| [Codex CLI](https://developers.openai.com/codex/cli/features/)和[权限配置](https://developers.openai.com/codex/cli/slash-commands/) | 当前配置可检查，权限限制与批准动作分开 | 状态常驻，/status 和 /permissions 可核对。策略在工具目录和执行处都生效。明确展示工具限制与操作系统隔离的区别。 |

## 交互路径

默认 yoke 和 yoke chat 在真实终端进入全屏工作台。输入区上方显示运行进度，包含当前模型请求、工具调用、审批、耗时与结束结果。工具日志不展示原始密钥或完整输出。用 PageUp / PageDown 浏览记录。保留 run、管道、--json 以及 --plain 行模式。模式和权限只改变操作范围，切换模型重新建立对话，禁止自动转发历史。沿用现有配置的 MCP 进程和 Skill。插件开关管理当前会话能调用的能力组，不任意下载安装代码。

## 验收标准

| 编号 | 从终端发起 | 可观察结果 |
|---|---|---|
| T1 | 启动、输入中文、缩放、退出 | 有品牌、目录、模型、模式、快捷键、上下文和编辑光标，正常退出恢复终端。 |
| T2 | / 筛选、上下、Tab、Enter、Esc、Ctrl+P | 菜单有选择态和动作反馈，菜单按键不误触模式，不将 slash 交给模型。 |
| T3 | 正文 Tab 切换 Plan 与 Build，/permissions 设只读 | 切换保留草稿。受限工具不出现在目录，伪造写调用也无法落盘。 |
| T4 | 提交多步请求与审批 | 等待模型、工具名、执行、完成均可见。拒绝零执行，单次允许只执行一次，Esc 可中断并继续。 |
| T5 | /model 切换、失败回滚，/settings 调整 | 新请求使用新路由，不带旧历史。不可用模型不破坏原会话，设置有作用范围。 |
| T6 | /plugins 与 /mcp | 可查看、开关并检查实际请求中的工具目录。禁用服务不可通过过期调用执行。 |
| T7 | 管道、--plain、run --json 回归 | 无全屏控制字符与交互阻塞，既有用例不退化。 |

验收用临时 HOME 和可控模型检查真实 PTY 画面、请求及文件副作用。网络实测另记，未进行的项目不计为通过。

## 实现与取舍

- [terminal.py](../../yoke/terminal.py) 使用 prompt-toolkit 处理 UTF-8 编辑、终端接管、焦点和键盘。一个队列依次处理命令与任务，模型仍由原来的 Session 驱动。进度从同一条事件流读取，当前动作、步骤和时钟独立刷新。收到流式增量时只发布字符计数和工具参数生成状态。答复和工具执行仍以已确认的完成事件为准。
- [view.py](../../yoke/view.py) 只负责渲染。按终端单元格计算中文宽度、换行、裁剪和翻页，去除模型输出中的终端控制序列。审批拥有最高优先级，目标和参数只在审批框中展示。屏幕记录限最近 300 条，模型历史由 Context 单独维护。
- [commands.py](../../yoke/commands.py) 统一菜单和直接输入。菜单只投递命令。Ctrl+P 打开时暂存输入文档，Esc 恢复草稿及光标。Tab 在命令列表补全，在正文切模式，在审批中不生效。
- [workbench.py](../../yoke/workbench.py) 为每条模型路由保留一个拥有资源的异步任务，确保 MCP 的打开和关闭在同一任务。新配置完成鉴权预检、模型选择、工具加载与会话恢复后再替换当前会话。候选初始化失败保留原会话。API Key 路径只做本地配置校验，远端拒绝请求不会自动切换计费渠道。切换期间按回车不会把文字提前发送给旧模型。
- [policy.py](../../yoke/policy.py) 不依赖 UI。Plan 和沙箱是两个独立条件，叠加内置插件组、MCP 开关与原有工具权限。目录筛选后仍执行权限检查，批准后再次校验。范围见[权限说明](../terminal-policy.md)。

## 按键与配置

| 操作 | 结果 |
|---|---|
| 输入 / 或 Ctrl+P | 按英文命令名或中文说明筛选。↑↓ 选择，Tab 补全，Enter 执行，Esc 关闭。 |
| Tab | 普通输入区在 Build 和 Plan 之间切换，不清除草稿。 |
| Enter、Ctrl+J | 提交、换行。输入区上下键可回看历史，PgUp / PgDn 浏览消息和长审批。 |
| Y、N | 仅对当前审批有效。Y 只同意这一次，N、Enter、Esc 拒绝。 |
| Esc、Ctrl+D | 运行中 Esc 请求中断。已发生的外部操作无法撤销。空闲时 Ctrl+D 或 /exit 退出。 |
| /model、/model deepseek deepseek-flash | 选择或直接指定提供方与模型。实际切换开始新对话。命名会话和未确认操作禁止换模型。自定义端点可在 [providers.名称] 下增加 models 字符串数组作为菜单候选。 |
| /plugins、/mcp、/tools | 开关内置工具组或已连接服务，查看模型当前可用的工具。选择具体工具查看说明和参数名。 |
| /skills、/new | 选定下次请求使用的技能，或新建临时会话。 |
| /permissions、/mode、/settings | 调整当前会话的工具限制、模式、自动压缩和工具详情。 |
| /status、/context、/compact | 查看实际路由和工作区、查看估算用量、主动整理历史。 |

普通设置即时生效。只有选择设置中的 save 或执行 /settings save 才会写入 `~/.config/yoke/terminal/`。保存内容仅有模式、工具沙箱、禁用列表、自动压缩和详情开关。路径按工作区与配置文件分开，使用私有目录和原子替换。模型、令牌、任务、聊天内容不写入偏好。下次启动显式 --mode、--sandbox 和 [terminal] 中同名值优先。设置只由全屏前端读取，脚本不会自动继承交互偏好。

## 实测入口

```sh
python examples/demo_config.py > .venv/example.toml
yoke chat --config .venv/example.toml --workspace examples
```

本机在 100×28 伪终端使用已登录的 ChatGPT 和真实库存 MCP 服务。依次打开命令、模型、权限、插件、MCP、设置，按 Tab 切换 Plan 后切回 Build。提交“加载 registry-check 技能，通过项目文件和 inventory 查询本项目的登记版本。只回答项目名与版本。”。界面显示四步、17.3 秒，答复 Orchid 1.4.2，退出码 0。耗时是本次测量，不是延迟保证。模型和文件负例见[独立终端验收](terminal-qa.md)。

合入前开启本地回环与 Playwright MCP 后，完整回归通过 197 项测试和 42 个子测试，另有 10 项因实网开关、凭据或 Docker 环境未就绪而跳过。上面的真实交互任务单独执行。
