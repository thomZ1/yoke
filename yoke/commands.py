"""The slash palette and typed commands share action names and handlers."""

from copy import copy

from .effort import available_efforts, set_effort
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
    "memory": "查看当前项目记忆 · add 内容 / clear",
    "fork": "从当前对话创建命名分支",
    "hooks": "查看或切换外部插件",
    "computer": "电脑控制与授权",
    "worktree": "隔离开发、独立审查与合入",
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
MODES = {"build": "执行任务 · 受工具沙箱限制", "plan": "只读分析 · 工作区下联网逐次确认"}
PERMISSIONS = {
    "workspace": "工作区 · Shell 按策略审批，联网逐次确认",
    "read-only": "只读 · 包括已授权只读的 MCP 工具",
    "strict": "本地只读 · 仅文件、时间与技能",
}
EFFORT_LABELS = {
    "default": "由服务商决定",
    "none": "关闭",
    "minimal": "最少",
    "low": "低",
    "medium": "中",
    "high": "高",
    "xhigh": "极高",
    "max": "最高",
}
LABELS = {
    "shell": "Shell 命令",
    "agents": "并行只读子任务",
    "web": "网页检索",
    "files": "工作区文件",
    "computer": "电脑控制",
    "skills": "技能加载",
}


def models(cfg):
    active = cfg.get("provider")
    rows = [(f"chatgpt {name}", "ChatGPT 套餐") for name in cfg.get("_catalog", [])]
    if not rows and not cfg.get("standalone"):
        rows.append(("chatgpt", "使用已登录账号的模型偏好"))
    for name in dict.fromkeys(["deepseek", "openai", *cfg.get("providers", {}), "codex"]):
        if name == "chatgpt" or (cfg.get("standalone") and name == "codex"):
            continue
        opts = cfg.get("providers", {}).get(name, {})
        names = [*opts.get("models", []), *cfg.get("_remote_models", {}).get(name, [])]
        if name == "deepseek" and not names:
            names = ["deepseek-flash", "deepseek-v4-pro"]
        if opts.get("model"):
            names = [opts["model"], *names]
        if name == active and cfg.get("model"):
            names = [cfg["model"], *names]
        for slug in dict.fromkeys(names or [""]):
            label = "CLI 兼容" if name == "codex" else "API Key"
            if opts.get("base_url", "").startswith("http://") and not opts.get("api_key_env"):
                label = "本地服务"
            rows.append((f"{name} {slug}".strip(), label))
    return [(key, "当前" if key == f"{active} {cfg.get('model')}" else note) for key, note in rows]


def model_target(cfg, value):
    """Keep the old /model PROVIDER shorthand alongside /model MODEL."""
    choices = {key for key, _ in models(cfg)}
    if value in {key.split()[0] for key in choices}:
        return value, None
    active = cfg["provider"]
    if f"{active} {value}" not in choices and value.isalpha():
        raise ValueError(f"Unknown provider · 指定新模型请用 /model {active} {value}")
    return active, value


def computer_status(cfg, visible):
    from .ax import capabilities

    backends = []
    if "computer_app_status" in visible:
        backends.append("macOS 应用")
    if "mcp__browser__browser_navigate" in visible:
        backends.append("隔离 Chrome" if cfg.get("_local_browser") else "浏览器 MCP")
    if "mcp__playwright__browser_navigate" in visible:
        backends.append("Playwright MCP")
    if any(name.startswith("mcp__computer-use__") for name in visible):
        backends.append("computer-use MCP")
    info = "\n电脑控制 · " + (" / ".join(backends) or "当前不可用")
    if cfg.get("computer", {}).get("enabled"):
        caps = capabilities()
        labels = {"accessibility": "设备控制 AX", "screen_capture": "屏幕录制", "post_event": "模拟输入"}
        info += "\n原生权限 · " + " · ".join(
            label + (" 已授权" if caps[key] else " 未授权") for key, label in labels.items()
        )
    if cfg.get("standalone"):
        info += "\n独立模式 · 不使用 Codex 或订阅"
    return info


