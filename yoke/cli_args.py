"""Argument parser definition for the `yoke` command line, kept separate from dispatch."""

import argparse
from pathlib import Path


def build_parser():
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
            sub.add_argument("--request-ax", action="store_true", help=argparse.SUPPRESS)
        if name == "chat":
            sub.add_argument("--plain", action="store_true", help="Use the line interface")
        if name in ("chat", "run"):
            sub.add_argument("--session")
            sub.add_argument("--mode", choices=("build", "plan"))
            sub.add_argument("--sandbox", choices=("workspace", "read-only", "strict"))
        sub.add_argument("--model")
        sub.add_argument("--effort", help="Reasoning effort, default omits the parameter")
        sub.add_argument("--desktop", help=argparse.SUPPRESS)
        sub.add_argument("--skill")
        sub.add_argument("--json", action="store_true")
        if name == "run":
            sub.add_argument("text")
        if name in ("skills", "tools"):
            sub.add_argument("action", choices=["list"])
    return parser
