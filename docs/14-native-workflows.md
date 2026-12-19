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
