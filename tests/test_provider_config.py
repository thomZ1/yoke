"""User-level configuration and tool boundaries with a disposable HOME."""

from contextlib import AsyncExitStack
from types import SimpleNamespace

import pytest

from yoke import commands
from yoke.imports import configure_mcp
from yoke.local import SkillStore, ToolError, local_tools
from yoke.mcp_bridge import mcp_tools
from yoke.provider_admin import configure_provider, home


async def test_key_directory_is_private_even_in_home_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = home() / "keys"
    directory.mkdir(parents=True)
    (directory / "opaque-id").write_text("private")
    for root in (tmp_path, directory):
        read = local_tools(root, SkillStore([], pytest.fail))[0]
        with pytest.raises(ToolError, match="private"):
            await read.handler(path=str((directory / "opaque-id").relative_to(root)))


async def test_admin_refreshes_menu_without_changing_active_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    home().mkdir(parents=True, mode=0o755)
    path = home() / "config.toml"
    path.write_text('provider="lab" # retained\n[providers.lab]\nmodel="one"\n')
    session = SimpleNamespace(cfg={"provider": "lab", "providers": {"lab": {"model": "one"}}})
    ui = SimpleNamespace(
        args=SimpleNamespace(config=None, standalone=False), session=session, note=lambda s: None
    )
    await commands.execute(ui, "/provider add gateway https://example.invalid/v1 two KEY_ENV")
    assert "gateway" in dict(commands.panel(ui, "provider")[1])
    assert session.cfg["provider"] == "lab"
    assert "# retained" in path.read_text() and path.stat().st_mode & 0o077 == 0
    before = path.read_bytes()
    with pytest.raises(ValueError):
        configure_provider(
            ["edit", "gateway", "https://example.invalid/v1", "two", "sk-not-an-env-name"]
        )
    assert before == path.read_bytes()
    path.write_text("standalone=true\n")
    with pytest.raises(ValueError, match="默认配置"):
        await commands.execute(ui, "/provider import restricted")


@pytest.mark.parametrize("required", [True, False])
async def test_unavailable_mcp_dependency(required):
    cfg = {"mcp_servers": {"missing": {"command": "yoke-not-installed-for-test", "required": required}}}
    configure_mcp(cfg)
    warnings = []
    async with AsyncExitStack() as stack:
        if required:
            with pytest.raises(ValueError, match="command not found"):
                await mcp_tools(cfg["mcp"], stack, pytest.fail)
        else:
            assert not await mcp_tools(cfg["mcp"], stack, warnings.append)
            assert "command not found" in warnings[0]


def test_invalid_tool_policy_never_defaults_to_discover_all():
    with pytest.raises(ValueError, match="unsupported settings"):
        configure_mcp({"mcp_servers": {"lab": {"tools": ["echo"]}}})
    cfg = {"mcp_servers": {"lab": {"enabled_tools": []}}}
    configure_mcp(cfg)
    assert cfg["mcp"]["lab"]["enabled"] is False
