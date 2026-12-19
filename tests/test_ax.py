"""Synthetic AX controls, plus one explicitly opted-in Mac integration test."""

import asyncio
import os
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from yoke import ax, macos
from yoke.tools import ToolError

WINDOW = macos.Window(37, 8, 3, 5, 300, 200)
DIGIT = ax.Element(44, "AXButton", "7", "press")
CALC = ax.Snapshot("Calculator", WINDOW, 99, (DIGIT, ax.Element(66, "AXStaticText", "0")))
BLANK = ax.Snapshot("TextEdit", WINDOW, 33, (ax.Element(77, "AXTextArea", "", "fill"),))


@pytest.fixture
def api(monkeypatch):
    def get(node, key, unused):
        if node.get("AXSubrole") == "AXSecureTextField" and key == "AXValue":
            pytest.fail("read secure content")
        return (0, node[key]) if key in node else (-1, None)

    driver = SimpleNamespace(
        AXIsProcessTrusted=lambda: True,
        AXUIElementCopyAttributeValue=get,
        AXUIElementIsAttributeSettable=lambda *args: (0, True),
        AXUIElementSetMessagingTimeout=Mock(),
        AXUIElementPerformAction=Mock(return_value=0),
        AXUIElementSetAttributeValue=Mock(return_value=0),
        AXUIElementCreateApplication=Mock(),
        kAXErrorAttributeUnsupported=-1,
        kAXErrorNoValue=-2,
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", driver)
    return driver


def test_permissions_denied_before_access(monkeypatch, api):
    api.AXIsProcessTrusted = lambda: False
    assert not macos.capabilities()["accessibility"]
    window = Mock()
    for app in ("Calculator", "TextEdit", "Terminal"):
        with pytest.raises(ToolError) as error:
            ax._snapshot(app, window)
        assert error.value.code == "denied"
    window.assert_not_called()
    api.AXUIElementCreateApplication.assert_not_called()


def test_bounded_secure_tree_and_saved_document(api):
    root = dict(
        AXRole="AXWindow",
        AXSubrole="AXStandardWindow",
        AXChildren=[
            dict(AXRole="AXButton", AXDescription="7", AXEnabled=True),
            dict(AXRole="AXButton", AXTitle="Delete", AXValue="0", AXEnabled=True),
            dict(AXRole="AXButton", AXTitle="4", AXEnabled=False),
            dict(AXRole="AXTextField", AXSubrole="AXSecureTextField", AXValue="private"),
            dict(AXRole="AXStaticText", AXValue="42"),
            dict(AXRole="AXTextArea", AXValue="x" * 400),
        ],
    )
    api.AXUIElementCreateApplication.return_value = dict(AXWindows=[root])

    def window(_):
        return WINDOW

    calc = ax._snapshot("Calculator", window)
    assert [(e.label, e.action) for e in calc.elements] == [("7", "press"), ("42", "")]
    for invalid in ({}, {"AXDocument": "file:///Users/test/document.txt"}):
        root.update(invalid)
        with pytest.raises(ToolError, match="untitled"):
            ax._snapshot("TextEdit", window)
    root["AXDocument"] = ""
    text = ax._snapshot("TextEdit", window)
    assert text.elements[0].label == "x" * 200 and not text.elements[0].action
    root["AXChildren"] = [root]
    with pytest.raises(ToolError, match="limit"):
        ax._snapshot("TextEdit", window)


@pytest.mark.parametrize(
    "change",
    [
        dict(window=replace(WINDOW, pid=8)),
        dict(window=replace(WINDOW, x=10)),
        dict(root=8),
        dict(elements=(replace(DIGIT, handle=78), CALC.elements[1])),
        dict(elements=(DIGIT, replace(CALC.elements[1], label="3"))),
    ],
)
async def test_recheck_and_consume_before_mutation(api, monkeypatch, change):
    monkeypatch.setattr(ax, "_snapshot", Mock(side_effect=[CALC, replace(CALC, **change)]))
    observe, press, *_ = macos.ax_tools()
    frame = await observe.handler("Calculator")
    for _ in range(2):
        with pytest.raises(ToolError) as err:
            await press.handler(frame["frame_id"], "e0")
        assert err.value.code == "stale_frame"
    api.AXUIElementPerformAction.assert_not_called()


async def test_approve_target_and_single_use(api, monkeypatch):
    monkeypatch.setattr(ax, "_snapshot", Mock(side_effect=[CALC, CALC, BLANK, BLANK]))
    observe, press, fill, _ = macos.ax_tools()
    assert [t.effect for t in (observe, press, fill)] == ["screen", "input", "input"]
    data = await observe.handler("Calculator")
    assert data["readings"] == ["0"]
    assert data["elements"][0] == dict(ref="e0", role="AXButton", label="7", action="press")
    token = data["frame_id"]
    assert "Calculator" in press.prepare(token, "e0")
    for ref in ("e1", "e-1", "e0.0"):
        with pytest.raises(ToolError):
            press.prepare(token, ref)
    assert (await press.handler(token, "e0"))["submitted"]
    api.AXUIElementPerformAction.assert_called_once_with(44, "AXPress")
    with pytest.raises(ToolError):
        await press.handler(token, "e0")
    blank = await observe.handler("TextEdit")
    for text in ("", "a\nb", "a" * 201):
        with pytest.raises(ToolError):
            fill.prepare(blank["frame_id"], "e0", text)
    await fill.handler(blank["frame_id"], "e0", "你好 Yoke")
    api.AXUIElementSetAttributeValue.assert_called_once_with(77, "AXValue", "你好 Yoke")


async def test_expired_at_dispatch(monkeypatch, api):
    monkeypatch.setattr(ax, "_snapshot", Mock(return_value=CALC))
    observe, press, *_ = macos.ax_tools()
    frame = await observe.handler("Calculator")
    monkeypatch.setattr(ax, "time", SimpleNamespace(monotonic=lambda: float("inf")))
    with pytest.raises(ToolError) as error:
        await press.handler(frame["frame_id"], "e0")
    assert error.value.code == "stale_frame"
    api.AXUIElementPerformAction.assert_not_called()


@pytest.mark.skipif(
    os.getenv("YOKE_AX_TEST") != "1",
    reason="requires disposable, cleared Mac Calculator and AX approval",
)
async def test_live_press_digit_and_verify():
    """User opt-in permits one digit in a cleared system calculator. CLI approval is tested separately."""
    observe, press, *_ = macos.ax_tools()
    before = await observe.handler("Calculator")

    def displays(data):
        return [e["label"] for e in data["elements"] if e["action"] == "read"]

    assert displays(before) == ["0"], "Use an empty Calculator window with no history visible"
    digit = next(e for e in before["elements"] if e["label"] == "7" and e["action"] == "press")
    await press.handler(before["frame_id"], digit["ref"])
    for _ in range(4):
        await asyncio.sleep(0.25)
        if displays(await observe.handler("Calculator")) == ["7"]:
            return
    pytest.fail("Calculator did not display the expected single digit")


async def test_revoked_or_unacknowledged_action_is_not_success(monkeypatch, api):
    monkeypatch.setattr(ax, "_snapshot", Mock(return_value=CALC))
    observe, press, *_ = macos.ax_tools()
    frame = await observe.handler("Calculator")
    api.AXIsProcessTrusted = lambda: False
    with pytest.raises(ToolError, match="revoked"):
        await press.handler(frame["frame_id"], "e0")
    api.AXUIElementPerformAction.assert_not_called()
    api.AXIsProcessTrusted = lambda: True
    api.AXUIElementPerformAction.return_value = -25204
    frame = await observe.handler("Calculator")
    with pytest.raises(ToolError, match="unconfirmed"):
        await press.handler(frame["frame_id"], "e0")
    with pytest.raises(ToolError, match="again"):
        await press.handler(frame["frame_id"], "e0")
    api.AXUIElementPerformAction.assert_called_once()


def test_localized_calculator_buttons(api):
    for key, label in (
        ("Add", "+"),
        ("Equals", "="),
        ("Subtract", "−"),
        ("Multiply", "×"),
        ("Divide", "÷"),
    ):
        button = dict(AXEnabled=True, AXIdentifier=key, AXDescription="本地化")
        assert ax._control(api, button, "AXButton", "Calculator") == ax.Element(
            button, "AXButton", label, "press"
        )
    assert (
        ax._control(
            api,
            dict(AXEnabled=True, AXIdentifier="Clear", AXDescription="清除"),
            "AXButton",
            "Calculator",
        )
        is None
    )


def test_prompt_only_if_explicit_and_missing(api):
    api.kAXTrustedCheckOptionPrompt = "ask"
    api.AXIsProcessTrustedWithOptions = Mock()
    ax.request_access()
    api.AXIsProcessTrusted = lambda: False
    ax.capabilities()
    api.AXIsProcessTrustedWithOptions.assert_not_called()
    ax.request_access()
    api.AXIsProcessTrustedWithOptions.assert_called_once_with({"ask": True})


async def test_read_only_snapshot_drops_action_handles(monkeypatch):
    monkeypatch.setattr(ax, "_snapshot", Mock(return_value=CALC))
    observe, press, _, read = macos.ax_tools()
    start = await observe.handler("Calculator")
    assert await read.handler("Calculator") == {"text": "0"}
    with pytest.raises(ToolError, match="again"):
        await press.handler(start["frame_id"], "e0")
