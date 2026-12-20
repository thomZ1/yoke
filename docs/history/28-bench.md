# Yoke + Astra · 本机公开任务小样本

2026-12-20，macOS arm64，Python 3.12.3，Yoke 0bffaa2，业务代码无修改。先试[本地读写实验](harness-lab.md)，再看[第三期计划](../phase3.md)。[脱敏逐请求记录](28-bench.jsonl)保留 14 条本机 Yoke 数据，其中 7 道工程题为主结果，另有 5 道代码题和 2 道自建题。

## 实际结果

以下均为一次独立 CLI 任务，判分前没有把测试失败信息反馈给模型。同一次任务可以有多次编辑。7 题都产生了指定文件，未新增无关文件，CLI 退出码均为 0。外部判分时间单列，不计入 Yoke 耗时。

| 上游任务 | 通过的上游测试 | Yoke 秒 | 请求数 | 批准写入 | 输入加输出 token |
|---|---:|---:|---:|---:|---:|
| Terminal-Bench 2.0 · regex-log | 1/1 | 19.994 | 2 | 1 | 4,152 |
| Terminal-Bench 2.0 · cancel-async-tasks | 6/6 | 20.883 | 3 | 1 | 5,672 |
| Aider · proverb | 8/8 | 20.867 | 4 | 1 | 7,246 |
| Aider · grade-school | 20/20 | 33.460 | 4 | 1 | 7,965 |
| Aider · transpose | 12/12 | 22.341 | 4 | 1 | 7,084 |
| Aider · book-store | 20/20 | 35.231 | 4 | 1 | 9,932 |
| Aider · wordy | 25/25 | 44.209 | 6 | 3 | 18,719 |

7 题中位 22.341 秒。进程启动到本地转发器收到首个请求的中位时间 0.510 秒。累计 196.985 任务秒中，188.556 秒处于请求往返区间，约 95.7%，包含连接、网络、排队、推理和响应传输。两组部分并行，累计任务秒不等同现场墙钟时长。27 个请求使用 60,770 token，其中 37,909 为网关报告的缓存输入。无账单，不推算价格。6 道题调用了 file_diff 复核修改。

## 复核口径

- 通过项目虚拟环境执行 python -m yoke run --standalone，每题独立 HOME 和工作区，临时配置隔离外部插件。仅转发到本机原有的 Responses API，核对请求模型为 gpt-6.3-astra，reasoning.effort 为 high。记录 calls、end 相对启动秒数，usage 每项依次为输入、输出、缓存输入。模型内部推理不可见。
- [Terminal-Bench 2.0](https://huggingface.co/datasets/harborframework/terminal-bench-2.0/tree/main) 选取可在本机直接验证的 [regex-log](https://huggingface.co/datasets/harborframework/terminal-bench-2.0/tree/main/regex-log) 与 [cancel-async-tasks](https://huggingface.co/datasets/harborframework/terminal-bench-2.0/tree/main/cancel-async-tasks)。原题指令与测试中的 /app/ 映射到临时工作目录，要求用 edit_file 创建指定文件。外部 pytest 9.2.0 执行上游 test_outputs.py。异步题沿用上游 test.py，通过沙箱子进程做实际限流和 SIGINT 清理，判分另耗 14.44 秒。使用本机 Python 和 Seatbelt，未运行官方 Linux 镜像或 Harbor 总控。
- [Aider Polyglot 固定版本](https://github.com/Aider-AI/polyglot-benchmark/tree/7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f/python/exercises/practice)使用原始 Python 骨架与 instructions、可用的 append 指令。五个原始文件分别有 8、20、12、20、25 项未通过。删除工作区测试后让模型读取并修改指定文件，再由外部沙箱运行未改动的上游 unittest。两组任务限时 120 秒，只自动批准指定路径的编辑。明确提示使用编辑工具，不允许模型运行 Shell。未测自主执行测试或失败后的第二轮修复。
- [HumanEval](https://github.com/openai/human-eval) 固定 0 至 4，要求读文件后返回完整源码，在隔离子进程中执行原始 check。5/5，中位 11.19 秒。另两道自建规则文件题通过，仅作工具链检查。预跑时判分器被系统阻止启动，改用项目的沙箱策略并单独验证后再计分。切换测评范围时中断了一次尚未完成的 HumanEval 1，重跑完成。早先 OpenCode 预跑和两道已完成的代码题均未计入对照。
- 本轮限 CLI 批处理，未复测 TUI。题目公开、数量少、手工选取，不能排除训练集覆盖。未运行 SWE-bench Lite、真实多仓库修复、官方全量评测。未更改用户配置。临时工作区、测试代理、下载的软件与题目均清理，未启用本地模型。

## 官方参照

[Terminal-Bench 2.0 榜单](https://www.tbench.ai/?version=2.0)列出的 Codex CLI + GPT-5.5 为 82.2% ± 2.2。[Aider 官方榜单](https://aider.chat/docs/leaderboards/)的 GPT-5 high 在 225 道六语言题上首试 52.0%，二次累计 88.0%。未查到 OpenCode 在相同模型、题目和条件下的官方分数。这里的 2 题和 5 题结果只能用作 Yoke 回归基线，不能拿来计算排名或相对优势。
