"""Scoped desktop backend checks. No local apps or credentials needed."""

import sys
from contextlib import AsyncExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from test_mcp import PEER

from yoke.commands import computer_status
from yoke.core import Session
from yoke.mcp_bridge import mcp_tools
from yoke.runtime import configure
from yoke.tools import ToolError, authorize, output
from yoke.workflow_commands import manage


def desktop(tmp_path, *options):
    config = tmp_path / "test.toml"
    config.write_text(f'[mcp_servers.computer-use]\ncommand="{sys.executable}"\n' + "\n".join(options))
    args = SimpleNamespace(
        config=config,
        standalone=True,
        provider="local",
        workspace=tmp_path,
        desktop=None,
        model="test",
        skill=None,
        timezone="UTC",
    )
    return configure(args, None, pytest.fail)[0]


def test_desktop_exclusive(tmp_path):
    assert not desktop(tmp_path).get("computer", {}).get("enabled")
    with pytest.raises(ValueError, match="legacy"):
        desktop(tmp_path, "[computer]", "enabled=true")
    cfg = desktop(tmp_path, "enabled=false", "[computer]", 'driver="cua"')
    assert cfg["mcp"]["computer-use"] == {"enabled": False}


async def test_desktop_approvals_and_result(tmp_path):
    cfg = desktop(tmp_path, 'enabled_tools=["keep"]')
    cfg["mcp"]["computer-use"]["args"] = ["-c", PEER, "confirmed"]
    async with AsyncExitStack() as stack:
        catalog = await mcp_tools(cfg["mcp"], stack, pytest.fail)
        (tool,) = catalog
        s = Session(cfg, None, [], None, Mock(), AsyncMock(side_effect=[False, True]), external=catalog)
        ui = SimpleNamespace(session=s, note=Mock())
        assert "mcp__computer-use__" in s.instructions()["content"]
        assert "computer-use MCP" in computer_status(cfg, {tool.name})
        call = dict(name=tool.name, arguments='{"project":"test"}')
        with pytest.raises(ToolError, match="refused"):
            await authorize(s, tool, call, False, {})
        await authorize(s, tool, call, False, {})
        assert s.approve.await_count == 2
        data = await tool.handler(project="树" * 5000)
        result, short = output("1", data, limit=tool.output_limit)
        assert not short and "confirmed" in result["output"]
        for mode, sandbox in [("plan", "workspace"), ("build", "strict"), ("build", "read-only")]:
            s.policy.set_mode(mode)
            s.policy.set_sandbox(sandbox)
            assert not s.policy.allows(tool)
        s.policy.set_sandbox("workspace")
        assert not s.policy.toggle_plugin("computer")
        assert not s.policy.allows(tool)
        assert s.policy.toggle_plugin("computer")
        await manage(ui, "computer", [])
        assert "1 个可用" in ui.note.call_args.args[0]
        await manage(ui, "computer", ["revoke"])
        await manage(ui, "computer", ["revoke"])
        assert "mcp__computer-use__" not in s.instructions()["content"]
        with pytest.raises(ToolError, match="Blocked"):
            await authorize(s, tool, call, False, {})
        assert s.policy.toggle_server("computer-use") and s.policy.allows(tool)


@pytest.fixture
def scope(monkeypatch):
    from yoke.desktop_mcp import WindowScope

    app = Mock()
    app.isTerminated.return_value = False
    app.processIdentifier.return_value = 8
    app.bundleIdentifier.return_value = "org.example.Pad"
    app.launchDate.return_value = "today"
    ns = Mock()
    ns.runningApplicationsWithBundleIdentifier_.return_value = [app]
    ns.runningApplicationWithProcessIdentifier_.return_value = app
    quartz = Mock()
    quartz.CGWindowListCopyWindowInfo.return_value = [{"kCGWindowNumber": 42, "kCGWindowOwnerPID": 8}]
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSRunningApplication=ns))
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    return WindowScope({"org.example.Pad"}), app, quartz


def driver_tool(scope, name, result=None):
    from yoke.core import Tool

    names = "pid window_id element_token session target delivery_mode screenshot_out_file text action path key"
    schema = dict(type="object", required=[], properties={k: {} for k in names.split()})
    send = AsyncMock(return_value=result or {})
    tool = Tool(name, name, schema, "input", send, source="mcp:computer-use")
    return scope.restrict(name, tool), send


