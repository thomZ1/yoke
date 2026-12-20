"""Interactive controls for workspace context, extension processes and desktop access."""


async def manage(ui, name, args):
    s = ui.session
    if name == "memory":
        verified = None
        if args == ["capture"]:
            proposal = getattr(s, "proposal", None)
            if not proposal or not proposal.published or not proposal.verified_test:
                raise ValueError("请先用 /worktree check 验证并应用提案")
            verified = proposal.verified_sources
            target = next(iter(proposal.after))
            args = ["propose", proposal.token, f"{target} 在隔离副本通过 {proposal.verified_test}"]
        ui.note(s.project.change(args, verified=verified))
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
                if s.policy.desktop:
                    s.policy.desktop.reset()
                s.policy.disabled_mcp.add("computer-use")
                return ui.note("本会话已禁用 computer-use MCP · 未修改系统授权")
            count = sum(t.source == "mcp:computer-use" for t in s.policy.visible_tools())
            if s.policy.desktop:
                from .desktop_commands import manage_desktop

                return manage_desktop(ui, args, count)
            return ui.note(
                f"computer-use MCP · {count} 个可用工具 · 逐次审批 · 应用权限由驱动管理\n"
                "/computer revoke 禁用 · /mcp computer-use 切换 · /plugins 查看电脑控制"
            )
        ui.note("未启用桌面 MCP · /status 查看其他电脑工具")
