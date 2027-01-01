# 终端权限如何生效

在输入区按 Tab 切换 Build / Plan，用 `/permissions` 选择工具沙箱。两者叠加生效。只想查资料时可先选 Plan。若希望切回 Build 后仍不能写，请另选 read-only。用 `/tools` 检查当前模型可见的工具。

| 模式和沙箱 | 可用范围 |
| --- | --- |
| Build + workspace | 工作区读文件、读取本地 Skill 和时钟、已授权的只读 MCP。write_file 仅可在已有 out/ 中新建。经单次审批的 macOS Shell 可改删工作区普通文件。写入、网页检索、电脑观察和输入、MCP 的 ask 调用均逐次确认。 |
| Plan + workspace | 允许本地只读工具和明确列入 read_only 的 MCP。另允许内置 web_search 和 web_fetch，搜索与开页逐次批准。禁止写入、桌面输入和自动发现的 MCP 调用。 |
| 任何模式 + read-only | 仅只读工具。内置 web_search 和 web_fetch 属于联网操作，不会暴露。 |
| 任何模式 + strict | 只允许内置的 read_file、clock_now 和 load_skill。后者可读取已配置且受信任的本地 Skill 根目录。MCP 调用全部停用。 |

## 预设与开关

在受信任的用户配置或显式 `--config` 指定的文件中，可以预设启动限制。例子中的 inventory 指已配置的 MCP 服务名称。

```toml
[terminal]
mode = "plan"
sandbox = "read-only"
disabled_plugins = ["web", "computer"]
disabled_mcp = ["inventory"]
```

- `/plugins` 控制已有的 files、skills、web、computer 工具组。实际列出哪些组选项取决于当前已注册工具。files 控制工作区文件读写。skills 关闭后，新请求不再附带索引，也不能通过 load_skill 或显式 --skill 注入正文。历史中的旧内容仍然保留。
- `/mcp` 控制已连接服务的工具可见性。开启某组或服务还须满足模式、沙箱及原配置的权限。未分类工具始终拒绝。用户标为 read_only 的远端 MCP 仍可能产生网络流量，请仅授予可信服务。
- 终端限制作用于 Yoke 的工具分发。模型推理、会话存档、审计日志、MCP 进程启动及目录协商有各自的生命周期。即使选择 strict，也不提供操作系统级隔离或断网。若需阻止服务启动，在 `[mcp.服务名]` 配置 `enabled = false` 并重新启动，或移除对应导入。需要操作系统隔离时请另用容器等受限环境。

## 全屏审批

每次请求都从「拒绝」开始。→ 选择「仅本次」，← 回退，Enter 确认当前选项。N 或 Esc 直接拒绝。普通文字和粘贴不会批准。选中允许后，打字、粘贴、退格、Tab 或上下方向键都会回到拒绝。PgUp 和 PgDn 可翻阅参数。审批过程中，已有草稿保留，输入的新文字不会追加到草稿。

仅可复用的 Shell 命令提供额外两档。「本任务同命令」到本次对话轮结束，「本会话同命令」最多到本会话结束。电脑控制按申请显示实际范围。授权生效和工具启动前仍会核对目标、策略与相关待办依据。普通提问若用到本轮送达的常见测试命令，授权前也会核对对应项目约定。约定被替换或失效时停止旧命令，需重新核对。详见[动作依据复核](automatic-memory.md#提交审批和续期)和[审批和切换验收](history/38-memory-acceptance.md)。

## 代码与验收

[策略](../yoke/policy.py)负责组合限制。[会话](../yoke/core.py)每次请求前过滤目录，[工具授权](../yoke/tools.py)在执行前和异步审批返回后再次检查策略。历史中的旧调用名称不能绕过当前设置。

执行 `python -m pytest -q tests/test_policy.py`。测试检查模型看到的实际工具定义、模拟过期调用、审批期间权限变化、真实临时工作区中写入或拒绝后的文件状态，以及切换回 Build 后仍需遵守沙箱的行为。


## Shell 与其他工具

`/plugins shell` 和 `/plugins files` 各自控制工具入口，关闭其中之一不会限制另一组。若要禁写请选 read-only 或 strict。启动目录为用户主目录或其祖先、非 macOS 或缺少可执行的 sandbox-exec 时不注册 Shell。`doctor` 展示后端可发现性，`/status` 展示当前可用性。工具调用完成和命令执行成功分开记录，查看 tool.end 的 exit_code 判断命令结果。默认自动执行固定 Git 查询。全屏审批用 ←→ 选择，按 Enter 确认。选择「本会话同命令」后，只有完全相同的普通命令能复用这次授权。联网和安装需单独审批。详见[沙箱设计](history/11-project-shell.md)。
