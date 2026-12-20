"""In-process draft test double. No production registration or external I/O."""

import secrets

from yoke.core import Tool, ToolError, schema
from yoke.release import Release


class Gate:
    frame = None
    attempted = False

    def request(self, action, frame_id=None, target=None, text="", key=""):
        valid = frame_id and self.frame == frame_id
        self.frame = None
        if action != "observe":
            if not valid or self.snapshot() != self.before:
                return {"error": "stale_frame"}
            state = self.before
            if action == "click" and target in ("field", "save", "reopen"):
                if target == "save":
                    if self.attempted or not state["text"]:
                        return {"error": "denied"}
                    self.attempted = True
                if target == "reopen" and not self.attempted:
                    return {"error": "denied"}
            elif state["focus"] != "field":
                return {"error": "denied"}
            elif action == "type":
                if state["text"] or not (0 < len(text) <= 512 and text.isascii() and text.isprintable()):
                    return {"error": "denied"}
            elif action != "key" or key != "Tab":
                return {"error": "denied"}
            self.apply(action, target, text)
        self.before = self.snapshot()
        self.frame = secrets.token_hex(12)
        return dict(self.before, frame_id=self.frame, image=self.capture(), app="DraftPad")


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
    driver = config["_driver"]

    def tool(action, description, **fields):
        writing = action != "observe"

        def prepare(**args):
            if action == "click" and args.get("target") not in ("field", "save", "reopen"):
                raise ToolError("denied", "Forbidden DraftPad target")
            return "DraftPad"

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


class DraftRelease(Release):
    """The simulated draft story adds save and reopen checks to read-only evidence."""

    def reset(self, day):
        super().reset(day)
        self.current = self.saved = self.confirmed = None

    def before(self, name, args):
        if name == "desktop_observe":
            return
        if name not in {"desktop_type", "desktop_click", "desktop_key"}:
            return super().before(name, args)
        if not self.line:
            raise ToolError("verification_required", "Need verified stable release before input", True)
        if name == "desktop_type" and args["text"] != self.line:
            raise ToolError("denied", "Unexpected draft contents")
        if args.get("target") == "save" and self.current != self.line:
            raise ToolError("denied", "Check draft before saving")

    def record(self, name, args, data):
        if not name.startswith("desktop_"):
            return super().record(name, args, data)
        self.current = data["text"]
        if args.get("target") == "save":
            self.saved = self.current if data["saved"] else None
        if name == "desktop_observe" and data["reopened"] and data["saved"] and data["save_count"] == 1:
            self.confirmed = self.current

    def failure(self):
        return "未核实当天稳定版，未填写草稿" if not self.line else "草稿状态未确认，请核对"

    def finish(self):
        if self.line and self.saved == self.confirmed == self.line:
            return self.line + "（已保存草稿，未发布）"
