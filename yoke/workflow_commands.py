"""Interactive controls for workspace context, extension processes and desktop access."""


async def manage(ui, name, args):
    s = ui.session
    if name == "memory":
        ui.note(s.project.change(args))
        s.history[0] = s.instructions()
    elif name == "fork":
        if len(args) != 1:
            return ui.note("/fork 分支名称 · 从当前进度继续，保留原对话")
        s.memory.fork(args[0])
        ui.args.session = args[0]
        ui.note(f"已切换到分支 {args[0]} · 恢复用 yoke chat --session {args[0]}")
    elif name == "hooks":
        hooks = s.cfg.get("_hooks")
        if not hooks:
            return ui.note("暂无插件 · 在用户配置添加 [plugins.NAME]")
        if not args:
            return ui.open_menu(
                "hooks",
                "外部插件 · Enter 切换",
                [(k, "ON" if k in hooks.active else "OFF") for k in hooks.entries],
            )
        if len(args) != 1:
            raise ValueError("/hooks 插件名")
        await hooks.toggle(args[0])
        ui.note(f"{args[0]} · " + ("ON" if args[0] in hooks.active else "OFF"))
    elif name == "computer":
        if args == ["revoke"]:
            s.policy.revoke_observations()
            return ui.note("已撤销本会话的持续观察授权")
        if not s.cfg.get("computer", {}).get("native"):
            return ui.note("未启用原生 Helper · /status 查看现有工具")
        import asyncio

        from .mac_native import status

        result = await asyncio.to_thread(status)
        if "error" in result:
            return ui.warn(result["error"])
        names = {"accessibility": "设备控制", "screen_capture": "录屏", "post_event": "模拟输入"}
        access = " · ".join(v + (" ✓" if result.get(k) else " 未授权") for k, v in names.items())
        grants = sum(isinstance(k, tuple) for k in s.policy.grants)
        ui.note(f"YokeControl2 · {access}\n持续观察 {grants} 项 · /computer revoke 撤销")
