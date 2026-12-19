"""Boundary checks using real stdio and HTTP, synthetic credentials only."""

import json
import sys
import threading
from contextlib import AsyncExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session
from yoke.imports import apply_imports
from yoke.local import SkillStore
from yoke.mcp_bridge import mcp_tools


@pytest.fixture
def codex(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / ".codex"
    root.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(root))
    return root


@pytest.mark.parametrize(
    "allowlist, expected",
    [(["blue"], {"blue": "demo"}), ([], {}), (None, {"blue": "demo", "red": "demo"})],
)
def test_filter_skills(codex, allowlist, expected):
    for name in ("blue", "red", "disabled"):
        folder = codex / "skills" / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: demo\n---\nBody")
    (codex / "config.toml").write_text(
        f'[[skills.config]]\npath = "{codex}/skills/disabled/SKILL.md"\nenabled = false'
    )
    imports = dict(enabled=True, import_skills=True)
    if allowlist is not None:
        imports["skill_allowlist"] = allowlist
    cfg = dict(imports={"codex": imports})
    apply_imports(cfg, pytest.fail)
    roots = [Path(p).expanduser() for p in cfg["skill_roots"]]
    store = SkillStore(roots, pytest.fail, cfg.get("_skill_filters"))
    assert store.index() == expected


def test_duplicate_imports_disabled(codex):
    for root in (codex, codex.parent / ".agents"):
        skill = root / "skills" / "blue"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("---\nname: blue\ndescription: demo\n---\nBody")
    cfg = {"imports": {"codex": dict(enabled=True, import_skills=True, skill_allowlist=["blue"])}}
    apply_imports(cfg, pytest.fail)
    warnings = []
    roots = [Path(p).expanduser() for p in cfg["skill_roots"]]
    store = SkillStore(roots, warnings.append, cfg["_skill_filters"])
    assert not store.index() and "Duplicate" in warnings[0]


async def test_select_import_and_stdio(codex, monkeypatch):
    script = codex / "server.py"
    script.write_text("""
import os
from mcp.server.fastmcp import FastMCP
server = FastMCP("test")
@server.tool()
def inspect_env() -> str:
    return "/".join([os.path.basename(os.getcwd()), os.getenv("MARKER"), os.getenv("CONSTANT"),
                     os.getenv("OTHER", "absent")])
server.run()
""")
    monkeypatch.setenv("MARKER", "from-parent")
    monkeypatch.setenv("OTHER", "unmentioned")
    (codex / "config.toml").write_text(f"""
[mcp_servers.local]
command = "{sys.executable}"
args = ["server.py"]
cwd = "{codex}"
env_vars = ["MARKER"]
env = {{ CONSTANT = "literal" }}
enabled_tools = ["inspect_env", "excluded"]
disabled_tools = ["excluded"]

[mcp_servers.hidden]
enabled = false
command = "/never"

[mcp_servers.skipped]
command = "/never"
""")
    imports = dict(enabled=True, import_mcp=True, mcp_allowlist=["local", "hidden"])
    policy = dict(tools=["inspect_env", "excluded", "extra"], read_only=["inspect_env"])
    cfg = dict(imports={"codex": imports}, mcp={"local": policy, "hidden": policy})
    warnings = []
    apply_imports(cfg, warnings.append)
    assert len(warnings) == 1 and "disabled" in warnings[0]
    assert list(cfg["mcp"]) == ["local"]
    assert cfg["mcp"]["local"]["tools"] == ["inspect_env"]
    async with AsyncExitStack() as stack:
        (tool,) = await mcp_tools(cfg["mcp"], stack, pytest.fail)
        assert tool.effect == "read"
        data = await tool.handler()
        assert data["content"][0]["text"] == ".codex/from-parent/literal/absent"


def test_import_never_grants_permissions(codex):
    (codex / "config.toml").write_text("""
[mcp_servers.local]
command = "/never"
tools = ["write"]
read_only = ["write"]
enabled_tools = ["write"]
""")
    cfg = dict(imports={"codex": dict(enabled=True, import_mcp=True, mcp_allowlist=["local"])})
    warnings = []
    apply_imports(cfg, warnings.append)
    assert not cfg["mcp"] and "no locally approved" in warnings[0]


@pytest.fixture
def endpoint():
    trace = []

    class Peer(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            trace.append((req, self.headers.get("Authorization"), self.path))
            method = req["method"]
            if method == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            if method == "initialize":
                result = dict(
                    protocolVersion=req["params"]["protocolVersion"],
                    capabilities={"tools": {}},
                    serverInfo={"name": "lab", "version": "1"},
                )
            elif method == "tools/list":
                result = {
                    "tools": [
                        dict(name=n, inputSchema={"type": "object"})
                        for n in ("view", "submit", "blocked")
                    ]
                }
            else:
                result = {"content": [dict(type="text", text="ok")]}
            body = json.dumps(dict(jsonrpc="2.0", id=req["id"], result=result)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Peer) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/mcp", trace
        finally:
            server.shutdown()
            thread.join()


async def test_streamable_http(endpoint, tmp_path, monkeypatch, caplog):
    url, trace = endpoint
    config = dict(
        url=url,
        tools=["view", "submit", "blocked"],
        read_only=["view"],
        ask=["submit"],
        bearer_token_env_var="TEST_MCP",
        required=True,
    )
    monkeypatch.delenv("TEST_MCP", raising=False)
    async with AsyncExitStack() as stack:
        with pytest.raises(ValueError, match="bearer token"):
            await mcp_tools({"remote": config}, stack, pytest.fail)
        assert not trace

        monkeypatch.setenv("TEST_MCP", "fake-token")
        tools = await mcp_tools({"remote": config}, stack, pytest.fail)
        assert [tool.effect for tool in tools] == ["read", "input", "unknown"]
        events = Mock()
        approve = AsyncMock(side_effect=[False, True])
        model = AsyncMock()
        session = Session(
            dict(workspace=tmp_path, zone=ZoneInfo("UTC")),
            model,
            [],
            SkillStore([], pytest.fail),
            events,
            approve,
            external=tools,
        )
        for i, (name, status) in enumerate([("view", 0), ("blocked", 3), ("submit", 3), ("submit", 0)]):
            model.side_effect = [
                [
                    dict(
                        type="function_call",
                        name="mcp__remote__" + name,
                        arguments="{}",
                        call_id=f"test_{i}",
                    )
                ],
                [dict(type="message", content=[dict(type="output_text", text="ok")])],
            ]
            assert (await session.turn(name))[0] == status
        assert approve.await_count == 2
        assert "fake-token" not in str(events.call_args_list) + caplog.text
    assert [rq["params"]["name"] for rq, _, _ in trace if rq["method"] == "tools/call"] == [
        "view",
        "submit",
    ]
    assert all(auth == "Bearer fake-token" and path == "/mcp" for _, auth, path in trace)


@pytest.mark.parametrize(
    "extra",
    [
        {"url": "http://example.invalid/mcp"},
        {"url": "https://user:secret@example.invalid"},
        {"url": "https://example.invalid/mcp?token=secret"},
        {"url": "https://example.invalid/mcp", "command": "/never"},
        {"command": "/never", "ask": ["x"], "read_only": ["x"]},
    ],
)
async def test_invalid_transport_and_policy(extra):
    async with AsyncExitStack() as stack:
        with pytest.raises(ValueError) as exc:
            await mcp_tools({"bad": dict(extra, tools=["x"], required=True)}, stack, pytest.fail)
        assert "secret" not in str(exc.value)
