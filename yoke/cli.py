"""CLI assembly. The model and all configured tools share one exit stack per route.

The audit log (`Events`) lives in `events.py` and the argparse definition in
`cli_args.py`; both are imported here so existing callers and monkeypatches
of `yoke.cli.Events` / `yoke.cli.main` keep working unchanged.
"""

import asyncio
import logging
import os
import sys
from contextlib import AsyncExitStack

import httpx

from .auth import Auth, AuthError
from .cli_args import build_parser
from .codex import preferences
from .core import Session, Stop, ToolError, dump
from .events import Events, warn
from .local import SkillStore, local_tools
from .providers import choose_provider, responses
from .runtime import configure, connect, connect_chatgpt, select_model

__all__ = [
    "main",
    "build",
    "Events",
    "connect_chatgpt",
    "preferences",
    "choose_provider",
    "responses",
    "select_model",
]


async def prompt(message):
    if not sys.stdin.isatty():
        return (await asyncio.to_thread(sys.stdin.readline)).strip()
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    print(message, end="", file=sys.stderr, flush=True)

    def ready():
        loop.remove_reader(sys.stdin)
        future.set_result(sys.stdin.readline())

    loop.add_reader(sys.stdin, ready)
    try:
        return (await future).strip()
    finally:
        loop.remove_reader(sys.stdin)


async def build(cfg, stack, skills, warning=warn):
    from .edit import edit_tools
    from .mcp_bridge import mcp_tools
    from .shell import development_tools
    from .web import web_tools

    if cfg.get("context", {}).get("result_readback") and not cfg.get("_child"):
        tools = local_tools(cfg["workspace"], skills, readback=True)
    else:
        tools = local_tools(cfg["workspace"], skills)
    tools.extend(edit_tools(cfg))
    tools.extend(development_tools(cfg, stack))
    if cfg.get("web"):
        tools.extend(web_tools(cfg["web"]))
    external = await mcp_tools(cfg.get("mcp", {}), stack, warning)
    return tools, external


async def manage(args):
    auth = Auth()
    if args.command == "login":
        warn("Continue with ChatGPT. Eligible requests use your ChatGPT plan or credits.")
        await auth.login(open_browser=not args.no_browser, new=args.new, account=args.account)
        warn("Manage plan usage in ChatGPT settings.")
    elif args.command == "models":
        from .commands import models
        from .config import requested_provider, route_config

        cfg = route_config(args)
        name = requested_provider(args, cfg)
        if name not in (None, "chatgpt", "codex") and (args.provider or not cfg["standalone"]):
            from .provider_admin import list_models

            print(dump(await list_models(cfg, name)))
            return 0
        if cfg["standalone"] or name == "codex":
            print(dump([dict(route=route, source=source) for route, source in models(cfg)]))
            return 0
        async with AsyncExitStack() as stack:
            model = await connect_chatgpt(stack, auth)
            rows = await model.models()
        print(
            dump([{"slug": r["slug"], "display_name": r.get("display_name", r["slug"])} for r in rows])
        )
        return 0
    elif args.action == "logout":
        await auth.logout()
    print(dump(auth.status()))
    return 0


def verifier_for(cfg, external):
    if cfg["skill"] != "release-check":
        return None
    if not any(t.name == "mcp__inventory__get_version" for t in external):
        raise ValueError("inventory.get_version is required")
    web = cfg.get("web", {})
    if web.get("_hosted"):
        raise ValueError("release-check requires original HTML, not hosted page summaries")
    if not web or not os.getenv(web.get("api_key_env", "BRAVE_SEARCH_API_KEY")):
        raise ValueError("Search credentials required")
    from .release import Release

    return Release(cfg["zone"])


async def open_session(cfg, stack, skills, model, events, approve, warning=warn):
    """Both terminal frontends own one lifetime for tools, hooks and the model."""
    from .hooks import install
    from .project import Project

    cfg["_project"] = Project(cfg)
    await install(cfg, stack, warning)
    tools, external = await build(cfg, stack, skills, warning)
    session = Session(
        cfg,
        model,
        tools,
        skills,
        events,
        approve,
        external=external,
        verifier=verifier_for(cfg, external),
    )
    stack.push_async_callback(session.memory.close)
    stack.push_async_callback(session.project.learning.close)
    return session


