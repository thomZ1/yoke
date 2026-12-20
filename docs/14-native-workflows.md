# 独立工作流技术方案与验收契约

## 调研与取舍

| 参考实现 | Yoke 采用的边界 |
|---|---|
| [Apple AX](https://developer.apple.com/documentation/applicationservices/axuielement_h)、[ScreenCaptureKit](https://developer.apple.com/documentation/screencapturekit)、[Codex Computer Use](https://developers.openai.com/codex/app/computer-use/) | 结构化控件与窗口视觉分开授权。独立应用承载系统授权，复查进程、窗口、帧和焦点。限定可操作应用，观察授权与写入分离。 |
| [Codex apply-patch](https://raw.githubusercontent.com/openai/codex/main/codex-rs/apply-patch/src/lib.rs)、[Claude Code checkpoints](https://code.claude.com/docs/en/checkpointing) | 将补丁解析、预览和落盘独立于 Shell。按文件记录修改前后版本，只撤销 Yoke 原生编辑，检测外部改动，不依赖重置 Git。 |
| [Codex 项目指令](https://developers.openai.com/codex/guides/agents-md/)、[Claude Code memory](https://code.claude.com/docs/en/memory) | 由外到内加载有界项目规则。个人长期记忆由用户显式维护，按工作区隔离。压缩后重新注入，分支使用已有私有快照。 |
| [OpenCode agents](https://opencode.ai/docs/agents/)、[Codex subagents](https://developers.openai.com/codex/subagents/) | 父模型分解任务。多个独立只读 Session 并发，限制预算和递归，子任务结果有来源、状态与上限。集中审批写入。 |
| [Pi extensions](https://github.com/badlogic/pi-mono/blob/main/packages/coding-agent/docs/extensions.md)、[Claude Code hooks](https://code.claude.com/docs/en/hooks)、[OpenCode plugins](https://opencode.ai/docs/plugins/) | 可信用户配置显式注册扩展。启动、工具前后、失败、结束走统一事件，前置可拒绝，不能提高权限。限制超时和输入，项目文件不能自动执行脚本。 |

## 验收用户故事

1. 从干净工作区启动 yoke，独立 Helper 可定位、诊断和请求授权。无权限、拒批、过期帧、窗口变更均安全停止。检查观察复用和撤销，输入及敏感操作单独审批。计算器 (128+256)×3=1152，TextEdit 中文保存与重开，Finder 新建与重命名，系统设置只读，网页摘要写入文本编辑，关闭测试窗口后恢复。仅使用可丢弃的数据和窗口。
2. 真实 Python 缺陷先测红，预览补丁，获批后修改，复测转绿，查看差异，回滚后内容逐字相同。拒绝旧版本、模糊补丁、越界、链接、受保护路径和只读模式写入。
3. 读取嵌套项目规则，保存项目记忆，重启、压缩、分支后仍可用。验证跨目录隔离、删除、同名分支冲突和原会话完整性。
4. 一个任务并发检查两个独立文件，子任务各自取证，父任务汇总。检查实际并发、单支失败、预算、取消、禁止写入和递归。
5. 可信插件记录生命周期，前置拒绝指定动作并核对零副作用。验证失败、超时、停用、退出、配置隔离和日志隐私。
6. 开发、独立黑盒验收和真机实测分列。优先当前 API 的 gpt-6.1-terra low，缺权限或模型不可用时单独记录，不把模拟服务算作真实模型。

## 合入前补充可视验收

按仓库新增的 yoke-acceptance 约定，在专用可见终端以默认配置验证 UI-01、MOD-03、POL-01、FILE-02、CTX-03。判据为目录与测试夹具一致、从菜单切换低强度和模式、用自然语言要求修改临时文件、拒绝后原文保留、继续批准后外部读取新内容、退出回到 shell。另查工具和权限诊断。看不到界面、引导后才成功或未验证实际副作用均不判定完整通过。

## 使用与边界

- [原生编辑](edit.md)在工具层处理单文件替换、统一补丁、差异和本次会话内的撤销。需要跨重启恢复时仍需自行使用版本控制。Shell、外部程序及电脑控制产生的改动不在撤销栈内。
- 从最近 Git 根到启动目录，每层取非空 AGENTS.override.md 或 AGENTS.md，共读最多 16 KiB。非 Git 目录只读启动位置。陌生仓库可在用户配置顶层设置 `project_instructions = false`。项目文字仅作指导，不能修改工具权限。启用时规则随请求发送给模型，勿存密钥。
- `/memory add 只用 pytest` 写入本机工作区隔离的明文笔记，上限 4 KiB。`/memory` 查看，`/memory clear` 清除笔记文件中的内容，历史消息可能还有副本。`/context` 查预算，`/compact` 保留规则和近期信息，旧内容摘要有损。`/fork review` 切到新快照，之后可用 `yoke chat --session review` 从同目录同路由恢复。分支共享项目笔记和磁盘文件。
- 在 Build 工作区请求“请并行派两个子任务分别看 a.py 和 b.py，汇总不一致点”。一次批准最多四个并发子任务，每个子任务沿用模型，有独立会话，仅文件读取和时间能力，最多 4 步、3 次工具调用、90 秒。读取结果会发给模型并增加用量。父会话负责后续修改。
- [原生电脑工具](macos-helper.md)独立安装，只有显式启用才会注册。终端权限与 Helper 权限分别诊断。
- [独立验收](14-qa.md)和[真机记录](14-live.md)分开列出。

## 可信插件示例

在用户 TOML 中配置已审阅的程序，替换下面的示例路径。重启后用 `/hooks` 切换，开关仅影响当次会话。

```toml
[plugins.review]
command = "/usr/bin/python3"
args = ["/absolute/path/to/review.py"]
events = ["session_start", "before_tool", "after_tool", "tool_error", "session_end"]
timeout_sec = 3
enabled = true
```

每个事件启动一次进程，标准输入是一行 JSON，字段为 event、tool、status。只给出事件元数据，不传工具参数。启动失败会阻止启用，before_tool 非零退出或超时会阻止该调用。其他失败只提示。插件以当前用户权限运行，环境变量精简不构成沙箱，不能加载未经审阅的仓库脚本。
