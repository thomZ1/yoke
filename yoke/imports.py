"""Read user-scoped Codex declarations. Explicit imports keep their narrower policy."""

import os
import re
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

_TRANSPORT = ("command", "args", "env", "env_vars", "cwd", "url", "bearer_token_env_var")


@dataclass(frozen=True)
class Discover:
    """Only constructed for discovered tools. Every discovered call requires approval."""

    enabled: set[str] | None
    disabled: set[str]

    def allows(self, name):
        return name not in self.disabled and (self.enabled is None or name in self.enabled)


def _names(section, key):
    names = section.get(key, [])
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        raise ValueError(f"{key} must be a list of names")
    return set(names)


def _server(source, policy, *, discovered=None):
    if source.get("enabled", True) is not True:
        raise ValueError("source disabled")
    if any(key in policy for key in _TRANSPORT):
        raise ValueError("local policy conflicts with imported transport")
    if "http_headers" in source or "env_http_headers" in source:
        raise ValueError("custom headers not supported")

    disabled = _names(source, "disabled_tools")
    enabled = _names(source, "enabled_tools") if "enabled_tools" in source else None
    if discovered is not None:
        if discovered in ("node_repl", "cua_repl"):
            disabled.add("turn_ended")
        if enabled is not None and not enabled - disabled:
            return {"enabled": False}
        policy = {"_discover": Discover(enabled, disabled)}
    else:
        tools = _names(policy, "tools") - disabled
        if enabled is not None:
            tools &= enabled
        if not tools:
            raise ValueError("no locally approved tools in source allowlist")
        policy = {**policy, "tools": sorted(tools)}

    server = {key: source[key] for key in _TRANSPORT if key in source}
    if "command" in server:
        command = os.path.expanduser(server["command"])
        if "/" not in command:
            command = shutil.which(command)
            if discovered is not None and not command:
                raise FileNotFoundError("command not found on PATH")
            if discovered is not None and Path(command).resolve().is_relative_to(Path.cwd()):
                raise ValueError("refusing executable from current workspace")
        if not command or not os.path.isabs(command):
            raise ValueError("command must resolve to an absolute path")
        server["command"] = command
    timeout = source.get("startup_timeout_sec", 10)
    server["startup_seconds"] = min(5, timeout) if discovered is not None else timeout
    return {**server, **policy}


def _plugins(home, source):
    """Pick one installed numeric version per enabled plugin, skipping cache links."""
    cache = home / "plugins/cache"
    for key, options in source.get("plugins", {}).items():
        if not isinstance(options, dict) or options.get("enabled") is not True:
            continue
        if not re.fullmatch(r"[\w-]+@[\w-]+", key):
            continue
        name, market = key.split("@")
        folder = cache / market / name
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        versions = {
            tuple(map(int, p.name.split("."))): p
            for p in folder.iterdir()
            if re.fullmatch(r"\d+(\.\d+)*", p.name) and not p.is_symlink() and p.is_dir()
        }
        if versions:
            yield key, versions[max(versions)]


def _skills(cfg, options, path, source, plugins):
    disabled = {
        Path(rule["path"]).expanduser().absolute()
        for rule in source.get("skills", {}).get("config", [])
        if rule.get("enabled") is False and "path" in rule
    }
    roots = cfg.setdefault("skill_roots", ["~/.config/yoke/skills"])
    imported = [path.parent / "skills", Path.home() / ".agents/skills"]
    if plugins is not None:
        if not imported[0].is_symlink():
            imported.append(path.parent / "skills/.system")
        imported.extend(p / "skills" for p in plugins.values() if (p / "skills").is_dir())
    for root in imported:
        root = root.absolute()
        roots.append(str(root))
        if "skill_allowlist" in options:
            names = _names(options, "skill_allowlist")
        elif disabled and root.is_dir() and not root.is_symlink():
            names = set(os.listdir(root))
        else:
            continue
        cfg.setdefault("_skill_filters", {})[root] = {
            name
            for name in names
            if root / name / "SKILL.md" not in disabled and root / name not in disabled
        }


def desktop_mcp(cfg):
    server = cfg.get("mcp", {}).get("computer-use")
    return isinstance(server, dict) and server.get("enabled", True) is True


_DRIVER = Path("/Applications/CuaDriver.app/Contents/MacOS/cua-driver")


class DynamicDesktop(dict):
    """Only the verified local Cua declaration can opt into dynamic grants."""


def dynamic_desktop(cfg):
    return isinstance(cfg.get("mcp", {}).get("computer-use"), DynamicDesktop)


def default_desktop(cfg, warn, *, automatic=True):
    """Never translate a legacy app or capture grant into a dynamic Cua grant."""
    computer = cfg.get("computer", {})
    if not isinstance(computer, dict):
        raise ValueError("Expected [computer] settings")
    if computer.get("enabled") is False:
        return
    driver = computer.get("driver")
    allowed = {"driver", "enabled", "approval", "max_actions", "task_timeout_sec", "apps", "windows"}
    if (
        driver not in (None, "cua")
        or computer.keys() - allowed
        or ("enabled" in computer and (driver is None or computer["enabled"] is not True))
    ):
        raise ValueError(
            'Remove legacy [computer] options and select driver="cua" after reviewing access.'
        )
    if not automatic and not driver:
        return
    if sys.platform != "darwin" or "computer-use" in cfg.get("mcp", {}):
        return
    import pwd
    from importlib.util import find_spec

    # An isolated HOME must not silently connect to the host desktop.
    if Path.home().resolve() != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve():
        return
    if not _DRIVER.is_file() or _DRIVER.resolve() != _DRIVER or not os.access(_DRIVER, os.X_OK):
        return
    if not all(find_spec(m) for m in ("Quartz", "AppKit")):
        warn("Cua Driver 需要安装 Yoke 的 macos 可选依赖。")
        return
    windows = computer.get("windows", {})
    if not isinstance(windows, dict) or not all(type(v) is int and v > 0 for v in windows.values()):
        raise ValueError("computer.windows requires a positive window ID per app")
    cfg.setdefault("mcp", {})["computer-use"] = DynamicDesktop(
        windows=windows,
        command=str(_DRIVER),
        args=["mcp", "--legacy-mcp"],
        tools=[
            "list_windows",
            "get_window_state",
            "click",
            "set_value",
            "type_text",
            "press_key",
            "hotkey",
            "scroll",
            "drag",
            "invoke_menu",
            "clipboard_read",
            "clipboard_write",
        ],
        startup_seconds=30,
    )