async def interact(session, args):
    """A provider change closes the old stack and starts with fresh history and tools."""
    cfg = session.cfg
    memory = session.memory
    memory.restore()
    session.project.learning.start(session)
    while True:
        text = args.text if args.command == "run" else await prompt("yoke> ")
        if args.command == "chat" and (not text or text == "/exit"):
            return 0
        if args.command == "chat" and text.startswith("/"):
            match text.split():
                case ["/memory", *values]:
                    from types import SimpleNamespace

                    from .workflow_commands import manage as workflow

                    try:
                        await workflow(SimpleNamespace(session=session, note=print), "memory", values)
                    except (ValueError, OSError) as exc:
                        warn(str(exc))
                case ["/task", *values]:
                    from .tasks import command

                    try:
                        print(command(session, values))
                    except ValueError as exc:
                        warn(str(exc))
                case ["/context"]:
                    print(dump(memory.stats()))
                case ["/compact"]:
                    changed = await memory.compact()
                    if changed:
                        memory.save()
                    print(dump(dict(compacted=changed, **memory.stats())))
                case ["/tools"]:
                    print(dump(list(await session.catalog())))
                case ["/skills"]:
                    print(dump(session.skills.index()))
                case ["/mcp"]:
                    print(dump([tool.name for tool in session.external]))
                case ["/effort", *values] if len(values) <= 1:
                    from .effort import set_effort

                    if values:
                        set_effort(session, values[0])
                    print(cfg.get("model_reasoning_effort") or "default")
                case ["/model"]:
                    print(dump(dict(provider=cfg["provider"], model=cfg["model"])))
                case ["/model", provider, *rest] if len(rest) <= 1:
                    if cfg["session"] or session.unresolved:
                        warn("Cannot switch a saved session or one with unresolved actions.")
                        continue
                    args.provider, args.model = provider, next(iter(rest), None)
                    warn("Switching provider with fresh history.")
                    return None
                case _:
                    warn(
                        "/model [provider [model]], /effort [level], /tools, /mcp, /skills, /context, /compact, /exit"
                    )
            continue
        code, _ = await session.turn(text)
        memory.save()
        if args.command == "run" or code == 130:
            return code


async def start(args):
    if args.command == "provider":
        from .provider_admin import check_api, configure_provider

        if args.action == "check":
            if args.params:
                raise ValueError("yoke provider check [--provider NAME] [--model MODEL] [--effort low]")
            cfg, _, _ = configure(args, Auth(), warn)
            print(await check_api(cfg))
        else:
            if args.provider or args.model or args.effort:
                raise ValueError("仅 check 支持这些选项，请查看 yoke provider --help")
            print("已保存服务商", configure_provider([args.action, *args.params]))
        return 0
    if args.command in ("login", "auth", "models"):
        return await manage(args)

    if (
        args.command == "chat"
        and not args.plain
        and not args.json
        and sys.stdin.isatty()
        and sys.stdout.isatty()
        and os.environ.get("TERM") != "dumb"
    ):
        from .terminal import launch

        return await launch(args)

    async def approve(tool, params, resource):
        if args.json or not sys.stdin.isatty():
            return False
        note = " (may send screenshot to model)" if tool.effect in ("screen", "input") else ""
        if tool.name == "mcp__computer-use__hotkey":
            note += " (may request macOS Automation permission)"
        return await prompt(f"{tool.name}{note} {dump(params)} {dump(resource)} [y/N] ") == "y"

    while True:
        auth = Auth()
        cfg, status, prefs = configure(args, auth, warn)
        cfg["_desktop_noninteractive"] = args.json or not sys.stdin.isatty()
        skills = SkillStore.from_config(cfg, warn)
        if args.command == "doctor":
            from .imports import desktop_mcp
            from .shell import shell_tool

            backend = "computer-use MCP" if desktop_mcp(cfg) else None
            if args.request_ax:
                warn("请为 Cua Driver 授予设备控制和录屏权限，Yoke 不再申请终端 AX 权限。")
            print(
                dump(
                    dict(
                        provider=cfg["provider"],
                        model=cfg["model"] or prefs.get("model"),
                        effort=cfg.get("model_reasoning_effort") or "default",
                        chatgpt=status.get("plan_enabled", False),
                        timezone=str(cfg["zone"]),
                        skills=list(skills.index()),
                        mcp=[k for k, v in cfg.get("mcp", {}).items() if v.get("enabled", True)],
                        disabled_mcp=[
                            k for k, v in cfg.get("mcp", {}).items() if not v.get("enabled", True)
                        ],
                        search=cfg.get("web", {}).get("provider"),
                        computer=backend,
                        standalone=cfg["standalone"],
                        shell="macOS Seatbelt" if shell_tool(cfg["workspace"]) else None,
                    )
                )
            )
            return 0
        if args.command == "skills":
            print(dump(skills.index()))
            return 0
        async with AsyncExitStack() as stack:
            if args.command == "tools":
                tools, external = await build(cfg, stack, skills)
                for t in [*tools, *external]:
                    print(t.name, t.source, t.effect)
                if cfg.get("agents", {}).get("enabled", True):
                    print("parallel_agents builtin network")
                print("clock_now builtin read")
                return 0
            model = await connect(stack, cfg, auth, status, prefs)
            session = await open_session(cfg, stack, skills, model, Events(args.json), approve)
            code = await interact(session, args)
            if code is not None:
                return code


def main():
    logging.getLogger("mcp").addHandler(logging.NullHandler())
    logging.getLogger("mcp").propagate = False
    parser = build_parser()
    try:
        argv = sys.argv[1:] or ["chat"]
        if argv[0] in ("--config", "--standalone", "--effort", "--provider", "--model"):
            argv = ["chat", *argv]
        return asyncio.run(start(parser.parse_args(argv)))
    except KeyboardInterrupt:
        return 130
    except Stop as stop:
        warn(stop.reason)
        return stop.code
    except httpx.HTTPError:
        warn("无法连接服务，请检查地址与网络")
        return 4
    except (ValueError, KeyError, ToolError, OSError, TypeError, AuthError) as exc:
        warn("Configuration or I/O error: " + str(exc))
        return 2
