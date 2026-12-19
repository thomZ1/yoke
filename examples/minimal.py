"""Offline tour through the real loop. Replace only model() to try another provider."""

import asyncio
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from yoke.core import Session
from yoke.local import SkillStore
from yoke.tools import Tool, schema


async def inventory(project):
    return {"version": {"Orchid": "1.4.2"}[project]}


async def model(history, specs):
    """A scripted decision makes the two requests easy to inspect without an API key."""
    last = history[-1]
    if last.get("role") == "user":
        assert any(tool["name"] == "inventory" for tool in specs)
        return [
            dict(
                type="function_call",
                call_id="demo",
                name="inventory",
                arguments=json.dumps({"project": last["content"]}),
            )
        ]
    result = json.loads(last["output"])
    return [dict(type="message", content=[dict(type="output_text", text=result["version"])])]


async def main():
    config = dict(workspace=Path.cwd(), zone=ZoneInfo("Asia/Shanghai"))
    read = Tool("inventory", "Look up a project version", schema(project=str), "read", inventory)

    async def deny(*args):
        return False

    session = Session(
        config, model, [read], SkillStore([], print), lambda event, **data: print(event, data), deny
    )
    outcome = await session.turn("Orchid")
    assert outcome == (0, "1.4.2")


if __name__ == "__main__":
    asyncio.run(main())
