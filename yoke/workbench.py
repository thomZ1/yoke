"""Terminal session lifecycle. A candidate route must be ready before replacing the old one."""

import asyncio
import hashlib
import json
import os
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path

from .auth import Auth
from .cli import Events, build, verifier_for
from .core import Session
from .local import SkillStore
from .runtime import configure, connect, route_config


def settings_path(args):
    config = args.config or Path.home() / ".config/yoke/config.toml"
    scope = f"{args.workspace.resolve()}\n{config.resolve()}"
    name = hashlib.sha256(scope.encode()).hexdigest()[:24] + ".json"
    return Path.home() / ".config/yoke/terminal" / name


def preferences(session, detail, *, include_route=False):
    policy = session.policy
    result = dict(
        mode=policy.mode,
        sandbox=policy.sandbox,
        disabled_plugins=sorted(policy.disabled_plugins),
        disabled_mcp=sorted(policy.disabled_mcp),
        detail=detail,
        auto_compact=session.memory.auto,
    )
    if include_route:
        cfg = session.cfg
        result["route"] = dict(
            provider=cfg["provider"],
            model=cfg.get("model"),
            effort=cfg.get("model_reasoning_effort") or "default",
            standalone=cfg["standalone"],
        )
    return result


def restore_route(args, saved):
    """Apply a saved selection before opening the provider. Keep standalone isolated."""
    if not saved:
        return
    cfg = route_config(args)
    provider = saved.get("provider")
    if cfg["standalone"] != saved.get("standalone") or args.provider not in (None, provider):
        return
    if provider not in ("chatgpt", "codex", "deepseek", "openai") and provider not in cfg.get(
        "providers", {}
    ):
        return
    args.provider = provider
    args.model = args.model or saved.get("model")
    if args.model == saved.get("model") and not getattr(args, "effort", None):
        args.effort = saved.get("effort")


def save_settings(args, values):
    path = settings_path(args)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.is_symlink() or path.parent.stat().st_mode & 0o077:
        raise ValueError("Terminal settings directory must be private")
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete_on_close=False) as f:
        json.dump(values, f)
        f.flush()
        os.replace(f.name, path)


def load_settings(cfg, saved, current):
    settings = cfg.setdefault("terminal", {})
    if current is not None:
        settings.update(current)
    else:
        for key in ("mode", "sandbox", "disabled_plugins", "disabled_mcp", "detail", "auto_compact"):
            if key in saved:
                settings.setdefault(key, saved[key])
    if "auto_compact" in settings:
        cfg.setdefault("context", {})["auto_compact"] = settings["auto_compact"]


class Route:
    """Keep AnyIO's MCP contexts on the task that opened them, also during a model switch."""

    def __init__(self, args, ui):
        self.args = args
        self.ui = ui
        self.stop = asyncio.Event()
        self.ready = asyncio.get_running_loop().create_future()
        self.task = asyncio.create_task(self.serve())

    async def serve(self):
        auth = Auth()
        ui = self.ui
        path = settings_path(self.args)
        saved = json.loads(path.read_text()) if not ui.session and path.exists() else {}
        restore_route(self.args, saved.get("route"))
        cfg, status, prefs = configure(self.args, auth, ui.warn)
        cfg["_interactive"] = True
        previous = preferences(ui.session, ui.state["detail"]) if ui.session else None
        load_settings(cfg, saved, previous)
        roots = cfg.get("skill_roots", ["~/.config/yoke/skills"])
        skills = SkillStore([Path(p).expanduser() for p in roots], ui.warn, cfg.get("_skill_filters"))
        if self.args.skill and self.args.skill not in skills.index():
            raise ValueError("Skill unavailable")
        async with AsyncExitStack() as stack:
            ui.progress("正在连接模型 · " + cfg["provider"])
            model = await connect(stack, cfg, auth, status, prefs)
            if hasattr(model, "progress"):
                model.progress = ui.progress
            ui.progress("正在加载工具与 MCP")
            tools, external = await build(cfg, stack, skills, ui.warn)
            session = Session(
                cfg,
                model,
                tools,
                skills,
                Events(False, ui.observe, ui.warn),
                ui.approve,
                external=external,
                verifier=verifier_for(cfg, external),
            )
            if ui.session and ui.session.task and cfg.get("session"):
                if (ui.session.cfg["provider"], ui.session.cfg.get("route_id")) != (
                    cfg["provider"],
                    cfg.get("route_id"),
                ):
                    raise ValueError("任务仅支持同一服务地址切换模型")
                session.task = ui.session.task
                session.memory.save()  # New label only. Never overwrite a previous session.
            else:
                session.memory.restore()
            self.ready.set_result(session)
            await self.stop.wait()

    async def open(self):
        try:
            await asyncio.wait((self.task, self.ready), return_when=asyncio.FIRST_COMPLETED)
            if self.task.done():
                self.task.result()
            return self.ready.result()
        except asyncio.CancelledError:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            raise

    async def close(self):
        self.stop.set()
        await self.task
