"""Only delivered notes can be rated, and only live previews advertise readback."""

import json
from copy import copy
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke import tasks
from yoke.core import Session
from yoke.project import Project
from yoke.tools import Tool, ToolError, schema
from yoke.workflow_commands import manage


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = dict(
        zone=ZoneInfo("UTC"),
        workspace=tmp_path,
        session="test",
        provider="sdk",
        model="gpt-5.4",
        context=dict(result_readback=True, result_preview_bytes=1024),
    )
    cfg["_project"] = Project(cfg)
    source = Tool(
        "report", "test report", schema(), "read", AsyncMock(return_value=dict(text="abcd" * 800))
    )
    answer = [dict(type="message", content=[dict(type="output_text", text="done")])]
    return Session(cfg, AsyncMock(return_value=answer), [source], None, Mock(), AsyncMock())


def seed(s, *ids):
    for i in ids:
        s.project.change(["propose", "team", f"Orchid Evidence{i}"])
        s.project.change(["confirm", str(i)])


async def feedback(s, ident, result="useful"):
    await manage(SimpleNamespace(session=s, note=Mock()), "memory", ["feedback", str(ident), result])


def call(name, **args):
    return [dict(type="function_call", name=name, arguments=json.dumps(args), call_id="a")]


async def test_no_feedback_for_preview_or_oversized_turn(session):
    s = session
    seed(s, 1)
    await s.begin("Orchid")
    assert "Evidence1" in str(s.memory.prepare().history)
    with pytest.raises(ValueError, match="本轮实际召回"):
        await feedback(s, 1)
    s.cfg["context_bytes"] = 1
    assert await s.turn("Orchid") == (5, "context_limit")
    s.model.assert_not_awaited()
    assert "memory.recall" not in str(s.emit.call_args_list)
    with pytest.raises(ValueError, match="本轮实际召回"):
        await feedback(s, 1)


async def test_failed_followup_does_not_inherit_feedback(session):
    s = session
    seed(s, 1)
    await s.turn("Orchid")
    await feedback(s, 1)
    s.model.side_effect = ConnectionError("failed request")
    assert (await s.turn("继续"))[0] == 4
    with pytest.raises(ValueError, match="本轮实际召回"):
        await feedback(s, 1)


async def test_feedback_cannot_rate_a_replacement_until_sent(session):
    s = session
    seed(s, 1, 2, 3, 4)
    await s.turn("Orchid")
    assert "Evidence1" not in str(s.model.await_args.args[0])
    await feedback(s, 4, "wrong")
    assert "Evidence1" in str(s.memory.prepare().history)
    with pytest.raises(ValueError, match="本轮实际召回"):
        await feedback(s, 1)
    await s.turn("继续")
    assert "Evidence1" in str(s.model.await_args.args[0])
    await feedback(s, 1)
    s.project.change(["recall", "off"])
    s.project.change(["recall", "on"])
    with pytest.raises(ValueError, match="本轮实际召回"):
        await feedback(s, 1)


async def test_feedback_accumulates_successful_steps_and_rechecks_expiry(session, monkeypatch):
    s = session
    seed(s, 1)
    await s.begin("Orchid")
    await s.memory.request([])
    seed(s, 2, 3, 4)
    await s.memory.request([])
    assert "Evidence1" not in str(s.model.await_args.args[0])
    await feedback(s, 1, "wrong")
    s.project.change(["confirm", "1"])
    with pytest.raises(ValueError, match="本轮实际召回"):
        await feedback(s, 1)
    await feedback(s, 4)
    monkeypatch.setattr("yoke.experience.time.time", lambda: 1e11)
    with pytest.raises(ValueError, match="失效"):
        await feedback(s, 4)


def result(rows):
    return json.loads(next(row["output"] for row in rows if row.get("type") == "function_call_output"))


async def test_dynamic_task_step_does_not_issue_an_unreadable_reference(session):
    s = session
    tasks.command(s, ["start", "lab | a | b"])
    evidence = "证" * 550
    s.model.side_effect = [call("task_step", evidence=evidence), s.model.return_value]
    await s.turn("do first")
    data = result(s.model.await_args.args[0])
    assert "result_id" not in data and evidence in data["progress"]
    assert not s.results.records


@pytest.mark.parametrize("cause", ["revoke", "expire", "replace", "restore", "disabled"])
async def test_stale_references_disappear_only_in_request_copy(session, cause):
    s = session
    s.model.side_effect = [call("report"), s.model.return_value]
    await s.turn("read")
    ref = result(s.model.await_args.args[0])
    key = ref["result_id"]
    assert result(s.memory.prepare().history) == ref
    if cause == "revoke":
        s.policy.revoke()
    elif cause == "expire":
        now = s.tick()
        s.tick = lambda: now + 901
    elif cause == "replace":
        s.tools[0] = copy(s.tools[0])
    else:
        cfg = dict(s.cfg, context={}) if cause == "disabled" else s.cfg
        s = Session(cfg, AsyncMock(), [s.tools[0]], None, Mock(), AsyncMock())
        s.memory.restore()
    replay = result(s.memory.prepare().history)
    assert replay["text"] == ref["text"] and replay["readback"] == "result_unavailable"
    assert not {"result_id", "more", "next_offset", "tail_offset"} & replay.keys()
    assert result(s.history) == ref
    s.model.side_effect = None
    await s.memory.request([])
    assert result(s.model.await_args.args[0]) == replay
    if s.results:
        with pytest.raises(ToolError, match="expired"):
            await s.results.read(key, 0, 1)


def test_compaction_omits_readback_handles_but_preserves_ordinary_output(session):
    from yoke.compaction import excerpt

    ref = session.results.preview(session.tools[0], dict(text="example " * 250))
    row = dict(type="function_call_output", output=json.dumps(ref))
    assert excerpt(row, 1200) == "result " + ref["text"]
    ordinary = json.dumps(dict(result_id="report 712", text="example"))
    assert excerpt(dict(row, output=ordinary)) == "result " + ordinary
