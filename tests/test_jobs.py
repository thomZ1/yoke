import asyncio
import os
from contextlib import AsyncExitStack
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import urlsplit

import httpx
import pytest

from yoke import commands, runner, sandbox
from yoke.tools import ToolError


@pytest.mark.skipif(
    not sandbox.available() or os.getenv("YOKE_SHELL_TEST") != "1", reason="requires local Seatbelt"
)
async def test_job_listener(tmp_path):
    (tmp_path / "main.py").write_text("""import socket
def application(environ, start):
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1",0))
        except PermissionError:
            pass
        else:
            raise AssertionError("unexpected bind permission")
    start("200 OK",[("Content-Type","text/plain")])
    return [b"example19"]
""")
    async with AsyncExitStack() as stack:
        tools = {t.name: t.handler for t in runner.process_tools(tmp_path, stack)}
        serve = tools["process_serve"]
        for args in [("main.py", 0), ("main:application", 22), ("main:application", 65536)]:
            with pytest.raises(ToolError):
                await serve(*args)
        r = await serve("main:application", 0)
        key = r["process_id"]
        url = r["url"]
        port = urlsplit(url).port
        assert url.startswith("http://127.0.0.1:")
        async with asyncio.timeout(5):
            while True:
                data = await tools["process_logs"](key)
                assert data["status"] == "running", data
                if "WSGI ready" in data["stdout"]:
                    break
                await asyncio.sleep(0.02)
        with pytest.raises(ToolError):
            await serve("main:application", port)
        async with httpx.AsyncClient(trust_env=False) as client:
            assert (await client.get(url)).text == "example19"
        await tools["process_stop"](key)
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", port)


async def test_job_ui(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "argv", lambda root, temp, command: ["/bin/sh", "-c", command])
    async with AsyncExitStack() as stack:
        tools = runner.process_tools(tmp_path, stack)
        ui = SimpleNamespace(
            session=SimpleNamespace(policy=SimpleNamespace(visible_tools=lambda: tools)), note=Mock()
        )
        start = tools[0].handler
        key = (await start("echo hi; echo err >&2; exit 5"))["process_id"]
        for cmd, expected in [
            ("/jobs", key),
            ("/jobs wait " + key, "exit=5"),
            ("/jobs logs " + key, "err"),
            ("/jobs logs " + key, "hi"),
            ("/jobs stop " + key, "exited"),
            ("/jobs", "无后台任务"),
        ]:
            await commands.execute(ui, cmd)
            assert expected in ui.note.call_args.args[0]
        with pytest.raises(ValueError):
            await commands.execute(ui, "/jobs stop " + key)


async def test_tail_is_bounded_and_independent_of_poll(tmp_path, monkeypatch):
    monkeypatch.setattr(sandbox, "argv", lambda root, temp, command: ["/bin/sh", "-c", command])
    async with AsyncExitStack() as stack:
        tools = {t.name: t.handler for t in runner.process_tools(tmp_path, stack)}
        key = (await tools["process_start"]("printf '%5000sEND' x"))["process_id"]
        data = await tools["process_wait"](key)
        assert data["stdout"].endswith("END") and len(data["stdout"]) == 1400
        assert (await tools["process_logs"](key)) == data
        result = await tools["process_poll"](key)
        assert result["truncated"] and "END" not in result["stdout"]
        assert not (await tools["process_list"]())["jobs"]
