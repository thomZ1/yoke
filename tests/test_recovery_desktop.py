"""Exercise the complete policy, history, approval and read-back path."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session, Tool, ToolError
from yoke.desktop_review import DesktopChecks

PREFIX = "mcp__computer-use__"
ARGS = dict(pid=17, window_id=9)
TARGET = dict(**ARGS, bundle_id="example.pad", launched="today")
ELEMENT = dict(role="AXTextField", element_index=3, frame=[0, 1, 2, 3])
TOKEN = "s00000001:3"


def observation(snapshot, value, **extra):
    row = dict(ELEMENT, element_token=snapshot + ":3", value=value)
    return dict(structuredContent=dict(ARGS, snapshot_id=snapshot, elements=[row], **extra))


def call(cid, name="get_window_state", **args):
    return [dict(type="function_call", name=PREFIX + name, call_id=cid, arguments=json.dumps(args))]


def answer():
    return [dict(type="message", content=[dict(type="output_text", text="done")])]


def scenario(steps, responses, failure=None, approved=True):
    checks = DesktopChecks({"example.pad"})

    def target(**args):
        current = dict(TARGET, pid=args["pid"], window_id=args.get("window_id"))
        return dict(current, focus="foreground") if args.get("expect", {}).get("closed") else current

    def make(name, effect, send):
        spec = dict(type="object", properties={})
        t = Tool(PREFIX + name, name, spec, effect, send, source="mcp:computer-use", prepare=target)
        checks.attach(name, t)
        return t

    write = AsyncMock(return_value=dict(content=[]), side_effect=failure)
    tools = [
        make("set_value", "input", write),
        make("get_window_state", "screen", AsyncMock(side_effect=responses)),
        make("list_windows", "screen", AsyncMock(return_value=dict(structuredContent={"windows": []}))),
    ]
    session = Session(
        dict(workspace=".", zone=ZoneInfo("UTC")),
        None,
        [],
        None,
        Mock(),
        AsyncMock(return_value=approved),
        external=tools,
    )
    session.memory.request = AsyncMock(side_effect=steps)
    return session, write


def edit(cid="edit", **extra):
    return call(cid, "set_value", **ARGS, element_token=TOKEN, value="new", **extra)


@pytest.mark.parametrize(
    "failure",
    [
        None,
        ToolError("mcp_tool_error", "private data", True),
        TimeoutError(),
        ToolError("mcp_disconnected", "private data", True),
    ],
)
async def test_readback_after_unclear_send(failure):
    s, write = scenario(
        [call("before", **ARGS), edit(expect=dict(value="new")), call("after", **ARGS), answer()],
        [observation("s00000001", "old"), observation("s00000002", "new", tree_markdown="edited")],
        failure,
    )
    assert await s.turn("change") == (0, "done")
    write.assert_awaited_once_with(**ARGS, element_token=TOKEN, value="new")
    assert "private data" not in str(s.history)
    specs = s.memory.request.await_args_list[2].args[0]
    assert {t["name"] for t in specs} == {PREFIX + "get_window_state", PREFIX + "list_windows"}
    assert s.approve.await_count == 3 and not s.unresolved
    s.emit.assert_any_call("tool.reviewed", call_id="edit", evidence="after")


@pytest.mark.parametrize(
    "window,snapshot,value", [(10, "s00000002", "new"), (9, "s00000001", "new"), (9, "s00000002", "old")]
)
async def test_missing_evidence_never_replays(window, snapshot, value):
    s, write = scenario(
        [
            call("before", **ARGS),
            edit(expect=dict(value="new")),
            call("after", pid=17, window_id=window),
            edit("retry"),
            answer(),
        ],
        [observation("s00000001", "old"), observation(snapshot, value, window_id=window)],
        TimeoutError(),
    )
    code, _ = await s.turn("change")
    assert code == 4 and s.unresolved == {"edit"} and write.await_count == 1


async def test_uncertain_action_without_expect_only_allows_readback():
    s, write = scenario(
        [edit(), call("read", **ARGS), answer()],
        [observation("s00000002", "new", tree_markdown="edited")],
        TimeoutError(),
    )
    code, _ = await s.turn("change")
    assert code == 4 and s.approve.await_count == 2 and write.await_count == 1


async def test_denial_and_cancel_stop_immediately():
    s, write = scenario([edit()], [], approved=False)
    assert (await s.turn("change"))[0] == 3 and not write.called
    s, write = scenario([edit()], [], asyncio.CancelledError())
    assert (await s.turn("change"))[0] == 130 and s.unresolved == {"edit"}
    assert s.memory.request.await_count == 1


@pytest.mark.parametrize("was_new", [True, False])
async def test_new_window_requires_exact_identity(monkeypatch, was_new):
    monkeypatch.setattr("yoke.desktop_review._windows", lambda: {9} if was_new else {9, 55})
    s, _ = scenario(
        [
            edit(expect=dict(title="draft", app="example.pad")),
            call("read", pid=17, window_id=55),
            answer(),
        ],
        [observation("s00000002", "new", window_title="draft", window_id=55)],
        TimeoutError(),
    )
    assert (await s.turn("open"))[0] == (0 if was_new else 4)


@pytest.mark.parametrize("present", [True, False])
async def test_close_requires_independent_disappearance(monkeypatch, present):
    monkeypatch.setattr("yoke.desktop_review._windows", lambda: {9} if present else {17})
    s, _ = scenario(
        [edit(expect=dict(closed=True)), call("read", "list_windows", pid=17), answer()],
        [],
        TimeoutError(),
    )
    assert (await s.turn("close"))[0] == (4 if present else 0)


def test_awaiting_review_survives_restart_and_is_cleared_only_by_evidence(tmp_path, monkeypatch):
    from yoke.cli import Events

    monkeypatch.setenv("HOME", str(tmp_path))
    warnings = []
    events = Events(False, observer=Mock())
    events("tool.start", call_id="edit", effect="input")
    events("tool.end", call_id="edit", status="awaiting_review")
    Events(False, warning=warnings.append)
    assert len(warnings) == 1 and "1 unresolved" in warnings[0]
    events("tool.reviewed", call_id="edit", evidence="check")
    Events(False, warning=warnings.append)
    assert len(warnings) == 1


def test_review_ui_distinguishes_dispatch_and_verification():
    from yoke.terminal import Terminal

    ui = Mock()
    Terminal.observe(ui, dict(type="tool.end", name="control", status="awaiting_review"))
    ui.note.assert_called_once_with("control  ·  已发送，等待观察核实")
    Terminal.observe(ui, dict(type="tool.reviewed", call_id="control", evidence="check"))
    ui.note.assert_called_with("窗口观察已核实预期结果", "ok")


async def test_detached_text_editor_is_not_a_stable_target():
    detached = observation("s00000001", "draft")
    detached["structuredContent"]["elements"][0]["depth"] = 0
    s, write = scenario([call("before", **ARGS), edit(), answer()], [detached])
    await s.turn("edit")
    write.assert_not_awaited()
    assert "transient_editor" in str(s.history) and "stale_frame" in str(s.history)
    assert not s.unresolved


@pytest.mark.parametrize("text", ["Yoke5d82eb66", "你好Yoke6789", "e\u0301✨尾字66"])
async def test_implicit_whole_field_check_waits_for_exact_text(text):
    """A short read cannot confirm an edit. Observe again without repeating it."""
    s, write = scenario(
        [
            call("before", **ARGS),
            call("edit", "set_value", **ARGS, element_token=TOKEN, value=text),
            call("short", **ARGS),
            call("complete", **ARGS),
            answer(),
        ],
        [
            observation("s00000001", ""),
            observation("s00000002", text[:-1]),
            observation("s00000003", text),
        ],
    )
    for tool in s.external:
        tool.checks.apps = None
    assert await s.turn("replace") == (0, "done")
    write.assert_awaited_once_with(**ARGS, element_token=TOKEN, value=text)
    reviewed = [c.kwargs for c in s.emit.call_args_list if c.args == ("tool.reviewed",)]
    assert reviewed == [dict(call_id="edit", evidence="complete")]
