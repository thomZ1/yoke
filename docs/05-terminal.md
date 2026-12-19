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
