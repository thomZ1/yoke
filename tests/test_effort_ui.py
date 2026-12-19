"""Terminal-only checks. No external API or user settings required."""

from types import SimpleNamespace

import pytest
from prompt_toolkit.utils import get_cwidth

from yoke import commands, view
from yoke.workbench import restore_route


async def test_mcp_disabled_config_differs_from_connection_failure_and_session_toggle():
    cfg = {"mcp": {"computer-use": {"enabled": False}, "offline": {}, "hidden": {}}}
    policy = SimpleNamespace(servers=lambda: {"hidden": False})
    session = SimpleNamespace(cfg=cfg, policy=policy, external=[])
    notes = []
    ui = SimpleNamespace(session=session, note=notes.append)
    rows = dict(commands.panel(ui, "mcp")[1])
    assert rows["computer-use"].startswith("配置已禁用")
    assert rows["offline"].startswith("未连接")
    assert rows["hidden"].startswith("OFF · 已连接")
    await commands.execute(ui, "/mcp computer-use")
    assert rows["computer-use"] in notes[0]


def test_computer_status_keeps_mcp_separate_from_native_permissions(monkeypatch):
    visible = {"mcp__playwright__browser_navigate", "mcp__computer-use__list_apps"}
    status = commands.computer_status({}, visible)
    assert "Playwright MCP" in status and "computer-use MCP" in status
    assert "授权" not in status and "当前不可用" not in status
    caps = dict(accessibility=False, screen_capture=True, post_event=False)
    monkeypatch.setattr("yoke.ax.capabilities", lambda: caps)
    status = commands.computer_status({"computer": {"enabled": True}}, visible)
    assert "原生权限 · 设备控制 AX 未授权 · 屏幕录制 已授权 · 模拟输入 未授权" in status


def test_model_catalog_with_remote_names():
    cfg = dict(
        provider="lab",
        providers={"lab": {"model": "one", "models": ["two"]}},
        _remote_models={"lab": ["two", "three"]},
        standalone=True,
    )
    rows = commands.models(cfg)
    assert [key for key, _ in rows if key.startswith("lab ")] == ["lab one", "lab two", "lab three"]
    assert commands.model_target(cfg, "three") == ("lab", "three")
    assert commands.model_target(cfg, "model-v2") == ("lab", "model-v2")
    assert commands.model_target(cfg, "deepseek") == ("deepseek", None)


async def test_effort_menu_scoped_to_active_provider():
    cfg = dict(provider="lab", providers={"lab": {"efforts": ["low", "max"]}})
    session = SimpleNamespace(cfg=cfg, model=SimpleNamespace())
    ui = SimpleNamespace(session=session, args=SimpleNamespace(), note=lambda _: None)
    assert [key for key, _ in commands.panel(ui, "effort")[1]] == ["default", "low", "max"]
    await commands.execute(ui, "/effort max")
    with pytest.raises(ValueError):
        await commands.execute(ui, "/effort high")
    assert ui.args.effort == session.model.effort == cfg["model_reasoning_effort"] == "max"
    await commands.execute(ui, "/effort default")
    assert session.model.effort is None


def test_saved_route_never_overrides_explicit_flags_or_standalone(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    saved = dict(provider="chatgpt", model="old", effort="high", standalone=False)
    args = SimpleNamespace(provider=None, model=None, effort=None, standalone=True)
    restore_route(args, saved)
    assert not (args.provider or args.model or args.effort)
    args.standalone = False
    args.provider = "openai"
    restore_route(args, saved)
    assert args.provider == "openai" and not (args.model or args.effort)
    args.provider = None
    args.effort = "default"
    restore_route(args, saved)
    assert (args.provider, args.model, args.effort) == ("chatgpt", "old", "default")


@pytest.mark.parametrize("effort", ["high", "default"])
def test_footer_at_eighty_columns(effort):
    state = dict(provider="ideastead", model="gpt-6.3-astra", effort=effort, tokens=1234, window=8192)
    line = "".join(text for _, text in view.footer(state, 80))
    assert get_cwidth(line) <= 80
    assert all(t in line for t in ("ideastead", "gpt-6.3-astra", effort, "workspace", "15%", "Tab"))
