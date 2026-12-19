"""Approval-gated controls for Yoke's own macOS DraftPad, with optional window pixels."""

import asyncio
import json
import os
import sys
from pathlib import Path

from .tools import Tool, ToolError, schema


class AppKitLab:
    """Start only on approved observation. Serialize one request and reply at a time."""

    def __init__(self, output, images):
        if not output.is_absolute() or output.exists() or output.is_symlink():
            raise ValueError("DraftPad needs a new absolute output path")
        self.output = output.parent.resolve(strict=True) / output.name
        self.directory = self.output.parent.stat()
        self.images = images
        self.process = None
        self.lock = asyncio.Lock()

    def check_path(self):
        if (
            not os.path.samestat(self.output.parent.stat(), self.directory)
            or self.output.exists()
            or self.output.is_symlink()
        ):
            raise ToolError("denied", "Draft destination changed or occupied")

    async def start(self):
        self.check_path()
        fd = os.open(self.output.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not os.path.samestat(os.fstat(fd), self.directory):
                raise ToolError("denied", "Draft directory changed")
            self.process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(Path(__file__).with_name("cocoa_worker.py")),
                str(fd),
                self.output.name,
                str(int(self.images)),
                pass_fds=(fd,),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=2 << 20,
            )
        finally:
            os.close(fd)

    async def close(self):
        if self.process and self.process.returncode is None:
            self.process.stdin.close()
            try:
                await asyncio.wait_for(self.process.wait(), 2)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()

    async def exchange(self, action, **args):
        async with self.lock:
            if not self.process:
                if action != "observe":
                    raise ToolError("stale_frame", "Observe DraftPad first")
                await self.start()
            try:
                self.process.stdin.write(json.dumps(dict(action=action, **args)).encode() + b"\n")
                await self.process.stdin.drain()
                result = json.loads(await self.process.stdout.readline())
            except asyncio.CancelledError:
                # A delayed response must never be mistaken for a later command's result.
                await self.close()
                raise
            except (OSError, ValueError) as exc:
                await self.close()
                raise ToolError(
                    "desktop_unavailable", "Inspect the local DraftPad and its output", True
                ) from exc
            if error := result.get("error"):
                raise ToolError(error, "DraftPad refused the action. Observe again.")
            return result


def cocoa_tools(stack, output: Path, *, images=False):
    driver = AppKitLab(output, images)
    stack.push_async_callback(driver.close)

    def tool(action, description, **fields):
        params = schema(**fields)
        if action == "click":
            params["properties"]["target"]["enum"] = ["field", "save", "reopen"]

        def prepare(**args):
            target = "Yoke DraftPad · local window" + (" · send window image" if images else "")
            if args.get("target") == "save":
                driver.check_path()
                target += f" · create {driver.output}"
            return target

        async def handle(**args):
            return await driver.exchange(action, **args)

        return Tool(
            "computer_pad_" + action,
            description + " Use returned frame_id for the next action.",
            params,
            "screen" if action == "observe" else "input",
            handle,
            prepare=prepare,
        )

    return [
        tool("observe", "Open or inspect Yoke's native Mac DraftPad."),
        tool(
            "click",
            "DraftPad: focus field, save once, or reopen the saved draft.",
            frame_id=str,
            target=str,
        ),
        tool(
            "type",
            "Fill DraftPad's focused empty field with 1–512 printable characters.",
            frame_id=str,
            text=str,
        ),
    ]
