"""A named task owns its evidence even when the enclosing turn fails."""

import json
from unittest.mock import AsyncMock

import pytest

from yoke import tasks
from yoke.core import Tool, schema
from yoke.sessions import Snapshot


def started(create, next_step="比对数量"):
    s = create()
    s.project.change(["learn", "on"])
    s.memory.fork("batch")
    tasks.command(s, ["start", f"核对批次 | 查询数据 | {next_step} | 记录结果"])
    return s


def restart(create):
    s = create()
    s.memory.snapshot = Snapshot(dict(s.cfg, session="batch"))
    s.memory.restore()
    return s


def record():
    return dict(
        type="function_call",
        call_id="step1",
        name="task_step",
        arguments=json.dumps(dict(evidence="已查")),
    )


async def continued(create):
    s = create()
    assert await s.turn("继续") == (0, "ok")
    return str(s.model.await_args.args[0])


@pytest.mark.parametrize("tool", [False, True])
@pytest.mark.parametrize("step", ["等待审批", "比对数量"])
async def test_progress_is_visible_at_checkpoint_even_if_the_reply_fails(memory_session, tool, step):
    s = started(memory_session, step)
    if tool:
        s.model.side_effect = [[record()], RuntimeError("lost reply")]
        assert (await s.turn("以后用 pnpm test。下次检查测试结果"))[0] == 4
        assert "pnpm test" not in s.project.change(["list"])
    else:
        tasks.command(s, ["done", "已查"])

    restored = restart(memory_session)
    assert restored.task["evidence"] == ["已查"]
    listed = restored.project.change(["tasks"])
    recalled = await continued(memory_session)
    assert "查询数据" not in listed + recalled
    assert "检查测试结果" not in listed + recalled
    if step == "等待审批":
        assert "T1 已暂停" in listed
        assert step not in listed + recalled
        assert "核对批次" not in recalled
        other = memory_session()
        assert (await other.turn("继续 T1"))[0] == 3
        other.model.assert_not_awaited()
    else:
        assert step in listed and step in recalled
    tasks.command(restored, ["done", "已核实"])
    assert "记录结果" in await continued(memory_session)


async def test_crash_between_snapshot_and_publish_cannot_replay_old_work(memory_session, monkeypatch):
    s = started(memory_session)
    save = s.memory.save

    def interrupt():
        save()
        raise InterruptedError

    monkeypatch.setattr(s.memory, "save", interrupt)
    with pytest.raises(InterruptedError):
        tasks.command(s, ["done", "已查"])
    assert restart(memory_session).task["evidence"] == ["已查"]
    assert "T1 已暂停" in s.project.change(["tasks"])
    assert "查询数据" not in await continued(memory_session)


@pytest.mark.parametrize("migrated", [False, True])
async def test_legacy_owner_needs_a_checkpoint_before_resuming(memory_session, migrated):
    s = started(memory_session)
    # Old releases checkpointed a successful tool but lost the SQLite update
    # when the subsequent model request failed.
    s.task["evidence"].append("已查")
    s.memory.save()
    with s.project.learning.exp._open(create=True) as db:
        db.execute("ALTER TABLE handoff DROP COLUMN checkpoint")
    if migrated:
        s.project.change(["learn", "on"])
    assert "查询数据" not in s.project.change(["tasks"])
    for prompt in ("继续", "继续 T1"):
        other = memory_session()
        code, message = await other.turn(prompt)
        assert code == 3 and "进度待核对" in message
        other.model.assert_not_awaited()
    restored = restart(memory_session)
    assert restored.task["evidence"] == ["已查"]
    tasks.command(restored, ["done", "已比对"])
    assert "记录结果" in await continued(memory_session)


