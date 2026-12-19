"""Opt-in discovery. An imported service supplies transport, never permission."""

import os
import shutil
import tomllib
from pathlib import Path

# The local policy section owns tools, read_only, ask and required.
_TRANSPORT = ("command", "args", "env", "env_vars", "cwd", "url", "bearer_token_env_var")


def _names(section, key):
    names = section.get(key, [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        raise ValueError(f"{key} must be a list of names")
    return set(names)


def _server(source, policy):
    if source.get("enabled", True) is not True:
        raise ValueError("source disabled")
    if any(key in policy for key in _TRANSPORT):
        raise ValueError("local policy conflicts with imported transport")
    if "http_headers" in source or "env_http_headers" in source:
        raise ValueError("custom headers not supported")

    tools = _names(policy, "tools") - _names(source, "disabled_tools")
    if "enabled_tools" in source:
        tools &= _names(source, "enabled_tools")
    if not tools:
        raise ValueError("no locally approved tools in source allowlist")

    server = {key: source[key] for key in _TRANSPORT if key in source}
    if "command" in server:
        command = os.path.expanduser(server["command"])
        if "/" not in command:
            command = shutil.which(command)
        if not command or not os.path.isabs(command):
            raise ValueError("command must resolve to an absolute path")
        server["command"] = command
    server["startup_seconds"] = source.get("startup_timeout_sec", 10)
    return {**server, **policy, "tools": sorted(tools)}


def _skills(cfg, options, path, source):
    disabled = {
        Path(rule["path"]).expanduser().absolute()
        for rule in source.get("skills", {}).get("config", [])
        if rule.get("enabled") is False and "path" in rule
    }
    roots = cfg.setdefault("skill_roots", ["~/.config/yoke/skills"])
    for root in (path.parent / "skills", Path.home() / ".agents/skills"):
        root = root.absolute()
        roots.append(str(root))
        if "skill_allowlist" in options:
            names = _names(options, "skill_allowlist")
        elif disabled and root.is_dir() and not root.is_symlink():
            names = set(os.listdir(root))
        else:
            continue
        cfg.setdefault("_skill_filters", {})[root] = {
            name for name in names if root / name / "SKILL.md" not in disabled
        }


def apply_imports(cfg, warn):
    """Combine trusted user-scoped declarations without starting a process."""
    options = cfg.get("imports", {}).get("codex", {})
    if options.get("enabled") is not True:
        return
    home = Path(os.getenv("CODEX_HOME", Path.home() / ".codex"))
    path = Path(options.get("config", home / "config.toml")).expanduser()
    selected = _names(options, "mcp_allowlist") if options.get("import_mcp") is True else set()
    skills = options.get("import_skills") is True
    if not selected and not skills:
        return
    source = tomllib.loads(path.read_text()) if path.exists() else {}
    if skills:
        _skills(cfg, options, path, source)
    if not selected:
        return
    sources = source.get("mcp_servers", {})
    servers = cfg.setdefault("mcp", {})
    for name in sorted(selected):
        policy = servers.pop(name, {})
        if policy.get("enabled", True) is not True:
            continue
        try:
            if name not in sources:
                raise ValueError("not found")
            servers[name] = _server(sources[name], policy)
        except ValueError as exc:
            message = f"Skipping Codex MCP {name}: {exc}"
            if policy.get("required"):
                raise ValueError(message) from None
            warn(message)
