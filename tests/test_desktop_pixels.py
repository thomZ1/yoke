"""Synthetic MCP windows only. No desktop reads or clipboard writes."""

import base64
import io
from unittest.mock import AsyncMock

import jsonschema
import pytest
from PIL import Image

from yoke import desktop_mcp, desktop_pixels
from yoke.desktop_access import decision
from yoke.desktop_mcp import WindowScope
from yoke.desktop_policy import DesktopPolicy
from yoke.desktop_review import DesktopChecks
from yoke.tools import Tool, ToolError, output

APP = "org.example.test"
WIN = dict(pid=3, window_id=8)
TARGET = dict(**WIN, bundle_id=APP, launched="now")


def bind(scope, name, response=None):
    keys = "pid window_id element_token x y from_x from_y to_x to_y direction include_screenshot include_accessibility_tree session"
    spec = dict(type="object", properties={k: {} for k in keys.split()})
    send = AsyncMock(return_value=response)
    t = Tool("mcp__computer-use__" + name, name, spec, "input", send, "mcp:computer-use")
    t = scope.restrict(name, t)
    if t:
        DesktopChecks(None).attach(name, t)
    return t, send


@pytest.fixture
def screen(monkeypatch):
    monkeypatch.setattr(desktop_mcp, "_target", lambda *a: TARGET)
    # A window on a display to the left at 2x scale.
    pos = [-600, 0, 50, 40]
    monkeypatch.setattr(desktop_pixels, "_bounds", lambda w: tuple(pos))
    image = io.BytesIO()
    Image.new("RGB", (100, 80)).save(image, format="PNG")
    url = "data:image/png;base64," + base64.b64encode(image.getvalue()).decode()
    scope = WindowScope(None)
    obs, send = bind(
        scope,
        "get_window_state",
        dict(
            image=url,
            content=[{"text": "private"}],
            structuredContent=dict(
                **WIN, window_title="private", tree_markdown="private", snapshot_id="a"
            ),
        ),
    )
    return scope, obs, send, pos


async def test_visual_only_and_window_local_pixels(screen):
    scope, obs, send, pos = screen
    result = await obs.handler(**WIN, visual_only=True)
    send.assert_awaited_once_with(**WIN, include_accessibility_tree=False, include_screenshot=True)
    assert result["structuredContent"] == dict(**WIN, pixel_size=(100, 80))
    item, _ = output("capture", result)
    assert "private" not in str(item)
    assert item["output"][1]["type"] == "input_image"
    drag, move = bind(scope, "drag")
    args = dict(**WIN, from_x=0, from_y=0, to_x=99, to_y=79)
    for invalid in (dict(from_x=-1), dict(to_y=80), dict(to_x=100)):
        with pytest.raises(ToolError, match="inside"):
            drag.prepare(**(args | invalid))
    move.assert_not_awaited()
    await drag.handler(**args)
    move.assert_awaited_once_with(**args)
    with pytest.raises(ToolError, match="again"):
        drag.prepare(**args)
    await obs.handler(**WIN, visual_only=True)
    pos[0] = 100
    with pytest.raises(ToolError, match="moving"):
        drag.prepare(**args)


async def test_navigation_and_control_risk(screen):
    scope, obs, send, pos = screen
    await obs.handler(**WIN, visual_only=True)
    scroll, wheel = bind(scope, "scroll")
    with pytest.raises(ToolError):
        scroll.prepare(**WIN, direction="up")
    with pytest.raises(ToolError):
        scroll.prepare(**WIN, direction="up", element_token="a:1")
    args = dict(**WIN, direction="down", x=50, y=50)
    d = DesktopPolicy({})
    for level, expected in [("observe", "deny"), ("navigate", "allow"), ("control", "allow")]:
        d.grant({APP: level})
        d.decide("get_window_state", {}, TARGET)
        assert d.decide("scroll", args, TARGET) == expected
        for action in ("invoke_menu", "drag"):
            assert d.decide(action, {}, TARGET) == ("ask" if level == "control" else "deny")
    await scroll.handler(**args)
    wheel.assert_awaited_once_with(**args)


@pytest.mark.parametrize(
    "name,args", [("clipboard_read", {"include_text": True}), ("clipboard_write", {"text": "test"})]
)
def test_clipboard_single_approval_only(name, args):
    from types import SimpleNamespace

    for scope in [WindowScope({APP}), WindowScope(None, {APP: 8})]:
        assert bind(scope, name)[0] is None
    tool, send = bind(WindowScope(None), name)
    session = SimpleNamespace(
        cfg={}, policy=SimpleNamespace(desktop=DesktopPolicy({"approval": "auto"}))
    )
    jsonschema.validate(args, tool.schema)
    assert decision(session, tool, args, tool.prepare(**args), {}) is True
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(dict(args, file_path="/tmp/test"), tool.schema)
    assert not tool.review
    send.assert_not_awaited()
