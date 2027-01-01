"""Task checkpoints: inspect actual private snapshots across independent Sessions."""

import json
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session, Tool, schema
from yoke.tasks import command


def call(cid, name="write_file", **kwargs):
    return dict(type="function_call", name=name, arguments=json.dumps(kwargs), call_id=cid)


def answer(text):
    return [dict(type="message", role="assistant", content=[dict(type="output_text", text=text)])]


@pytest.fixture
def create(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))

    def build(*items, **extra):
        cfg = dict(
            session="named", workspace=tmp_path, provider="test", model="one", zone=ZoneInfo("UTC")
        )
        tool = Tool("write_file", "mutate", schema(), "write", AsyncMock(return_value={}))
        session = Session(
            cfg | extra, AsyncMock(side_effect=items), [tool], None, Mock(), AsyncMock(return_value=True)
        )
        session.memory.restore()
        return session

    return build


async def test_crash_snapshot_closes_batch_and_freezes_actions(create):
    s = create([call("first"), call("second")], answer("ok"))
    snapshots = []

    async def inspect():
        snapshots.append(create([call("forbidden")]))
        return {"marker": "test"}

    s.tools[0].handler.side_effect = inspect
    assert await s.turn("write twice") == (0, "ok")
    one, two = snapshots
    assert one.unresolved == {"first"}
    assert two.unresolved == {"second"}
    assert "test" in str(two.history)
    assert [item["call_id"] for item in one.history[-2:]] == ["first", "second"]
    assert "interrupted" in one.history[-1]["output"]
    assert await one.turn("again") == (3, "denied")
    one.tools[0].handler.assert_not_called()
    assert not create().unresolved


async def test_pending_verify_and_freeze(create):
    s = create()
    s.unresolved.add("u")
    s.memory.save()
    t = create([call("no")])
    assert await t.turn("again") == (3, "denied")
    t.tools[0].handler.assert_not_called()
    with pytest.raises(ValueError):
        command(t, ["clear"])
    command(t, ["verify", "u"])
    assert not create().unresolved


async def test_budget_and_step_survive_compaction_restart(create):
    s = create(
        [call("1", "task_step", evidence="marker")],
        answer("x" * 5000),
        answer("y" * 5000),
        answer("ok"),
        task={"max_calls": 1},
    )
    command(s, ["start", "goal | read | write"])
    assert await s.turn("read evidence") == (0, "x" * 5000)
    await s.turn("second")
    await s.turn("third")
    assert await s.memory.compact()
    s.memory.save()
    t = create([call("over")])
    assert "marker" in command(t, [])
    assert await t.turn("try") == (5, "task_call_limit")
    t.tools[0].handler.assert_not_called()
    sent = t.model.await_args.args[0]
    saved = [i for i, row in enumerate(sent) if str(row.get("content")).startswith("Saved task ")]
    assert len(saved) == 1 and "marker" in sent[saved[0]]["content"]
    assert saved[0] < len(sent) - 1 and sent[-1]["content"] == "try"
    t.task["deadline"] = 0
    assert await t.turn("again") == (5, "task_deadline")


def test_manual_progress_and_limits(create):
    s = create()
    with pytest.raises(ValueError):
        command(s, ["start", "missing steps"])
    command(s, ["start", "goal | one"])
    command(s, ["done", "note"])
    with pytest.raises(ValueError):
        command(s, ["done", "again"])
    assert "note" in command(create(), [])
    command(s, ["clear"])
    assert create().task is None


async def test_recent_results_are_bounded_and_saved(create):
    s = create([call(str(i)) for i in range(8)], answer("ok"))
    command(s, ["start", "goal | one"])
    s.tools[0].handler.return_value = {"marker": "x" * 400}
    assert await s.turn("collect") == (0, "ok")
    restored = create()
    assert len(restored.task["recent"]) == 6
    name, excerpt = restored.task["recent"][-1]
    assert name == "write_file" and "marker" in excerpt and len(excerpt) < 200
