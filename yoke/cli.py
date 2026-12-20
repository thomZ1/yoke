"""CLI assembly. The model and all configured tools share one exit stack per route."""

import argparse
import asyncio
import json
import logging
import os
import shutil
import sys
import uuid
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .auth import Auth, AuthError
from .codex import preferences
from .core import Session, Stop, ToolError, dump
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


def warn(message):
    print(message, file=sys.stderr)


class Events:
    def __init__(self, machine, observer=None, warning=None):
        self.observer = observer
        self.machine = machine
        self.session = uuid.uuid4().hex
        self.seq = self.step = 0
        self.turn = None
        root = Path.home() / ".local/state/yoke"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / "events.jsonl"
        pending = set()
        if self.path.exists():
            with self.path.open() as log:
                for line in log:
                    row = json.loads(line)
                    key = (row["session_id"], row.get("call_id"))
                    if row.get("effect") in ("input", "write") and row["type"] == "tool.start":
                        pending.add(key)
                    elif row["type"] == "tool.reviewed" or (
                        row["type"] == "tool.end"
                        and row["status"] not in ("unknown_effect", "awaiting_review")
                    ):
                        pending.discard(key)
        if pending:
            (warning or warn)(f"Check {len(pending)} unresolved actions in {self.path} before retrying")

    def __call__(self, event, **data):
        if event == "turn.start":
            self.turn, self.step = uuid.uuid4().hex, 0
        self.step = data.pop("step", self.step)
        self.seq += 1
        row = dict(
            type=event,
            seq=self.seq,
            session_id=self.session,
            turn_id=self.turn,
            step=self.step,
            at=datetime.now(timezone.utc).isoformat(),
            **data,
        )
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as log:
            print(dump({k: v for k, v in row.items() if k != "answer"}), file=log, flush=True)
            if event in ("tool.start", "tool.end", "tool.reviewed"):
                os.fsync(log.fileno())
        if self.observer:
            self.observer(row)
        elif self.machine:
            print(dump(row), flush=True)
        elif event == "turn.end":
            print(data["answer"])
        elif event == "tool.request":
            warn("→ " + data["name"])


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
    from .hooks import install
    from .mcp_bridge import mcp_tools
    from .project import Project
    from .shell import development_tools
    from .web import web_tools

    tools = local_tools(cfg["workspace"], skills)
    tools.extend(edit_tools(cfg))
    if cfg.get("_interactive") or cfg.get("_run_session"):
        cfg["_project"] = Project(cfg)
        await install(cfg, stack, warning)
    tools.extend(development_tools(cfg, stack))
    if cfg.get("web"):
        tools.extend(web_tools(cfg["web"]))
    profile = cfg.get("profile")
    if cfg.get("computer", {}).get("enabled") and not profile:
        if cfg["computer"].get("native"):
            from .mac_documents import document_tools
            from .mac_native import native_tools

            tools.extend(document_tools(cfg))
            cfg["_grants"] = set()
            tools.extend(native_tools(cfg["computer"], cfg.get("vision", False), cfg["_grants"]))
        else:
            from .macos import app_tools, ax_tools, computer_tools

            if cfg["computer"].get("local_apps", cfg.get("standalone", False)):
                tools.extend(app_tools())
                tools.extend(ax_tools())
            if cfg["provider"] != "codex" and cfg.get("vision", False):
                tools.extend(computer_tools(cfg["computer"]))
    if profile:
        if profile not in cfg.get("desktop", {}):
            raise ValueError(
                f"Unknown desktop profile {profile!r}. For macOS use [computer] native=true."
            )
        from .desktop import desktop_tools

        if not cfg.get("vision", False):
            raise ValueError("Set vision=true for an image-capable model")
        tools += desktop_tools(dict(cfg["desktop"][profile], _stack=stack))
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
        from .runtime import route_config

        cfg = route_config(args)
        name = args.provider or cfg.get("provider") or cfg.get("default_provider")
        if name not in (None, "chatgpt", "codex") and (args.provider or not cfg["standalone"]):
            from .provider_admin import list_models

            print(dump(await list_models(cfg, "openai" if name == "responses" else name)))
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

    return Release(cfg["zone"], bool(cfg["profile"]))


