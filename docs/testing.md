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

[本轮结果](24-results.md) · [历史 14 项基准](23-benchmark.md) · [故障注入](23-faults.md)

同一进程 low 切 high 的订阅实测单独运行 `python -m pytest -q -s tests/subscription_continuity.py`，会消耗订阅额度。见[出站与回显证据](25-rsi.md)。
