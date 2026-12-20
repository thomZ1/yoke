# 一个端口改动，怎样证明 Harness 完成了任务？

用户要求把 app.ini 中的端口从 8000 改成 9000，并保留其他内容。假设模型回复“已完成”，你会相信它吗？这个实验把判断权交给一段能直接读取磁盘的 Python 代码。

## 先在本地跑两次

按 [README 安装步骤](../../README.md#快速使用)准备 Python 3.12 和依赖，在仓库根目录运行。默认不调用模型服务。

```sh
python examples/verified_edit.py
python examples/verified_edit.py --deny
```

每次启动都会创建独立的临时目录，写入两行配置。第二行含随机标记，用来发现意外覆盖。实验退出后删除目录。

| 观察位置 | 默认批准 | 加上 `--deny` |
|---|---|---|
| 读文件 | `read_file ok` | `read_file ok` |
| 修改预览 | 看到删除 8000、新增 9000 | 同样看到拟议改动 |
| 写入结果 | `edit_file ok` | `edit_file denied` |
| 判分 | 只改变端口，标记不变 | 原文件每一个字节都不变 |

两种情况下都应看到 `PASS`。第二次通过说明拒绝生效，写入没有发生。示例只为临时目录里的 app.ini 自动审批，不会替真实项目配置权限。

## 沿着一次任务读源码

打开[完整示例](../../examples/verified_edit.py)，从 `run()` 看起。

| 步骤 | 关键代码 | 可以观察什么 |
|---|---|---|
| 1. 准备任务 | 示例的 `original` 和 `expected` | 执行前算好正确结果，评分不依赖模型解释 |
| 2. 选择工具 | [Session.loop](../../yoke/core.py) | 会话把历史和可见工具交给模型。离线的 `scripted` 先返回一次 read_file 请求 |
| 3. 读取并回填 | [local_tools](../../yoke/local.py)、[dispatch](../../yoke/tools.py) | 文件内容经工具输出回到会话，下一次模型请求能从中取到旧端口 |
| 4. 预览和授权 | [Policy](../../yoke/policy.py)、[edit_tools](../../yoke/edit.py) | 写入前先生成 Diff。批准后复核目标，写入并读回；拒绝后工具报告 denied |
| 5. 独立验收 | 示例的 `target.read_bytes()` | 检查调用顺序、审批记录、文件清单和实际字节。只说完成或者改错端口都会失败 |

离线时，模型决策由十几行脚本提供。会话、工具调度、审批和磁盘操作都走 Yoke 真实实现。读者可以把脚本中的 `new="port=9000"` 临时改成 9001，保持判分条件不变，观察工具成功但任务失败的区别。也可以直接运行[四个自动化用例](../../tests/test_verified_edit_example.py)。

```sh
python -m pytest -q tests/test_verified_edit_example.py
```

## 换成真实模型

已有[命名 API 配置](../providers.md)且在对应的 `[providers.NAME]` 中设置了模型后，可以运行下面两条命令。它们会把实验提示和临时配置内容发送给所选服务，可能产生费用。这个教学入口仅连接 API，不载入桌面、MCP 或其他工作区工具。

```sh
python examples/verified_edit.py --live
python examples/verified_edit.py --live --deny
```

本机用 gpt-6.3-astra high 实测两种路径均通过。批准时发出 3 次模型请求，拒绝时发出 2 次。模型可以选择不同步骤，验收依据是预定的操作和最终文件。

## 把相同思路用到公开题

以 [Aider 的 grade-school](https://github.com/Aider-AI/polyglot-benchmark/tree/7e0611e77b54e2dea774cdc0aa00cf9f7ed6144f/python/exercises/practice/grade-school) 为例。原始文件有 20 项测试失败。模型只看到题目与代码骨架，Yoke 实际调用了 `read_file → edit_file → file_diff`。任务结束后，独立判分器运行上游测试，20 项全部通过。这里的成功标准从核对文件字节变成了核对程序行为。

继续看[逐题结果和限制](28-bench.md)以及[下一组实验](../phase3.md)。