async def test_tool_progress_on_another_branch_only_pauses_its_own_reminder(memory_session):
    other = memory_session()
    git = other.cfg["workspace"] / ".git"
    git.mkdir()
    head = git / "HEAD"
    head.write_text("ref: refs/heads/main\n")
    s = started(memory_session)
    head.write_text("ref: refs/heads/trial\n")
    other.memory.fork("trial")
    tasks.command(other, ["start", "核对批次 | 核对试验"])
    s.model.side_effect = [[record()], RuntimeError("lost reply")]
    assert (await s.turn("继续"))[0] == 4
    assert "核对试验" in await continued(memory_session)
    head.write_text("ref: refs/heads/main\n")
    assert "T1 已暂停" in other.project.change(["tasks"])
    assert "核对批次" not in await continued(memory_session)


@pytest.mark.parametrize("op,status", [("cancel", "已取消"), ("done", "已完成"), ("forget", "暂无")])
async def test_withdrawal_during_publication_wins(memory_session, monkeypatch, op, status):
    s = started(memory_session)
    other = memory_session()
    save = s.memory.save

    def withdraw():
        save()
        other.project.change([op, "T1"])

    monkeypatch.setattr(s.memory, "save", withdraw)
    tasks.command(s, ["done", "已查"])
    assert status in s.project.change(["tasks"])
    assert "核对批次" not in await continued(memory_session)


@pytest.mark.parametrize("initial", ["off", "on"])
async def test_tool_does_not_publish_across_learning_gap(memory_session, initial):
    s = started(memory_session)
    other = memory_session()
    other.project.change(["learn", initial])

    async def respond(*args):
        if s.model.await_count == 1:
            other.project.change(["learn", "off"])
            other.project.change(["learn", "on"])
            return [record()]
        return s.model.return_value

    s.model.side_effect = respond
    assert await s.turn("继续") == (0, "ok")
    assert restart(memory_session).task["evidence"] == ["已查"]
    assert "T1 已暂停" in other.project.change(["tasks"])
    assert "核对批次" not in await continued(memory_session)


async def test_invalid_or_stale_progress_does_not_hide_current_work(memory_session):
    s = started(memory_session)
    with pytest.raises(ValueError, match="证据"):
        tasks.command(s, ["done", " "])
    assert "查询数据" in await continued(memory_session)
    s.memory.fork("parallel")
    old = restart(memory_session)
    tasks.command(s, ["done", "已查"])
    tasks.command(old, ["done", "再次核实"])
    assert "比对数量" in await continued(memory_session)


async def test_unknown_write_cannot_be_advanced_in_same_batch(memory_session):
    s = started(memory_session)
    damaged = AsyncMock(side_effect=RuntimeError("lost response"))
    s.tools.append(Tool("write_file", "write", schema(), "write", damaged))
    write = dict(type="function_call", name="write_file", arguments="{}", call_id="unclear")
    s.model.side_effect = [[write, record()], s.model.return_value]
    await s.turn("检查批次")
    damaged.assert_awaited_once()
    restored = restart(memory_session)
    assert restored.unresolved == {"unclear"}
    assert not restored.task["evidence"]
    assert "查询数据" not in restored.project.change(["tasks"])
    other = memory_session()
    assert (await other.turn("继续 T1"))[0] == 3
    other.model.assert_not_awaited()
    tasks.command(restored, ["verify", "unclear"])
    assert "查询数据" in await continued(memory_session)


@pytest.mark.parametrize("fault", ["missing", "invalid", "advanced", "replaced"])
async def test_stale_snapshot_is_not_authority_to_repeat_an_action(memory_session, fault):
    s = started(memory_session)
    path = s.memory.snapshot.path
    if fault == "missing":
        path.unlink()
    elif fault == "invalid":
        path.write_text("{")
    else:
        if fault == "advanced":
            s.task["evidence"].append("已查")
        else:
            s.task["_handoff"] = "new-owner"
        s.memory.save()
    other = memory_session()
    assert (await other.turn("继续 T1"))[0] == 3
    other.model.assert_not_awaited()