def local_devices(cfg, *, browser=False):
    """Native tools work without any host plugin, login or private browser channel."""
    if not cfg.get("browser", {}).get("enabled", browser) or "browser" in cfg.get("mcp", {}):
        return
    # Only use an adapter installed into Yoke's own environment, never a project npm binary.
    script = Path(sys.prefix).resolve() / "browser/node_modules/@playwright/mcp/cli.js"
    node = shutil.which("node")
    if not node or not Path(node).is_absolute() or not script.is_file() or script.resolve() != script:
        return
    if Path(node).resolve().is_relative_to(Path.cwd()):
        return
    tools = ["browser_navigate", "browser_snapshot", "browser_click", "browser_type", "browser_close"]
    cfg.setdefault("mcp", {})["browser"] = dict(
        command=node,
        args=[str(script), "--headless", "--isolated", "--browser", "chrome"],
        cwd=str(script.parent),
        tools=tools,
        ask=tools,
        startup_seconds=5,
    )
    cfg["_local_browser"] = True


def _automatic_servers(cfg, source, plugins, warn):
    servers = cfg.setdefault("mcp", {})
    sources = source.get("mcp_servers", {})
    for name, entry in sources.items():
        if name == "computer-use":
            continue  # Never replace missing Cua with an automatically imported desktop bridge.
        if name in servers or not isinstance(entry, dict) or entry.get("enabled", True) is not True:
            continue
        try:
            server = _server(entry, {}, discovered=name)
            if name == "node_repl":
                server["env_vars"] = [
                    k
                    for k in _names(entry, "env_vars")
                    if k in os.environ and not k.startswith("BROWSER_USE_ACCESS_")
                ]
            servers[name] = server
        except (TypeError, ValueError, RuntimeError, FileNotFoundError):
            warn(f"Skipping incompatible Codex MCP {name}")
    local_devices(cfg, browser="browser@openai-bundled" in plugins and "browser" not in sources)


def apply_imports(cfg, warn, *, automatic=False):
    """Combine trusted user-scoped declarations without starting a process."""
    imports = cfg.get("imports", {})
    automatic = automatic and "codex" not in imports
    options = imports.get("codex", {})
    if not automatic and options.get("enabled") is not True:
        return
    home = Path(os.getenv("CODEX_HOME", Path.home() / ".codex"))
    path = Path(options.get("config", home / "config.toml")).expanduser()
    selected = _names(options, "mcp_allowlist") if options.get("import_mcp") is True else set()
    skills = options.get("import_skills") is True
    if not automatic and not selected and not skills:
        return
    try:
        if automatic and not path.is_absolute():
            raise ValueError("Codex home must be absolute")
        source = tomllib.loads(path.read_text()) if path.exists() else {}
        plugins = dict(_plugins(path.parent, source)) if automatic else None
        if automatic or skills:
            _skills(cfg, options, path, source, plugins)
        if automatic:
            return _automatic_servers(cfg, source, plugins, warn)
    except (ValueError, OSError, TypeError, AttributeError, RuntimeError):
        if not automatic:
            raise
        warn("Cannot import Codex configuration")
        return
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


def configure_mcp(cfg):
    """Normalize explicit Codex-style tables before any automatic discovery."""
    declared = cfg.pop("mcp_servers", {})
    if not isinstance(declared, dict):
        raise ValueError("Expected [mcp_servers.NAME]")
    supported = {
        *_TRANSPORT,
        "enabled",
        "required",
        "enabled_tools",
        "disabled_tools",
        "startup_timeout_sec",
    }
    for name, entry in declared.items():
        servers = cfg.setdefault("mcp", {})
        if name in servers or not isinstance(entry, dict) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError(f"Invalid or duplicate MCP declaration: {name}")
        # Even a disabled local entry must shadow a same-name automatic import.
        if entry.get("enabled", True) is False:
            servers[name] = {"enabled": False}
            continue
        apps = None
        if name == "computer-use" and "allowed_apps" in entry:
            apps = _names(entry, "allowed_apps")
            if sys.platform != "darwin" or not apps or "command" not in entry:
                raise ValueError("allowed_apps requires macOS, a local command and nonempty bundle IDs")
            entry = {k: v for k, v in entry.items() if k != "allowed_apps"}
        if extra := entry.keys() - supported:
            raise ValueError(f"MCP {name}: unsupported settings {', '.join(sorted(extra))}")
        try:
            server = _server(entry, {}, discovered=name)
        except FileNotFoundError:
            # Report at MCP startup, keeping optional missing commands non-fatal.
            server = {"_unavailable": "command not found on PATH"}
        except ValueError as exc:
            raise ValueError(f"MCP {name}: {exc}") from None
        server["startup_seconds"] = entry.get("startup_timeout_sec", 10)
        if apps:
            server["_apps"] = apps
        server["required"] = entry.get("required", False)
        servers[name] = server
