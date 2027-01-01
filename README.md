# Yoke

用 Python 3.12 学习 AI Agent Harness。模型提出下一步，Yoke 负责准备上下文、检查权限、执行工具并把结果交还模型。你可以在本地跟踪这个循环，也可以接入自己的模型，把 Yoke 当作终端工作台使用。

[快速使用](#快速使用) · [项目阅读地图](#项目阅读地图) · [提示词在哪里](#提示词在哪里) · [使用手册](docs/usage.md) · [全部文档](docs/README.md)

## 项目阅读地图

| 我想知道 | 从这里开始 | 接着看 |
|---|---|---|
| 模型怎样调用一次工具？ | [最小可运行示例](examples/minimal.py) | [Session.loop](yoke/core.py) 和 [工具调度](yoke/tools.py) |
| 模型说“完成”就算成功吗？ | [批准与拒绝写入实验](docs/history/harness-lab.md) | [验收代码](examples/verified_edit.py) 和 [反例测试](tests/test_verified_edit_example.py) |
| 想直接用 Yoke 开发 | [配置模型](docs/providers.md) | [终端操作](docs/usage.md#终端工作台) 和 [权限](docs/terminal-policy.md) |
| 想接入外部工具 | [Skill 与 MCP](docs/mcp.md) | [示例配置](examples/yoke.toml) 和 [macOS 桌面控制](docs/macos.md) |
| 想从头理解整个项目 | [架构与源码顺序](docs/architecture.md) | [沿 Git 历史读开发过程](docs/development-guide.md) |
| 想让 Yoke 记住任务和项目约定 | [自动记忆与使用示例](docs/automatic-memory.md) | `/memory learn on` · [合入前独立验收](docs/history/40-tui-merge-acceptance.md) |
| 想了解多 Agent、记忆与自我开发 | [二期实现与限制](docs/history/25-rsi.md) | [隔离工作树实验](docs/history/rsi-lab.md) 和 [第三期计划](docs/phase3.md) |
| 想查某项功能是否可用 | [功能地图与实测证据](docs/feature-map.md) | [测试方法](docs/testing.md) 和 [公开题结果](docs/history/28-bench.md) |

## 快速使用

在仓库根目录安装依赖。下面三个实验无需登录或模型密钥，使用脚本模拟模型决策，实际运行 Yoke 的会话和工具。

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'

python examples/minimal.py
python examples/verified_edit.py
python examples/verified_edit.py --deny
```

| 实验 | 预期看到的结果 |
|---|---|
| 查询版本 | 两次模型请求之间执行一次 `inventory`，最终返回 `1.4.2` |
| 批准修改 | 临时文件端口从 8000 改成 9000，随机标记保持原样，显示 `PASS` |
| 拒绝修改 | 能看到拟议的 Diff，工具返回 `denied`，文件逐字节不变，同样显示 `PASS` |

要连接真实模型，可[配置自己的 API](docs/usage.md#直接使用自己的-api)或[登录 ChatGPT](docs/usage.md#可选的-chatgpt-套餐直连)。然后执行 `yoke`，输入 `/status` 检查当前模型与工具，按 `/` 打开命令菜单，按 Tab 切换 Build 和 Plan。默认交互会尝试读取本机 Codex 配置，独立使用见[不使用订阅](docs/usage.md#不使用订阅)。

## 沿一次请求读源码

```text
用户输入 → Session.turn → Session.loop → 模型请求
                            ↑              │
                            │          需要工具？
                            │              ├─ 否 → 返回答复或核验证据
                            └─ 回填结果 ← 权限判断与工具执行
```

1. 从 [cli.py](yoke/cli.py) 和 [workbench.py](yoke/workbench.py) 找到会话入口。命令行和全屏终端共用 [core.py](yoke/core.py) 的会话循环。
2. 跟进 [context.py](yoke/context.py)，看历史消息和工具定义怎样传给模型。模型接入见 [providers.py](yoke/providers.py) 和 [chatgpt.py](yoke/chatgpt.py)。
3. 在 [tools.py](yoke/tools.py) 找到 `dispatch`，跟踪 [权限判断](yoke/policy.py)、[文件读取](yoke/local.py) 和 [写入前预览](yoke/edit.py)。Shell 的系统级限制见 [sandbox.py](yoke/sandbox.py)。
4. 回到 [core.py](yoke/core.py)，看工具结果何时触发下一步。需要核验证据的任务可参考 [release-check 验收器](yoke/release.py)。

## 提示词在哪里

| 内容 | 来源 | 何时进入模型上下文 |
|---|---|---|
| Yoke 的身份、语言和工具使用规则 | [instructions.py](yoke/instructions.py) | 根据工作模式和可见工具组装为 `developer` 消息 |
| 当前项目的工作要求 | [project.py](yoke/project.py) 读取 [AGENTS.md](AGENTS.md) 或同目录优先的 `AGENTS.override.md` | 默认从 Git 根目录到工作目录逐层收集，总读取上限 16 KiB |
| 专项工作方法 | [Skill 加载器](yoke/local.py) 和 [示例 SKILL.md](examples/skills/release-check/SKILL.md) | 可用时先给出索引，调用 `load_skill` 后读取正文 |
| 手动笔记、历史经验 | [project.py](yoke/project.py) 和 [experience.py](yoke/experience.py) | 手动笔记随项目上下文加入，启用召回时按当前请求检索经验 |
| 时间与工作目录 | [core.py](yoke/core.py) | 每轮开始时加入，长任务中按需更新时间 |

[docs/](docs/README.md) 主要供人阅读。Yoke 启动时不会把整个目录装入提示词。项目指令可以要求 Agent 按需查阅其中的文档，例如本仓库的[验收 Skill](.agents/skills/yoke-acceptance/SKILL.md)会引导它查阅功能地图。

## 验证

```sh
python -m pytest -q tests/test_verified_edit_example.py
python -m pytest -q
```

默认回归无需模型密钥。真实服务测试、费用提示和验收范围见[使用手册](docs/usage.md#验证)与[测试指南](docs/testing.md)。

### Yoke 能完成哪些公开任务？

在 macOS 上使用 Yoke + gpt-6.3-astra high，独立判分得到以下小样本结果。每题只提交一次，题目经过挑选，不能外推到官方完整榜单。

| 题库 | 实际做了什么 | 通过题数 |
|---|---|---:|
| Terminal-Bench 2.0 本机适配 | 生成日志匹配规则、实现并发取消及清理 | 2 / 2 |
| Aider Polyglot Python | 读代码、改文件，再由验收侧运行 85 个上游测试 | 5 / 5 |
| HumanEval | 读取函数要求，返回源码并运行原始检查 | 5 / 5 |

[评测方法与逐题结果](docs/history/28-bench.md) · [脱敏记录](docs/history/28-bench.jsonl) · [第三期学习计划](docs/phase3.md)
