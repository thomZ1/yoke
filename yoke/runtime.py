"""Assemble one model route and its optional hosted search, outside the agent loop."""

import os
import sys
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

from .codex import preferences
from .imports import apply_imports
from .providers import api_model, choose_provider


async def connect_chatgpt(stack, auth):
    import httpx

    from .chatgpt import ChatGPT

    client = await stack.enter_async_context(
        httpx.AsyncClient(timeout=120, trust_env=False, follow_redirects=False)
    )
    return ChatGPT(auth, client)


async def select_model(model, requested, prefs, cfg):
    models = await model.models()
    if not models:
        raise ValueError("No eligible ChatGPT models for this account")
    slugs = {m["slug"] for m in models}
    if requested and requested not in slugs:
        raise ValueError("Model unavailable for this account. Run yoke models.")
    preferred = prefs.get("model")
    slug = requested or (preferred if preferred in slugs else models[0]["slug"])
    effort = cfg.get("model_reasoning_effort") or (
        prefs.get("model_reasoning_effort") if slug == preferred else None
    )
    model.select(slug, effort)
    cfg["_catalog"] = [row["slug"] for row in models]
    if not cfg.get("_interactive"):
        print(f"ChatGPT plan · {slug}", file=sys.stderr)


def configure(args, auth, warn):
    path = args.config or Path.home() / ".config/yoke/config.toml"
    cfg = tomllib.loads(path.read_text()) if args.config or path.exists() else {}
    auto = args.config is None and getattr(args, "command", None) in {
        "chat",
        "doctor",
        "skills",
        "tools",
    }
    apply_imports(cfg, warn, automatic=auto)
    requested = args.provider or cfg.get("provider") or cfg.get("default_provider")
    status = auth.status() if requested in (None, "chatgpt") else {}
    default_model = cfg.get("model") or os.getenv(cfg.get("model_env", "YOKE_MODEL"))
    provider = choose_provider(
        requested, os.getenv("OPENAI_API_KEY") and (args.model or default_model), status
    )
    options = cfg.get("providers", {}).get(provider, {})
    if provider not in ("chatgpt", "codex", "openai", "deepseek") and not options:
        raise ValueError("Unknown provider")
    prefs = {}
    if provider == "chatgpt" and cfg.get("inherit_codex_preferences", True):
        try:
            prefs = preferences()
        except (OSError, tomllib.TOMLDecodeError):
            warn("Cannot read Codex preferences. Inherited web access is off.")
            prefs = {"web_search": "disabled"}
    model = args.model or options.get("model")
    if not model and provider in ("chatgpt", "openai"):
        model = default_model
    if provider == "deepseek":
        model = model or "deepseek-flash"
    root = args.workspace.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Invalid workspace")
    zone = args.timezone or cfg.get("timezone") or os.getenv("TZ")
    if not zone:
        zone = str(Path("/etc/localtime").resolve()).partition("zoneinfo/")[2] or "UTC"
    cfg.update(
        provider=provider,
        model=model,
        workspace=root,
        zone=ZoneInfo(zone),
        profile=args.desktop,
        skill=args.skill,
        session=getattr(args, "session", None),
    )
    if "window_tokens" in options:
        cfg.setdefault("context", {})["window_tokens"] = options["window_tokens"]
    if "model_reasoning_effort" in options:
        cfg["model_reasoning_effort"] = options["model_reasoning_effort"]
    for key in ("mode", "sandbox"):
        if value := getattr(args, key, None):
            cfg.setdefault("terminal", {})[key] = value
    configure_web(cfg, prefs, warn)
    return cfg, status, prefs


def configure_web(cfg, prefs, warn):
    provider = cfg["provider"]
    disabled = prefs.get("web_search") == "disabled"
    if "web" not in cfg and provider == "chatgpt" and not disabled:
        cfg["web"] = dict(provider="chatgpt", _hosted_results=True)
    web = cfg.get("web", {})
    if not web or not web.get("enabled", True):
        cfg.pop("web", None)
        return
    search = web.setdefault("provider", "brave")
    if search not in ("codex", "chatgpt", "brave"):
        raise ValueError("Unknown web provider")
    if search == "chatgpt" and provider != "chatgpt":
        warn("ChatGPT search inactive on this provider.")
        cfg.pop("web")
        return
    if search == "codex" and provider == "chatgpt":
        raise ValueError('Use web.provider="chatgpt" for direct search.')
    if search == "chatgpt" and disabled:
        raise ValueError("Inherited web search is disabled")
    if search in ("codex", "chatgpt"):
        cfg.setdefault("tool_seconds", 90)


async def connect(stack, cfg, auth, status, prefs):
    provider = cfg["provider"]
    web = cfg.get("web", {})
    if provider == "chatgpt":
        if not status.get("logged_in") or not status.get("plan_enabled"):
            raise ValueError("ChatGPT plan authorization required. Run yoke login.")
        model = await connect_chatgpt(stack, auth)
        await select_model(model, cfg["model"], prefs, cfg)
        cfg.update(model=model.model, route_id=status["active"])
        if web.get("provider") == "chatgpt":
            web["_hosted"] = model
        return model
    if provider == "codex" or web.get("provider") == "codex":
        from .codex import Codex

        codex = Codex()
        cfg.setdefault("turn_seconds", 420)
        if web.get("provider") == "codex":
            if codex.search == "disabled":
                raise ValueError("Codex web search is disabled")
            codex.search = web.get("mode", codex.search)
            if codex.search not in ("live", "cached", "indexed"):
                raise ValueError("Unsupported Codex web mode")
            web["_hosted"] = codex
        if provider == "codex":
            if cfg.get("profile") or (
                cfg.get("computer", {}).get("enabled") and not cfg.get("_host_computer")
            ):
                raise ValueError("Desktop images require a direct provider")
            codex.model = cfg["model"] or codex.model
            cfg["model"] = codex.model
            return codex
    return await api_model(stack, cfg)
