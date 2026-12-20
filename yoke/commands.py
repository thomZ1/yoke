"""The slash palette and typed commands share action names and handlers.

Menu-row rendering (panels, labels, provider/model listings) lives in
`panels.py`; this module keeps the dispatcher and re-exports those names
for backward compatibility with existing imports.
"""

from copy import copy

from .effort import available_efforts, set_effort
from .panels import (  # noqa: F401 - re-exported for callers of yoke.commands
    EFFORT_LABELS,
    LABELS,
    MODES,
    PERMISSIONS,
    computer_status,
    mcp_unavailable,
    model_target,
    models,
    panel,
)
from .workbench import preferences, save_settings

COMMANDS = {
    "model": "选择模型和服务商",
    "provider": "切换与管理模型服务商",
    "effort": "调整思考强度并保留对话",
    "permissions": "工具沙箱与审批范围",
    "plugins": "启用或停用内置能力",
    "mcp": "查看 MCP 配置，管理已连接服务",
    "settings": "界面、自动压缩与保存设置",
    "mode": "切换执行和规划模式",
    "tools": "查看当前可用工具",
    "skills": "选择下次请求使用的技能",
    "status": "查看工作区和会话配置",
    "context": "查看上下文占用",
    "memory": "项目记忆 · add / stats / clear · audit / recall · 经验 propose / confirm / list / forget",
    "fork": "从当前对话创建命名分支",
    "hooks": "查看或切换外部插件",
    "computer": "电脑控制与授权",
    "worktree": "隔离开发 · check 测试与修复 · 独立审查与合入",
    "task": "长任务计划、证据与检查点",
    "jobs": "后台任务 · logs / wait / stop",
    "compact": "整理历史，保留近期步骤",
    "new": "开始空白对话",
    "help": "键盘与操作说明",
    "exit": "退出 Yoke",
}
ALIASES = {
    "models": "model",
    "sandbox": "permissions",
    "plugin": "plugins",
    "quit": "exit",
    "clear": "new",
}


