"""Download binary distributions in a clean host process, install offline under Seatbelt."""

import asyncio
import os
import re
import shlex
import sys
import sysconfig
import tempfile
from pathlib import Path

from . import runner
from .tools import Tool, ToolError, schema

_PIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_.-]*[A-Za-z0-9])?==[0-9][A-Za-z0-9_.+-]*")
_BOOT = "import mimetypes,runpy,sys;mimetypes.knownfiles=[];sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pip',run_name='__main__')"


async def _download(temp, args, requirement):
    env = dict(HOME=str(temp), TMPDIR=str(temp), PIP_CONFIG_FILE=os.devnull, PATH=os.defpath)
    proc = await asyncio.create_subprocess_exec(
        sys._base_executable,
        "-I",
        "-S",
        *args,
        "download",
        "--index-url=https://pypi.org/simple",
        "--only-binary=:all:",
        "--retries=1",
        requirement,
        cwd=temp,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        errors = runner.Output()
        await asyncio.gather(proc.wait(), errors.drain(proc.stderr))
        if proc.returncode:
            msg, short = errors.take()
            return dict(exit_code=proc.returncode, stdout="", stderr=msg, truncated=short)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


def install_tool(root: Path, timeout: float):
    directory = root / ".venv"
    identity = root.stat()

    def prepare(requirement):
        if len(requirement) > 180 or not _PIN.fullmatch(requirement):
            raise ToolError("invalid_args", "Expected one exact name==version pin")
        if root.resolve() != root or not os.path.samestat(root.stat(), identity):
            raise ToolError("denied", "Workspace changed")
        if (
            directory.is_symlink()
            or not (directory / "pyvenv.cfg").is_file()
            or not (directory / "bin/python").is_file()
        ):
            raise ToolError("denied", "Create the local .venv first")
        stat = directory.stat()
        return f"PyPI · {requirement} 及依赖 · 下载 wheel 后离线安装到 {directory} ({stat.st_dev}/{stat.st_ino})"

    async def install(requirement):
        target = prepare(requirement)
        bundled = Path(sysconfig.get_path("stdlib")) / "ensurepip" / "_bundled"
        wheel = next(bundled.glob("pip-*.whl"), None)
        if not wheel:
            raise ToolError("denied", "Missing bundled pip wheel")
        args = [
            "-c",
            _BOOT,
            str(wheel),
            "--isolated",
            "--disable-pip-version-check",
            "--no-input",
            "--no-cache-dir",
        ]
        with tempfile.TemporaryDirectory(prefix="yoke-install-") as tmp:
            temp = Path(tmp).resolve()
            async with asyncio.timeout(timeout):
                failure = await _download(temp, args, requirement)
                if failure:
                    return failure
                if prepare(requirement) != target:
                    raise ToolError("denied", "Virtual environment changed")
                cmd = shlex.join(
                    [
                        ".venv/bin/python",
                        "-I",
                        *args,
                        "install",
                        "--no-index",
                        "--only-binary=:all:",
                        f"--find-links={temp}",
                        requirement,
                    ]
                )
                return await runner.run(
                    root,
                    cmd,
                    timeout,
                    install=True,
                    extra_env={"PIP_CONFIG_FILE": os.devnull},
                    scratch=temp,
                )

    return Tool(
        "pip_install",
        "Install one PyPI name==version plus wheel dependencies into an existing local .venv.",
        schema(requirement=str),
        "write",
        install,
        prepare=prepare,
    )
