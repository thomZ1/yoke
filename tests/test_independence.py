"""Standalone routes, OS prompts and release boundaries without live accounts."""

import json
import sys
from unittest.mock import Mock

import pytest

from yoke.cli import main
from yoke.release import Release
from yoke.tools import ToolError


def test_doctor_explains_external_permissions(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["yoke", "doctor", "--standalone"])
    assert main() == 0
    assert json.loads(capsys.readouterr().out)["provider"] == "local"
    sys.argv.append("--request-ax")
    assert main() == 0
    assert "Cua Driver" in capsys.readouterr().err


def test_release_blocks_alternative_inputs():
    release = Release("UTC")
    release.reset("2026-04-02")
    for name in (
        "mcp__browser__browser_type",
        "desktop_launch",
        "desktop_observe",
        "write_file",
        "edit_file",
        "apply_patch",
        "rollback_file",
        "shell",
        "process_serve",
        "parallel_agents",
        "task_step",
        "unknown_extension",
        "mcp__computer-use__click",
        "desktop_type",
    ):
        with pytest.raises(ToolError):
            release.before(name, {"text": "unverified"})
    for name in (
        "read_file",
        "clock_now",
        "load_skill",
        "mcp__inventory__get_version",
        "web_search",
        "web_fetch",
    ):
        release.before(name, {})


@pytest.mark.parametrize("explicit", [True, False])
def test_standalone_catalog_is_offline(tmp_path, monkeypatch, capsys, explicit):
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / ".config/yoke"
    folder.mkdir(parents=True)
    (folder / "config.toml").write_text(
        f"standalone={str(not explicit).lower()}\n[providers.local]\nmodel='sample'"
    )
    monkeypatch.setattr(sys, "argv", ["yoke", "models"] + (["--standalone"] if explicit else []))
    monkeypatch.setattr("yoke.cli.connect_chatgpt", Mock(side_effect=AssertionError))
    assert main() == 0
    rows = json.loads(capsys.readouterr().out)
    routes = [row["route"] for row in rows]
    assert "local sample" in routes
    assert not any(route.startswith(("chatgpt", "codex")) for route in routes)


def test_menu_without_active_route_keeps_standalone(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from yoke.commands import panel

    monkeypatch.setenv("HOME", str(tmp_path))
    ui = SimpleNamespace(session=None, args=SimpleNamespace(standalone=True))
    _, choices = panel(ui, "model")
    assert any(name.startswith("local ") for name, _ in choices)
    assert not any(name.startswith(("chatgpt", "codex")) for name, _ in choices)


async def test_loopback_offline_has_actionable_error():
    import httpx

    from yoke.providers import compatible
    from yoke.tools import Stop

    def offline(request):
        raise httpx.ConnectError("connection failed")

    async with httpx.AsyncClient(transport=httpx.MockTransport(offline)) as client:
        request = compatible(client, "http://127.0.0.1:8080/v1", "local", "chat_completions")
        with pytest.raises(Stop, match="本地模型服务"):
            await request([], [])
