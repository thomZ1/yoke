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


async def test_one_prompt_twenty_observations_and_fresh_turn(monkeypatch, tmp_path):
    """Exercise real Session.turn, only model responses and desktop I/O are simulated."""
    monkeypatch.setattr("yoke.desktop_policy._lock", lambda: (tmp_path / "lock").open("w"))
    monkeypatch.setattr(desktop_apps, "resolve", lambda app: app)
    cfg = dict(zone=ZoneInfo("UTC"), workspace=tmp_path, mcp={"computer-use": DynamicDesktop()})
    request = desktop_apps.app_tools()[1]
    seen = AsyncMock(return_value={})
    read = Tool(
        "mcp__computer-use__get_window_state",
        "Read scoped window",
        schema(pid=int),
        "screen",
        seen,
        "mcp:computer-use",
        lambda pid: dict(bundle_id=f"demo.app{pid}", pid=pid, window_id=pid, launched="now"),
    )
    approve = AsyncMock(side_effect=[True, False])
    s = Session(cfg, None, [], None, Mock(), approve, external=[request, read])

    def call(tool, cid, **args):
        return dict(type="function_call", name=tool.name, call_id=str(cid), arguments=json.dumps(args))

    apps = [dict(app=f"demo.app{i}", access="observe") for i in [1, 2]]
    batches = [[call(read, i + j, pid=j + 1) for j in range(2)] for i in range(0, 20, 2)]
    s.memory.request = AsyncMock(
        side_effect=[
            [call(request, "grant", apps=apps)],
            *batches,
            [dict(type="message", content=[dict(type="output_text", text="ok")])],
            [call(request, "again", apps=apps)],
        ]
    )
    assert await s.turn("read both") == (0, "ok")
    assert approve.await_count == 1 and seen.await_count == 20
    assert not s.policy.desktop.grants and s.policy.desktop.lock is None
    assert await s.turn("read both again") == (3, "denied")
    assert approve.await_count == 2 and seen.await_count == 20
