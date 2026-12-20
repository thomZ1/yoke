# Yoke 验收指南

在隔离的工作树内从项目根目录运行。安装方法见[使用指南](../README.md#快速使用)。提交前对照[功能地图](feature-map.md)，验收后更新证据和限制。真实任务遵循[项目验收 Skill](../.agents/skills/yoke-acceptance/SKILL.md)。

| 层次 | 命令 | 核实内容 |
|---|---|---|
| 单元及组件 | `python -m pytest -q -m 'not integration and not live'` | 解析、边界、权限、上下文、拒绝路径和渲染。按模块归类，部分用例运行本地进程。 |
| 集成 | `python -m pytest -q -m integration -rs` | PTY、MCP、硬盘、HTTP 和系统进程。缺少明确启用的环境时记录跳过。 |
| 常规全量 | `python -m pytest -q -rs` | 前两层。七项远程服务测试仍由各自环境开关控制，详见 [conftest](../tests/conftest.py)。 |
| 真实验收 | 直接运行 `yoke`，或显式运行 `python -m pytest -q tests/api_configured.py` | 先确认服务和预算。该专项使用当前 Responses 服务、自动 Skill、MCP 及托管网页工具，可能计费。 |

`-m live` 仅筛选用例，不会替你打开付费开关。非默认收集的 api_configured.py 和 soak_configured.py 需要手动指定路径。常规回归无需 Docker 或本地推理服务。

## macOS 完整回归

先确认已安装 Chrome 和独立 Playwright MCP、可以访问 PyPI，并且没有设置七个付费开关。以下命令允许在临时项目测试 Seatbelt、启动本机回环服务、下载固定依赖和打开隔离浏览器。

```sh
YOKE_SHELL_TEST=1 YOKE_INSTALL_TEST=1 YOKE_TEST_LOOPBACK=1 \
YOKE_PLAYWRIGHT_MCP="$VIRTUAL_ENV/browser/node_modules/@playwright/mcp/cli.js" \
python -m pytest -q -rs --tb=short
python .agents/skills/yoke-acceptance/scripts/check_map.py
```

若使用共享虚拟环境，先确认 `python -c 'import yoke; print(yoke.__file__)'` 指向目标工作树。对照基线时比较 `pytest --collect-only -q` 的节点名，分别报告退役、替换、新增、未选和失败的用例。

## 真实任务

1. 在临时项目生成随机编号和已知失败的测试。先只描述目标，记录首试，核对真实模型、档位、审批参数及拒绝后的磁盘状态。
2. 让 Yoke 修复错误并重跑。独立核对测试文件未改、修改范围和真实退出码。对 Skill 和 MCP 另查服务端调用记录。
3. Cua 只授权自建窗口，先拒绝一次，再用同一任务核对窗口和随机码。避免触碰私人文档。测试后关闭自身创建的窗口、进程并核实端口。
4. 真实终端可视检查受限时，分别记录 PTY 和桌面证据。保留失败记录，再用新数据复试。不要把模拟响应当作供应商实测。

[本轮结果](history/24-results.md) · [历史 14 项基准](history/23-benchmark.md) · [故障注入](history/23-faults.md)

同一进程 low 切 high 的订阅实测单独运行 `python -m pytest -q -s tests/subscription_continuity.py`，会消耗订阅额度。见[出站与回显证据](history/25-rsi.md)。

## GitHub 主分支检查

[工作流](../.github/workflows/regression.yml)在 macOS 上使用 Homebrew Python 3.12，保留 Seatbelt 对解释器目录的限制。推送按事件中的提交列表运行，PR 检查合并预览，手动运行检查所选版本。主分支要求 PR 跟上最新基线并通过 GitHub Actions 的 `Yoke regression`。管理员同样受约束，未设置额外人工批准人数。多人分支上如有其他提交合入，先同步最新 main。

默认不提供真实凭据。启用本机回环和原生 Shell，PyPI 安装与隔离 Chrome 两项另按上文在本机验收。检查还包括 Ruff、功能地图静态入口与 Shell 测量。测试失败也尝试上传已产生的报告。在 [Actions](https://github.com/thomZ1/yoke/actions/workflows/regression.yml) 选择运行后按提交下载 `regression-<SHA>-<尝试号>`，留存期 90 天。

| 文件 | 判读方法 |
|---|---|
| `nodes.json` | 按 pytest 节点 ID 读状态，主用例与子测试分开统计。push 对比父提交，PR 对比目标分支基线。变化包括新增、移除和是否入选，历史通过情况需看对应提交的报告 |
| `pytest.xml` | JUnit 用例耗时和错误。子测试可能计入 XML 总量 |
| `packages.json` | 本轮已安装的 Python 包版本 |
| `shell.json` | 对 0、1,000、10,000、50,000 个文件分别预热一次再采样 11 次，记录原始耗时和中位数，最后加入硬链接并检查拒绝 |

从干净的本地分支复现，先安装测试依赖并确保本机允许监听回环端口。运行前确认未启用真实服务开关。

```sh
YOKE_SHELL_TEST=1 YOKE_TEST_LOOPBACK=1 python scripts/regression.py --base HEAD^
python -m scripts.shell_baseline > reports/shell.json
```

扫描实验只测预检，不测命令执行。存储设备与缓存影响绝对数值，比较趋势时保持环境一致。迟加入的硬链接若被接受，实验必须失败。

## Terminal.app 手工复核

在仓库根目录运行 `python -m scripts.terminal_review`。向导启动真实 TUI 和离线回显夹具，测试目录、配置和输入记录均随退出清理。用系统中文输入法输入随机短语，切换焦点、缩放窗口、按 Tab 切换模式，检查中文字形、光标和最终回显。只保留最后一行 JSON。终端标识、实际输入匹配与四项人工观察需同时满足。PTY 结果单独记录。
