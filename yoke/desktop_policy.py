"""Local desktop grants. The driver still validates each window and snapshot."""

import os
import re
from time import monotonic

from .tools import ToolError

MODES = ("always", "task", "session", "auto")
LEVELS = ("observe", "navigate", "control")
# Hard ceilings apply even to saved approvals. No executable or document paths.
_BLOCKED = {
    "com.apple.terminal",
    "com.googlecode.iterm2",
    "dev.warp.warp-stable",
    "com.mitchellh.ghostty",
    "com.microsoft.vscode",
    "com.todesktop.230313mzl4w4u92",
    "com.apple.dt.xcode",
    "com.apple.scripteditor2",
    "com.apple.automator",
    "com.apple.systempreferences",
    "com.apple.systemsettings",
    "com.apple.securityagent",
    "com.apple.passwords",
    "com.apple.keychainaccess",
    "com.1password.1password",
    "com.agilebits.onepassword7",
    "com.bitwarden.desktop",
    "com.apple.shortcuts",
}
_VIEW_ONLY = {"com.apple.safari", "com.google.chrome", "org.mozilla.firefox", "com.microsoft.edgemac"}


def _lock():
    import fcntl

    # Fixed per user even across workspaces, HOME overrides and Python processes.
    path = f"/tmp/yoke-desktop-{os.getuid()}.lock"
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        handle = os.fdopen(fd, "rb")
        try:
            if os.fstat(fd).st_uid != os.getuid():
                raise PermissionError()
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return handle
        except BaseException:
            handle.close()
            raise
    except OSError:
        raise ToolError("denied", "Desktop lock unavailable or already held") from None


def _window(target):
    return target["pid"], target["launched"], target["window_id"]


def _action(name, args, element, level, edited):
    """Recognize a small set of common actions; escalate ambiguous effects."""
    if element:
        label = " ".join(
            str(element.get(k, ""))
            for k in ("role", "subrole", "label", "title", "description", "automation_id")
        )
        if re.search(r"secure|password|passcode|密码|验证码", label, re.I):
            return "deny"
        if re.search(
            r"send|delete|submit|transfer|pay|upload|trade|发送|删除|提交|支付|转账|下单|上传",
            label,
            re.I,
        ):
            return "ask" if level == "control" else "deny"
        if (
            name == "click"
            and element.get("role") in {"AXScrollBar", "AXTab", "AXSplitter", "AXDisclosureTriangle"}
            and args.get("element_token")
            and element.get("element_token") == args["element_token"]
            and args.get("button", "left") == "left"
            and args.get("count", 1) == 1
            and args.get("action", "press") == "press"
            and "x" not in args
            and "y" not in args
        ):
            return "allow"
    if name == "scroll":
        if args.get("element_token") and not element:
            return "deny"
        return "allow"
    if name in ("hotkey", "press_key"):
        keys = args["keys"] if name == "hotkey" else [*args.get("modifiers", []), args.get("key")]
        if isinstance(keys, str):
            keys = keys.split("+")
        chord = tuple(str(key).lower() for key in keys)
        if chord in {("left",), ("right",), ("up",), ("down",), ("pageup",), ("pagedown",)}:
            return "allow"
        if edited and level == "control" and chord in {("cmd", "s"), ("command", "s")}:
            return "allow"
    if level != "control":
        return "deny"
    if (
        not element
        or not args.get("element_token")
        or element.get("element_token") != args["element_token"]
    ):
        return "ask"
    role = element.get("role")
    if name in ("set_value", "type_text") and role == "AXTextArea":
        if name == "set_value" or (args.get("literal") and not re.search(r"[\x00-\x1f]", args["text"])):
            return "allow"
    return "ask"


