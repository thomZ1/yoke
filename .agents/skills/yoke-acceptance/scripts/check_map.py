"""Read-only inventory of Yoke's statically named commands and built-in tools."""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
FACTORIES = {("edit", "writer"): "", ("agents", "_ParallelTool"): ""}
# The `yoke` subcommand parser moved from cli.py to cli_args.py; both are
# checked under the historical "cli" rules so this inventory keeps covering
# `yoke run`, `yoke chat`, etc. after that split.
CLI_STEMS = {"cli", "cli_args"}


def inventory(root=ROOT):
    names = set()
    for path in (root / "yoke").glob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if path.stem == "commands" and isinstance(node, ast.Assign):
                if getattr(node.targets[0], "id", "") in ("COMMANDS", "ALIASES"):
                    names.update("/" + key for key in ast.literal_eval(node.value))
            if path.stem in CLI_STEMS and isinstance(node, ast.For):
                if isinstance(node.iter, ast.Tuple) and any(
                    isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "add_parser"
                    for n in ast.walk(node)
                ):
                    names.update("yoke " + key for key in ast.literal_eval(node.iter))
            if not isinstance(node, ast.Call) or not node.args:
                continue
            arg = node.args[0]
            if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
                continue
            if path.stem in CLI_STEMS and getattr(node.func, "attr", "") == "add_parser":
                names.add("yoke " + arg.value)
            factory = getattr(node.func, "id", "")
            prefix = "" if factory == "Tool" else FACTORIES.get((path.stem, factory))
            if prefix is not None:
                names.add(prefix + arg.value)
    return names


def missing(names, document):
    # Keep historical notes from masking a missing entry in the live catalogue.
    current = document.split("## 排障与缺口", 1)[0]
    covered = {code.split(" ")[0] for code in re.findall(r"`([^`\n]+)`", current)}
    return sorted(
        name
        for name in names
        if name not in covered
        and not (name.startswith("yoke ") and re.search(r"`" + re.escape(name) + r"(?= |`)", current))
    )


if __name__ == "__main__":
    names = inventory()
    absent = missing(names, (ROOT / "docs/feature-map.md").read_text())
    print(f"静态入口 {len(names)} 个，地图未收录 {len(absent)} 个。仍需实测 UI、动态 MCP 与行为。")
    if absent:
        print(*absent, sep="\n")
        raise SystemExit(1)
