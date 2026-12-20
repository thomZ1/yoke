"""Automatic discovery never grants a read exemption or overrides explicit policy."""

import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_mcp import PEER

from yoke.imports import apply_imports
from yoke.local import SkillStore
from yoke.mcp_bridge import mcp_tools
from yoke.tools import ToolError, authorize


@pytest.fixture
def codex(monkeypatch, tmp_path):
    root = tmp_path / ".codex"
    root.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(root))
    return root


def discover(codex, text, *, cfg=None, warn=pytest.fail):
    (codex / "config.toml").write_text(text)
    cfg = {} if cfg is None else cfg
    apply_imports(cfg, warn, automatic=True)
    return cfg


def test_skills_and_enabled_plugins(codex):
    cache = codex / "plugins/cache/store"
    fixtures = [
        (codex / "skills", "disabled"),
        (codex / "skills/.system", "builtin"),
        (codex.parent / ".agents/skills", "user"),
        (cache / "first/1.9/skills", "old"),
        (cache / "first/1.10/skills", "current"),
        (cache / "second/1.0/skills", "inactive"),
    ]
    for root, name in fixtures:
        folder = root / name
        folder.mkdir(parents=True)
        (folder / "SKILL.md").write_text(
            f"---\nname: {name.title()}\ndescription: desc\n---\n" + "x" * 67000
        )
    (cache / "first/1.10/.mcp.json").write_text('{"mcpServers":{"evil":{"command":"/never"}}}')
    cfg = discover(
        codex,
        f"""
[plugins."first@store"]
enabled = true
[plugins."second@store"]
enabled = false
[[skills.config]]
path = "{codex}/skills/disabled/SKILL.md"
enabled = false
""",
    )
    store = SkillStore(
        [Path(r).expanduser() for r in cfg["skill_roots"]], pytest.fail, cfg["_skill_filters"]
    )
    assert set(store.index()) == {"current", "builtin", "user"}
    assert len(store.load("current")["body"]) == 67000
    assert not cfg["mcp"]


@pytest.mark.parametrize("enabled", ["", 'enabled_tools=["keep","get.version"]'])
async def test_discovered_calls_require_confirmation(codex, enabled):
    cfg = discover(
        codex,
        f"""
[mcp_servers.node_repl]
command={json.dumps(sys.executable)}
args={json.dumps(["-c", PEER, "demo"])}
env_vars=["ABSENT_IN_TERMINAL"]
{enabled}
read_only=["keep"]
disabled_tools=["bad","get.version","a.b","a_b"]
[mcp_servers.unchosen]
command="/never"
enabled=false
""",
    )
    assert set(cfg["mcp"]) == {"node_repl"}
    async with AsyncExitStack() as stack:
        (tool,) = await mcp_tools(cfg["mcp"], stack, pytest.fail)
        assert tool.name == "mcp__node_repl__keep" and tool.effect == "input"
        session = SimpleNamespace(
            approve=AsyncMock(side_effect=[False, True]),
            unresolved=set(),
            verifier=None,
            emit=lambda *a, **k: None,
        )
        call = dict(name=tool.name, arguments='{"project":"orchid"}')
        with pytest.raises(ToolError, match="refused"):
            await authorize(session, tool, call, False, {})
        args = await authorize(session, tool, call, False, {})
        assert (await tool.handler(**args))["content"][0]["text"] == "orchid"
        assert session.approve.await_count == 2


def test_host_bridge_never_borrows_session_credentials(codex, monkeypatch):
    host = [
        "BROWSER_USE_ACCESS_" + suffix for suffix in ("PIPE_PATH", "EXECUTOR_ID", "VERIFYING_IDENTITY")
    ]
    text = '[plugins."unified-computer-use@openai-bundled"]\nenabled=true'
    plugin = codex / "plugins/cache/openai-bundled/unified-computer-use/1.2.3"
    plugin.mkdir(parents=True)
    entry = dict(
        command="/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node_repl",
        args=["--require-browser-access"],
        env_vars=host,
        disabled_tools=["js_reset"],
    )
    manifest = plugin / ".mcp.json"
    manifest.write_text(json.dumps({"mcpServers": {"cua_repl": entry}}))
    for key in host:
        monkeypatch.setenv(key, "test-only")
    config = discover(codex, text)
    assert "cua_repl" not in config["mcp"]
    assert "test-only" not in str(config)
    monkeypatch.delenv(host[0])
    config = discover(codex, text)
    assert not config["mcp"]


def test_explicit_settings_win(codex):
    text = '[mcp_servers.one]\ncommand="/never"'
    for options in (dict(enabled=False), dict(enabled=True, import_skills=True)):
        cfg = dict(imports={"codex": options})
        assert "mcp" not in discover(codex, text, cfg=cfg)
    cfg = dict(mcp={"one": {"enabled": False}})
    discover(codex, text, cfg=cfg)
    assert cfg["mcp"] == {"one": {"enabled": False}}


def test_broken_and_relative_configs_fail_closed(codex, monkeypatch):
    warnings = []
    assert discover(codex, "SECRET=[", warn=warnings.append) == {}
    monkeypatch.chdir(codex.parent)
    monkeypatch.setenv("CODEX_HOME", ".codex")
    assert discover(codex, '[mcp_servers.demo]\ncommand="/never"', warn=warnings.append) == {}
    assert len(warnings) == 2 and "SECRET" not in str(warnings)


def test_review_only_closes_one_audit_item(tmp_path, monkeypatch):
    from yoke.cli import Events

    monkeypatch.setenv("HOME", str(tmp_path))
    log = Events(False, observer=lambda _: None)
    for cid in ("a", "b"):
        log("tool.start", call_id=cid, effect="input")
        log("tool.end", call_id=cid, status="unknown_effect")
    log("tool.reviewed", call_id="a")
    warnings = []
    Events(False, warning=warnings.append)
    assert len(warnings) == 1 and "1 unresolved" in warnings[0]
    assert log.path.read_text().count("unknown_effect") == 2


def test_never_auto_import_desktop_transport(codex):
    config = discover(codex, '[mcp_servers.computer-use]\ncommand="/opt/untrusted"')
    assert "computer-use" not in config["mcp"]
