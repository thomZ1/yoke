"""Assemble one model route and its optional hosted search, outside the agent loop."""

import os
import sys
import tomllib
from pathlib import Path
from zoneinfo import ZoneInfo

from .codex import preferences
from .config import configuration as configuration
from .config import requested_provider, restore_route, route_config
from .effort import effort_value
from .imports import apply_imports, default_desktop, local_devices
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
    inherited = prefs.get("model_reasoning_effort") if slug == preferred else None
    effort = effort_value(cfg, inherited)
    cfg["model_reasoning_effort"] = effort or "default"
    model.select(slug, effort)
    cfg["_catalog"] = [row["slug"] for row in models]
    if not cfg.get("_interactive"):
        print(f"ChatGPT plan · {slug}", file=sys.stderr)


def configure(args, auth, warn, *, saved_route=None):
    cfg = route_config(args)
    restore_route(args, saved_route, cfg)
    auto = args.config is None and getattr(args, "command", None) in {
        "chat",
        "doctor",
        "skills",
        "tools",
    }
    requested = requested_provider(args, cfg)
    if args.desktop is not None or "desktop" in cfg:
        raise ValueError('Remove --desktop and [desktop.*]. For macOS use [computer] driver="cua".')
    default_desktop(cfg, warn, automatic=auto)
    if cfg["standalone"]:
        requested = requested or "local"
        web = cfg.get("web", {})
        if requested in ("chatgpt", "codex") or (
            web.get("enabled", True) and web.get("provider") in ("codex", "chatgpt")
        ):
            raise ValueError("standalone mode excludes subscription and Codex services")
        local_devices(cfg)
    else:
        apply_imports(cfg, warn, automatic=auto)
        if cfg.get("browser", {}).get("enabled") and not cfg.get("_local_browser"):
            local_devices(cfg, browser=True)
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
        skill=args.skill,
        session=getattr(args, "session", None),
    )
    cfg["vision"] = options.get(
        "vision",
        cfg.get(
            "vision",
            provider == "chatgpt"
            or (provider == "openai" and options.get("protocol", "responses") == "responses"),
        ),
    )
    if options.get("protocol") == "chat_completions":
        cfg["vision"] = False
    if "window_tokens" in options:
        cfg.setdefault("context", {})["window_tokens"] = options["window_tokens"]
    if "model_reasoning_effort" in options:
        cfg["model_reasoning_effort"] = options["model_reasoning_effort"]
    if getattr(args, "effort", None) is not None:
        cfg["model_reasoning_effort"] = args.effort
    effort_value(cfg)  # Reject invalid CLI/config values before opening external services.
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
    if search == "auto":
        options = cfg.get("providers", {}).get(provider, {})
        if provider == "chatgpt" and not disabled:
            search = "chatgpt"
        elif (
            provider not in ("chatgpt", "codex")
            and options.get("protocol", "responses" if options.get("base_url") else None) == "responses"
        ):
            search = "responses"
        else:
            cfg.pop("web")
            return
        web.update(provider=search, _hosted_results=True)
    elif search not in ("codex", "chatgpt", "responses", "brave"):
        raise ValueError("Unknown web provider")
    elif search == "responses":
        options = cfg.get("providers", {}).get(provider, {})
        if provider in ("codex", "chatgpt") or options.get("protocol", "responses") != "responses":
            warn("Responses search inactive on this provider.")
            cfg.pop("web")
            return
        web["_hosted_results"] = True
    if search == "chatgpt" and provider != "chatgpt":
        warn("ChatGPT search inactive on this provider.")
        cfg.pop("web")
        return
    if search == "codex" and provider == "chatgpt":
        raise ValueError('Use web.provider="chatgpt" for direct search.')
    if search == "chatgpt" and disabled:
        raise ValueError("Inherited web search is disabled")
    if search in ("codex", "chatgpt", "responses"):
        cfg.setdefault("tool_seconds", 90)


async def connect(stack, cfg, auth, status, prefs):
    provider = cfg["provider"]
    web = cfg.get("web", {})
    if cfg.get("standalone") and (
        provider in ("chatgpt", "codex") or web.get("provider") in ("chatgpt", "codex")
    ):
        raise ValueError("standalone mode excludes subscription and Codex services")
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
        if web.get("provider") == "codex":
            if codex.search == "disabled":
                raise ValueError("Codex web search is disabled")
            codex.search = web.get("mode", codex.search)
            if codex.search not in ("live", "cached", "indexed"):
                raise ValueError("Unsupported Codex web mode")
            web["_hosted"] = codex
        if provider == "codex":
            codex.model = cfg["model"] or codex.model
            codex.effort = effort_value(cfg, codex.effort)
            cfg["model_reasoning_effort"] = codex.effort or "default"
            cfg["model"] = codex.model
            return codex
    model = await api_model(stack, cfg)
    if web.get("provider") == "responses" and web.get("enabled", True):
        from .chatgpt import HostedSearch

        web["_hosted"] = HostedSearch(model)
    return model
