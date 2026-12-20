# Yoke v1.0 架构阅读指南

第一次阅读时，先以 `python examples/minimal.py` 观察一次函数调用。再打开 [Session.loop](../yoke/core.py)，从模型返回一批调用开始，跟到同一批结果进入下一次模型请求。这个示例只替换模型决策，不需要登录。

```text
yoke run / chat --plain               yoke / chat
        cli.start                   workbench.Route
              └────── cli.open_session ──────┘
                           │
                     Session.turn
                           │
             ┌────── Session.loop ◄───────────┐
             │             │                  │
        最终答复      Context.request           │
                           │                  │
                  Session.record              │
                           │                  │
                     tools.dispatch           │
                           │                  │
                 权限、审批、执行、复核 ────────┘
```

## 八个阅读入口

| 关注点 | 源码 | 一条需要保住的约束 |
|---|---|---|
| 主循环 | [core](../yoke/core.py)、[instructions](../yoke/instructions.py) | 一整批调用先核验 ID，再执行。中断时补齐未完成结果。提示只影响模型选择。 |
| 配置和模型 | [config](../yoke/config.py)、[runtime](../yoke/runtime.py)、[providers](../yoke/providers.py) | 先解析配置再打开凭据。只有所选的 API 适配器处理协议差异。 |
| 工具 | [tools](../yoke/tools.py)、[local](../yoke/local.py)、[edit](../yoke/edit.py) | 先检查参数和目标，批准后复核。每个结果匹配原始 call_id。 |
| 上下文与恢复 | [context](../yoke/context.py)、[tasks](../yoke/tasks.py)、[sessions](../yoke/sessions.py) | 具名会话保存目标、证据与未决调用。重启先核对副作用，不能自动重复执行。 |
| 权限和沙箱 | [policy](../yoke/policy.py)、[sandbox](../yoke/sandbox.py)、[runner](../yoke/runner.py) | 工具可见性、单次授权和操作系统限制分开判断。Seatbelt 仅覆盖受控进程。 |
| Skill、MCP、Hooks | [SkillStore](../yoke/local.py)、[mcp_bridge](../yoke/mcp_bridge.py)、[hooks](../yoke/hooks.py) | Skill 先给索引，按需读正文。MCP 进程和 Hooks 来自可信配置，项目文本不能新增授权。 |
| 子代理 | [agents](../yoke/agents.py)、[worktrees](../yoke/worktrees.py) | 并行查询只读。工作树开发与审查隔离，用户核对摘要后应用。 |
| 终端和桌面 | [terminal](../yoke/terminal.py)、[view](../yoke/view.py)、[desktop_mcp](../yoke/desktop_mcp.py) | 终端展示真实事件。Cua 动作用一次性窗口观察，敏感输入需单独确认。 |

### 从一次终端操作找到代码

- [参数解析](../yoke/cli_args.py)把命令行转成参数，[CLI](../yoke/cli.py)组装会话。[事件日志](../yoke/events.py)追踪调用和重启时仍未确认的动作。
- [按键](../yoke/terminal_keys.py)将输入送入终端队列，[命令](../yoke/commands.py)分发操作，[面板](../yoke/panels.py)列出候选项。[终端事件](../yoke/terminal_events.py)把工具结果转成可见进度。
- [后台任务](../yoke/runner.py)管理会话内的任务编号和生命周期，[子进程](../yoke/process.py)执行受限命令、收集输出并回收进程组。主动停止须核对任务状态，退出码本身不能证明停止请求成功。

## 配置与生命周期

1. CLI 和全屏工作台都从 [config.py](../yoke/config.py) 取得一个配置快照。默认文件为 `~/.config/yoke/config.toml`，`--config PATH` 用可信文件替换它。保存的路由按工作区、配置路径、独立模式隔离。显式模型和思考强度优先，切换服务时不继承不匹配的保存项。
2. [runtime.configure](../yoke/runtime.py) 结合命令行、配置和允许的自动导入确定路由。独立模式排除 Codex 自动导入及订阅。自配 API 仍可能联网和计费。默认电脑控制只发现本机 Cua，找不到时保持关闭。
3. [cli.open_session](../yoke/cli.py) 初始化项目与 Hooks，组装工具和会话。CLI 与 TUI 的展示和批准回调不同。工具清单会连接显式 MCP，但不启动会话 Hooks。退出或切换路由时由对应的 AsyncExitStack 释放资源。
4. 需要接入工具时，在独立模块返回 Tool 并在 build 中注册，检查 Policy 分组、输入 schema、审批预览和失败状态。先写拒绝和超时测试，再写成功回填。避免把工具实现写入循环。

[使用指南](../README.md) · [功能地图](feature-map.md) · [验收指南](testing.md) · [技术方案](history/24-v1-plan.md)
