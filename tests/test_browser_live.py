"""Opt-in browser acceptance with real Playwright MCP and a local-only test page."""

import asyncio
import json
import os
import re
import secrets
import shutil
from contextlib import AsyncExitStack
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session
from yoke.mcp_bridge import mcp_tools


@pytest.mark.skipif(not os.getenv("YOKE_PLAYWRIGHT_MCP"), reason="requires Playwright MCP and Chrome")
async def test_browser_observe_click_and_verify(tmp_path):
    marker = secrets.token_hex(8)
    page = f"<button onclick=\"this.textContent='done-{marker}'\">start-{marker}</button>"

    async def serve(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n" + page.encode()
        )
        await writer.drain()
        writer.close()

    async with AsyncExitStack() as stack:
        server = await stack.enter_async_context(await asyncio.start_server(serve, "127.0.0.1", 0))
        origin = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        names = ["browser_navigate", "browser_click", "browser_snapshot"]
        args = [
            os.environ["YOKE_PLAYWRIGHT_MCP"],
            "--headless",
            "--browser",
            "chrome",
            "--isolated",
            "--allowed-origins",
            origin,
            "--output-dir",
            str(tmp_path),
        ]
        browser = dict(
            command=shutil.which("node"),
            args=args,
            required=True,
            cwd=str(tmp_path),
            tools=names,
            ask=names,
        )
        tools = await mcp_tools({"browser": browser}, stack, pytest.fail)
        assert len(tools) == 3
        sequence = [names[0], names[2], names[1], names[2]]
        approvals = []

        async def approve(tool, args, resource):
            approvals.append(tool.name)
            return tool.effect == "input" and args.get("url", origin) == origin

        async def model(history, specs):
            step = len(approvals)
            if step == 0:
                args = {"url": origin}
            else:
                result = json.loads(history[-1]["output"])
                assert result["ok"]
                view = "\n".join(x["text"] for x in result["content"])
                if step == 2:
                    assert "start-" + marker in view
                    ref = re.search(r"\[ref=(\w+)\]", view)[1]
                    args = {"target": ref, "element": "temporary button"}
                elif step in (1, 3):
                    args = {}
                else:
                    return [dict(type="message", content=[dict(type="output_text", text=view)])]
            return [
                dict(
                    type="function_call",
                    call_id=str(step),
                    name="mcp__browser__" + sequence[step],
                    arguments=json.dumps(args),
                )
            ]

        session = Session(
            dict(workspace=tmp_path, zone=ZoneInfo("UTC"), tool_seconds=35),
            model,
            [],
            Mock(index=lambda: {}),
            Mock(),
            approve,
            external=tools,
        )
        code, answer = await session.turn("click in the test page")
        assert code == 0 and "done-" + marker in answer, (code, answer, approvals, session.history[-1])
        assert approvals == ["mcp__browser__" + name for name in sequence]
