"""One approval covers one command and its child processes in a fixed workspace."""

import os
from pathlib import Path

from . import sandbox
from .tools import Tool, ToolError, schema


def shell_tool(root: Path):
    root = root.resolve(strict=True)
    if not sandbox.available() or Path.home().resolve().is_relative_to(root):
        return None
    identity = root.stat()

    def prepare(command):
        if (
            not command.strip()
            or len(command) > 4096
            or not command.replace("\n", "").replace("\t", "").isprintable()
        ):
            raise ToolError("invalid_args", "Expected a visible shell command of 1–4096 characters")
        if root.resolve(strict=True) != root or not os.path.samestat(root.stat(), identity):
            raise ToolError("denied", "Workspace changed")
        return f"macOS Seatbelt · {root} · 可改删项目文件 · 禁止联网 · 10s"

    async def execute(command):
        from .runner import run

        prepare(command)
        return await run(root, command)

    return Tool(
        "shell",
        "Run /bin/sh in the workspace on macOS, including edits and tests. No network. "
        "Requires approval each time. Inspect exit_code, stdout and stderr. Timeout 10s.",
        schema(command=str),
        "write",
        execute,
        prepare=prepare,
    )
