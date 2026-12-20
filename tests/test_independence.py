"""Standalone routes, OS prompts and release boundaries without live accounts."""

import json
import os
import secrets
import subprocess
import sys
from unittest.mock import Mock

import pytest

from yoke.cli import main
from yoke.release import Release
from yoke.tools import ToolError


def test_doctor_prompts_only_on_request(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = tmp_path / ".config/yoke/config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("[computer]\nenabled=true\nlocal_apps=true\n")
    request = Mock()
    monkeypatch.setattr("yoke.ax.request_access", request)
    monkeypatch.setattr(sys, "argv", ["yoke", "doctor", "--standalone"])
    assert main() == 0
    request.assert_not_called()
    assert json.loads(capsys.readouterr().out)["provider"] == "local"
    sys.argv.append("--request-ax")
    assert main() == 0
    request.assert_called_once_with()
    assert "设备控制和数据访问" in capsys.readouterr().err


def test_release_blocks_alternative_inputs():
    release = Release("UTC", desktop=True)
    release.reset("2026-04-02")
    for name in (
        "mcp__browser__browser_type",
        "computer_ax_press",
        "computer_type",
        "mcp__computer-use__click",
        "desktop_type",
    ):
        with pytest.raises(ToolError):
            release.before(name, {"text": "unverified"})
    release.before("desktop_observe", {})


@pytest.mark.skipif(
    os.getenv("YOKE_LOCAL_TEST") != "1", reason="requires loopback model with tool support"
)
def test_local_model_returns_random_file(tmp_path):
    marker = secrets.token_hex(12)
    (tmp_path / "marker.txt").write_text(marker)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "yoke",
            "run",
            "--standalone",
            "--workspace",
            str(tmp_path),
            "--sandbox",
            "strict",
            "--json",
            "Use read_file on marker.txt. Answer only the exact text in that file.",
        ],
        env=dict(
            HOME=str(tmp_path),
            PATH=os.defpath,
            TZ="UTC",
            YOKE_MODEL=os.getenv("YOKE_MODEL", "default_model"),
        ),
        capture_output=True,
        text=True,
        timeout=190,
    )
    assert result.returncode == 0, result.stderr + result.stdout[-500:]
    events = [json.loads(row) for row in result.stdout.splitlines()]
    assert any(
        row["type"] == "tool.end" and row["status"] == "ok" and row["name"] == "read_file"
        for row in events
    )
    assert events[-1]["answer"].strip() == marker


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


async def test_no_late_desktop_frame():
    from unittest.mock import AsyncMock

    from yoke.desktop import DockerLab

    lab = object.__new__(DockerLab)
    lab.process = Mock()
    lab.process.stdin.drain = AsyncMock()
    lab.process.stdout.readline = AsyncMock(side_effect=TimeoutError)
    lab.close = AsyncMock()
    with pytest.raises(TimeoutError):
        await lab.exchange({"action": "observe"})
    lab.close.assert_awaited_once()
