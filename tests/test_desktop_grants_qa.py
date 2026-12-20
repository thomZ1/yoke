"""Independent integration checks at the same authorization boundary used by the CLI."""

import json
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke import desktop_apps
from yoke.core import Session
from yoke.imports import DynamicDesktop
from yoke.tools import Tool, ToolError, authorize, schema


@pytest.mark.parametrize("mode,approvals", [("task", 1), ("session", 1), ("always", 3)])
async def test_two_apps_and_denials(monkeypatch, mode, approvals, tmp_path):
    # Mock windows must not contend with a live user's desktop.
    monkeypatch.setattr("yoke.desktop_policy._lock", lambda: (tmp_path / "lock").open("w"))
    monkeypatch.setattr(desktop_apps, "resolve", lambda app: app)
    request = next(t for t in desktop_apps.app_tools() if t.name == "desktop_request")
    cfg = {
        "zone": ZoneInfo("UTC"),
        "workspace": ".",
        "computer": {"approval": mode},
        "mcp": {"computer-use": DynamicDesktop()},
    }
    apps = [{"app": "test.a", "access": "observe"}, {"app": "test.b", "access": "control"}]

    def tool(name, app, effect="screen"):
        def target():
            return dict(bundle_id=app, pid=7, launched="now", window_id=2)

        return Tool(
            "mcp__computer-use__" + name,
            name,
            schema(),
            effect,
            AsyncMock(),
            "mcp:computer-use",
            target,
        )

    reader = tool("get_window_state", "test.a")
    editor = tool("get_window_state", "test.b")
    other = tool("get_window_state", "test.c")
    write = tool("set_value", "test.a", "input")
    approve = AsyncMock(return_value=True)
    s = Session(cfg, None, [], None, Mock(), approve, external=[request, reader, editor, other, write])

    async def check(t, **args):
        call = dict(name=t.name, arguments=json.dumps(args))
        await authorize(s, t, call, False, {})

    try:
        await check(request, apps=apps)
        await check(reader)
        await check(editor)
        with pytest.raises(ToolError):
            await check(other)
        with pytest.raises(ToolError):
            await check(write)
        assert approve.await_count == approvals
        s.policy.desktop.end_turn()
        if mode == "session":
            await check(reader)
            assert approve.await_count == approvals
        else:
            with pytest.raises(ToolError):
                await check(reader)
        s.policy.toggle_server("computer-use")
        s.policy.toggle_server("computer-use")
        with pytest.raises(ToolError):
            await check(reader)
        approve.return_value = False
        with pytest.raises(ToolError):
            await check(request, apps=apps)
        assert not s.policy.desktop.grants
    finally:
        s.policy.desktop.reset()
