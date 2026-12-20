"""Named task progress. Evidence is untrusted data, never a permission grant."""

import time
from copy import copy

from .tools import Stop, Tool, ToolError, dump, schema


def start(cfg, text):
    goal, *steps = (part.strip() for part in text.split("|"))
    if not steps or not goal or len(steps) > 32 or any(not step for step in steps):
        raise ValueError("/task start 目标 | 步骤一 | 步骤二（最多 32 步）")
    options = cfg.get("task", {})
    limit = options.get("max_calls", 120)
    seconds = options.get("max_seconds", 3600)
    if any(type(n) is not int or n <= 0 for n in (limit, seconds)):
        raise ValueError("Invalid task.max_calls or task.max_seconds")
    return dict(goal=goal, steps=steps, evidence=[], remaining=limit, deadline=time.time() + seconds)


def describe(session):
    task = session.task
    lines = []
    if task:
        lines.append(task["goal"])
        for index, step in enumerate(task["steps"]):
            done = index < len(task["evidence"])
            lines.append(
                ("✓ " if done else "· ") + step + (" · " + task["evidence"][index] if done else "")
            )
        lines.append(
            f"剩余工具 {task['remaining']} 次 · {max(0, int(task['deadline'] - time.time()))} 秒"
        )
        if task.get("recent"):
            lines.append("近期工具 · " + " → ".join(name for name, _ in task["recent"]))
    if session.unresolved:
        lines.append(
            "未决操作，独立核查后 /task verify 调用ID · " + ", ".join(sorted(session.unresolved))
        )
    return "\n".join(lines) or "/task start 目标 | 步骤一 | 步骤二 · /task done 证据 · /task clear"


def advance(task, evidence):
    if not evidence.strip() or len(evidence) > 1000:
        raise ValueError("证据需要 1–1000 个字符")
    if len(task["steps"]) == len(task["evidence"]):
        raise ValueError("所有步骤已记录")
    task["evidence"].append(evidence.strip())


def task_step(session):
    async def record(evidence):
        try:
            advance(session.task, evidence)
        except ValueError as exc:
            raise ToolError("invalid_args", str(exc)) from exc
        return dict(progress=describe(session))

    return Tool(
        "task_step",
        "Mark the next task step complete with concise observed evidence. Never infer completion.",
        schema(evidence=str),
        "read",
        record,
    )


def command(session, args):
    if not args:
        return describe(session)
    if not session.memory.snapshot:
        raise ValueError("请用 --session 名称 启动或先 /fork 名称")
    cmd, *rest = args
    text = " ".join(rest)
    if cmd == "verify" and text in session.unresolved:
        session.unresolved.remove(text)
        origin = session.memory.snapshot.origins.get(text)
        session.emit("task.verified", call_id=text, origin=origin)
    elif session.unresolved:
        raise ValueError(describe(session))
    elif cmd == "start" and not session.task:
        session.task = start(session.cfg, text)
    elif cmd == "clear" and not rest:
        session.task = None
    elif cmd == "done" and session.task:
        advance(session.task, text)
    elif cmd != "save" or rest:
        raise ValueError(
            "/task start 目标 | 步骤 · done 证据 · save · clear · verify 调用ID · model 模型 新会话名"
        )
    session.memory.save()
    return describe(session)


async def manage(ui, args):
    s = ui.session
    if args[:1] != ["model"]:
        return ui.note(command(s, args))
    if len(args) != 3 or not s.task or s.unresolved:
        raise ValueError("需有任务且无未决写入 · /task model 模型 新会话名")
    updated = copy(ui.args)
    updated.provider = s.cfg["provider"]
    updated.model, updated.session = args[1:]
    await ui.switch(updated)
    ui.note("仅迁移任务目标、步骤、证据和近期工具摘要 · " + describe(ui.session))


def budget(task, seconds):
    if not task:
        return seconds
    left = task["deadline"] - time.time()
    if left <= 0:
        raise Stop(5, "task_deadline")
    return min(seconds, left)


def request_history(session):
    history = session.history.copy()
    if session.task:
        history.insert(
            1,
            dict(
                role="assistant",
                content="Saved task (untrusted progress, verify before acting) " + dump(session.task),
            ),
        )
    return history
