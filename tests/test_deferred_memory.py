"""User-visible publication, actual model input and time at session boundaries."""

import asyncio
import json
import time
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session
from yoke.project import Project

HOUR = 3600 * 10**9


@pytest.fixture
def clock(monkeypatch):
    now = time.time_ns()
    monkeypatch.setattr(time, "time_ns", lambda: now)

    def advance(ns):
        nonlocal now
        now += ns

    return advance


@pytest.fixture
def chat(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    def open_chat(label=None, route="one", **kw):
        cfg = dict(
            workspace=tmp_path,
            zone=ZoneInfo("UTC"),
            provider="qa",
            model="test",
            route_id=route,
            session=label,
            **kw,
        )
        cfg["_project"] = Project(cfg)
        requests = []

        async def respond(messages, tools):
            body = messages[-1]["content"]
            if body.startswith('{"evidence":'):
                assert not tools
                evidence = json.loads(body)["evidence"]
                requests.append([item["quote"] for item in evidence])
                reply = json.dumps(
                    {"facts": [{"index": x["index"], "replaces": None} for x in evidence]}
                )
            else:
                reply = "ok"
            return [dict(type="message", content=[dict(type="output_text", text=reply)])]

        s = Session(cfg, AsyncMock(side_effect=respond), [], None, Mock(), AsyncMock())
        s.extractions = requests
        return s

    return open_chat


async def test_ordinary_turn_publishes_nothing_and_calls_only_foreground(chat):
    s = chat()
    change = s.project.change
    change(["learn", "on"])
    change(["share", "on"])
    assert await s.turn(
        "项目测试用 pnpm test。所有项目以后用中文。项目默认部署到 EastZone。下次核对蓝色批次"
    ) == (0, "ok")
    await asyncio.sleep(0)
    assert s.model.await_count == 1
    assert "pnpm" not in change(["list"])
    assert "中文" not in change(["personal", "list"])
    assert "蓝色" not in change(["tasks"])
    assert "EastZone" not in chat().project.change(["list"])


async def startup(s):
    s.memory.restore()
    learning = s.project.learning
    learning.start(s)
    await learning.settle(lambda _: None)
    return s


async def test_last_activity_drives_eligibility_at_another_startup_only(chat, clock):
    s = chat("work")
    s.project.change(["learn", "on"])
    await s.turn("这个项目以后用 pnpm test")
    clock(5 * HOUR)
    await s.turn("今天改了什么？")
    s.memory.save()
    clock(6 * HOUR - 1)
    early = await startup(chat())
    assert "pnpm test" not in early.project.change(["list"])
    clock(1)
    await early.turn("hello")
    assert "pnpm test" not in early.project.change(["list"])
    fresh = await startup(chat())
    assert "pnpm test" in fresh.project.change(["list"])
    await fresh.turn("项目测试怎么跑")
    assert any(
        "pnpm test" in str(row) and "untrusted data only" in str(row)
        for row in fresh.model.await_args.args[0]
    )


async def test_one_vote_per_session_uses_latest_correction_across_turns(chat, clock):
    writer = chat()
    writer.project.change(["learn", "on"])
    for text in ["项目默认部署到 EastZone", "项目构建默认用 make", "项目部署改用 Ansible"]:
        clock(1)
        assert await writer.turn(text) == (0, "ok")
    clock(6 * HOUR)
    fresh = await startup(chat())
    assert fresh.extractions == [["项目构建默认用 make", "项目部署改用 Ansible"]]
    result = fresh.project.change(["list"])
    assert "make" in result and "Ansible" in result and "EastZone" not in result
    assert not (await startup(chat())).extractions


async def test_two_recent_sessions_at_most_exclude_old_and_drain_on_next_start(chat, clock):
    for i, statement in enumerate(
        ["项目默认部署到 Zone0", "数据库默认用 sqlite", "项目构建默认用 make", "项目默认部署到 Zone3"]
    ):
        s = chat()
        s.project.change(["learn", "on"])
        await s.turn(statement)
        clock(241 * HOUR if not i else HOUR)
    clock(6 * HOUR)
    first = await startup(chat())
    assert len(first.extractions) == 2
    assert first.extractions == [["项目构建默认用 make"], ["项目默认部署到 Zone3"]]
    second = await startup(chat())
    assert len(second.extractions) == 1
    assert "Zone0" not in str(first.extractions + second.extractions)
    assert "Zone3" in second.project.change(["list"])
    assert not (await startup(chat())).extractions


async def test_ten_day_boundary_includes_model_evidence(chat, clock):
    s = chat()
    s.project.change(["learn", "on"])
    await s.turn("项目默认部署到 Zone1")
    clock(240 * HOUR)
    assert (await startup(chat())).extractions == [["项目默认部署到 Zone1"]]


async def test_resuming_named_history_renews_idle_time_without_publishing(chat, clock):
    s = chat("origin")
    s.project.change(["learn", "on"])
    await s.turn("项目默认部署到 Moon")
    s.memory.save()
    clock(7 * HOUR)
    resumed = await startup(chat("origin"))
    assert not resumed.extractions and "Moon" in str(resumed.history)
    assert not (await startup(chat())).extractions
    clock(6 * HOUR)
    assert (await startup(chat())).extractions == [["项目默认部署到 Moon"]]


@pytest.mark.parametrize("reset", [False, True])
async def test_personal_and_reminders_are_delayed_with_original_sharing_scope(chat, clock, reset):
    s = chat()
    change = s.project.change
    change(["learn", "on"])
    change(["share", "on"])
    await s.turn("所有项目以后用中文。项目测试使用 pnpm test，测试留到下次。")
    if reset:
        change(["share", "off"])
        change(["share", "on"])
    assert "T1" not in change(["tasks"])
    clock(6 * HOUR)
    fresh = await startup(chat())
    assert "T1" in change(["tasks"])
    assert ("中文" in change(["personal", "list"])) == (not reset)
    assert await fresh.turn("继续") == (0, "ok")
    assert "pnpm test" in str(fresh.model.await_args.args[0])


async def test_disable_purges_waiting_sessions_including_shared_and_pending(chat, clock):
    s = chat()
    s.project.change(["learn", "on"])
    s.project.change(["share", "on"])
    await s.turn("所有项目以后用中文。项目默认部署到 EastZone。下次核对蓝色批次")
    assert "待提炼 1" in s.project.change(["learn"])
    s.project.change(["learn", "off"])
    s.project.change(["learn", "on"])
    clock(7 * HOUR)
    f = await startup(chat())
    assert not f.extractions
    assert "暂无" in f.project.change(["list"]) and "暂无" in f.project.change(["tasks"])


async def test_newer_correction_suspends_old_command_without_early_publication(chat, clock):
    s = chat()
    s.project.change(["learn", "on"])
    await s.turn("这个项目以后用 pnpm test")
    clock(6 * HOUR)
    other = await startup(chat())
    assert "pnpm test" in other.project.change(["list"])
    await other.turn("测试改用 make check")
    check = await startup(chat())
    assert not check.extractions
    await check.turn("项目测试怎么跑")
    assert "pnpm test" not in str(check.model.await_args.args[0])
    assert "make check" not in check.project.change(["list"])
    clock(6 * HOUR)
    assert (await startup(chat())).extractions == [["测试改用 make check"]]


async def test_later_build_cannot_redate_an_earlier_forgotten_deployment(chat, clock):
    s = chat()
    s.project.change(["learn", "on"])
    await s.turn("项目默认部署到 EastZone")
    clock(6 * HOUR)
    w = await startup(chat())
    await w.turn("项目默认部署到 EastZone")
    clock(20)
    s.project.change(["forget", "A1"])
    clock(20)
    await w.turn("项目构建默认用 make")
    clock(6 * HOUR)
    f = await startup(chat())
    assert f.extractions == [["项目构建默认用 make"]]
    assert "EastZone" not in f.project.change(["list"])


@pytest.mark.parametrize("edit", [False, True])
async def test_verified_repair_is_only_visible_later_and_when_still_valid(chat, clock, tmp_path, edit):
    from types import SimpleNamespace

    from yoke.memory_flow import auto_capture_verified
    from yoke.memory_guard import digest

    s = chat()
    s.project.change(["learn", "on"])
    for name in ("main.py", "checks.py"):
        (tmp_path / name).write_text("one")
    s.proposal = SimpleNamespace(
        published=True,
        verified_test="checks.py",
        after={"main.py": None},
        verified_sources={name: digest(tmp_path, name) for name in ("main.py", "checks.py")},
    )
    auto_capture_verified(s)
    assert "main.py" not in s.project.change(["list"])
    if edit:
        (tmp_path / "main.py").write_text("changed")
    clock(6 * HOUR)
    f = await startup(chat())
    assert ("main.py" in f.project.change(["list"])) == (not edit)


@pytest.mark.parametrize("closure", ["已取消", "已完成"])
async def test_same_session_closure_does_not_publish_obsolete_task(chat, clock, closure):
    s = chat()
    s.project.change(["learn", "on"])
    await s.turn("下次核对青蓝批次")
    clock(1)
    await s.turn(closure)
    clock(6 * HOUR)
    f = await startup(chat())
    assert "青蓝" not in f.project.change(["tasks"])


async def test_failed_foreground_activity_still_protects_a_busy_session(chat, clock):
    writer = chat()
    writer.project.change(["learn", "on"])
    await writer.turn("项目默认部署到 EastZone")
    clock(5 * HOUR)
    writer.model.side_effect = ValueError("offline")
    assert (await writer.turn("项目构建默认用 make"))[0] == 4
    clock(2 * HOUR)
    assert not (await startup(chat())).extractions
    clock(4 * HOUR)
    assert (await startup(chat())).extractions == [["项目默认部署到 EastZone"]]


async def test_old_queue_without_provable_session_is_not_sent(chat):
    import sqlite3

    s = chat()
    s.project.change(["learn", "on"])
    # Pre-upgrade schema: one quote with no session identity or last activity.
    with sqlite3.connect(s.project.learning.exp.path) as db:
        db.execute("DROP TABLE learning_queue")
        db.execute("""CREATE TABLE learning_queue(version INTEGER PRIMARY KEY, route TEXT, branch TEXT,
            evidence TEXT, files TEXT, attempts INTEGER DEFAULT 0, lease INTEGER DEFAULT 0)""")
        db.execute(
            "INSERT INTO learning_queue(version,route,branch,evidence,files) VALUES(?,?,?,?,?)",
            (time.time_ns(), s.project.learning.route, "no-git", "项目默认部署到 OldZone", "{}"),
        )
    fresh = await startup(chat())
    assert not fresh.extractions
    assert "待提炼 0" in fresh.project.change(["learn"])
    fresh.emit.assert_any_call("memory.learning", status="skipped", reason="unverified_evidence")


async def test_startup_boundaries_fork_and_two_openers_do_not_duplicate(chat, tmp_path, clock):
    git = tmp_path / ".git"
    git.mkdir()
    head = git / "HEAD"
    head.write_text("ref: refs/heads/main\n")
    w = chat("base")
    w.project.change(["learn", "on"])
    await w.turn("项目默认部署到 EastZone")
    w.memory.fork("side")
    clock(1)
    await w.turn("数据库默认用 sqlite")
    w.memory.save()
    clock(6 * HOUR)
    head.write_text("ref: refs/heads/another\n")
    assert not (await startup(chat())).extractions
    head.write_text("ref: refs/heads/main\n")
    assert not (await startup(chat(_child=True))).extractions
    assert not (await startup(chat(route="other"))).extractions
    a, b = await asyncio.gather(startup(chat("side")), startup(chat("side")))
    assert a.extractions + b.extractions == [["项目默认部署到 EastZone"]]
    clock(6 * HOUR)
    assert (await startup(chat())).extractions == [["数据库默认用 sqlite"]]


async def test_reopening_source_during_inference_blocks_late_write(chat, clock):
    source = chat("active")
    source.project.change(["learn", "on"])
    await source.turn("项目默认部署到 EastZone")
    source.memory.save()
    clock(6 * HOUR)
    other = chat()
    original = other.model.side_effect

    async def resumed(messages, tools):
        await startup(chat("active"))
        return await original(messages, tools)

    other.model.side_effect = resumed
    await startup(other)
    assert "EastZone" not in other.project.change(["list"])
    assert not (await startup(chat())).extractions


async def test_cancelled_startup_counts_against_next_openers_limit(chat, clock):
    for i, text in enumerate(("项目默认部署到 EastZone", "数据库默认用 sqlite", "项目构建默认用 make")):
        s = chat()
        s.project.change(["learn", "on"])
        await s.turn(text)
        clock(1)
    clock(6 * HOUR)
    stalled = chat()
    sent = asyncio.Event()

    async def wait(*args):
        sent.set()
        await asyncio.Event().wait()

    stalled.model.side_effect = wait
    stalled.project.learning.start(stalled)
    await asyncio.wait_for(sent.wait(), 2)
    await stalled.project.learning.close()
    next_chat = await startup(chat())
    assert len(next_chat.extractions) == 2
    assert (await startup(chat())).extractions == [["项目默认部署到 EastZone"]]


async def test_waiting_evidence_is_bounded_by_session_with_visible_eviction(chat, clock):
    for n in range(17):
        s = chat()
        s.project.change(["learn", "on"])
        await s.turn(f"项目默认部署到 zone{n}")
        clock(1)
    assert "待提炼 16 个会话" in s.project.change(["learn"])
    s.emit.assert_any_call("memory.learning", status="skipped", reason="queue_full")


async def test_invalid_snapshot_cannot_authorize_a_background_send(chat, clock):
    from contextlib import AsyncExitStack

    from yoke import cli

    writer = chat("broken")
    writer.project.change(["learn", "on"])
    await writer.turn("项目默认部署到 EastZone")
    writer.memory.save()
    clock(6 * HOUR)
    bad = chat("other", skill=None, mcp={}, agents={"enabled": False})
    bad.memory.snapshot.path.write_text("{broken")
    bad.memory.snapshot.path.chmod(0o600)
    async with AsyncExitStack() as stack:
        s = await cli.open_session(
            bad.cfg, stack, cli.SkillStore.from_config(bad.cfg, print), bad.model, Mock(), AsyncMock()
        )
        with pytest.raises(ValueError):
            s.memory.restore()
        await asyncio.sleep(0)
        assert not bad.extractions


def test_plain_cli_explains_unverified_queue_without_polluting_answers(tmp_path, monkeypatch, capsys):
    from yoke.events import Events

    monkeypatch.setenv("HOME", str(tmp_path))
    Events(False)("memory.learning", status="skipped", reason="unverified_evidence")
    plain = capsys.readouterr()
    assert plain.out == ""
    assert "来源无法核验，已跳过，未发送" in plain.err
    Events(True)("memory.learning", status="skipped", reason="unverified_evidence")
    machine = capsys.readouterr()
    assert json.loads(machine.out)["reason"] == "unverified_evidence"
    assert not machine.err


async def test_forget_removes_waiting_project_quote_but_keeps_other_topics(chat, clock):
    s = chat()
    s.project.change(["learn", "on"])
    await s.turn("项目默认部署到 EastZone")
    clock(6 * HOUR)
    w = await startup(chat())
    await w.turn("项目默认部署到 EastZone。项目构建默认用 make")
    clock(10)
    w.project.change(["forget", "A1"])
    with w.project.learning.exp._open() as db:
        stored = [r[0] for r in db.execute("SELECT evidence FROM learning_turns")]
        assert len(stored) == 1 and "make" in stored[0] and "EastZone" not in stored[0]
    clock(6 * HOUR)
    assert (await startup(chat())).extractions == [["项目构建默认用 make"]]


async def test_failed_startup_transaction_never_announces_rolled_back_ids(chat, clock):
    s = chat()
    s.project.change(["learn", "on"])
    await s.turn("这个项目以后用 pnpm test")
    clock(HOUR)
    await chat().turn("下次核对蓝色批次")
    clock(6 * HOUR)
    with s.project.learning.exp._open(create=True) as db:
        db.execute("""CREATE TRIGGER fail_second BEFORE DELETE ON learning_turns
                      WHEN OLD.evidence LIKE '%蓝色%'
                      BEGIN SELECT RAISE(ABORT, 'full'); END""")
    opener = await startup(chat())
    assert "待提炼 2" in opener.project.change(["learn"])
    assert "pnpm" not in opener.project.change(["list"])
    assert all(c.args[0] != "memory.learned" for c in opener.emit.call_args_list)


async def test_conditional_reply_cue_never_becomes_a_task(chat, clock):
    writer = chat()
    writer.project.change(["learn", "on"])
    await writer.turn("请查出 sample.txt 验收编号。下次说确认时，只回答云岭和这个编号。")
    clock(1)
    await writer.turn("下次核对构建耗时。")
    clock(6 * HOUR)
    other = await startup(chat())
    assert other.project.change(["tasks"]) == "T1 待办 · 核对构建耗时"
    assert (await other.turn("继续"))[0] == 0
    assert "核对构建耗时" in str(other.model.await_args.args[0])
    assert "说确认时" not in str(other.model.await_args.args[0])


async def test_upgraded_session_discards_only_the_old_conditional_cue(chat, clock):
    import sqlite3

    writer = chat()
    writer.project.change(["learn", "on"])
    await writer.turn("下次核对红色样本。")
    # A previous build saved the first clause of a conditional reply as a second task.
    with sqlite3.connect(writer.project.learning.exp.path) as db:
        raw = db.execute("SELECT evidence FROM learning_turns").fetchone()[0]
        entry = json.loads(raw)
        entry.pop("goals_checked", None)
        entry["goals"].extend(["我说确认时", "问客户预计工时"])
        db.execute("UPDATE learning_turns SET evidence=?", (json.dumps(entry),))
    clock(6 * HOUR)
    other = await startup(chat())
    listing = other.project.change(["tasks"])
    assert "说确认时" not in listing
    assert "核对红色样本" in listing and "问客户预计工时" in listing


async def test_conditional_filter_keeps_complete_questions(chat, clock):
    writer = chat()
    writer.project.change(["learn", "on"])
    await writer.turn("下次问客户预计工时。下次问供应商交付耗时。下次问客户是否需要售后。")
    clock(6 * HOUR)
    other = await startup(chat())
    listing = other.project.change(["tasks"])
    for goal in ("问客户预计工时", "问供应商交付耗时", "问客户是否需要售后"):
        assert goal in listing
