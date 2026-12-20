import asyncio
import os
from types import SimpleNamespace

import pytest

from yoke import sandbox
from yoke.network import network_tool
from yoke.policy import Policy
from yoke.tools import ToolError


def test_exact_permissions(tmp_path):
    tool = network_tool(tmp_path, 10, dict(allowed_domains=["example.com"], localhost_ports=[8000]))
    tool.prepare("pwd", "https://example.com/foo")
    for url in [
        "http://example.com",
        "https://example.com:8443",
        "https://x.example.com",
        "https://a@example.com",
        "http://127.0.0.1:8001",
        "http://localhost:8000",
    ]:
        with pytest.raises(ToolError):
            tool.prepare("pwd", url)
    shell = SimpleNamespace(name="shell", source="builtin", effect="write")
    for level in ["always", "on-request", "auto"]:
        policy = Policy(SimpleNamespace(cfg={"shell": {"approval": level}}))
        assert policy.needs_approval(shell, dict(command="git diff")) == (level == "always")
        assert policy.needs_approval(shell, dict(command="pytest -q")) == (level != "auto")
        assert policy.needs_approval(shell, dict(command="pytest -q && pwd"))
        assert policy.needs_approval(tool, dict(command="git diff"))
        policy.set_mode("plan")
        assert not policy.allows(tool)


@pytest.mark.skipif(
    not sandbox.available() or os.getenv("YOKE_SHELL_TEST") != "1", reason="requires local Seatbelt"
)
async def test_response_only(tmp_path):
    requests = []

    async def origin(reader, writer):
        header = await reader.readuntil(b"\r\n\r\n")
        requests.append(header.splitlines()[0])
        writer.write(
            b"HTTP/1.0 200 OK\r\n\r\nproject-ok"
            if b"GET /ok " in header
            else b"HTTP/1.0 302 Found\r\nLocation: /ok\r\n\r\n"
        )
        await writer.drain()
        writer.close()

    async with await asyncio.start_server(origin, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        tool = network_tool(tmp_path, 10, dict(localhost_ports=[port]))
        result = await tool.handler(f'curl -fsS "$YOKE_URL" && ! curl -fsS {base}/direct', base + "/ok")
        assert result["exit_code"] == 0 and result["stdout"] == "project-ok", result
        with pytest.raises(ToolError):
            await tool.handler("pwd", base + "/redirect")
        assert requests == [b"GET /ok HTTP/1.1", b"GET /redirect HTTP/1.1"]


async def test_public_domain_rejects_reserved_address(tmp_path, monkeypatch):
    import socket

    monkeypatch.setattr(
        socket, "getaddrinfo", lambda *a, **kw: [(None, None, None, None, ("198.18.1.1", 443))]
    )
    tool = network_tool(tmp_path, 10, dict(allowed_domains=["example.com"]))
    with pytest.raises(ToolError, match="Non-public"):
        await tool.handler("pwd", "https://example.com/")


async def test_registered_developer_tools(tmp_path):
    from contextlib import AsyncExitStack

    from yoke.shell import development_tools

    async with AsyncExitStack() as stack:
        cfg = dict(workspace=tmp_path)
        tools = development_tools(cfg, stack)
        if not sandbox.available():
            assert not tools
            return
        policy = Policy(SimpleNamespace(cfg=cfg, tools=tools, external=[]))
        assert {t.name for t in policy.visible_tools()} == {
            "shell",
            "shell_network",
            "pip_install",
            "process_start",
            "process_serve",
            "process_list",
            "process_logs",
            "process_wait",
            "process_poll",
            "process_write",
            "process_stop",
        }
        assert {t.name for t in tools if t.effect == "read"} == {
            "process_list",
            "process_logs",
            "process_wait",
        }
        policy.set_mode("plan")
        assert not policy.visible_tools()
        policy.set_mode("build")
        policy.set_sandbox("read-only")
        assert not policy.visible_tools()
        policy.set_sandbox("workspace")
        policy.toggle_plugin("shell")
        assert not policy.visible_tools()
