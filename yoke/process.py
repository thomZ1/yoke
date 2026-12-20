"""Sandboxed subprocess primitives shared by foreground and session-owned jobs.

Tool registration (`process_tools`) and the `/jobs` command live in
`runner.py`, which re-exports `Output`, `Job`, `run` and `sandbox` from here
for backward compatibility.
"""

import asyncio
import codecs
import json
import os
import signal
import sys
import tempfile
import time
from contextlib import ExitStack, asynccontextmanager, suppress
from pathlib import Path

from . import sandbox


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
