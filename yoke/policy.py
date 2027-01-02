"""Per-session restrictions on the existing tool registry, independent of the terminal."""

from .tools import ToolError


def _plugin(tool):
    if tool.source == "mcp:computer-use":
        return "computer"
    if tool.source != "builtin":
        return None
    if tool.name == "parallel_agents":
        return "agents"
    if tool.name in (
        "read_file",
        "write_file",
        "edit_file",
        "file_diff",
        "apply_patch",
        "rollback_file",
    ):
        return "files"
    if tool.name in ("shell", "shell_network", "pip_install") or tool.name.startswith("process_"):
        return "shell"
    if tool.name == "load_skill":
        return "skills"
    if tool.name.startswith("web_"):
        return "web"
    if tool.name.startswith(("computer_", "desktop_")):
        return "computer"
    return None


def _disabled(settings, key):
    values = settings.get(key, [])
    if not isinstance(values, list) or not all(isinstance(v, str) and v for v in values):
        raise ValueError(f"terminal.{key} must be a list of names")
    return set(values)


class Policy:
    """A switch can remove access, never override the underlying approval rules."""

    def __init__(self, session):
        self.session = session
        settings = session.cfg.get("terminal", {})
        if not isinstance(settings, dict):
            raise ValueError("Expected [terminal] configuration")
        self.desktop = None
        from .imports import dynamic_desktop

        if dynamic_desktop(session.cfg) and not session.cfg.get("_child"):
            from .desktop_policy import DesktopPolicy

            self.desktop = DesktopPolicy(session.cfg.get("computer", {}))
        self.grants = set()
        self.task_grants = set()
        self.takeover = False
        self.approval = session.cfg.get("shell", {}).get("approval", "on-request")
        if self.approval not in ("always", "on-request", "auto"):
            raise ValueError("shell.approval must be always, on-request or auto")
        self.set_mode(settings.get("mode", "build"))
        self.set_sandbox(settings.get("sandbox", "workspace"))
        self.disabled_plugins = _disabled(settings, "disabled_plugins")
        self.disabled_mcp = _disabled(settings, "disabled_mcp")

    def set_mode(self, value):
        if value not in ("plan", "build"):
            raise ValueError("Choose plan or build")
        self.mode = value

    def set_sandbox(self, value):
        if value not in ("workspace", "read-only", "strict"):
            raise ValueError("Choose workspace, read-only or strict")
        self.sandbox = value

    def plugins(self):
        groups = {_plugin(t) for t in (*self.session.tools, *getattr(self.session, "external", ()))}
        return {name: name not in self.disabled_plugins for name in sorted(groups - {None})}

    def servers(self):
        external = self.session.external
        names = {s.name for s in getattr(external, "servers", ())}
        names.update(t.source[4:] for t in external if t.source.startswith("mcp:"))
        return {name: name not in self.disabled_mcp for name in sorted(names)}

    def toggle_plugin(self, name):
        if store := getattr(self.session, "results", None):
            store.records.clear()
        if name not in self.plugins():
            raise ValueError("Unknown plugin")
        if self.desktop and name == "computer":
            self.desktop.reset()
        self.disabled_plugins.symmetric_difference_update({name})
        return name not in self.disabled_plugins

    def toggle_server(self, name):
        if store := getattr(self.session, "results", None):
            store.records.clear()
        if name not in self.servers():
            raise ValueError("Unknown MCP server")
        if self.desktop and name == "computer-use":
            self.desktop.reset()
        self.disabled_mcp.symmetric_difference_update({name})
        return name not in self.disabled_mcp

    def revoke(self):
        if store := getattr(self.session, "results", None):
            store.records.clear()
        self.grants.clear()
        self.task_grants.clear()
        if self.desktop:
            self.desktop.reset()

    async def change(self, setting, value):
        """Only effective changes and explicit revocation invalidate running jobs."""
        enabled = None
        if setting == "mode":
            if self.mode == value.lower():
                return
            self.set_mode(value.lower())
        elif setting == "permissions":
            if value == self.sandbox:
                return
            if value != "revoke":
                self.set_sandbox(value)
        elif setting == "plugins":
            enabled = self.toggle_plugin(value)
            if value != "shell" or enabled:
                return enabled
        elif setting == "mcp":
            return self.toggle_server(value)
        else:
            raise ValueError("Unknown permission setting")

        from .runner import stop_all

        self.revoke()
        await stop_all(self.session.tools)
        return enabled

    def end_turn(self):
        self.task_grants.clear()
        if self.desktop:
            self.desktop.end_turn()

    def decide(self, tool, args, resource, meta):
        """Central decision after sandbox, argument and target checks."""
        meta["group"] = _plugin(tool) or tool.source
        if self.desktop and tool.source == "mcp:computer-use":
            from .desktop_access import decision

            return decision(self.session, tool, args, resource, meta), None
        key = self.grant_key(tool, args, resource)
        if key and key in self.task_grants | self.grants:
            meta["scope"] = "task" if key in self.task_grants else "session"
            return False, key
        ask = self.needs_approval(tool, args)
        meta["scope"] = "once" if ask else "policy"
        return ask, key

    def allows(self, tool):
        if self.takeover and _plugin(tool) == "computer":
            return False
        if (
            tool.source == "mcp:browser"
            and self.session.cfg.get("_local_browser")
            and "computer" in self.disabled_plugins
        ):
            return False
        if tool.name == "parallel_agents" and "files" in self.disabled_plugins:
            return False
        if _plugin(tool) in self.disabled_plugins:
            return False
        if tool.source.startswith("mcp:") and tool.source[4:] in self.disabled_mcp:
            return False
        if _plugin(tool) == "shell" and (self.sandbox != "workspace" or self.mode != "build"):
            return False
        if self.sandbox == "strict":
            return (
                tool.source == "builtin"
                and tool.effect == "read"
                and tool.name in ("clock_now", "read_file", "load_skill")
            )
        if self.sandbox == "read-only":
            return tool.effect == "read"
        if self.mode == "plan":
            # Research is allowed with individual approval. Never admit arbitrary network tools.
            return tool.effect == "read" or (
                tool.effect == "network"
                and _plugin(tool) == "web"
                and tool.name in ("web_search", "web_fetch")
            )
        return tool.effect in ("read", "input", "write", "network", "screen")

    def grant_key(self, tool, args, target):
        if tool.source == "builtin" and tool.name == "shell" and self.approval != "always":
            return args["command"]

    def needs_approval(self, tool, args):
        if tool.source == "builtin":
            if tool.name == "process_poll":
                return False
            if tool.name == "shell" and self.approval != "always":
                from .sandbox import git_query

                command = args["command"]
                if git_query(command) or command in self.grants or command in self.task_grants:
                    return False
                if self.approval == "auto" and command in {
                    "pytest",
                    "pytest -q",
                    "python -m pytest",
                    "python -m pytest -q",
                    "ruff check .",
                }:
                    return False
        return tool.effect != "read"

    def visible_tools(self):
        return [t for t in (*self.session.tools, *self.session.external) if self.allows(t)]

    def check(self, name, tool):
        # A hidden name may still be in model history. Report denial, not a retryable typo.
        if tool is None and self.session.cfg.get("_child"):
            raise ToolError("denied", "Subagent tools are read-only")
        if tool is None:
            tool = next(
                (t for t in (*self.session.tools, *self.session.external) if t.name == name), None
            )
        if tool is not None and not self.allows(tool):
            raise ToolError("denied", "Blocked by tool policy")