class DesktopPolicy:
    def __init__(self, config):
        self.mode = config.get("approval", "task")
        self.limit = config.get("max_actions", 100)
        self.timeout = config.get("task_timeout_sec", 600)
        if self.mode not in MODES or any(
            type(v) is not int or v <= 0 for v in (self.limit, self.timeout)
        ):
            raise ValueError("Invalid computer.approval, max_actions or task_timeout_sec")
        self.grants = {}
        self.saved = {}
        self.denied = set()
        self.ceilings = {}
        self.windows = {}
        self.modified = set()
        self.lock = None
        self.count = 0

        try:
            self._load_rules(config.get("apps", {}))
        except ToolError as exc:
            raise ValueError(str(exc)) from exc

    def _load_rules(self, rules):
        if not isinstance(rules, dict):
            raise ValueError("computer.apps must be a table")
        for app, rule in rules.items():
            if not isinstance(app, str) or not app:
                raise ValueError("Invalid computer.apps bundle identifier")
            access = rule.get("access") if isinstance(rule, dict) else rule
            if access not in (*LEVELS, "deny"):
                raise ValueError("Invalid computer.apps access")
            if access == "deny" or isinstance(rule, str) or rule.get("approval") == "always_allow":
                self.remember(app, access)
            else:
                self.validate({app: access})
                self.ceilings[app] = access

    def _level(self, app):
        return self.grants.get(app) or (self.saved.get(app) if self.mode == "auto" else None)

    def covers(self, grants):
        return all(
            app not in self.denied
            and self._level(app)
            and LEVELS.index(self._level(app)) >= LEVELS.index(level)
            for app, level in grants.items()
        )

    def remember(self, bundle, access):
        if access != "deny":
            self.validate({bundle: access})
        self.forget(bundle)
        if access == "deny":
            self.denied.add(bundle)
        else:
            self.saved[bundle] = access

    def forget(self, bundle):
        self.denied.discard(bundle)
        self.saved.pop(bundle, None)
        self.revoke(bundle)

    def validate(self, grants):
        for app, level in grants.items():
            if (
                not app
                or app in self.denied
                or app.lower() in _BLOCKED
                or app.lower().startswith("com.jetbrains.")
                or level not in LEVELS
                or LEVELS.index(level)
                > LEVELS.index(self.saved.get(app, self.ceilings.get(app, "control")))
                or (app.lower() in _VIEW_ONLY and level != "observe")
            ):
                raise ToolError("denied", f"Desktop access prohibited for {app} ({level})")

    def grant(self, grants):
        self.validate(grants)
        self.grants.update(grants)

    def edited(self, target):
        app = target["bundle_id"]
        if self.windows.get(app) == _window(target):
            self.modified.add(app)

    def revoke(self, bundle=None):
        if bundle is None:
            self.grants.clear()
            self.windows.clear()
            self.modified.clear()
        else:
            self.grants.pop(bundle, None)
            self.windows.pop(bundle, None)
            self.modified.discard(bundle)

    def end_turn(self):
        if self.lock:
            self.lock.close()
            self.lock = None
        self.windows.clear()
        self.modified.clear()
        self.count = 0
        if self.mode != "session":
            self.grants.clear()

    def reset(self):
        self.end_turn()
        self.revoke()

    def claim(self):
        if self.lock is None:
            self.lock = _lock()
            self.start = monotonic()
        if self.count >= self.limit or monotonic() - self.start >= self.timeout:
            raise ToolError("denied", "Desktop task action or time budget exhausted")
        self.count += 1

    def decide(self, name, args, target, element=None):
        app = target["bundle_id"]
        level = self._level(app)
        try:
            self.validate({app: level or "observe"})
        except ToolError:
            return "deny"
        if not level:
            return "ask"
        if name == "list_windows":
            result = "allow"
        elif name == "desktop_launch":
            result = "allow" if level == "control" else "deny"
        else:
            window = _window(target)
            if name == "get_window_state":
                result = "allow" if self.windows.setdefault(app, window) == window else "ask"
            elif level == "observe":
                return "deny"
            else:
                result = _action(name, args, element, level, app in self.modified)
                if result == "allow" and self.windows.get(app) != window:
                    return "ask"
        return "ask" if self.mode == "always" and result == "allow" else result
