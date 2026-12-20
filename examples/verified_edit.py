"""Run a real Yoke turn and check the file independently. Offline unless --live."""

import argparse
import asyncio
import json
import secrets
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from yoke.core import Session
from yoke.edit import edit_tools
from yoke.local import SkillStore, local_tools

TASK = "先读取 app.ini，再用 edit_file 把 port=8000 改为 port=9000。保留其余字节。若被拒绝立即停止。"


async def scripted(history, specs):
    """Stand in for the model only. Tool results come from the actual filesystem."""
    last = history[-1]
    args = {"path": "app.ini"}
    if last.get("role") == "user":
        name = "read_file"
    elif last.get("call_id") == "read_file":
        name = "edit_file"
        old = json.loads(last["output"])["text"].splitlines()[0]
        args.update(old=old, new="port=9000")
    else:
        return [dict(type="message", content=[dict(type="output_text", text="请检查文件。")])]
    return [dict(type="function_call", call_id=name, name=name, arguments=json.dumps(args))]


async def run(root, model, deny):
    target = root / "app.ini"
    original = f"port=8000\nmarker={secrets.token_hex(4)}\n".encode()
    target.write_bytes(original)
    expected = original.replace(b"port=8000", b"port=9000")
    completed = []
    decisions = []

    def trace(event, **data):
        if event == "model.request":
            print("模型请求", data["step"])
        elif event == "tool.end":
            print("工具", data["name"], data["status"])
            if data["status"] == "ok":
                completed.append(data["name"])

    async def approve(tool, args, preview):
        print(preview["diff"])
        allowed = not deny and tool.name == "edit_file" and args["path"] == target.name
        decisions.append(allowed)
        print("批准" if allowed else "拒绝")
        return allowed

    cfg = dict(workspace=root, zone=ZoneInfo("UTC"), max_steps=6, turn_seconds=120)
    skills = SkillStore([], print)
    tools = local_tools(root, skills) + edit_tools(cfg)
    tools = [tool for tool in tools if tool.name in ("read_file", "edit_file")]
    session = Session(cfg, model, tools, skills, trace, approve)
    code, _ = await session.turn(TASK)

    # A model can claim success without changing anything. Judge the saved bytes.
    if list(root.iterdir()) != [target] or not target.is_file() or target.is_symlink():
        return False
    if deny:
        return decisions == [False] and completed == ["read_file"] and target.read_bytes() == original
    return (
        code == 0
        and completed[:2] == ["read_file", "edit_file"]
        and decisions == [True]
        and target.read_bytes() == expected
    )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deny", action="store_true", help="reject the edit and verify no change")
    parser.add_argument("--live", action="store_true", help="use your configured API, may incur charges")
    args = parser.parse_args()
    async with AsyncExitStack() as stack:
        model = scripted
        if args.live:
            from yoke.providers import api_model
            from yoke.runtime import configuration

            cfg = configuration()
            name = cfg.get("provider")
            opts = cfg.get("providers", {}).get(name, {})
            if name in ("chatgpt", "codex") or not opts.get("model"):
                parser.error("--live requires an API provider with a configured model")
            cfg.update(
                model=opts["model"],
                model_reasoning_effort=opts.get(
                    "model_reasoning_effort", cfg.get("model_reasoning_effort")
                ),
            )
            print("API", name, cfg["model"], cfg["model_reasoning_effort"] or "default")
            model = await api_model(stack, cfg)
        else:
            print("离线演示 · 模型决策由脚本提供")
        with TemporaryDirectory() as tmp:
            passed = await run(Path(tmp), model, args.deny)
    print("PASS" if passed else "FAIL", "拒绝后保持原样" if args.deny else "只修改端口并保留随机标记")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
