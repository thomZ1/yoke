"""One approved batch of independent, bounded, read-only model loops."""

import asyncio
from dataclasses import replace

from .roles import ROLES, report
from .tools import Tool, ToolError


class _ParallelTool(Tool):
    def spec(self):
        # Strict providers require every key; local validation also accepts legacy omissions.
        spec = super().spec()
        spec["parameters"] = dict(self.schema, required=["tasks", "roles"])
        return spec


def parallel_tool(parent):
    from .core import Session

    async def run(tasks, roles=None):
        if (
            not isinstance(tasks, list)
            or not 1 <= len(tasks) <= 4
            or not all(isinstance(t, str) and t.strip() and len(t) <= 400 for t in tasks)
        ):
            raise ToolError("invalid_args", "Expected 1-4 nonempty tasks of at most 400 characters")
        if roles is None:
            roles = ["explorer"] * len(tasks)
        if (
            not isinstance(roles, list)
            or len(roles) != len(tasks)
            or not all(isinstance(r, str) and r in ROLES for r in roles)
        ):
            raise ToolError("invalid_args", "Provide one explorer, reviewer or tester per task")
        readers = [
            t for t in parent.policy.visible_tools() if t.source == "builtin" and t.name == "read_file"
        ]
        if len(readers) != 1 or readers[0].effect != "read":
            raise ToolError("denied", "Need builtin file read access")
        reader = readers[0]
        group = next(iter(parent.pending), "")

        # Reserve before fan-out. Return unused calls even on cancellation.
        reservation = sum(ROLES[role][0] for role in roles)
        task_state = parent.task
        if task_state and task_state["remaining"] < reservation:
            raise ToolError("task_call_limit", "Not enough task budget for these roles")
        consumed = 0

        async def worker(index, task):
            role = roles[index - 1]
            budget, prompt = ROLES[role]
            evidence = []
            calls = 0

            async def read(path):
                data = await reader.handler(path=path)
                if data.get("ok", True) and not data.get("error") and path not in evidence:
                    evidence.append(path)
                return data

            def observe(event, **row):
                nonlocal calls, consumed
                if event == "tool.start":
                    calls += 1
                    consumed += 1
                if event in ("model.usage", "model.retry"):
                    parent.emit(event, agent=index, batch=group, **row)
                if event in ("tool.start", "tool.end"):
                    parent.emit("agent." + event, agent=index, batch=group, name=row["name"])

            try:
                parent.emit("agent.start", agent=index, batch=group, role=role, budget=budget)
                try:
                    cfg = dict(
                        parent.cfg,
                        session=None,
                        _project=None,
                        skill=None,
                        max_steps=budget + 1,
                        max_calls=budget,
                        terminal={"sandbox": "strict"},
                        turn_seconds=90,
                        _child=True,
                    )
                    tools = [replace(reader, handler=read)]
                    child = Session(cfg, parent.model, tools, None, observe, None)
                    child.context(dict(role=role, instructions=prompt, tool_call_budget=budget))
                    code, answer = await child.turn(task)
                    if code == 130:
                        raise asyncio.CancelledError
                    answer = answer.encode()[:1200].decode(errors="ignore")
                finally:
                    parent.emit(
                        "agent.end",
                        agent=index,
                        batch=group,
                        role=role,
                        calls=calls,
                        reads=len(evidence),
                    )
            except Exception as exc:
                code, answer = 4, type(exc).__name__
            return dict(
                task=task,
                role=role,
                evidence=evidence,
                calls=calls,
                status="ok" if code == 0 else "error",
                answer=answer,
            )

        if task_state:
            task_state["remaining"] -= reservation
        try:
            async with asyncio.TaskGroup() as tg:
                jobs = [tg.create_task(worker(i, t)) for i, t in enumerate(tasks, 1)]
        finally:
            if task_state:
                task_state["remaining"] += reservation - consumed
        return report([job.result() for job in jobs])

    return _ParallelTool(
        "parallel_agents",
        "Delegate 1-4 independent read-only tasks concurrently. Include exact file paths. "
        "Set roles to null for explorer or supply one role per task. Tool budgets: explorer 3, "
        "reviewer 2, tester 2. Each child has only read_file and clock, no parent history. "
        "Use only when user requests delegation.",
        dict(
            type="object",
            additionalProperties=False,
            required=["tasks"],
            properties={
                "tasks": dict(
                    type="array",
                    minItems=1,
                    maxItems=4,
                    items=dict(type="string", minLength=1, maxLength=400),
                ),
                "roles": dict(
                    type=["array", "null"],
                    minItems=1,
                    maxItems=4,
                    items=dict(type="string", enum=list(ROLES)),
                ),
            },
        ),
        "network",
        run,
        output_limit=48 * 1024,
    )
