"""Optional macOS window scope for Cua Driver's individual MCP tools."""

from time import monotonic

from .desktop_pixels import check_pixels, frame
from .tools import ToolError, schema

# Only known window-local parameters. No alternate targets, sessions, output paths
# or implicit foreground delivery. Unknown driver additions stay hidden until reviewed.
_FIELDS = {
    "list_windows": "on_screen_only",
    "get_window_state": (
        "include_accessibility_tree include_screenshot max_depth max_dimension max_elements "
        "max_image_dimension query screenshot_format screenshot_quality tree_format"
    ),
    "click": "element_token x y count button action",
    "hotkey": "element_token keys",
    "press_key": "element_token key modifiers",
    "type_text": "element_token text literal delay_ms",
    "set_value": "element_token value",
    "invoke_menu": "path",
    "drag": "from_x from_y to_x to_y duration_ms",
    "scroll": "direction amount x y element_token",
}


def _target(apps, pid, window_id):
    try:
        import Quartz
        from AppKit import NSRunningApplication as App

        requested = pid if isinstance(pid, str) else None
        if requested:
            if apps is not None and requested not in apps:
                raise ValueError
            (app,) = App.runningApplicationsWithBundleIdentifier_(requested)
            pid = app.processIdentifier()
        app = App.runningApplicationWithProcessIdentifier_(pid)
        bundle = app.bundleIdentifier()
        if apps is None:
            from .desktop_apps import verify

            verify(bundle, app.bundleURL().path())
        elif bundle not in apps:
            raise ValueError
        if (requested and bundle != requested) or app.isTerminated():
            raise ValueError
        if window_id is not None:
            (window,) = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionIncludingWindow, window_id
            )
            if window["kCGWindowOwnerPID"] != pid or window["kCGWindowNumber"] != window_id:
                raise ValueError
        return dict(
            bundle_id=str(bundle), pid=int(pid), window_id=window_id, launched=str(app.launchDate())
        )
    except Exception:
        raise ToolError("denied", "Need one running allowed app and its own window") from None


def _only_window(pid, window_id):
    """Without an element token, process-directed keys can reach a sibling window."""
    try:
        import Quartz

        windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, 0)
        return [
            w["kCGWindowNumber"]
            for w in windows
            if w["kCGWindowOwnerPID"] == pid and w["kCGWindowLayer"] == 0
        ] == [window_id]
    except Exception:
        return False


