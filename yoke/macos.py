"""Optional macOS adapter. Never activate apps, post global events, or capture a display."""

import asyncio
import base64
import hashlib
import io
import secrets
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from . import ax
from .ax import capabilities as capabilities
from .tools import Tool, ToolError, schema

_KEYS = {"Tab": 48, "Left": 123, "Right": 124, "Down": 125, "Up": 126}


@dataclass(frozen=True)
class Window:
    pid: int
    number: int
    x: float
    y: float
    width: float
    height: float


def _window(app="TextEdit"):
    import Quartz as q
    from AppKit import NSRunningApplication

    if app not in _APPS:
        raise ToolError("denied", "Unsupported application")
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(_APPS[app])
    if len(apps) != 1 or str(apps[0].bundleURL().path()) != f"/System/Applications/{app}.app":
        raise ToolError("denied", f"Open the system {app} app first")
    pid = apps[0].processIdentifier()
    rows = q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly, 0)
    windows = [row for row in rows if row[q.kCGWindowOwnerPID] == pid and row[q.kCGWindowLayer] == 0]
    if len(windows) != 1:
        raise ToolError("denied", f"Keep exactly one visible {app} window")
    row = windows[0]
    bounds = row[q.kCGWindowBounds]
    return Window(
        pid, row[q.kCGWindowNumber], bounds["X"], bounds["Y"], bounds["Width"], bounds["Height"]
    )


def _capture():
    import Quartz as q
    from PIL import Image

    if not q.CGPreflightScreenCaptureAccess():
        raise ToolError("denied", "Screen Recording permission required")
    window = _window()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "window.png"
        subprocess.run(
            ["/usr/sbin/screencapture", "-x", "-o", "-l", str(window.number), str(path)],
            check=True,
            timeout=5,
            stderr=subprocess.DEVNULL,
        )
        if window != _window():
            raise ToolError("stale_frame", "Window changed during capture")
        with Image.open(path) as original:
            image = original.convert("RGB")
    digest = hashlib.sha256(image.tobytes()).digest()
    image.thumbnail((1280, 960))
    data = io.BytesIO()
    image.save(data, format="JPEG", quality=80)
    return (window, digest, image.size), data.getvalue()


def _post(window, action, args, size):
    """Target the previously observed process. Submission does not prove a UI change."""
    import Quartz as q

    if not q.CGPreflightPostEventAccess():
        raise ToolError("denied", "Accessibility permission required")
    if action == "click":
        width, height = size
        point = (
            window.x + args["x"] * window.width / width,
            window.y + args["y"] * window.height / height,
        )
        events = [
            q.CGEventCreateMouseEvent(None, kind, point, q.kCGMouseButtonLeft)
            for kind in (q.kCGEventLeftMouseDown, q.kCGEventLeftMouseUp)
        ]
    else:
        events = []
        key = _KEYS.get(args.get("key"), 0)
        for text in args.get("text", [""]):
            for down in (True, False):
                event = q.CGEventCreateKeyboardEvent(None, key, down)
                if text:
                    q.CGEventKeyboardSetUnicodeString(event, len(text.encode("utf-16-le")) // 2, text)
                events.append(event)
    if window != _window():
        raise ToolError("stale_frame", "Window changed before input")
    for event in events:
        q.CGEventSetFlags(event, 0)
        q.CGEventPostToPid(window.pid, event)


def computer_tools(config):
    if config.get("enabled") is not True or config.get("app") != "TextEdit":
        raise ValueError("Explicitly enable computer access for TextEdit")
    frame = None

    async def capture():
        try:
            return await asyncio.to_thread(_capture)
        except (ImportError, OSError, subprocess.SubprocessError) as exc:
            raise ToolError(
                "desktop_unavailable", "Check macOS dependencies and permissions", True
            ) from exc

    async def observe():
        nonlocal frame
        frame = None
        state, jpeg = await capture()
        token = secrets.token_hex(12)
        frame = token, time.monotonic(), state
        return dict(
            app="TextEdit",
            frame_id=token,
            width=state[2][0],
            height=state[2][1],
            image="data:image/jpeg;base64," + base64.b64encode(jpeg).decode(),
        )

    def input_tool(action, description, **fields):
        def prepare(frame_id, **args):
            if not frame or frame_id != frame[0] or time.monotonic() - frame[1] > 90:
                raise ToolError("stale_frame", "Observe TextEdit again")
            width, height = frame[2][2]
            if action == "click" and not (0 <= args["x"] < width and 0 <= args["y"] < height):
                raise ToolError("denied", "Click outside observed image")
            if action == "type" and not (0 < len(args["text"]) <= 200 and args["text"].isprintable()):
                raise ToolError("denied", "Expected 1–200 printable characters")
            if action == "key" and args["key"] not in _KEYS:
                raise ToolError("denied", "Only Tab and arrow keys are supported")
            return "TextEdit (recheck window pixels locally and send one input)"

        async def handle(frame_id, **args):
            nonlocal frame
            prepare(frame_id, **args)
            _, created, observed = frame
            frame = None
            fresh, _ = await capture()
            if fresh != observed or time.monotonic() - created > 90:
                raise ToolError("stale_frame", "Window changed, observe again")
            _post(fresh[0], action, args, fresh[2])
            return {"submitted": True, "verify": "Use computer_observe to check the result"}

        return Tool(
            "computer_" + action,
            description,
            schema(frame_id=str, **fields),
            "input",
            handle,
            prepare=prepare,
        )

    return [
        Tool(
            "computer_observe",
            "Inspect the only TextEdit window. Each frame allows one action.",
            schema(),
            "screen",
            observe,
            prepare=lambda: "Send a TextEdit window screenshot to the model",
        ),
        input_tool("click", "Click at image pixel coordinates from the upper left.", x=int, y=int),
        input_tool("type", "Type up to 200 printable characters in TextEdit.", text=str),
        input_tool("key", "Press Tab, Left, Right, Up or Down.", key=str),
    ]


_APPS = {"Calculator": "com.apple.calculator", "TextEdit": "com.apple.TextEdit"}


def _running(app):
    from AppKit import NSRunningApplication

    return any(
        str(item.bundleURL().path()) == f"/System/Applications/{app}.app"
        for item in NSRunningApplication.runningApplicationsWithBundleIdentifier_(_APPS[app])
    )


def app_tools():
    """Query one named application, or launch it in the background after confirmation."""
    params = schema(app=str)
    params["properties"]["app"]["enum"] = list(_APPS)

    async def status(app):
        return dict(app=app, running=_running(app))

    async def launch(app):
        if app not in _APPS:
            raise ToolError("denied", "Unsupported application")
        if not _running(app):
            await asyncio.to_thread(
                subprocess.run,
                ["/usr/bin/open", "-g", f"/System/Applications/{app}.app"],
                check=True,
                timeout=8,
                capture_output=True,
            )
            for _ in range(20):
                if _running(app):
                    break
                await asyncio.sleep(0.1)
        return await status(app)

    return [
        Tool(
            "computer_app_status",
            "Check if one system app is running without capturing its windows.",
            params,
            "screen",
            status,
        ),
        Tool(
            "computer_open_app",
            "Launch a system app in the background and verify it is running.",
            params,
            "input",
            launch,
        ),
    ]


def ax_tools():
    """Expose only our fixed system applications to the accessibility adapter."""
    return ax.tools(_window)
