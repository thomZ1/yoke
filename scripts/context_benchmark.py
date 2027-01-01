"""Offline SDK wire-size experiment. Run python -B scripts/context_benchmark.py.

A scripted responder knows one relevant build tool and asks for it only when
absent. This measures actual HTTP payload bytes, not model accuracy, cost or speed.
"""

import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import httpx
from openai import AsyncOpenAI

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yoke.core import Session, Tool, schema  # noqa: E402
from yoke.protocol import discovered, functions  # noqa: E402
from yoke.providers import responses  # noqa: E402

TARGET = "mcp__build__quartz"
QUESTION = "Check the Quartz build for project Yoke on branch dev."


async def measure(count, history_chars, strategy):
    sizes, events = [], []
    run = AsyncMock(return_value={"build": "ORCHID-42"})
    names = [TARGET] + [f"mcp__build__check_{n:02d}" for n in range(1, count)]
    tools = [
        Tool(
            name,
            "Check build details by project and branch",
            schema(project=str, branch=str),
            "read",
            run,
            source="mcp:build",
        )
        for name in names
    ]

    def respond(req):
        sizes.append(len(req.content))
        payload = json.loads(req.content)
        history, specs = payload["input"], payload["tools"]
        visible = {i["name"] for i in (*functions(specs), *discovered(history))}
        if run.await_count:
            assert history[-1]["call_id"] == "work" and "ORCHID-42" in history[-1]["output"]
            item = dict(
                type="message",
                role="assistant",
                phase="final_answer",
                content=[dict(type="output_text", text="ORCHID-42", annotations=[])],
            )
        elif TARGET in visible:
            item = dict(
                type="function_call",
                name=TARGET,
                call_id="work",
                arguments=json.dumps(dict(project="Yoke", branch="dev")),
            )
        elif "search_tools" in visible:
            item = dict(
                type="function_call",
                name="search_tools",
                call_id="find",
                arguments=json.dumps(dict(query="quartz")),
            )
        else:
            assert any(s["type"] == "tool_search" for s in specs)
            item = dict(
                type="tool_search_call",
                execution="client",
                call_id="find",
                arguments=dict(query="quartz"),
            )
        return httpx.Response(
            200,
            json=dict(
                id="resp",
                object="response",
                model="gpt-5.4",
                created_at=1,
                status="completed",
                output=[dict(item, id="item_" + str(len(sizes)), status="completed")],
            ),
        )

    context = dict(
        tool_search={"direct": "off", "preselect": "native"}.get(strategy, strategy),
        tool_preselect=3 if strategy == "preselect" else 0,
    )
    cfg = dict(
        model="gpt-5.4", provider="openai", context=context, workspace=Path("/benchmark"), zone=UTC
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond), trust_env=False) as client:
        sdk = AsyncOpenAI(
            api_key="fixture", base_url="https://mock.invalid/v1", http_client=client, max_retries=0
        )
        session = Session(
            cfg,
            responses(sdk, cfg["model"]),
            [],
            Mock(index=lambda: {}),
            lambda event, **kv: events.append(event),
            AsyncMock(return_value=True),
            external=tools,
            now=lambda: datetime(2026, 1, 1, tzinfo=UTC),
        )
        if history_chars:
            session.history.extend(
                [dict(role="user", content="Prior"), dict(role="assistant", content="x" * history_chars)]
            )
        assert await session.turn(QUESTION) == (0, "ORCHID-42")
    run.assert_awaited_once_with(project="Yoke", branch="dev")
    searches = events.count("tools.search")
    assert searches == int(count >= 30 and strategy in ("native", "portable")), (
        count,
        strategy,
        sizes,
        events,
    )
    assert len(sizes) == searches + 2
    return dict(
        tools=count,
        history_chars=history_chars,
        strategy=strategy,
        requests=len(sizes),
        searches=searches,
        executions=run.await_count,
        first_bytes=sizes[0],
        total_bytes=sum(sizes),
    )


async def main():
    rows = [
        await measure(n, history, strategy)
        for n in (20, 70)
        for history in (0, 50_000)
        for strategy in ("direct", "portable", "native", "preselect")
    ]
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
