"""Bounded macOS Accessibility snapshots. AX handles never leave the adapter."""

import asyncio
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass

from .tools import Tool, ToolError, schema


def request_access():
    """Display the OS prompt only on explicit user request from the CLI."""
    try:
        import ApplicationServices as api
    except ImportError:
        raise ValueError("Install Yoke's macos extras on macOS to request AX") from None
    if not api.AXIsProcessTrusted():
        api.AXIsProcessTrustedWithOptions({api.kAXTrustedCheckOptionPrompt: True})


def capabilities():
    """Preflight only. No prompt, window enumeration or screen capture."""
    flags = dict(ax_backend=False, accessibility=False, screen_capture=False, post_event=False)
    try:
        import ApplicationServices as api

        flags.update(ax_backend=True, accessibility=bool(api.AXIsProcessTrusted()))
    except (ImportError, AttributeError, OSError):
        pass
    try:
        import Quartz

        flags.update(
            screen_capture=bool(Quartz.CGPreflightScreenCaptureAccess()),
            post_event=bool(Quartz.CGPreflightPostEventAccess()),
        )
    except (ImportError, AttributeError, OSError):
        pass
    return flags


@dataclass(frozen=True)
class Element:
    handle: object
    role: str
    label: str
    action: str = ""


@dataclass(frozen=True)
class Snapshot:
    app: str
    window: object
    root: object
    elements: tuple[Element, ...]


def _get(api, node, attribute):
    error, value = api.AXUIElementCopyAttributeValue(node, attribute, None)
    if error == api.kAXErrorAttributeUnsupported and attribute == "AXDocument":
        raise ToolError("denied", "Cannot verify that the document is untitled")
    if error in (api.kAXErrorAttributeUnsupported, api.kAXErrorNoValue):
        return None
    if error:
        raise ToolError("stale_frame", "Cannot read the AX window. Observe again")
    return value


# The system Calculator localizes descriptions (e.g. 加) but keeps these IDs.
_OPERATORS = {"Add": "+", "Subtract": "−", "Multiply": "×", "Divide": "÷", "Equals": "="}


def _control(api, node, role, app):
    if app == "Calculator":
        if role == "AXButton" and _get(api, node, "AXEnabled"):
            # AXValue can be the toggle state of an unrelated button, not its title.
            if operator := _OPERATORS.get(_get(api, node, "AXIdentifier")):
                return Element(node, role, operator, "press")
            for attr in ("AXTitle", "AXDescription"):
                label = str(_get(api, node, attr)).strip()
                if re.fullmatch(r"[0-9+−×÷=]", label):
                    return Element(node, role, label, "press")
        elif role in ("AXStaticText", "AXTextField"):
            value = _get(api, node, "AXValue")
            if value is not None and re.fullmatch(r"[0-9.,+−×÷=E e%-]{1,64}", str(value)):
                return Element(node, role, str(value))
    elif app == "TextEdit" and role == "AXTextArea":
        value = _get(api, node, "AXValue")
        if isinstance(value, str):
            error, writable = api.AXUIElementIsAttributeSettable(node, "AXValue", None)
            action = "fill" if value == "" and not error and writable else ""
            return Element(node, role, value[:200], action)


def _elements(api, window, app):
    """Never read text in secure controls, toolbars, sheets or unknown subtrees."""
    pending = deque([(window, 0)])
    for _ in range(240):
        if not pending:
            return
        node, depth = pending.popleft()
        role = _get(api, node, "AXRole")
        if _get(api, node, "AXSubrole") in ("AXSecureTextField", "AXSecureTextArea"):
            continue
        if role not in ("AXWindow", "AXGroup", "AXScrollArea", "AXSplitGroup", "AXLayoutArea"):
            if element := _control(api, node, role, app):
                yield element
            continue
        children = _get(api, node, "AXChildren") or ()
        if depth >= 12 or len(children) + len(pending) > 240:
            raise ToolError("denied", "AX tree exceeds inspection limit")
        pending.extend((child, depth + 1) for child in children)
    if pending:
        raise ToolError("denied", "AX tree exceeds inspection limit")


