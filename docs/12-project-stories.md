# 开发工作流验收判据

先固定故事，独立验收、真实模型和回归分别记录。

- P0-A 在隔离 Git worktree 中启动真实 yoke 和 gpt-6.1-terra，识别 .venv、查看 Git 状态、跑一个预置失败测试、分析并实现真实小功能、重跑并查看差异。外部比对所有变更及测试文件。仅合并审查后的功能。
- P0-B 允许项目 Python 和 pytest，禁止普通命令写虚拟环境、访问凭据、修改 Git 元数据、越界读写和联网。验证普通仓库与 worktree。
- P0-C 验证自动、拒绝、单次和会话授权，以及复合命令不会继承前缀批准。运行超过原有 10 秒与 15 秒的命令并核对退出码，验证中断清理。
- P1-A 用一次性虚拟环境真实安装依赖，核对版本。验证白名单、本机端口、未授权地址和直连拒绝。
- P1-B 后台命令返回 ID，轮询增量、写 stdin、正常退出、停止和会话关闭。跨会话访问受阻。
- 独立模式无需 Codex 凭据，验证真实执行与回填。记录系统边界、未通过项和可复跑命令。

## 2026-12-19 实测记录

| 故事 | 证据与判定 |
| --- | --- |
| P0-A 自身开发 | 在 `test/terra-clock` 隔离工作树先提交 `fefd70c` 固定测试。通过 PTY 启动 `yoke`，选择 `gpt-6.1-terra`。初始状态、解释器检查、失败测试和追加函数的退出码依次为 0、0、1、0。Terra 读取测试并写入 `duration_text`，外部审查只改动 `yoke/view.py` 10 行，提交 `d7e2ebb`。已接入运行中和完成时的耗时显示。 |
| P0-A 复测 | 首次写入后模型报错，重启诊断返回 `subscription_sharing_usage_limit_exceeded`。未完成 Terra 同一模型的最终复测和汇报。独立模式在同一工作树用本地 Qwen 真实运行 `python -m pytest -q tests/test_duration.py`，终端 2 步，退出 0。宿主和 Seatbelt 各自复跑，1 passed。另在两处沙箱核对 `git status --short`、`git diff --stat`、`which python`，均为 0，分别使用各自的 `.venv/bin/python`。 |
| P0-B/C、P1-B | 详见[独立验收](project-qa.md)。真实本机进程与临时仓库，覆盖 16 秒长任务、审批撤销、越界拒绝、交互和清理。 |
| P1-A 安装 | 空白临时虚拟环境，宿主从 PyPI 下载 `colorama==0.4.6`，沙箱离线安装，项目 Python 读回 0.4.6。项目同名 pip.py 未执行。 |
| P1-A 网络 | 真实本机 HTTP 服务返回 project-ok，系统 curl 读到了批准的响应，直连原端口失败。拒绝 302、非名单域名和端口。macOS curl 仅读取额外的系统 openssl.cnf。此机常见公网域名解析为 198.18.* 保留地址，按策略拒绝，公网 GET 成功路径未在此 DNS 环境验证。 |

### 临时模型启动与回收

复用[首次电脑控制验收](08-macos-stories.md)留下的 `.venv/qwen3`（Qwen3 0.6B 4bit，约 335 MB）和 `.venv/mlx`（约 402 MB）。启用 `HF_HUB_OFFLINE=1`，用 `mlx_lm.server` 仅监听 `127.0.0.1:8080`，以临时 HOME 运行 `yoke --standalone`。未修改默认模型或设置常驻启动。脚本记录本次启动的 PID 并在退出时发送 TERM。保留本地权重和运行环境用于复验，均未提交到 Git。

### 专项复测

```sh
YOKE_SHELL_TEST=1 YOKE_INSTALL_TEST=1 .venv/bin/python -m pytest -q \
  tests/test_{shell_network,sandbox,processes,project_acceptance,shell_acceptance,install,duration,chatgpt,policy}.py
```

本轮专项 64 项通过。安装用例会连接 PyPI，其余专项不要求订阅。

包含本地模型、临时原生窗口、浏览器、回环服务、Shell 和 PyPI 的扩展回归记录为 294 通过、1 失败、11 跳过，另有 42 子测试通过。失败项 `test_local_model_returns_random_file` 中 Qwen 调用 read_file 并返回了正确随机串，但额外加了说明或格式。尝试调整提示后仍不稳定，已恢复原提示，保留原严格断言。另试开启思考模式，1024 token 内未完成。未运行的 11 项涉及 AX 计算器、ChatGPT 和 Codex 在线链路、DeepSeek、Docker、Responses API、Brave、视觉模型与桌面实验室。此处的跳过项不计为通过。

**关闭确认**　最后一次验证后，已对本次 MLX 服务执行 TERM 并等待退出。再次运行 `lsof -nP -iTCP:8080 -sTCP:LISTEN` 和 `pgrep -fl 'mlx_lm[.]server'` 均无匹配。模型服务已关闭。

最终默认回归 `.venv/bin/python -m pytest -q` 为 278 通过、28 跳过，另有 42 子测试通过。变更的 23 个 Python 文件通过 Ruff 检查与格式检查。已移除临时工作树，主仓库保留提交历史。
