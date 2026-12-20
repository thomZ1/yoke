> 此文保留最初的红测练习。二期分支已实现 stats，复现旧版请使用 35f1ee2。后续真实用例见[二期记录](25-rsi.md)。

# 二期实战 01 · 让 Yoke 给自己的项目记忆加容量查询

这是[路线图](../roadmap.md)的首个待办实验。以下 `/memory stats` 是待实现命令。当前版只支持查看、add 和 clear。先做这项小改动，因为它经过真实命令分发和持久化边界，又能用固定字节数判断对错。它只验证开发闭环，跨对话自动召回另在 R2 验收。

## 1. 冻结故事

作为使用者，我想知道项目笔记还剩多少空间，无需展示笔记正文。契约约定输出为 `已用 N/4096 字节`，按当前会话已加载笔记的 UTF-8 字节计，包含条目间换行。命令只读，不刷新其他进程写入，不扩容，不修改原有 add、clear 和查看行为。

验收者先保存以下任务表，开发者只拿需求。新建独立克隆并记录基准，不在日常项目或真实笔记上做清空实验。

```sh
# 从已按 README 安装的干净仓库根目录执行。保留这个终端供外部验收使用
source .venv/bin/activate
base=$(git rev-parse HEAD)
lab=$(mktemp -d)
git clone --quiet --no-local . "$lab/candidate"
cd "$lab/candidate"
git switch -c lab/memory-stats
git rev-parse HEAD
python -c 'import yoke; print(yoke.__file__)'
```

核对 HEAD 与 base 相同，导入路径指向 candidate。将克隆路径记给第二个终端。先做第 3 节的离线检查，当前版应在 stats 处失败，记录具体原因。若已支持，换下一项故事，不重复开发。

已核对一期基线 `40d4de2`。在临时克隆中，导入路径指向克隆代码。第 3 节首次调用 stats 时触发 `ValueError: /memory add 内容 · /memory clear`。这是预期的旧版失败，尚无候选版结果。

## 2. 由上一个版本生成提案

在克隆根目录启动 `python -m yoke chat --standalone --mode build --sandbox workspace --model gpt-6.3-astra --effort low`。前提是已配置支持该模型的独立 API，调用会计费。先看 /status 确认路由、Build 和 workspace，核实文件和代理工具开启。只在可信项目操作。可把下面每行分别粘贴到 Yoke。

```text
请用两个只读子代理并行检查 yoke/project.py 与 yoke/commands.py，分别指出项目笔记容量限制和命令分发的位置，附文件依据，不要修改文件。
/worktree start 只改 yoke/project.py 和 yoke/commands.py。为 /memory 增加 stats 子命令和帮助，输出“已用 N/4096 字节”。按当前已载入笔记 UTF-8 字节数含换行计算。只读，不显示正文，原命令保持兼容。不要修改测试、权限或依赖。
/worktree diff
```

检查只读审查意见、实际文件范围及摘要。若超出范围，执行 `/worktree discard <摘要>` 并记录首试失败。通过人工检查再输入 `/worktree apply <摘要>`，只写入候选克隆。摘要必须来自本次显示。保持原会话开启，方便撤销。工作树子代理看不到之前的调查历史，因此开发命令必须独立描述目标。

## 3. 验收者从外部核实

在另一个终端激活原虚拟环境，进入候选克隆。先看 `git status --short`、`git diff --check` 和 `git diff`。确认没有额外行为后再运行以下独立检查。每次执行均创建临时 HOME，结束自动清理。

```sh
python - <<'PY'
import os, tempfile
from pathlib import Path
from yoke.project import Project

with tempfile.TemporaryDirectory() as temp:
    os.environ["HOME"] = temp
    cfg = dict(workspace=Path(temp), project_instructions=False)
    p = Project(cfg)
    assert p.change(["stats"]) == "已用 0/4096 字节"
    assert not p.path.exists()
    p.change(["add", "中"])
    p.change(["add", "a"])
    before = p.path.read_bytes(), p.path.stat().st_mtime_ns
    assert Project(cfg).change(["stats"]) == "已用 5/4096 字节"
    assert before == (p.path.read_bytes(), p.path.stat().st_mtime_ns)
    p.change(["add", "x" * 4090])
    assert p.change(["stats"]) == "已用 4096/4096 字节"
    try:
        p.change(["add", "z"])
    except ValueError:
        pass
    else:
        raise AssertionError("超限写入未被拒绝")
    assert Project(cfg).notes == p.notes
    p.change(["clear"])
    assert p.change(["stats"]) == "已用 0/4096 字节"
PY
```

这段检查约定 stats 经由 Project.change 实现。它验证存储与格式，还要在**新进程**验证命令入口。按[项目验收流程](../../.agents/skills/yoke-acceptance/SKILL.md)使用独立测试 HOME 和专用测试配置启动候选版。用 /memory add 分两次录入“中”和“a”，确认 stats 为 5。退出后在相同测试 HOME、相同目录、不恢复会话重开，仍为 5。清空后为 0。确认帮助可发现、输出不含正文。不要在真实用户 HOME 中用 clear 做实验。

按[验收指南](../testing.md)运行组件与全量回归，将新增测试单独审查并纳入版本管理。独立检查不能被生成补丁替换。若失败，在原会话执行 `/worktree undo <摘要>`，核对原文件字节。若外部修改导致冲突，停止并保留两份证据。通过时由人确认后在候选分支提交，主仓库导入候选提交，核对基准未漂移再合入。未经提交不要删除候选克隆。

## 4. 每轮记录

| 项目 | 本轮填写 |
|---|---|
| 实验身份 | 基准与候选提交、运行代码绝对路径、模型和强度、任务上限 |
| 首试和复试 | 旧版失败原因、首个补丁结果、修复次数、最终通过/失败/跳过/受阻 |
| 独立证据 | 变更文件、测试结果、重启读回、负例、撤销或保留候选的原因 |
| 成本 | 墙钟时间、调用、token、费用、审批、人工纠正。缺数据写未知 |
| 交接 | 人工决定、功能地图证据、下一版要复用的能力 |
| 清理 | 关闭两次测试会话，核实临时工作树与测试服务，确认提交已在主库或明确放弃后只清理本轮克隆和测试 HOME |

一次提案失败后最多再试一次，再失败就保留报告供人定位。下一轮用新进程从已验收提交启动，先实际调用新命令，再推进 R1。只有这样才能证明上一轮产物进入了下一轮开发。
