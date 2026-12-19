"""Shell tools share one immutable workspace and bounded execution settings."""

import os
from pathlib import Path

from . import runner, sandbox
from .tools import Tool, ToolError, schema


def check_command(command):
    visible = command.replace("\n", "").replace("\t", "")
    if not command.strip() or len(command) > 4096 or not visible.isprintable():
        raise ToolError("invalid_args", "Expected a visible shell command of 1–4096 characters")


def seconds(options, name, default):
    value = options.get(name, default)
    if type(value) is not int or not 1 <= value <= 86400:
        raise ValueError(f"shell.{name} must be 1–86400 seconds")
    return value


def shell_tool(root: Path, timeout=120):
    root = root.resolve(strict=True)
    if not sandbox.available() or Path.home().resolve().is_relative_to(root):
        return None
    identity = root.stat()

    def prepare(command):
        check_command(command)
        if root.resolve(strict=True) != root or not os.path.samestat(root.stat(), identity):
            raise ToolError("denied", "Workspace changed")
        return f"macOS Seatbelt · {root} · 可改删项目文件 · 禁止联网 · {timeout}s"

    async def execute(command):
        prepare(command)
        return await runner.run(root, command, timeout)

    return Tool(
        "shell",
        "Run one offline command in the workspace, including edits and tests. Project .venv is on PATH. "
        "Use git status, git diff or git log --oneline as separate commands. "
        f"Inspect exit_code, stdout and stderr. Timeout {timeout}s.",
        schema(command=str),
        "write",
        execute,
        prepare=prepare,
    )


def development_tools(cfg, stack):
    root = cfg["workspace"]
    opts = cfg.get("shell", {})
    timeout = seconds(opts, "timeout", 120)
    shell = shell_tool(root, timeout)
    if not shell:
        return []
    background = seconds(opts, "background_timeout", 1800)
    from .install import install_tool
    from .network import network_tool

    return [
        shell,
        network_tool(root, timeout, opts),
        install_tool(root, timeout),
        *runner.process_tools(root, stack, background),
    ]
