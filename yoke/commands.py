"""The slash palette and typed commands share action names and handlers.

Menu-row rendering (panels, labels, provider/model listings) lives in
`panels.py`; this module keeps the dispatcher and re-exports those names
for backward compatibility with existing imports.
"""

from copy import copy

from .effort import available_efforts, set_effort
from .memory_ref import OPERATIONS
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
    "memory": "自动记忆 learn on|off · tasks · share · recall · list / search / {operations} · add / stats / clear · audit · propose / confirm · auto · feedback",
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
COMMANDS["memory"] = COMMANDS["memory"].format(operations=" / ".join(OPERATIONS))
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
            "审批    ←→ 选择    Enter 确认    默认拒绝    Esc 拒绝\n"
            "模型    /model    /provider help    /effort\n"
            "会话    /context    /memory    /fork    /new\n记忆    /memory learn on|off    /memory tasks\n"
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
        if name == "new" and s and s.project:
            await s.project.learning.settle(ui.progress)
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
            await s.memory.toggle_auto()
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
        stats = s.memory.stats(detailed=True)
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
        ui.note(
            f"请求上限 {stats['limit_bytes']:,} B · 历史 {stats['history_bytes']:,} B "
            f"（图片 {stats['image_count']}）· 工具 {stats['tools_bytes']:,} B · 协议 {stats['protocol_bytes']:,} B"
        )
        source = "配置" if stats["window_configured"] else "默认"
        mode = {"direct": "直发", "portable": "按需搜索", "native": "原生搜索"}[stats["discovery"]]
        ui.note(f"待发估算 · {source}窗口 · 约 3 B/token · 工具{mode}（定义数 / 可用数）")
        for group, info in stats["tool_groups"].items():
            label = {"builtin": "内置", "search": "搜索目录"}.get(group, group)
            count = str(info["sent"])
            if info["available"]:
                count += f"/{info['available']}"
            ui.note(f"  {label} · {count} · {info['bytes']:,} B")
        sources = dict(
            identity="身份", policy="权限", skills="技能目录", project="项目", experience="召回"
        )
        reasons = dict(fixed="固定", regenerate="重建", revalidate="重验")
        ui.note(
            "规则块 · "
            + " · ".join(
                f"{sources[part['source']]} {part['bytes']} B（{reasons[part['retention']]}）"
                for part in stats["blocks"]
            )
        )
        labels = {"main": "主答", "summary": "摘要", "subagent": "子任务", "hosted": "托管工具"}
        groups = getattr(s, "usage", {})
        if len(groups) > 1:
            inputs = [g["input"] for g in groups.values() if "input" in g]
            totals = [g["total"] for g in groups.values() if g["known"]]
            ui.note(
                f"会话已知用量 · 输入 {sum(inputs) if inputs else '未知'}"
                f" · 总计 {sum(totals) if totals else '未知'} tokens"
            )
        for purpose, stats in groups.items():
            usage = stats["last"]
            total = stats["total"] if stats["known"] else "未知"
            ui.note(
                f"{labels.get(purpose, purpose)} · 已知累计 {total} tokens"
                f"（{stats['known']}/{stats['calls']} 次有数据）"
            )
            ui.note(
                f"上次实测 · {usage.get('model', '未知')} · 尝试 {usage.get('attempt', 1)} · 输入 {usage.get('input_tokens', usage.get('prompt_tokens', '未知'))}"
                f" · 缓存 {usage.get('cached_tokens', '未知')} · 输出 {usage.get('output_tokens', usage.get('completion_tokens', '未知'))}"
                f" · 推理 {usage.get('reasoning_tokens', '未知')}"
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
