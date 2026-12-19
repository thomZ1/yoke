"""Synthetic windows only. No macOS import or real screen/event access."""

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from yoke import macos
from yoke.tools import ToolError, dispatch

WINDOW = macos.Window(42, 9, 100, 200, 200, 300)
IMAGE = (WINDOW, b"pixels", (100, 150))


@pytest.fixture
def target(monkeypatch):
    monkeypatch.setattr(macos, "_capture", Mock(return_value=(IMAGE, b"not a real image")))
    monkeypatch.setattr(macos, "_post", Mock())
    return macos.computer_tools(dict(enabled=True, app="TextEdit"))


def test_explicit_app_only():
    for config in [{}, {"app": "TextEdit"}, {"enabled": True, "app": "Terminal"}]:
        with pytest.raises(ValueError):
            macos.computer_tools(config)


async def test_one_observation_per_action(target):
    observe, click, type_text, key = target
    assert [t.effect for t in target] == ["screen", "input", "input", "input"]
    for tool, args in [
        (click, dict(x=50, y=75)),
        (type_text, dict(text="你好")),
        (key, dict(key="Tab")),
    ]:
        frame = await observe.handler()
        assert frame["image"].startswith("data:image/jpeg;base64,")
        result = await tool.handler(frame_id=frame["frame_id"], **args)
        assert result["submitted"]
        macos._post.assert_called_once_with(WINDOW, tool.name.removeprefix("computer_"), args, IMAGE[2])
        with pytest.raises(ToolError, match="Observe"):
            await tool.handler(frame_id=frame["frame_id"], **args)
        macos._post.reset_mock()


async def test_invalid_actions_and_stale_window(target):
    observe, click, type_text, key = target
    token = (await observe.handler())["frame_id"]
    for tool, args in [
        (click, dict(x=100, y=0)),
        (type_text, dict(text="x\n")),
        (key, dict(key="Return")),
    ]:
        with pytest.raises(ToolError) as error:
            tool.prepare(frame_id=token, **args)
        assert error.value.code == "denied"
    macos._capture.return_value = (WINDOW, b"changed", IMAGE[2]), b"new image"
    with pytest.raises(ToolError, match="Window changed"):
        await click.handler(frame_id=token, x=0, y=0)
    macos._post.assert_not_called()


async def test_expiry(target, monkeypatch):
    observe, click, *_ = target
    token = (await observe.handler())["frame_id"]
    monkeypatch.setattr(macos, "time", SimpleNamespace(monotonic=lambda: float("inf")))
    with pytest.raises(ToolError, match="Observe"):
        await click.handler(frame_id=token, x=1, y=2)
    macos._post.assert_not_called()


async def test_refusal_prevents_capture(target):
    from yoke.tools import Stop

    session = SimpleNamespace(
        emit=Mock(),
        tick=lambda: 0,
        unresolved=set(),
        verifier=None,
        approve=AsyncMock(return_value=False),
        history=[],
        pending={},
    )
    observe = target[0]
    call = dict(name=observe.name, call_id="one", arguments="{}")
    with pytest.raises(Stop) as error:
        await dispatch(session, call, {observe.name: observe}, False)
    assert error.value.code == 3
    macos._capture.assert_not_called()


def test_pid_and_click_scaling(monkeypatch):
    quartz = Mock(kCGEventLeftMouseDown=1, kCGEventLeftMouseUp=2, kCGMouseButtonLeft=0)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    monkeypatch.setattr(macos, "_window", lambda: WINDOW)
    macos._post(WINDOW, "click", dict(x=50, y=75), IMAGE[2])
    assert quartz.CGEventPostToPid.call_count == 2
    for call in quartz.CGEventPostToPid.call_args_list:
        assert call.args[0] == 42
    assert quartz.CGEventCreateMouseEvent.call_args.args[2] == (200, 350)
    monkeypatch.setattr(macos, "_window", lambda: None)
    with pytest.raises(ToolError, match="changed"):
        macos._post(WINDOW, "key", dict(key="Tab"), IMAGE[2])
    assert quartz.CGEventPostToPid.call_count == 2


def test_reject_other_executable_and_ambiguous_windows(monkeypatch):
    app = Mock()
    app.processIdentifier.return_value = 42
    app.bundleURL.return_value.path.return_value = "/tmp/TextEdit.app"
    apps = Mock()
    apps.runningApplicationsWithBundleIdentifier_.return_value = [app]
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSRunningApplication=apps))
    quartz = Mock(
        kCGWindowOwnerPID="pid", kCGWindowLayer="layer", kCGWindowNumber="id", kCGWindowBounds="bounds"
    )
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    with pytest.raises(ToolError, match="system TextEdit"):
        macos._window()
    app.bundleURL.return_value.path.return_value = "/System/Applications/TextEdit.app"
    row = dict(pid=42, layer=0, id=9, bounds=dict(X=100, Y=200, Width=200, Height=300))
    quartz.CGWindowListCopyWindowInfo.return_value = [row, dict(row, id=10)]
    with pytest.raises(ToolError, match="exactly one"):
        macos._window()
    quartz.CGWindowListCopyWindowInfo.return_value = [row, dict(row, pid=77)]
    assert macos._window() == WINDOW


async def test_system_app_launch_is_scoped_and_rechecked(monkeypatch):
    status, launch = macos.app_tools()
    running = Mock(side_effect=[False, False, True, True])
    monkeypatch.setattr(macos, "_running", running)
    process = Mock()
    monkeypatch.setattr(macos.subprocess, "run", process)
    assert not (await status.handler("Calculator"))["running"]
    with pytest.raises(ToolError):
        await launch.handler("Terminal")
    assert (await launch.handler("Calculator"))["running"]
    assert process.call_args.args == (["/usr/bin/open", "-g", "/System/Applications/Calculator.app"],)
    assert status.effect == "screen" and launch.effect == "input"
