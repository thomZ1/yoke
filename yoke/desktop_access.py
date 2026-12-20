"""Bridge user-approved application groups to individual scoped driver calls."""

from .tools import ToolError


def short(name):
    return name.removeprefix("mcp__computer-use__")


def decision(session, tool, args, target, meta):
    desktop = session.policy.desktop
    if session.cfg.get("_desktop_noninteractive"):
        raise ToolError("denied", "Desktop access requires an interactive terminal")
    name = short(tool.name)
    if name == "desktop_find":
        return False
    if name in ("clipboard_read", "clipboard_write"):
        meta.update(app="全局剪贴板", scope="once")
        return True
    windows = session.cfg.get("computer", {}).get("windows", {})
    if name == "desktop_request":
        apps = target["apps"]
        desktop.validate(apps)
        if windows and not apps.keys() <= windows.keys():
            raise ToolError("denied", "Outside configured desktop scope")
        meta.update(apps=apps, scope=desktop.mode)
        return desktop.mode == "always" or not desktop.covers(apps)

    app = target["bundle_id"]
    if windows and (app not in windows or name == "desktop_launch"):
        raise ToolError("denied", "Outside configured desktop scope")
    if not desktop.covers({app: "observe"}):
        raise ToolError("approval_required", "First use desktop_request for all needed apps together")
    checks = getattr(tool, "checks", None)
    token = args.get("element_token")
    element = (
        next((e for e in checks.elements if e.get("element_token") == token), None)
        if checks and token
        else None
    )
    result = desktop.decide(name, args, target, element)
    if result == "deny":
        raise ToolError("denied", "Outside desktop permission scope")
    meta.update(app=app, window=target.get("window_id"), scope=desktop.mode)
    return result == "ask"


def commit(session, tool, target, asked, meta):
    desktop = session.policy.desktop
    name = short(tool.name)
    if name == "desktop_request":
        if asked:
            desktop.grant(target["apps"])
            session.emit("desktop.granted", **meta)
    elif name != "desktop_find":
        desktop.claim()
        meta["action"] = desktop.count
