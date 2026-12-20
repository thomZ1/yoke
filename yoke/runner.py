"""Tool registration and the /jobs command for sandboxed background processes.

Low-level subprocess spawning (Output, Job, run, _spawn) lives in
`process.py`; this module re-exports `Output`, `Job`, `run` and `sandbox`
for backward compatibility with existing imports.
"""

import asyncio
import os
import secrets
import socket
import time

from . import loopback
from .process import Job, Output, _spawn, run, sandbox  # noqa: F401 - re-exported
from .tools import Tool, ToolError, schema


def process_tools(root, stack, timeout=120):
    """Each tool group owns its IDs. Consuming a terminal result releases the slot."""
    jobs = {}
    identity = root.stat()

    async def monitor(job, context):
        try:
            await job.wait(timeout)
            return "exited"
        except TimeoutError:
            return "timed_out"
        finally:
            await context.__aexit__(None, None, None)

    async def close():
        await asyncio.sleep(0)  # Let newly scheduled monitors enter their cleanup scope.
        for _, task in jobs.values():
            task.cancel()
        await asyncio.gather(*(task for _, task in jobs.values()), return_exceptions=True)
        jobs.clear()

    stack.push_async_callback(close)

    def prepare(command):
        from .shell import check_command

        check_command(command)
        if root.resolve(strict=True) != root or not os.path.samestat(root.stat(), identity):
            raise ToolError("denied", "Workspace changed")
        if len(jobs) >= 8:
            raise ToolError("denied", "Poll or stop an existing process first")
        return f"macOS Seatbelt · {root} · 后台运行 · 可改删项目文件 · 禁止联网 · {timeout}s"

    async def start(command, listener=None):
        prepare(command)
        context = _spawn(root, command, interactive=True, listener=listener)
        job = Job(await context.__aenter__())
        key = secrets.token_hex(8)
        jobs[key] = job, asyncio.create_task(monitor(job, context))
        return dict(process_id=key, status="running")

    def serve_scope(app, port):
        loopback.validate(app, port)
        prepare(app)
        return f"macOS Seatbelt · {root} · 可改删项目文件 · 本机可访问 127.0.0.1:{port or '随机端口'} · 禁止外连 · {timeout}s"

    async def serve(app, port):
        serve_scope(app, port)
        with socket.socket() as listener:
            url = loopback.bind(listener, port)
            result = await start(app, listener)
            jobs[result["process_id"]][0].url = url
            return dict(result, url=url)

    def lookup(process_id, text=None):
        if process_id not in jobs:
            raise ToolError("invalid_args", "Unknown or finished process")
        if text and (
            len(text.encode()) > 4096
            or not (" " + text.replace("\n", "").replace("\t", "")).isprintable()
        ):
            raise ToolError("invalid_args", "Expected visible input up to 4096 bytes")
        return f"macOS Seatbelt · {root} · {process_id}"

    def status(task):
        if not task.done():
            return "running"
        return "stopped" if task.cancelled() else task.result()

    async def listing():
        return {
            "jobs": [
                dict(
                    process_id=key,
                    status=status(task),
                    url=getattr(job, "url", None),
                    age_seconds=int(time.monotonic() - job.started),
                )
                for key, (job, task) in jobs.items()
            ]
        }

    async def logs(process_id):
        lookup(process_id)
        job, task = jobs[process_id]
        return dict(
            process_id=process_id,
            status=status(task),
            exit_code=job.proc.returncode,
            stdout=job.out.tail,
            stderr=job.err.tail,
        )

    async def wait(process_id):
        lookup(process_id)
        await asyncio.wait([jobs[process_id][1]], timeout=5)
        return await logs(process_id)

    async def poll(process_id):
        lookup(process_id)
        job, task = jobs[process_id]
        if task.done():
            jobs.pop(process_id)
        return dict(process_id=process_id, status=status(task), **job.result())

    async def write(process_id, text):
        lookup(process_id, text)
        job, task = jobs[process_id]
        stream = job.proc.stdin
        if not task.done() and not stream.is_closing():
            if text:
                stream.write(text.encode())
                await stream.drain()
            else:
                stream.close()
        return await poll(process_id)

    async def stop(process_id):
        lookup(process_id)
        _, task = jobs[process_id]
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return await poll(process_id)

    start.stop_all = close
    return [
        Tool(
            "process_start",
            "Start an offline background shell. Keep process_id for polling.",
            schema(command=str),
            "write",
            start,
            prepare=prepare,
        ),
        Tool(
            "process_serve",
            "Start a sandboxed WSGI app (main:application) on 127.0.0.1. Port 0 chooses a free port. Check logs for WSGI ready, then use a browser. Stop after testing.",
            schema(app=str, port=int),
            "write",
            serve,
            prepare=serve_scope,
        ),
        Tool("process_list", "List this session's jobs and URLs.", schema(), "read", listing),
        Tool(
            "process_logs",
            "Read the last 1400 characters per stream without consuming output.",
            schema(process_id=str),
            "read",
            logs,
            prepare=lookup,
        ),
        Tool(
            "process_wait",
            "Wait up to five seconds for completion. Does not consume output.",
            schema(process_id=str),
            "read",
            wait,
            prepare=lookup,
        ),
        Tool(
            "process_poll",
            "Read incremental output. Final result consumes the ID.",
            schema(process_id=str),
            "write",
            poll,
            prepare=lookup,
        ),
        Tool(
            "process_write",
            "Send exact stdin text. Empty text closes input.",
            schema(process_id=str, text=str),
            "write",
            write,
            prepare=lookup,
        ),
        Tool(
            "process_stop",
            "Terminate a background process group.",
            schema(process_id=str),
            "write",
            stop,
            prepare=lookup,
        ),
    ]


async def stop_all(tools):
    """Revoke outstanding background jobs when a session tightens permissions."""
    for tool in tools:
        if tool.name == "process_start" and tool.source == "builtin":
            await tool.handler.stop_all()


async def jobs_command(ui, args):
    action, *rest = args or ["list"]
    if action not in ("list", "logs", "wait", "stop") or len(rest) != int(action != "list"):
        raise ValueError("/jobs · /jobs logs|wait|stop 任务ID")
    tool = next(
        (
            t
            for t in ui.session.policy.visible_tools()
            if t.source == "builtin" and t.name == "process_" + action
        ),
        None,
    )
    if not tool:
        raise ValueError("后台任务不可用 · 请检查 Shell 和权限模式")
    try:
        data = await tool.handler(*rest)
    except ToolError as exc:
        raise ValueError(str(exc)) from exc
    if action == "list":
        rows = [
            f"{r['process_id']}  {r['status']}  {r['age_seconds']}s  {r['url'] or ''}"
            for r in data["jobs"]
        ]
        return ui.note("\n".join(rows) or "无后台任务")
    ui.note(
        f"{data['process_id']} {data['status']} exit={data['exit_code']}\n"
        + data["stdout"]
        + "\n"
        + data["stderr"]
    )
