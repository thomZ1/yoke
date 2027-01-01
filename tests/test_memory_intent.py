"""Input-time intent across turns, other sessions, and named snapshots."""

import json

import pytest

from yoke import tasks
from yoke.sessions import Snapshot


def start(s):
    s.project.change(["learn", "on"])
    s.memory.fork("demo")
    tasks.command(s, ["start", "蓝色批次 | 查询数据 | 比较数量 | 记录结果"])


def restore(s):
    s.memory.snapshot = Snapshot(dict(s.cfg, session="demo"))
    s.memory.restore()
    return s


async def request(s, text):
    assert await s.turn(text) == (0, "ok")
    return " ".join(
        row["content"] for row in s.model.await_args.args[0] if row.get("role") == "developer"
    )


@pytest.mark.parametrize("op,status", [("cancel", "已取消"), ("done", "已完成"), ("forget", "暂无")])
async def test_removed_reminder_stays_removed_after_restore_and_progress(memory_session, op, status):
    s = memory_session()
    start(s)
    s.project.change([op, "T1"])
    resumed = restore(memory_session())
    await request(resumed, "你好")
    assert "比较数量" in tasks.command(resumed, ["done", "已查"])
    assert status in resumed.project.change(["tasks"])
    assert "蓝色批次" not in await request(memory_session(), "继续")


async def test_progress_requires_original_branch_and_new_evidence(memory_session):
    s = memory_session()
    git = s.cfg["workspace"] / ".git"
    git.mkdir()
    head = git / "HEAD"
    head.write_text("ref: refs/heads/main\n")
    start(s)
    head.write_text("ref: refs/heads/trial\n")
    await request(s, "你好")
    tasks.command(s, ["done", "已查"])
    assert "暂无" in s.project.change(["tasks"])
    head.write_text("ref: refs/heads/main\n")
    await request(s, "你好")
    assert "T1 已暂停" in s.project.change(["tasks"])
    assert "查询数据" not in await request(memory_session(), "继续")
    assert (await memory_session().turn("继续 T1"))[0] == 3
    resumed = restore(memory_session())
    step = dict(
        type="function_call",
        call_id="step1",
        name="task_step",
        arguments=json.dumps(dict(evidence="ok")),
    )
    resumed.model.side_effect = [[step], resumed.model.return_value]
    await request(resumed, "继续")
    assert resumed.task["_handoff"] not in str(resumed.model.await_args_list)
    assert "记录结果" in await request(memory_session(), "继续")
    tasks.command(resumed, ["done", "记完"])
    tasks.command(resumed, ["clear"])
    assert "T1 已完成" in resumed.project.change(["tasks"])


def test_redeclaration_disowns_old_task(memory_session):
    s = memory_session()
    start(s)
    other = memory_session()
    other.memory.fork("second")
    tasks.command(other, ["start", "蓝色批次 | 新计划"])
    tasks.command(s, ["done", "已查"])
    tasks.command(s, ["clear"])
    assert "T1 待办 · 蓝色批次 → 新计划" in other.project.change(["tasks"])


def test_legacy_task_and_schema_do_not_claim_existing_reminder(memory_session):
    s = memory_session()
    start(s)
    s.task.pop("_handoff")
    with s.project.learning.exp._open(create=True) as db:
        db.execute("ALTER TABLE handoff DROP COLUMN owner")
        db.execute("ALTER TABLE handoff DROP COLUMN progress")
    tasks.command(s, ["done", "已查"])
    assert "查询数据" in s.project.change(["tasks"])
    tasks.command(s, ["clear"])
    tasks.command(s, ["start", "蓝色批次 | 新计划"])
    assert "新计划" in s.project.change(["tasks"])


@pytest.mark.parametrize("text,op,label", [("已完成", "done", "已完成"), ("取消了", "cancel", "已取消")])
async def test_ambiguous_closure_is_local_and_does_not_guess(memory_session, text, op, label):
    s = memory_session()
    s.project.change(["learn", "on"])
    await request(s, "下次检查红色。下次检查蓝色。")
    await request(s, "继续 T1")
    s.model.reset_mock()
    code, note = await s.turn(text)
    assert code == 3 and f"/memory {op} T" in note
    s.model.assert_not_awaited()
    assert s.project.change(["tasks"]).count("待办") == 2
    s.project.change(["forget", "T1"])
    await request(s, text)
    assert f"T2 {label}" in s.project.change(["tasks"])


@pytest.mark.parametrize("initial", [False, True])
async def test_close_does_not_apply_to_new_or_reopened_target(memory_session, initial):
    s, other = memory_session(), memory_session()
    s.project.change(["learn", "on"])
    if initial:
        await request(s, "下次检查红色")

    async def switch(*args):
        if initial:
            other.project.change(["cancel", "T1"])
        await request(other, "下次检查红色")
        return s.model.return_value

    s.model.side_effect = switch
    await request(s, "已完成")
    assert "T1 待办" in s.project.change(["tasks"])


@pytest.mark.parametrize(
    "initial,changes,shared",
    [
        ("off", [], False),
        ("off", ["on"], False),
        ("on", ["off"], False),
        ("on", ["off", "on"], False),
        ("on", ["on"], True),
        ("on", [], True),
    ],
)
async def test_sharing_requires_uninterrupted_consent(memory_session, initial, changes, shared):
    s, other, peer = memory_session(), memory_session(), memory_session("peer")
    s.project.change(["learn", "on"])
    s.project.change(["share", initial])
    peer.project.change(["share", "on"])
    # An existing database can be read before any migration.
    with s.project.learning.exp._open(create=True) as db:
        db.execute("ALTER TABLE learning DROP COLUMN share_epoch")

    async def switch(*args):
        for value in changes:
            other.project.change(["share", value])
        return s.model.return_value

    s.model.side_effect = switch
    await request(s, "以后所有项目都用中文交接。这个项目以后用 pnpm test")
    assert "pnpm test" in await request(memory_session(), "测试")
    assert ("中文交接" in await request(peer, "hello")) == shared
    other.project.change(["share", "on"])
    await request(other, "以后所有项目都用中文交接")
    assert "中文交接" in await request(memory_session("peer"), "hello")
