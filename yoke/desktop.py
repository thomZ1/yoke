"""Serial lab transport. Never connects to the user's display."""

import asyncio
import json
import os
import secrets
import shutil
import subprocess
from pathlib import Path

from .core import Tool, ToolError, schema
from .worker import Gate

IMAGE = "yoke-draftpad:local"


class DockerLab:
    def __init__(self, config):
        self.docker = shutil.which("docker")
        try:
            if not self.docker:
                raise FileNotFoundError
            subprocess.run(
                [self.docker, "image", "inspect", IMAGE],
                check=True,
                timeout=5,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError):
            raise ValueError(f"Docker and local {IMAGE} image required") from None
        self.name = "yoke-" + secrets.token_hex(12)
        self.process = None
        self.output = Path(
            config.get("output", f"~/.local/state/yoke/drafts/{self.name}.txt")
        ).expanduser()
        if not self.output.is_absolute() or self.output.exists() or self.output.is_symlink():
            raise ValueError("desktop output must be a new absolute file")
        self.layout = int(config.get("offset", 20)), float(config.get("scale", 1.3))
        if not (0 <= self.layout[0] <= 250 and 1 <= self.layout[1] <= 2):
            raise ValueError("desktop offset 0..250, scale 1..2 required")
        config["_stack"].push_async_callback(self.close)

    async def command(self, *args):
        proc = await asyncio.create_subprocess_exec(
            self.docker, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            data, _ = await asyncio.wait_for(proc.communicate(), 5)
            if proc.returncode:
                raise OSError("lab command failed")
            return data
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

    async def exchange(self, payload):
        if self.process is None:
            self.process = await asyncio.create_subprocess_exec(
                self.docker,
                "run",
                "--pull=never",
                "--init",  # xvfb-run must receive the X server readiness signal outside PID 1.
                "--name",
                self.name,
                "--rm",
                "-i",
                "--network=none",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=32m",
                "--cap-drop=ALL",
                "--security-opt=no-new-privileges",
                "--pids-limit=64",
                "--memory=256m",
                IMAGE,
                *map(str, self.layout),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=2 << 20,
            )
        proc = self.process
        try:
            proc.stdin.write(json.dumps(payload).encode() + b"\n")
            await proc.stdin.drain()
            reply = json.loads(await asyncio.wait_for(proc.stdout.readline(), timeout=12))
        except (TimeoutError, asyncio.CancelledError):
            # Never consume a delayed frame as the response to another command.
            await self.close()
            raise
        if payload.get("target") == "save" and not reply.get("error"):
            raw = await self.command("exec", self.name, "cat", "/tmp/draft.txt")
            if not reply["saved"] or reply["save_count"] != 1 or raw.decode("ascii") != reply["text"]:
                raise OSError("save mismatch")
            self.output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with open(self.output, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
                stream.write(raw)
            if self.output.read_bytes() != raw:
                raise OSError("copy mismatch")
            reply["output"] = str(self.output)
        return reply

    async def close(self):
        if self.process is not None:
            self.process.stdin.close()
            try:
                await asyncio.wait_for(self.process.wait(), 3)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()
                await self.command("rm", "-f", self.name)


class FakeDesktop(Gate):
    """In-process test double. Never selectable via TOML."""

    text = disk = ""
    focus = None
    save_count = publish_count = 0
    reopened = False
    window = 1

    def snapshot(self):
        return dict(
            text=self.text,
            saved=bool(self.save_count),
            reopened=self.reopened,
            focus=self.focus,
            save_count=self.save_count,
            publish_count=self.publish_count,
            controls=["field", "save", "reopen"],
            window=self.window,
        )

    def capture(self):
        return (
            "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC"
            "AAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )

    def apply(self, action, target, text):
        if action == "type":
            self.text = text
        elif action == "key":
            self.focus = "save"
        else:
            self.focus = target
            if target == "save":
                self.save_count += 1
                self.disk = self.text
            elif target == "reopen":
                self.text = self.disk
                self.reopened = True

    async def exchange(self, payload):
        return self.request(**payload)


def desktop_tools(config):
    if (
        config.get("transport", "isolated-worker") != "isolated-worker"
        or config.get("app", "DraftPad") != "DraftPad"
    ):
        raise ValueError("only isolated DraftPad is supported")
    driver = config.get("_driver")
    if not isinstance(driver, FakeDesktop):
        driver = DockerLab(config)

    def tool(action, description, **fields):
        writing = action != "observe"

        def prepare(**args):
            if action == "click" and args.get("target") not in ("field", "save", "reopen"):
                raise ToolError("denied", "Forbidden DraftPad target")
            resource = "DraftPad (send a fresh window screenshot to the model)"
            if args.get("target") == "save" and isinstance(driver, DockerLab):
                if driver.output.exists() or driver.output.is_symlink():
                    raise ToolError("denied", "Draft destination occupied")
                resource += f" · create {driver.output}"
            return resource

        async def handle(**args):
            try:
                result = await driver.exchange(dict(action=action, **args))
                if "error" in result:
                    raise ToolError(
                        result["error"],
                        "DraftPad input refused; observe again",
                        terminal=result["error"] == "denied",
                    )
                if result["publish_count"] or not result["frame_id"]:
                    raise ValueError
                return result
            except ToolError:
                raise
            except Exception as exc:
                raise ToolError(
                    "unknown" if writing else "desktop_unavailable",
                    "Check isolated DraftPad manually",
                    terminal=True,
                ) from exc

        return Tool(
            "desktop_" + action,
            description + " Returns a new frame and screenshot.",
            schema(**fields),
            "input" if writing else "screen",
            handle,
            prepare=prepare,
        )

    return [
        tool("observe", "Observe isolated DraftPad."),
        tool("click", "Click field, save (once), or reopen.", frame_id=str, target=str),
        tool("type", "Fill focused empty field with printable ASCII.", frame_id=str, text=str),
        tool("key", "Press Tab from the focused field.", frame_id=str, key=str),
    ]
