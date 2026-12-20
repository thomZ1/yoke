"""One sandboxed execution path shared by foreground and session-owned processes."""

import asyncio
import codecs
import json
import os
import secrets
import signal
import socket
import sys
import tempfile
import time
from contextlib import ExitStack, asynccontextmanager, suppress
from pathlib import Path

from . import loopback, sandbox
from .tools import Tool, ToolError, schema


class Output:
    """Always drain both pipes. Bound memory and JSON payload between polls."""

    def __init__(self):
        self.text = self.tail = ""
        self.truncated = False

    async def drain(self, stream):
        decode = codecs.getincrementaldecoder("utf-8")(errors="replace").decode
        while True:
            chunk = await stream.read(65536)
            decoded = decode(chunk, final=not chunk)
            self.tail = (self.tail + decoded)[-1400:]
            room = 3500 - len(self.text)
            self.text += decoded[:room]
            self.truncated |= len(decoded) > room
            if not chunk:
                return

    def take(self):
        text, short = self.text, self.truncated
        self.text, self.truncated = "", False
        while len(json.dumps(text, ensure_ascii=False).encode()) > 3800:
            text = text[: len(text) * 3 // 4]
            short = True
        return text, short


# A single-threaded isolated launcher forks a watcher in the new job group.
# Only Yoke owns the pipe writer. EOF also covers SIGKILL, without a PID lookup.
_GUARD = """
import os, signal, sys, shutil
lease = int(sys.argv[1])
if os.fork():
    os.close(lease)
    os.execv(sys.argv[4], sys.argv[4:])
for fd in (0, 1, 2, int(sys.argv[2])):
    if fd >= 0:
        os.close(fd)
try:
    os.read(lease, 1)
    shutil.rmtree(sys.argv[3], ignore_errors=True)
finally:
    os.killpg(0, signal.SIGKILL)
"""


@asynccontextmanager
async def _spawn(
    root, command, *, interactive=False, extra_env=None, scratch=None, listener=None, **options
):
    with ExitStack() as stack:
        if scratch is None:
            scratch = stack.enter_context(tempfile.TemporaryDirectory(prefix="yoke-"))
        elif interactive:
            raise ValueError("Background jobs need private scratch space")
        temp = Path(scratch).resolve()
        env = dict(
            PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            HOME=str(temp),
            TMPDIR=str(temp),
            LANG="en_US.UTF-8",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
            PYTHONUNBUFFERED="1",
        )
        venv = root / ".venv"
        if not venv.is_symlink() and (venv / "pyvenv.cfg").is_file() and (venv / "bin/python").is_file():
            env.update(VIRTUAL_ENV=str(venv), PATH=f"{venv}/bin:{env['PATH']}")
        env.update(extra_env or {})
        fds = ()
        if listener is not None:
            fds = (listener.fileno(),)
            options["listener_fd"] = listener.fileno()
        argv = await asyncio.to_thread(sandbox.argv, root, temp, command, **options)
        if interactive:
            lease, writer = os.pipe()
            stack.callback(os.close, lease)
            stack.callback(os.close, writer)
            argv = [
                sys.executable,
                "-I",
                "-S",
                "-c",
                _GUARD,
                str(lease),
                str(fds[0] if fds else -1),
                str(temp),
                *argv,
            ]
            fds += (lease,)
        launch = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *argv,
                cwd=root,
                env=env,
                start_new_session=True,
                pass_fds=fds,
                stdin=asyncio.subprocess.PIPE if interactive else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        )
        try:
            yield await asyncio.shield(launch)
        finally:
            proc = await launch
            if proc.stdin:
                proc.stdin.close()
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            with suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), timeout=1)


class Job:
    def __init__(self, proc):
        self.started = time.monotonic()
        self.proc = proc
        self.out, self.err = Output(), Output()

    async def wait(self, timeout):
        async with asyncio.timeout(timeout):
            await asyncio.gather(
                self.proc.wait(), self.out.drain(self.proc.stdout), self.err.drain(self.proc.stderr)
            )

    def result(self):
        out, short_out = self.out.take()
        err, short_err = self.err.take()
        return dict(
            exit_code=self.proc.returncode, stdout=out, stderr=err, truncated=short_out or short_err
        )


async def run(
    root: Path,
    command: str,
    timeout: float = 120,
    *,
    proxy_port=None,
    install=False,
    extra_env=None,
    scratch=None,
    read_only=False,
):
    options = dict(proxy_port=proxy_port, install=install) if proxy_port is not None or install else {}
    if read_only:
        options["read_only"] = True
    async with _spawn(root, command, extra_env=extra_env, scratch=scratch, **options) as proc:
        job = Job(proc)
        await job.wait(timeout)
        return job.result()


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
