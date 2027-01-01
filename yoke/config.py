"""Trusted user configuration. Resolve the route before opening any credentials or tools."""

import os
import tomllib
from pathlib import Path

from .imports import configure_mcp


def home():
    return Path.home() / ".config/yoke"


def config_path(path=None):
    return path if path is not None else home() / "config.toml"


def configuration(path=None):
    source = config_path(path)
    if path is None and not source.exists():
        return {}
    with source.open("rb") as stream:
        return tomllib.load(stream)


def _check_flags(name, table, *keys):
    for key in keys:
        if key in table and not isinstance(table[key], bool):
            raise ValueError(f"{name}.{key} must be a boolean")


def _validate(cfg):
    for field in ("provider", "default_provider"):
        if field in cfg and (not isinstance(cfg[field], str) or not cfg[field].strip()):
            raise ValueError(f"Expected a nonempty {field}")
    for key in ("providers", "web", "terminal", "context", "mcp", "mcp_servers", "memory"):
        if key in cfg and not isinstance(cfg[key], dict):
            raise ValueError(f"Expected [{key}] table")
    for key in ("providers", "mcp", "mcp_servers"):
        for name, entry in cfg.get(key, {}).items():
            if not isinstance(entry, dict):
                raise ValueError(f"Expected [{key}.{name}] table")
            if key != "providers":
                _check_flags(f"{key}.{name}", entry, "required", "enabled")
    _check_flags("memory", cfg.get("memory", {}), "recall", "auto_propose")
    ctx = cfg.get("context", {})
    _check_flags("context", ctx, "semantic_compact", "result_readback", "compact_skill_index")
    if ctx.get("tool_search", "auto") not in ("off", "auto", "portable", "native"):
        raise ValueError("context.tool_search must be off, auto, portable or native")
    for key, lower, upper in (
        ("tool_search_threshold", 1, 100000),
        ("tool_preselect", 0, 32),
        ("native_compact_threshold", 0, 10000000),
        ("result_preview_bytes", 1024, 65536),
    ):
        if key in ctx and (type(ctx[key]) is not int or not lower <= ctx[key] <= upper):
            raise ValueError(f"context.{key} must be an integer in {lower}..{upper}")
    if ctx.get("semantic_compact") and ctx.get("native_compact_threshold"):
        raise ValueError("Choose only one of semantic_compact and native_compact_threshold")
    _check_flags("web", cfg.get("web", {}), "enabled", "fetch_original")


def requested_provider(args, cfg):
    name = args.provider or cfg.get("provider") or cfg.get("default_provider")
    return "openai" if name == "responses" else name


def route_config(args):
    """Resolve model options without opening credentials, adapters or network connections."""
    cfg = configuration(getattr(args, "config", None))
    _validate(cfg)
    configure_mcp(cfg)
    standalone = getattr(args, "standalone", False) or cfg.get("standalone", False)
    if not isinstance(standalone, bool):
        raise ValueError("standalone must be a boolean")
    cfg["standalone"] = standalone
    if not standalone:
        return cfg
    local = cfg.setdefault("providers", {}).setdefault("local", {})
    local.setdefault("base_url", "http://127.0.0.1:8080/v1")
    local.setdefault("protocol", "chat_completions")
    local.setdefault("model", os.getenv("YOKE_MODEL") or "default_model")
    return cfg


def restore_route(args, saved, cfg=None):
    """Apply a saved selection before opening the provider. Keep standalone isolated."""
    if not saved:
        return
    if cfg is None:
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
