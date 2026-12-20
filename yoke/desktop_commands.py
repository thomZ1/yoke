"""Only typed user commands can persist application permissions."""

from .desktop_apps import find, resolve
from .desktop_policy import LEVELS, MODES
from .tools import ToolError


def manage_desktop(ui, args, count):
    d = ui.session.policy.desktop
    if args in (["takeover"], ["resume"]):
        d.reset()
        ui.session.policy.takeover = args == ["takeover"]
        return ui.note(
            "已接管 · /computer resume 交还控制"
            if ui.session.policy.takeover
            else "已交还桌面控制 · 临时授权已清空"
        )
    if not args:
        return ui.note(
            f"computer-use MCP · {count} 个可用工具 · {d.mode} · 每任务 {d.limit} 次 / {d.timeout} 秒\n"
            "/computer permissions 权限 · apps 搜索 · mode 模式 · revoke 禁用 · Esc 中断 · Ctrl+G 接管 · resume 交还\n"
            "/computer allow 应用 [observe|navigate|control] · deny/revoke 应用 · save 应用 权限 · forget 应用"
        )
    cmd, *rest = args
    if cmd == "mode":
        if not rest:
            return ui.open_menu(
                "computer",
                "电脑授权 · 切换将清空临时授权",
                [
                    (f"mode {key}", desc)
                    for key, desc in zip(MODES, ("逐次", "任务", "会话", "仅自动复用已保存规则"))
                ],
            )
        if len(rest) != 1 or rest[0] not in MODES:
            raise ValueError("always / task / session / auto")
        d.reset()
        d.mode = rest[0]
        return ui.note("电脑授权 · " + d.mode)
    if cmd == "permissions":
        rules = d.saved
        return ui.note(
            f"授权模式 {d.mode} · 临时 {d.grants or '无'}\n已保存授权 {rules or '无'} · 禁止 {sorted(d.denied) or '无'} · 上限 {d.ceilings or '无'}\n仅 auto 自动复用已保存授权。"
        )
    if cmd == "stop":
        d.reset()
        return ui.note("已停止并清除临时授权")
    if cmd == "apps":
        if not rest:
            return ui.note("/computer apps 应用名称或标识的一部分")
        rows = find(" ".join(rest))
        return ui.note("\n".join(f"{x['name']} · {x['bundle_id']}" for x in rows) or "没有匹配的应用")
    if cmd not in ("allow", "deny", "revoke", "save", "forget") or not rest:
        raise ValueError("/computer allow|deny|revoke|save|forget 应用 [observe|navigate|control|deny]")
    access = rest.pop() if cmd in ("allow", "save") and rest[-1] in (*LEVELS, "deny") else None
    try:
        key = " ".join(rest)
        app = key if cmd == "forget" and (key in d.saved or key in d.denied) else resolve(key)
        if app in d.ceilings and cmd in ("save", "forget"):
            raise ValueError("请直接在用户配置修改应用权限上限")
        if cmd == "allow":
            d.grant({app: access or "observe"})
            return ui.note(
                f"{app} · {access or 'observe'} · " + ("本会话" if d.mode == "session" else "下次任务")
            )
        if cmd in ("deny", "revoke"):
            d.revoke(app)
            d.denied.add(app)
            return ui.note(f"{app} 本会话已禁止 · /computer forget 可清除规则")
        if ui.args.config:
            raise ValueError("请在默认用户配置下管理持久权限")
        if cmd == "save":
            if not access:
                raise ValueError("请指定 observe / navigate / control / deny")
            if access != "deny":
                d.validate({app: access})
            persist(app, access)
            d.remember(app, access)
            return ui.note(f"{app} 已保存 {access} · auto 模式复用")
        persist(app, None)
        d.forget(app)
        return ui.note(f"{app} 规则已清除")
    except ToolError as exc:
        raise ValueError(str(exc)) from exc


def persist(app, access):
    import tomlkit

    from .provider_admin import _write, home

    path = home() / "config.toml"
    doc = tomlkit.parse(path.read_text() if path.exists() else "")
    computer = doc.setdefault("computer", tomlkit.table())
    apps = computer.setdefault("apps", tomlkit.table())
    if access:
        apps[app] = {"access": access, "approval": "always_allow" if access != "deny" else "deny"}
    else:
        apps.pop(app, None)
    _write(path, tomlkit.dumps(doc))
