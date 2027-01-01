# Yoke 文档地图

[项目首页](../README.md) · [提示词与上下文来源](../README.md#提示词在哪里) · [功能地图](feature-map.md) · [使用手册](usage.md)

第一次来可以跳过编号文档。先按下面的目标选入口。想查某个功能现在能否使用，先看功能地图中的限制与证据，再查相应版本的记录。

当前的架构、配置和使用指南保留在本目录。按阶段编号的设计与验收记录归入 [历史文档](history/)。历史结论只适用于当时的版本。

## 学习与使用

| 目标 | 推荐顺序 |
|---|---|
| 手动跑一个任务 | [安装和启动](usage.md#快速使用) → [文件读写实验](history/harness-lab.md) → [四个判分用例](../tests/test_verified_edit_example.py) |
| 跨会话续做任务、管理项目约定 | [自动记忆](automatic-memory.md) → [合入前独立验收](history/40-tui-merge-acceptance.md) |
| 理解核心代码 | [架构图](architecture.md) → [源码导读和开发过程](development-guide.md) → [上下文管理](context.md) |
| 使用自己的模型和工具 | [模型配置](providers.md) → [Skill 与 MCP](mcp.md) → [桌面控制](macos.md) |
| 理解权限与副作用 | [终端权限](terminal-policy.md) → [文件编辑与回滚](edit.md) → [Shell 与沙箱](usage.md#macos-原生-shell) |
| 做独立验收 | [测试指南](testing.md) → [仓库验收 Skill](../.agents/skills/yoke-acceptance/SKILL.md) → [公开任务结果](history/28-bench.md)和[逐题数据](history/28-bench.jsonl) |
| 研究 Yoke 如何修改自己 | [二期规划](roadmap.md) → [工作树实验](history/rsi-lab.md) → [实际结果](history/25-rsi.md) → [第三期计划](phase3.md) |

## 开发历史与验收档案

编号代表开发阶段。同一阶段可能有设计、用户故事、开发实测和独立验收。旧方案中提到的工具、权限和测试范围可能已变更。例如，追溯桌面驱动选型可以看 14–18，配置当前桌面能力请看 [macOS 指南](macos.md)。

| 主题 | 设计与任务 | 验收与后续变化 |
|---|---|---|
| 01–04 最小内核 | [初版设计](history/01-python-cli-harness.md) · [用户故事](history/02-harness-acceptance.md) · [样板设计](history/03-blueprint.md) · [用例](history/04-blueprint-stories.md) | [早期结果](history/acceptance.md) · [样板验收](history/blueprint-qa.md) |
| 05–06 终端 | [工作台](history/05-terminal.md) · [默认启动](history/06-default.md) | [工作台验收](history/terminal-qa.md) · [启动验收](history/default-qa.md) |
| 07–08 原生桌面探索 | [方案](history/07-macos-design.md) · [判据](history/08-macos-stories.md) | [原生验收](history/native-acceptance.md) · [独立检查](history/independent-macos-qa.md) |
| 09–12 工程开发 | [Shell 设计](history/09-shell-design.md) · [故事](history/10-shell-stories.md) · [项目沙箱](history/11-project-shell.md) · [判据](history/12-project-stories.md) | [Shell 验收](history/shell-qa.md) · [工程验收](history/project-qa.md) |
| 13 模型服务 | [服务商、强度和 MCP](history/13-provider-workbench.md) | [配置验收](history/provider-qa.md) |
| 14–15 桌面工作流 | [独立工作流](history/14-native-workflows.md) · [统一控制](history/15-unified-control.md) | [14 实测](history/14-live.md) · [14 验收](history/14-qa.md) · [15 实测](history/15-live.md) · [15 验收](history/15-qa.md) |
| 16–18 桌面驱动与授权 | [MCP 选型](history/16-desktop-mcp.md) · [操作核验](history/17-desktop-recovery.md) · [任务授权](history/18-desktop-grants.md) | [驱动对照](history/16-qa.md) · [多窗口](history/17-qa.md) · [授权验收](history/18-qa.md) |
| 19–21 长任务与进程 | [五阶段计划](history/19-five-stages.md) · [后台任务](history/19-jobs.md) · [中断恢复](history/20-checkpoints.md) | [手势](history/19-gestures.md) · [桌面](history/19-qa.md) · [恢复](history/20-qa.md) · [工程任务](history/21-qa.md) |
| 22–23 隔离与评测 | [工作树](history/22-worktree.md) · [综合基准](history/23-benchmark.md) | [独立验收](history/22-qa.md) · [故障注入](history/23-faults.md) · [本地模型](history/23-local.md) |
| 24 v1.0 | [架构收敛](history/24-v1-plan.md) | [桌面](history/24-cua.md) · [独立验收](history/24-qa.md) · [汇总](history/24-results.md) |
| 25–28 自我开发与公开任务 | [二期实现](history/25-rsi.md) · [终端面板](history/26-tui.md) | [检索和终端复测](history/27-p0.md) · [公开题小样本](history/28-bench.md) |
| 29 工程加固 | — | [CI、经验库凭据检测、Shell 预检基准](history/29-guardrails.md) |
| 30 模块拆分与文档归档 | [从终端操作找到代码](architecture.md#从一次终端操作找到代码) | [界面与进程实测](history/30-structure.md) |
