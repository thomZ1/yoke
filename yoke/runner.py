"""Run one approved command in a fresh process group and private scratch directory."""

import asyncio
import json
import os
import signal
import tempfile
from contextlib import suppress
from pathlib import Path

from . import sandbox


async def _capture(stream):
    # Continue draining after the cap so a noisy child never blocks on a full pipe.
    data = bytearray()
    limit = 3500
    while chunk := await stream.read(65536):
        data.extend(chunk[: limit + 1 - len(data)])
    text = data[:limit].decode("utf-8", errors="replace")
    truncated = len(data) > limit
    # Control characters can expand sixfold in the JSON tool result.
    while len(json.dumps(text, ensure_ascii=False).encode()) > 3800:
        text = text[: len(text) * 3 // 4]
        truncated = True
    return text, truncated


async def run(root: Path, command: str, timeout: float = 10):
    with tempfile.TemporaryDirectory(prefix="yoke-") as scratch:
        temp = Path(scratch).resolve()
        env = dict(
            PATH="/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            HOME=str(temp),
            TMPDIR=str(temp),
            LANG="en_US.UTF-8",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONNOUSERSITE="1",
        )
        # Preflight may traverse a large project. Keep the UI cancellable.
        argv = await asyncio.to_thread(sandbox.argv, root, temp, command)
        launch = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *argv,
                cwd=root,
                env=env,
                start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        )
        # Keep the PID available for cleanup even if cancelled during process creation.
        try:
            proc = await asyncio.shield(launch)
            pending = asyncio.gather(proc.wait(), _capture(proc.stdout), _capture(proc.stderr))
            code, (out, short_out), (err, short_err) = await asyncio.wait_for(pending, timeout)
            return dict(exit_code=code, stdout=out, stderr=err, truncated=short_out or short_err)
        finally:
            proc = await launch
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            # An escaped descendant can keep inherited pipes open after the leader exits.
            with suppress(TimeoutError):
                await asyncio.wait_for(proc.wait(), timeout=1)