async def test_window_binding(scope):
    import jsonschema

    guard, app, quartz = scope
    assert driver_tool(guard, "list_apps")[0] is None
    listing, send = driver_tool(guard, "list_windows")
    assert listing.schema["required"] == ["pid"]
    assert listing.effect == "screen"
    await listing.handler(pid="org.example.Pad")
    send.assert_awaited_once_with(pid=8)
    state = dict(pid=8, window_id=42, snapshot_id="s00000001")
    observe, _ = driver_tool(guard, "get_window_state", {"structuredContent": state})
    assert observe.effect == "screen"
    await observe.handler(pid=8, window_id=42)
    action, send = driver_tool(guard, "type_text")
    request = dict(pid=8, window_id=42, text="草稿", element_token="s00000001:4")
    jsonschema.validate(request, action.schema)
    for invalid in (
        {"delivery_mode": "foreground"},
        {"session": "x"},
        {"target": {}},
        {"screenshot_out_file": "x"},
    ):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(request | invalid, action.schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"element_token": "s00000001:4"}, action.schema)
    await action.handler(**request)
    send.assert_awaited_once_with(pid=8, text="草稿", element_token="s00000001:4")
    with pytest.raises(ToolError):
        action.prepare(**(request | dict(element_token="s00000002:4")))
    app.bundleIdentifier.return_value = "other.app"
    with pytest.raises(ToolError):
        action.prepare(**request)
    app.bundleIdentifier.return_value = "org.example.Pad"
    quartz.CGWindowListCopyWindowInfo.return_value[0]["kCGWindowOwnerPID"] = 9
    with pytest.raises(ToolError):
        action.prepare(**request)


async def test_recheck_after_prompt(scope):
    import json

    guard, app, _ = scope
    tool, send = driver_tool(guard, "list_windows")

    async def approve(*args):
        app.launchDate.return_value = "later"
        return True

    session = Session({}, None, [], None, Mock(), approve, external=[tool])
    call = dict(name=tool.name, arguments=json.dumps(dict(pid=8)))
    with pytest.raises(ToolError, match="Target changed"):
        await authorize(session, tool, call, False, {})
    send.assert_not_awaited()


