"""One approved batch of independent, bounded, read-only model loops."""

import asyncio

from .tools import Tool, ToolError


def parallel_tool(parent):
    from .core import Session

    async def run(tasks):
        readers = [
            t for t in parent.policy.visible_tools() if t.source == "builtin" and t.name == "read_file"
        ]
        if not readers or not all(t.strip() for t in tasks):
            raise ToolError("denied", "Need file access and nonempty tasks")
        group = next(iter(parent.pending), "")

        async def worker(index, task):
            cfg = dict(
                parent.cfg,
                session=None,
                skill=None,
                max_steps=4,
                max_calls=3,
                terminal={"sandbox": "strict"},
                turn_seconds=90,
                _child=True,
            )

            def observe(event, **row):
                if event in ("tool.start", "tool.end"):
                    parent.emit("agent." + event, agent=index, batch=group, name=row["name"])

            child = Session(cfg, parent.model, readers, None, observe, None)
            parent.emit("agent.start", agent=index, batch=group)
            try:
                code, answer = await child.turn(task)
                return dict(
                    task=task,
                    status="ok" if code == 0 else "error",
                    answer=answer.encode()[:1200].decode(errors="ignore"),
                )
            finally:
                parent.emit("agent.end", agent=index, batch=group)

        async with asyncio.TaskGroup() as tg:
            jobs = [tg.create_task(worker(i, t)) for i, t in enumerate(tasks, 1)]
        return {"results": [job.result() for job in jobs]}

    return Tool(
        "parallel_agents",
        "Delegate 1-4 independent read-only tasks concurrently. Include exact file paths. Each child has only read_file and clock, no parent history. Use only when user requests delegation.",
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
                )
            },
        ),
        "network",
        run,
        output_limit=48 * 1024,
    )
