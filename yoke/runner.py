"""One sandboxed execution path shared by foreground and session-owned processes."""

import asyncio
import codecs
import json
import os
import secrets
import signal
import tempfile
from contextlib import asynccontextmanager, nullcontext, suppress
from pathlib import Path

from . import sandbox
from .tools import Tool, ToolError, schema


class Output:
    """Always drain both pipes. Bound memory and JSON payload between polls."""

    def __init__(self):
        self.text = ""
        self.truncated = False

    async def drain(self, stream):
        decode = codecs.getincrementaldecoder("utf-8")(errors="replace").decode
        while True:
            chunk = await stream.read(65536)
            decoded = decode(chunk, final=not chunk)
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


@asynccontextmanager
async def _spawn(root, command, *, interactive=False, extra_env=None, scratch=None, **options):
    with nullcontext(scratch) if scratch else tempfile.TemporaryDirectory(prefix="yoke-") as scratch:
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
        argv = await asyncio.to_thread(sandbox.argv, root, temp, command, **options)
        launch = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *argv,
                cwd=root,
                env=env,
                start_new_session=True,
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
):
    options = dict(proxy_port=proxy_port, install=install) if proxy_port is not None or install else {}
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

    async def start(command):
        prepare(command)
        context = _spawn(root, command, interactive=True)
        job = Job(await context.__aenter__())
        key = secrets.token_hex(8)
        jobs[key] = job, asyncio.create_task(monitor(job, context))
        return dict(process_id=key, status="running")

    def lookup(process_id, text=None):
        if process_id not in jobs:
            raise ToolError("invalid_args", "Unknown or finished process")
        if text and (
            len(text.encode()) > 4096
            or not (" " + text.replace("\n", "").replace("\t", "")).isprintable()
        ):
            raise ToolError("invalid_args", "Expected visible input up to 4096 bytes")
        return f"macOS Seatbelt · {root} · {process_id}"

    async def poll(process_id):
        lookup(process_id)
        job, task = jobs[process_id]
        status = "running"
        if task.done():
            jobs.pop(process_id)
            status = "stopped" if task.cancelled() else task.result()
        return dict(process_id=process_id, status=status, **job.result())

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
