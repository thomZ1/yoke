"""Display rows for the slash-command menus. No side effects, no session mutation."""

from .effort import available_efforts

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
    backends = []
    if "mcp__browser__browser_navigate" in visible:
        backends.append("隔离 Chrome" if cfg.get("_local_browser") else "浏览器 MCP")
    if "mcp__playwright__browser_navigate" in visible:
        backends.append("Playwright MCP")
    if any(name.startswith("mcp__computer-use__") for name in visible):
        backends.append("computer-use MCP")
    info = "\n电脑控制 · " + (" / ".join(backends) or "当前不可用")
    if cfg.get("standalone"):
        info += "\n独立模式 · 不使用 Codex 或订阅"
    return info


def mcp_unavailable(entry):
    if entry.get("enabled") is False:
        return "配置已禁用 · 修改配置后重启"
    return "未连接 · 检查配置后重启"


def panel(ui, name):
    from .commands import COMMANDS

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