def _snapshot(app, window):
    if app not in ("Calculator", "TextEdit"):
        raise ToolError("denied", "Unsupported application")
    flags = capabilities()
    if not flags["ax_backend"]:
        raise ToolError("denied", "Install Yoke's macos optional dependencies for AX")
    if not flags["accessibility"]:
        raise ToolError("denied", "Enable macOS Accessibility for the terminal running Yoke")
    import ApplicationServices as api

    target = window(app)
    application = api.AXUIElementCreateApplication(target.pid)
    api.AXUIElementSetMessagingTimeout(application, 1.0)
    windows = _get(api, application, "AXWindows") or ()
    if len(windows) != 1:
        raise ToolError("denied", "Keep exactly one application window")
    root = windows[0]
    if _get(api, root, "AXSubrole") != "AXStandardWindow" or _get(api, root, "AXSheets"):
        raise ToolError("denied", "Close dialogs before using AX")
    if app == "TextEdit" and _get(api, root, "AXDocument"):
        raise ToolError("denied", "Use only a new, untitled TextEdit document")
    elements = tuple(_elements(api, root, app))
    if not 1 <= len(elements) <= 40 or (app == "TextEdit" and len(elements) != 1):
        raise ToolError("denied", "Unsupported or ambiguous AX controls")
    if window(app) != target:
        raise ToolError("stale_frame", "Window changed during inspection")
    return Snapshot(app, target, root, elements)


def _apply(element, text):
    import ApplicationServices as api

    if not api.AXIsProcessTrusted():
        raise ToolError("denied", "Accessibility permission revoked")
    api.AXUIElementSetMessagingTimeout(element.handle, 1.0)
    if element.action == "press":
        error = api.AXUIElementPerformAction(element.handle, "AXPress")
    elif element.action == "fill":
        error = api.AXUIElementSetAttributeValue(element.handle, "AXValue", text)
    else:
        raise ToolError("denied", "Unsupported AX action")
    if error:
        raise ToolError("ax_failed", "AX action unconfirmed. Check the app before retrying", True)


def tools(window):
    frame = None

    async def observe(app):
        nonlocal frame
        frame = None
        snapshot = await asyncio.to_thread(_snapshot, app, window)
        token = secrets.token_hex(8)
        frame = token, time.monotonic(), snapshot
        elements = [
            dict(ref=f"e{i}", role=node.role, label=node.label, action=node.action or "read")
            for i, node in enumerate(snapshot.elements)
        ]
        readings = [node.label for node in snapshot.elements if not node.action]
        return dict(app=app, frame_id=token, elements=elements, readings=readings)

    async def read(app):
        # A read-only request returns no control references and invalidates prior frames.
        nonlocal frame
        frame = None
        snapshot = await asyncio.to_thread(_snapshot, app, window)
        return dict(text="\n".join(node.label for node in snapshot.elements if not node.action))

    def action_tool(kind, description, **fields):
        def prepare(frame_id, ref, text=None):
            if not frame or frame_id != frame[0] or time.monotonic() - frame[1] > 90:
                raise ToolError("stale_frame", "Observe the app again")
            snap = frame[2]
            node = next((n for i, n in enumerate(snap.elements) if ref == f"e{i}"), None)
            if node is None or node.action != kind:
                raise ToolError("denied", "Unknown or incompatible AX target")
            if kind == "fill" and not (text and text.isprintable() and len(text) <= 200):
                raise ToolError("denied", "Expected 1–200 printable characters")
            return f"{snap.app} · {kind} · {node.label or 'empty text area'}"

        async def handle(frame_id, ref, text=None):
            nonlocal frame
            prepare(frame_id, ref, text)
            _, created, before = frame
            frame = None
            fresh = await asyncio.to_thread(_snapshot, before.app, window)
            if fresh != before or time.monotonic() - created > 90:
                raise ToolError("stale_frame", "Window or control changed. Observe again")
            await asyncio.to_thread(_apply, fresh.elements[int(ref[1:])], text)
            return dict(submitted=True, verify="Use computer_ax_observe again to verify the result")

        return Tool(
            "computer_ax_" + kind,
            description,
            schema(frame_id=str, ref=str, **fields),
            "input",
            handle,
            prepare=prepare,
        )

    params = schema(app=str)
    params["properties"]["app"]["enum"] = ["Calculator", "TextEdit"]
    return [
        Tool(
            "computer_ax_observe",
            "Inspect Calculator controls or one untitled TextEdit document. "
            "Read the readings array for displayed values. Each frame permits a single action.",
            params,
            "screen",
            observe,
            prepare=lambda app: f"Share {app} controls and up to 200 characters with the model",
        ),
        action_tool("press", "Press one Calculator key marked press. Reobserve to verify."),
        action_tool(
            "fill",
            "Fill an empty untitled TextEdit document with plain text. Reobserve to verify.",
            text=str,
        ),
        Tool(
            "computer_ax_read",
            "Read displayed text only, without controls. Use once for a read-only desktop query.",
            params,
            "screen",
            read,
            prepare=lambda app: f"Share {app} displayed values only (up to 200 TextEdit characters)",
        ),
    ]
