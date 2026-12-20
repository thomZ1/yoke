"""Explicit trusted executables. Metadata in, exit status out. Never grant access."""

import asyncio
import os
import re
import signal
from contextlib import suppress
from pathlib import Path

from .tools import ToolError, dump

EVENTS = ("session_start", "before_tool", "after_tool", "tool_error", "session_end")


class Hooks:
    def __init__(self, entries, warn):
        self.entries = {}
        self.active = set()
        self.warn = warn
        for name, options in entries.items():
            if not re.fullmatch(r"[\w-]+", name) or not isinstance(options, dict):
                raise ValueError("Expected [plugins.NAME]")
            command = Path(options["command"]).expanduser()
            args = options.get("args", [])
            events = options.get("events", list(EVENTS))
            timeout = float(options.get("timeout_sec", 3))
            if (
                not command.is_absolute()
                or not isinstance(args, list)
                or not all(isinstance(a, str) for a in args)
                or not isinstance(events, list)
                or not set(events) <= set(EVENTS)
                or not 0 < timeout <= 30
            ):
                raise ValueError(f"Invalid plugin {name}")
            self.entries[name] = ([str(command), *args], events, timeout)

    async def toggle(self, name):
        if name not in self.entries:
            raise ValueError("未知插件")
        if name in self.active:
            self.active.remove(name)
            await self.invoke(name, "session_end")
        else:
            await self.invoke(name, "session_start")
            self.active.add(name)

    async def close(self):
        for name in reversed(self.entries):
            if name in self.active:
                await self.toggle(name)

    async def emit(self, event, tool, status=None):
        for name in self.entries:
            if name in self.active:
                await self.invoke(name, event, tool, status)

    async def invoke(self, name, event, tool=None, status=None):
        argv, events, timeout = self.entries[name]
        if event not in events:
            return
        payload = dump(dict(event=event, tool=tool, status=status)).encode() + b"\n"
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=Path(argv[0]).parent,
                env={"PATH": os.defpath, "LANG": "en_US.UTF-8"},
                start_new_session=True,
            )
            try:
                async with asyncio.timeout(timeout):
                    await proc.communicate(payload)
                if proc.returncode == 0:
                    return
                reason = f"exit {proc.returncode}"
            finally:
                if proc.returncode is None:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    await proc.wait()
        except (OSError, TimeoutError) as exc:
            reason = type(exc).__name__
        message = f"Plugin {name} · {event} · {reason}"
        if event == "before_tool":
            raise ToolError("denied", message)
        if event == "session_start":
            raise ValueError(message)
        self.warn(message)


async def install(cfg, stack, warn):
    entries = cfg.get("plugins", {})
    if not entries:
        return
    hooks = Hooks(entries, warn)
    stack.push_async_callback(hooks.close)
    for name, options in entries.items():
        if options.get("enabled", True) is True:
            await hooks.toggle(name)
    cfg["_hooks"] = hooks