def test_allowed_apps_local_only(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    cfg = desktop(tmp_path, 'allowed_apps=["org.example.Pad"]')
    assert cfg["mcp"]["computer-use"]["_apps"] == {"org.example.Pad"}
    with pytest.raises(ValueError, match="nonempty"):
        desktop(tmp_path, "allowed_apps=[]")
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(ValueError, match="macOS"):
        desktop(tmp_path, 'allowed_apps=["org.example.Pad"]')


@pytest.mark.parametrize("name", ["hotkey", "press_key", "invoke_menu"])
async def test_untargeted_actions_need_unique_window_and_fresh_snapshot(scope, name):
    guard, _, quartz = scope
    args = dict(pid=8, window_id=42)
    state = dict(**args, snapshot_id="s00000001")
    observe, _ = driver_tool(guard, "get_window_state", {"structuredContent": state})
    action, send = driver_tool(guard, name)
    with pytest.raises(ToolError, match="get_window_state"):
        action.prepare(**args)
    await observe.handler(**args)
    included = quartz.CGWindowListCopyWindowInfo.return_value
    all_windows = [dict(included[0], kCGWindowLayer=0)]
    quartz.kCGWindowListOptionAll = 0
    quartz.CGWindowListCopyWindowInfo.side_effect = lambda option, wid: (
        all_windows if option == 0 else included
    )
    action.prepare(**args)
    all_windows.append(dict(kCGWindowNumber=43, kCGWindowOwnerPID=8, kCGWindowLayer=0))
    with pytest.raises(ToolError, match="Cannot safely"):
        await action.handler(**args)
    send.assert_not_awaited()
    all_windows.pop()
    send.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await action.handler(**args)
    with pytest.raises(ToolError, match="get_window_state"):
        await action.handler(**args)
    send.assert_awaited_once()


async def test_text_needs_fresh_token_even_with_one_window(scope):
    import jsonschema

    guard, _, _ = scope
    args = dict(pid=8, window_id=42)
    state = dict(**args, snapshot_id="s00000001")
    observe, _ = driver_tool(guard, "get_window_state", {"structuredContent": state})
    action, send = driver_tool(guard, "type_text")
    await observe.handler(**args)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(dict(**args, text="A"), action.schema)
    with pytest.raises(ToolError, match="element_token"):
        await action.handler(**args, text="A")
    await action.handler(**args, text="A", element_token="s00000001:1")
    with pytest.raises(ToolError, match="get_window_state"):
        await action.handler(**args, text="A", element_token="s00000001:1")
    send.assert_awaited_once()


async def test_window_open_needs_token(scope):
    import jsonschema

    guard, _, _ = scope
    args = dict(pid=8, window_id=42)
    state = dict(**args, snapshot_id="s00000001")
    observe, _ = driver_tool(guard, "get_window_state", {"structuredContent": state})
    assert observe.effect == "screen"
    await observe.handler(**args)
    click, send = driver_tool(guard, "click")
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(dict(**args, action="arbitrary"), click.schema)
    with pytest.raises(ToolError, match="AX actions"):
        await click.handler(**args, action="open")
    await click.handler(**args, action="open", element_token="s00000001:2")
    send.assert_awaited_once_with(pid=8, action="open", element_token="s00000001:2")


async def test_foreground_shortcut_requires_window_without_control(scope):
    guard, _, _ = scope
    args = dict(pid=8, window_id=42)
    observe, _ = driver_tool(
        guard, "get_window_state", {"structuredContent": dict(**args, snapshot_id="s00000001")}
    )
    keys, send = driver_tool(guard, "hotkey")
    await observe.handler(**args)
    request = dict(**args, delivery_mode="foreground")
    assert "focus" in keys.prepare(**request)
    with pytest.raises(ToolError, match="window"):
        await keys.handler(**request, element_token="s00000001:0")
    await keys.handler(**request)
    send.assert_awaited_once_with(**request)
    with pytest.raises(ToolError, match="get_window_state"):
        await keys.handler(**request)


async def test_filter_titles_excludes_other_process_and_raw_text(scope):
    guard, _, _ = scope
    rows = [dict(pid=8, title="Example"), dict(pid=9, title="Example"), dict(pid=8, title="private")]
    listing, send = driver_tool(
        guard, "list_windows", {"structuredContent": {"windows": rows}, "content": ["private"]}
    )
    result = await listing.handler(pid=8, title_contains="xamp")
    assert result["structuredContent"]["windows"] == rows[:1]
    assert "private" not in str(result)
    send.assert_awaited_once_with(pid=8)


@pytest.mark.parametrize("fault", ["expired", "terminated", "restarted", "reassigned", "closed"])
async def test_window_lost_after_observation(scope, monkeypatch, fault):
    guard, app, quartz = scope
    args = dict(pid=8, window_id=42)
    observe, _ = driver_tool(
        guard, "get_window_state", {"structuredContent": dict(**args, snapshot_id="frame")}
    )
    monkeypatch.setattr("yoke.desktop_mcp.monotonic", lambda: 100)
    await observe.handler(**args)
    action, send = driver_tool(guard, "type_text")
    if fault == "expired":
        monkeypatch.setattr("yoke.desktop_mcp.monotonic", lambda: 190)
    elif fault == "terminated":
        app.isTerminated.return_value = True
    elif fault == "restarted":
        app.launchDate.return_value = "later"
    elif fault == "reassigned":
        quartz.CGWindowListCopyWindowInfo.return_value[0]["kCGWindowOwnerPID"] = 9
    else:
        quartz.CGWindowListCopyWindowInfo.return_value = []
    with pytest.raises(ToolError):
        await action.handler(**args, element_token="frame:1", text="draft")
    send.assert_not_awaited()


@pytest.mark.parametrize("name", ["type_text", "press_key", "invoke_menu"])
async def test_interrupted_action_cannot_reuse_frame(scope, name):
    guard, _, quartz = scope
    args = dict(pid=8, window_id=42)
    observe, _ = driver_tool(
        guard, "get_window_state", {"structuredContent": dict(**args, snapshot_id="frame")}
    )
    await observe.handler(**args)
    action, send = driver_tool(guard, name)
    send.side_effect = TimeoutError
    if name == "invoke_menu":
        quartz.CGWindowListCopyWindowInfo.return_value[0]["kCGWindowLayer"] = 0
        args.update(path=["View", "Zoom"])
    else:
        args.update(
            element_token="frame:1", **({"key": "Tab"} if name == "press_key" else {"text": "draft"})
        )
    with pytest.raises(TimeoutError):
        await action.handler(**args)
    with pytest.raises(ToolError, match="get_window_state"):
        await action.handler(**args)
    send.assert_awaited_once()


async def test_ambiguous_window_blocks_process_menu(scope):
    guard, _, quartz = scope
    args = dict(pid=8, window_id=42)
    observe, _ = driver_tool(
        guard, "get_window_state", {"structuredContent": dict(**args, snapshot_id="frame")}
    )
    await observe.handler(**args)
    menu, send = driver_tool(guard, "invoke_menu")
    (first,) = quartz.CGWindowListCopyWindowInfo.return_value
    first["kCGWindowLayer"] = 0
    quartz.CGWindowListCopyWindowInfo.side_effect = [[first], [first, dict(first, kCGWindowNumber=99)]]
    with pytest.raises(ToolError, match="untargeted"):
        await menu.handler(**args, path=["View", "Zoom"])
    send.assert_not_awaited()
