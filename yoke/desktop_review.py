"""Yoke-local postconditions for separately approved Cua observations."""

from .tools import ToolError


def _windows():
    import Quartz

    return {
        row["kCGWindowNumber"]
        for row in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, 0)
    }


def _control(element):
    return tuple(element.get(k) for k in ("role", "parent_index", "element_index", "automation_id"))


def _detached(element):
    return element.get("role") == "AXTextField" and element.get("depth") == 0


class DesktopReview:
    """Keep only the pre-action identity. A receipt alone cannot verify an action."""

    def __init__(self, cid, args, target, checks):
        self.checks = checks
        self.cid, self.target = cid, target
        token = args.get("element_token")
        old = next((e for e in checks.elements if e.get("element_token") == token), None)
        if token and old and _detached(old):
            raise ToolError("stale_frame", "Cannot target a detached editor. Observe its parent window.")
        self.expect = args.get("expect", {})
        # A whole-field write has an exact postcondition even if the model omits it.
        if checks.apps is None and "value" in args:
            expected = {"value": args["value"]}
            if self.expect and self.expect != expected:
                raise ToolError("invalid_args", "Expected value must match the requested replacement")
            self.expect = expected
        if "title" in self.expect:
            self.before = _windows()
        if "value" in self.expect:
            if not token or not old or old.get("element_index") is None:
                raise ToolError("stale_frame", "Observe the exact control with tree_format=both first")
            self.control = _control(old)
            self.snapshot = token.split(":")[0]

    def matches(self, name, target, data):
        state = data.get("structuredContent") or {}
        if self.expect.get("closed"):
            return (
                name.endswith("__list_windows")
                and all(target.get(k) == self.target[k] for k in ("pid", "launched", "bundle_id"))
                and isinstance(state.get("windows"), list)
                and all(w.get("window_id") != self.target["window_id"] for w in state["windows"])
                and self.target["window_id"] not in _windows()
            )
        if not name.endswith("__get_window_state") or any(
            target[k] != state.get(k) for k in ("pid", "window_id")
        ):
            return False
        if "title" in self.expect:
            return (
                target["bundle_id"] == self.expect["app"]
                and target["window_id"] not in self.before
                and state.get("window_title") == self.expect["title"]
            )
        if "value" in self.expect and target == self.target:
            snapshot = state.get("snapshot_id")
            return bool(snapshot and snapshot != self.snapshot) and [
                e.get("value") for e in self.checks.elements if _control(e) == self.control
            ] == [self.expect["value"]]
        return False


class DesktopChecks:
    def __init__(self, apps):
        self.apps, self.elements = apps, []

    def attach(self, name, tool):
        tool.checks = self
        if name == "get_window_state":
            observe = tool.handler

            async def capture(**args):
                self.elements = []
                if (
                    not args.get("visual_only")
                    and args.get("include_accessibility_tree", True)
                    and args.get("tree_format", "markdown") == "markdown"
                ):
                    args["tree_format"] = "both"
                result = await observe(**args)
                state = result.get("structuredContent") or {}
                self.elements = state.get("elements") or []
                if any(_detached(e) for e in self.elements):
                    result["transient_editor"] = (
                        "This root text field has no window parent. Do not write to it. "
                        "If your own last action started this untouched inline edit and cancelling is safe, "
                        "use press_key escape with delivery_mode=foreground and NO element_token. "
                        "Observe again to address the stable field. Otherwise stop."
                    )
                if state.get("tree_markdown"):
                    # Keep one rendering; the structured controls remain local for review.
                    state.pop("elements", None)
                    state.pop("observations", None)
                    result["content"] = []
                return result

            tool.handler = capture
        elif tool.effect == "input" and name not in ("clipboard_read", "clipboard_write"):
            text = dict(type="string", minLength=1)
            tool.schema["properties"]["expect"] = dict(
                type="object",
                properties=dict(
                    closed={"const": True},
                    title=text,
                    app={"enum": sorted(self.apps)} if self.apps is not None else text,
                    value={"type": "string"},
                ),
                additionalProperties=False,
                oneOf=[dict(required=[k], maxProperties=1) for k in ("value", "closed")]
                + [dict(required=["title", "app"], maxProperties=2)],
                description="Optional postcondition. Use closed=true for close, app + exact title for opening a new window, or value for a control observed with tree_format=both.",
            )
            tool.review = lambda cid, args, target: DesktopReview(cid, args, target, self)
            send = tool.handler

            async def submit(**args):
                args.pop("expect", None)
                return await send(**args)

            tool.handler = submit