def mcp_unavailable(entry):
    if entry.get("enabled") is False:
        return "配置已禁用 · 修改配置后重启"
    return "未连接 · 检查配置后重启"


def panel(ui, name):
    s = ui.session
    if name in ("model", "provider"):
        from .runtime import route_config

        cfg = s.cfg if s else route_config(ui.args)
        active = cfg.get("provider")
        rows = sorted(models(cfg), key=lambda row: row[0].split()[0] != active)
        if name == "model":
            return "模型  ·  切换后新建对话  ·  /provider models 刷新", rows
        names = dict.fromkeys(key.split()[0] for key, _ in rows)
        return "服务商  ·  切换后新建对话", [
            *((key, "● 当前" if key == active else "切换") for key in names),
            ("models", "查询可用模型"),
            ("check", "实测 API 与工具回填，会消耗额度"),
            ("help", "添加、修改和导入服务商"),
        ]
    if name == "effort":
        current = s.cfg.get("model_reasoning_effort") or "default"
        return "思考强度  ·  保留当前对话", [
            (key, ("● 当前  " if key == current else "") + EFFORT_LABELS.get(key, ""))
            for key in available_efforts(s.cfg)
        ]
    policy = s.policy
    if name in ("permissions", "mode"):
        values = PERMISSIONS if name == "permissions" else MODES
        active = policy.sandbox if name == "permissions" else policy.mode
        return COMMANDS[name], [
            (key, ("● " if key == active else "") + desc) for key, desc in values.items()
        ]
    if name == "plugins":
        return "内置插件  ·  Enter 切换", [
            (k, ("ON   " if v else "OFF  ") + LABELS[k]) for k, v in policy.plugins().items()
        ]
    if name == "mcp":
        rows = []
        connected = policy.servers()
        for server, enabled in connected.items():
            count = sum(t.source == "mcp:" + server for t in s.external)
            rows.append((server, ("ON" if enabled else "OFF") + f" · 已连接 · {count} 工具"))
        for server, entry in s.cfg.get("mcp", {}).items():
            if server not in connected:
                rows.append((server, mcp_unavailable(entry)))
        return "MCP  ·  Enter 切换已连接服务的工具", rows
    if name == "skills":
        return "技能  ·  仅下次请求", list(s.skills.index().items())
    if name == "settings":
        return "设置  ·  当前工作区", [
            ("detail", "工具详情  " + ("ON" if ui.state["detail"] else "OFF")),
            ("auto", "自动压缩  " + ("ON" if s.memory.auto else "OFF")),
            ("permissions", "工具沙箱  " + policy.sandbox),
            ("plugins", "内置插件"),
            ("mcp", "MCP 服务"),
            ("provider", "服务商  " + s.cfg["provider"]),
            ("model", "模型  " + (s.cfg.get("model") or "默认")),
            ("effort", "思考强度  " + (s.cfg.get("model_reasoning_effort") or "default")),
            ("save", "保存模型、思考强度及终端偏好"),
        ]
    return "当前可用工具", [(t.name, t.effect + " · " + t.source) for t in policy.visible_tools()]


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
            "Tab 切换 Build / Plan · / 筛选命令 · Ctrl+P 命令面板 · ↑↓ 选择或翻历史\n"
            "Enter 发送或选择 · Ctrl+J 换行 · Esc 关闭或中断 · PgUp/PgDn 翻页 · Ctrl+D 退出\n"
            "/provider help 服务商管理 · /model [服务商] 模型 · /effort 思考强度\n"
            "/task 长任务计划 · /memory add 项目记忆 · /fork 分支名 · /hooks 插件 · /computer 电脑控制\n"
            "/jobs 后台任务 · /permissions 工具级沙箱 · /settings save 保存偏好"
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
        search = "逐次确认" if "web_search" in visible else "不可用"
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
