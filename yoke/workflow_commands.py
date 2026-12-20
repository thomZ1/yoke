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
        from .imports import desktop_mcp

        if desktop_mcp(s.cfg):
            if args == ["revoke"]:
                s.policy.disabled_mcp.add("computer-use")
                return ui.note("本会话已禁用 computer-use MCP · 未修改系统授权")
            count = sum(t.source == "mcp:computer-use" for t in s.policy.visible_tools())
            return ui.note(
                f"computer-use MCP · {count} 个可用工具 · 逐次审批 · 应用权限由驱动管理\n"
                "/computer revoke 禁用 · /mcp computer-use 切换 · /plugins 查看电脑控制"
            )
        if args == ["revoke"]:
            s.policy.revoke_observations()
            return ui.note("已撤销本会话的持续观察授权")
        computer = s.cfg.get("computer", {})
        if not (computer.get("enabled") and computer.get("native")):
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