async def interact(session, args):
    """A provider change closes the old stack and starts with fresh history and tools."""
    cfg = session.cfg
    memory = session.memory
    memory.restore()
    while True:
        text = args.text if args.command == "run" else await prompt("yoke> ")
        if args.command == "chat" and (not text or text == "/exit"):
            return 0
        if args.command == "chat" and text.startswith("/"):
            match text.split():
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
        roots = cfg.get("skill_roots", ["~/.config/yoke/skills"])
        skills = SkillStore([Path(p).expanduser() for p in roots], warn, cfg.get("_skill_filters"))
        if args.command == "doctor":
            from .ax import capabilities, request_access
            from .imports import desktop_mcp
            from .shell import shell_tool

            computer = cfg.get("computer", {})
            native = computer.get("enabled") and computer.get("native")
            backend = "YokeControl2" if native else computer.get("app")
            if desktop_mcp(cfg):
                backend = "computer-use MCP"
                if args.request_ax:
                    warn("请为外部电脑控制驱动单独授权。")
            helper = None
            if native:
                from .mac_native import rpc
                from .mac_native import status as helper_status

                if args.request_ax:
                    rpc({"op": "request-ax"})
                helper = helper_status()
            elif args.request_ax and not desktop_mcp(cfg):
                request_access()
                warn(
                    "请为运行 Yoke 的终端授权。macOS 27 请查看“隐私与安全性 → 设备控制和数据访问”。授权后在同一终端重跑 yoke doctor。"
                )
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
                        helper=helper,
                        standalone=cfg["standalone"],
                        macos=capabilities() if sys.platform == "darwin" else None,
                        shell="macOS Seatbelt" if shell_tool(cfg["workspace"]) else None,
                        docker=bool(shutil.which("docker")),
                    )
                )
            )
            return 0
        if args.command == "skills":
            print(dump(skills.index()))
            return 0
        if args.skill and args.skill not in skills.index():
            raise ValueError("Skill unavailable")
        async with AsyncExitStack() as stack:
            if args.command != "tools":
                model = await connect(stack, cfg, auth, status, prefs)
                cfg["_run_session"] = True
            tools, external = await build(cfg, stack, skills)
            if args.command == "tools":
                for t in [*tools, *external]:
                    print(t.name, t.source, t.effect)
                if cfg.get("agents", {}).get("enabled", True):
                    print("parallel_agents builtin network")
                print("clock_now builtin read")
                return 0
            session = Session(
                cfg,
                model,
                tools,
                skills,
                Events(args.json),
                approve,
                external=external,
                verifier=verifier_for(cfg, external),
            )
            code = await interact(session, args)
            if code is not None:
                return code


def main():
    logging.getLogger("mcp").addHandler(logging.NullHandler())
    logging.getLogger("mcp").propagate = False
    parser = argparse.ArgumentParser(prog="yoke")
    commands = parser.add_subparsers(dest="command", required=True)
    login = commands.add_parser("login", help="Continue with ChatGPT")
    login.add_argument("--no-browser", action="store_true")
    account = login.add_mutually_exclusive_group()
    account.add_argument("--new", action="store_true")
    account.add_argument("--account", metavar="LABEL")
    commands.add_parser("auth").add_argument("action", choices=["status", "logout"])
    inventory = commands.add_parser("models", help="Query provider models or list standalone routes")
    inventory.add_argument("--provider")
    inventory.add_argument("--standalone", action="store_true")
    inventory.add_argument("--config", type=Path)
    admin = commands.add_parser(
        "provider",
        help="Manage API routes or run a two-request tool check",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""yoke provider import [NAME]
yoke provider add|edit NAME BASE_URL MODEL KEY_ENV [responses|chat_completions]
yoke provider check [--provider NAME] [--model MODEL] [--effort low]
Use an environment variable name only. The check makes two billable API requests.""",
    )
    admin.add_argument("action", choices=["import", "add", "edit", "check"])
    admin.add_argument("params", nargs="*")
    admin.add_argument("--provider")
    admin.add_argument("--model")
    admin.add_argument("--effort")
    admin.set_defaults(workspace=Path.cwd(), config=None, timezone=None, desktop=None, skill=None)
    for name in ("run", "chat", "doctor", "skills", "tools"):
        sub = commands.add_parser(name)
        sub.add_argument(
            "--config", type=Path, help="Explicit trusted TOML instead of user configuration"
        )
        sub.add_argument("--workspace", type=Path, default=Path.cwd())
        sub.add_argument("--timezone")
        sub.add_argument("--provider")
        sub.add_argument(
            "--standalone", action="store_true", help="Exclude Codex and subscription routes"
        )
        if name == "doctor":
            sub.add_argument(
                "--request-ax", action="store_true", help="Ask macOS for terminal Accessibility access"
            )
        if name == "chat":
            sub.add_argument("--plain", action="store_true", help="Use the line interface")
        if name in ("chat", "run"):
            sub.add_argument("--session")
            sub.add_argument("--mode", choices=("build", "plan"))
            sub.add_argument("--sandbox", choices=("workspace", "read-only", "strict"))
        sub.add_argument("--model")
        sub.add_argument("--effort", help="Reasoning effort, default omits the parameter")
        sub.add_argument("--desktop")
        sub.add_argument("--skill")
        sub.add_argument("--json", action="store_true")
        if name == "run":
            sub.add_argument("text")
        if name in ("skills", "tools"):
            sub.add_argument("action", choices=["list"])
    try:
        argv = sys.argv[1:] or ["chat"]
        if argv[0] in ("--standalone", "--effort", "--provider", "--model"):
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