class WindowScope:
    def __init__(self, apps, windows=None):
        self.windows = windows or {}
        self.apps = apps
        self.snapshot = self.frame = None

    def restrict(self, name, tool):
        if name in ("clipboard_read", "clipboard_write"):
            if self.apps is not None or self.windows:
                return None
            write = name == "clipboard_write"
            tool.schema = schema(text=str) if write else schema(include_text=bool)
            tool.description = (
                "Global macOS clipboard. Plain text only, requires separate user approval."
            )
            tool.prepare = lambda **_: {
                "scope": "全局剪贴板 · 覆盖原内容" if write else "全局剪贴板 · 可能将内容发送给模型"
            }
            return tool
        if name not in _FIELDS:
            return None
        listing = name == "list_windows"
        action = not listing and name != "get_window_state"
        if not action:
            tool.effect = "screen"
        required = ["pid"] if listing else ["pid", "window_id"]
        if name in ("set_value", "type_text"):
            required.append("element_token")
        properties = tool.schema.get("properties", {})
        keep = set(required + _FIELDS[name].split())
        if (
            not keep.issuperset(tool.schema.get("required", []))
            or not set(required) <= properties.keys()
        ):
            return None
        fields = {k: v for k, v in properties.items() if k in keep}
        if name == "click" and "action" in fields:
            fields["action"] = {"type": "string", "enum": ["press", "open", "confirm"]}
        number = {"type": "integer", "minimum": 1, "maximum": 2147483647}
        if name in ("hotkey", "press_key") and "delivery_mode" in properties:
            fields["delivery_mode"] = {
                "type": "string",
                "enum": ["background", "foreground"],
                "description": "For window commands use foreground with window_id and NO element_token. Temporarily raises that window. Background only for focused controls.",
            }
        if name == "get_window_state":
            fields["visual_only"] = dict(
                type="boolean",
                description="Return screenshot pixels only without AX text or title. Use for visual tasks.",
            )
        if listing:
            fields["title_contains"] = {"type": "string", "minLength": 1, "maxLength": 256}
            app = {"type": "string", "minLength": 1, "maxLength": 255}
            if self.apps is not None:
                app["enum"] = sorted(self.apps)
            fields["pid"] = {"anyOf": [number, app]}
            tool.description = "List windows by PID or exact allowed bundle ID of one running app. Use title_contains for a known title."
        else:
            fields.update(pid=number, window_id=number)
            tool.description = (
                f"{name} in the specified window. Always supply pid and window_id. "
                "Call get_window_state before EACH action. Use fresh element_token values "
                "from that result. For window shortcuts use delivery_mode=foreground without "
                "element_token. Never try to focus a window root as a control."
            )
        if name in ("scroll", "drag", "click"):
            tool.description += " Use window-local screenshot pixels from the top left. Scroll needs an element_token or x,y."
        required.extend(k for k in tool.schema.get("required", []) if k not in required)
        tool.schema = dict(
            type="object", properties=fields, required=required, additionalProperties=False
        )

        def prepare(pid, window_id=None, element_token=None, **args):
            target = _target(self.apps, pid, window_id)
            if self.windows:
                only = self.windows.get(target["bundle_id"])
                if not only or (not listing and only != window_id):
                    raise ToolError("denied", "App or window outside configured scope")
            foreground = args.get("delivery_mode") == "foreground"
            if foreground:
                if element_token or name not in ("hotkey", "press_key"):
                    raise ToolError("invalid_args", "Foreground keys need only a window, not a control")

            if action:
                if (
                    not self.snapshot
                    or monotonic() >= self.expires
                    or self.snapshot[0] != target
                    or (element_token and self.snapshot[1] != element_token.split(":")[0])
                ):
                    raise ToolError("stale_frame", "Call get_window_state again for this window")
                if args.get("action") and not element_token:
                    raise ToolError("denied", "AX actions require a window element")
                if name in ("scroll", "click", "drag"):
                    if element_token and ("x" in args or "y" in args):
                        raise ToolError("denied", "Use a token or pixels, never both")
                    if not element_token:
                        if name != "drag" and not {"x", "y"} <= args.keys():
                            raise ToolError("denied", "Supply a window pixel or an element token")
                        check_pixels(self.frame, window_id, args)
                if name in ("set_value", "type_text") and not element_token:
                    raise ToolError("denied", "Text input needs an observed element_token")
                if name in ("hotkey", "press_key", "invoke_menu") and not element_token:
                    if not foreground and not _only_window(pid, window_id):
                        raise ToolError("denied", "Cannot safely send an untargeted key or menu action")
            return dict(target, focus="临时切到前台发送按键") if foreground else target

        send = tool.handler

        async def scoped(**args):
            target = prepare(**args)
            args["pid"] = target["pid"]
            if args.get("element_token"):
                # Cua's token already encodes the window and excludes window_id.
                args.pop("window_id")
            if not listing:
                # A send may have taken effect even when delivery fails or times out.
                self.snapshot = self.frame = None
            visual = args.pop("visual_only", False)
            if visual:
                args.update(include_screenshot=True, include_accessibility_tree=False)
            title = args.pop("title_contains", None)
            result = await send(**args)
            if listing and (title or self.windows):
                # Discard unfiltered text, even if the server also supplied structured data.
                rows = (result.get("structuredContent") or {}).get("windows", [])
                matches = [
                    row
                    for row in rows
                    if row.get("pid") == target["pid"]
                    and (not self.windows or row.get("window_id") == self.windows[target["bundle_id"]])
                    and (not title or title.casefold() in (row.get("title") or "").casefold())
                ]
                return {"structuredContent": {"windows": matches}, "content": [], "isError": False}
            if name == "get_window_state":
                state = result.get("structuredContent") or {}
                if any(state.get(k) != target[k] for k in ("pid", "window_id")):
                    raise ToolError("denied", "Driver did not confirm the requested window")
                if image := result.get("image"):
                    self.frame = frame(image, target["window_id"])
                    state["pixel_size"] = self.frame[0]
                if visual:
                    if not self.frame:
                        raise ToolError("stale_frame", "No confirmed screenshot available")
                    state = {k: state[k] for k in ("pid", "window_id", "pixel_size")}
                    result = dict(structuredContent=state, image=image, content=[], isError=False)
                if self.frame or state.get("snapshot_id"):
                    self.snapshot = target, state.get("snapshot_id")
                    self.expires = monotonic() + 90
            return result

        tool.prepare, tool.handler = prepare, scoped
        return tool