async def execute(ui, text):
    name, *args = text.lstrip("/").split() or ["help"]
    name = ALIASES.get(name, name)
    value = args[0] if args else None
    s = ui.session
    if name == "exit":
        ui.exit()
        return
    if name == "help":
        ui.note(
            "键盘    Tab 切换 Build / Plan    Ctrl+P 命令面板\n"
            "        Enter 发送    Ctrl+J 换行    Esc 关闭或中断\n"
            "        ↑↓ 选择或翻历史    PgUp/PgDn 翻页    Ctrl+D 退出\n\n"
            "模型    /model    /provider help    /effort\n"
            "会话    /context    /memory    /fork    /new\n"
            "任务    /task    /jobs    /worktree    /computer\n"
            "配置    /settings    /permissions    /mcp    /hooks\n\n"
            "输入 / 查看全部命令和说明"
        )
        return
    if name == "provider" and value in ("add", "edit", "import", "check", "models", "help"):
        from .provider_admin import handle

        if value in ("models", "check"):
            ui.progress("正在查询模型列表" if value == "models" else "正在验证 API 与工具回填")
        return await handle(ui, args)
    if not s and name not in ("model", "provider"):
        ui.warn("未连接模型，请使用 /model 选择可用服务。")
        return
    if name == "worktree":
        from .worktrees import manage

        return await manage(ui, args)
    if name == "task":
        from .tasks import manage

        return await manage(ui, args)
    if name == "jobs":
        from .runner import jobs_command

        return await jobs_command(ui, args)
    if name in ("memory", "fork", "hooks", "computer"):
        from .workflow_commands import manage

        return await manage(ui, name, args)
    if (
        name
        in (
            "model",
            "provider",
            "effort",
            "plugins",
            "mcp",
            "mode",
            "permissions",
            "tools",
            "settings",
            "skills",
        )
        and not args
    ):
        if name == "tools":
            await s.catalog()
        title, rows = panel(ui, name)
        if not rows:
            if name == "mcp":
                source = ui.args.config or "~/.config/yoke/config.toml"
                ui.note(f"MCP · 暂无已连接服务。请在 {source} 中添加 [mcp_servers.服务名] 并重启。")
            else:
                ui.note(f"{name} · 暂无可用项，请检查配置文件。")
        else:
            ui.open_menu(name, title, rows)
        return
    if name == "effort":
        if len(args) != 1:
            raise ValueError("思考强度可选 " + " / ".join(available_efforts(s.cfg)))
        set_effort(s, value)
        ui.args.effort = value
        ui.note(f"思考强度 · {value} · 下一次请求生效，已保留当前对话")
        return
    if name in ("model", "provider", "new"):
        if s and (s.cfg.get("session") or s.unresolved):
            ui.warn("命名会话或含未确认操作，无法重置或切换。")
            return
        updated = copy(ui.args)
        if name != "new":
            if len(args) > (1 if name == "provider" else 2):
                raise ValueError("/provider 服务商 或 /model [服务商] 模型")
            updated.provider = value
            updated.model = args[1] if len(args) > 1 else None
            if s and name == "model" and len(args) == 1:
                updated.provider, updated.model = model_target(s.cfg, value)
            if s and updated.provider == s.cfg["provider"]:
                if updated.model is None or updated.model == s.cfg.get("model"):
                    ui.note("已在使用该模型 · 保留当前对话")
                    return
            else:
                updated.effort = None
        await ui.switch(updated)
        return
    policy = s.policy
    if name in ("mode", "permissions") or (name == "plugins" and value == "shell"):
        from .runner import stop_all

        policy.revoke()
        await stop_all(s.tools)
    if name == "tools":
        tool = (await s.catalog()).get(value)
        if not tool:
            raise ValueError("工具不可用")
        fields = ", ".join(tool.schema.get("properties", {})) or "无"
        ui.note(f"{tool.name} · {tool.source} · {tool.effect}\n{tool.description}\n参数  {fields}")
    elif name == "mode":
        policy.set_mode(value.lower())
        ui.note(f"模式 · {value.title()} · {MODES[policy.mode]}")
    elif name == "permissions":
        if value == "revoke":
            return ui.note("已撤销临时工具授权并停止后台进程 · 已保存配置不变")
        policy.set_sandbox(value)
        ui.note(f"工具沙箱 · {value} · {PERMISSIONS[value]}")
    elif name in ("plugins", "mcp"):
        if name == "mcp" and value in s.cfg.get("mcp", {}) and value not in policy.servers():
            ui.note(f"MCP · {value} · {mcp_unavailable(s.cfg['mcp'][value])}")
            return
        enabled = policy.toggle_plugin(value) if name == "plugins" else policy.toggle_server(value)
        ui.note(f"{name} · {value} · {'ON' if enabled else 'OFF'}")
    elif name == "skills":
        if "skills" in policy.disabled_plugins or value not in s.skills.index() or ui.args.skill:
            raise ValueError("技能不可用或已指定固定技能")
        ui.next_skill = value
        ui.note(f"下一次请求将加载 {value}")
    elif name == "settings":
        if value == "detail":
            ui.state["detail"] = not ui.state["detail"]
        elif value == "auto":
            s.memory.auto = not s.memory.auto
        elif value == "save":
            save_settings(ui.args, preferences(s, ui.state["detail"], include_route=True))
            ui.note("已保存当前工作区的终端偏好 · 不包含模型凭据和对话")
            return
        elif value in ("permissions", "plugins", "mcp", "model", "provider", "effort"):
            return await execute(ui, "/" + value)
        else:
            raise ValueError("未知设置")
        return await execute(ui, "/settings")
    elif name == "compact":
        changed = await s.memory.compact()
        if changed:
            s.memory.save()
        ui.note("已整理历史" if changed else "暂无可压缩的历史")
    elif name == "context":
        stats = s.memory.stats()
        if getattr(s, "project", None):
            ui.note(
                "项目规则 · "
                + (", ".join(s.project.rules) or "无")
                + f" · 项目记忆 {len(s.project.notes.encode())} 字节"
            )
        ui.note(
            f"上下文约 {stats['estimated_tokens']:,} / {stats['window_tokens']:,} tokens · "
            f"{stats['items']} 项 · {stats['bytes']:,} 字节 · 已压缩 {stats['compactions']} 次"
        )
    elif name == "status":
        cfg = s.cfg
        visible = {t.name for t in policy.visible_tools()}
        search = "不可用"
        if "web_search" in visible:
            search = f"{cfg.get('web', {}).get('provider', 'brave')} · 逐次确认"
        computer = computer_status(cfg, visible)
        shell = (
            f"Seatbelt · {policy.approval} · {cfg.get('shell', {}).get('timeout', 120)}s"
            if "shell" in visible
            else "不可用"
        )
        ui.note(
            f"{cfg['provider']} · {cfg['model']} · 思考 {cfg.get('model_reasoning_effort') or 'default'} · {cfg.get('session') or '临时会话'}\n"
            f"{cfg['workspace']}\n{policy.mode} · {policy.sandbox} · 工具级限制，MCP 进程独立运行\n"
            f"{len(policy.visible_tools())} 工具 · {len(policy.servers())} MCP · {len(s.skills.index())} 技能 · 网页检索 {search} · Shell {shell}{computer}"
        )
    else:
        ui.warn("未知命令 · 输入 / 查看可用命令")
