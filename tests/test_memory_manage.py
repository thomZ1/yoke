"""Check visible reference round trips, provenance and cross-store revocation."""

import re
import sqlite3
from types import SimpleNamespace

import pytest
from idle_history import after_idle

from yoke.commands import execute
from yoke.memory_ref import parse
from yoke.project import Project


@pytest.fixture
def app(memory_session):
    session = memory_session(route=None)
    msg = []
    ui = SimpleNamespace(session=session, note=msg.append)

    async def run(command):
        await execute(ui, "/memory " + command)
        return msg.pop()

    session.project.change(["learn", "on"])
    return session, run


@pytest.mark.parametrize(
    "bad", ["A0", "00", "-1", "T1.1", "1e2", "#", "##G1", "GA1", "G9223372036854775808"]
)
def test_reject_ambiguous_ids(bad):
    with pytest.raises(ValueError):
        parse(bad)


async def seed(s, run):
    await run("propose team orbit")
    await run("confirm #1")
    await run("share on")
    await s.turn("这个项目以后用 pnpm test，下次核对蓝色批次。")
    await s.turn("以后所有项目都用中文交接")


@pytest.mark.parametrize("command", ["personal forget #G1", "personal forget 1", "forget #g1"])
async def test_round_trip_personal(app, command):
    s, run = app
    await seed(s, run)
    assert "#G1" in await run("personal list")
    assert "#G1" in await run("personal show 1")
    with pytest.raises(ValueError):
        await run("personal forget #A1")
    assert "#G1" in await run(command)
    assert "orbit" in await run("show #1")
    assert "pnpm" in await run("show A1")
    assert "蓝色" in await run("show #T1")
    assert "#G1" not in await run("list")


async def test_preview_and_validate_every_target(app):
    s, run = app
    await seed(s, run)
    stores = [s.project.experience, s.project.learning.exp, s.project.learning.shared]
    before = [store.path.read_bytes() for store in stores]
    result = await run("preview #1 a1 #T1 G1 A1")
    assert "预览 4 条" in result and "仅删除任务" in result
    assert result.splitlines()[-3:] == ["/memory forget 1", "/memory forget A1 T1", "/memory forget G1"]
    assert [store.path.read_bytes() for store in stores] == before
    with pytest.raises(ValueError):
        await run("forget 1 A1 T1 G999")
    assert [store.path.read_bytes() for store in stores] == before
    await run("share off")
    with pytest.raises(ValueError):
        await run("forget A1 G1")
    await run("share on")
    with pytest.raises(ValueError, match="跨库"):
        await run("forget G1 #1 T1 #A1")
    with pytest.raises(ValueError, match="不存在"):
        await run("forget A1 T999")
    assert "orbit" in await run("show 1") and "中文" in await run("show G1")
    assert "#A1" in await run("forget T1 #A1")
    await run("forget #1")
    await run("forget G1")
    assert "暂无相关" in await run("list")
    assert "暂无任务" in await run("tasks")
    for store in stores:
        with store._open() as db:
            assert not db.execute("SELECT * FROM memory_source").fetchall()


async def test_keep_other_sources_and_forget_last(app):
    s, run = app
    await s.turn("这个项目以后用 pnpm test")
    await s.turn("这个项目以后用 pnpm test")
    summary = await run("show #A1")
    assert re.findall(r"^S\d+", summary, re.M) == ["S1", "S2"]
    assert "保留" in await run("preview-source #A1 S1")
    assert "S1" in await run("show A1")
    assert "保留" in await run("forget-source A1 S1")
    with pytest.raises(ValueError):
        await run("forget-source A1 S1")
    assert s.project.learning.exp.recall("pnpm")
    assert "最后一条" in await run("preview-source A1 S2")
    assert "撤销" in await run("forget-source #A1 S2")
    assert not s.project.learning.exp.recall("pnpm")
    await s.turn("这个项目以后用 pnpm test")
    assert "S3" in await run("show A2")


async def test_replacement_never_redirects_old_deletes(app):
    s, run = app
    await s.turn("这个项目以后用 pnpm test")
    await s.turn("以后改用 bun test")
    assert "已由 #A2 替代" in await run("show A1")
    assert "替代 #A1" in await run("show #A2")
    for cmd in ("forget A1", "forget A2 A1", "forget-source A2 S1"):
        with pytest.raises(ValueError):
            await run(cmd)
    assert "bun" in await run("show A2")
    await run("forget A2")
    with pytest.raises(ValueError):
        await run("show A1")


async def test_quarantine_and_branch_route_scope(app):
    s, run = app
    root = s.cfg["workspace"]
    package = root / "package.json"
    package.write_text("original")
    await seed(s, run)
    assert "package.json" in await run("show A1")
    package.write_text("changed")
    result = await run("show A1")
    assert "来源已变化" in result and "pnpm" not in result
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("other")
    for cmd in ("show A1", "forget T1", "preview A1", "forget-source A1 S1"):
        with pytest.raises(ValueError):
            await run(cmd)
    other = Project(dict(workspace=root, provider="another"))
    other.change(["share", "on"])
    with pytest.raises(ValueError):
        other.change(["forget", "G1"])
    assert "#G1" in await run("show G1")


@pytest.fixture
def legacy_store(app):
    s, _ = app
    path = s.project.experience.path
    path.touch(mode=0o600)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE experience(id INTEGER PRIMARY KEY,source TEXT,content TEXT,expires REAL)"
        )
        db.execute("INSERT INTO experience VALUES(1,'old','legacy',NULL)")
    return path


async def test_legacy_source_preview_does_not_migrate(app, legacy_store):
    s, run = app
    path = legacy_store
    old = path.read_bytes()
    assert "S0" in await run("show 1")
    assert "最后一条" in await run("preview-source 1 S0")
    assert path.read_bytes() == old
    await run("forget-source 1 S0")
    assert "legacy" not in await run("list")


async def test_retired_legacy_number_cannot_delete_newer_record(app, legacy_store):
    s, run = app
    await run("forget 1")
    await run("propose owner NewMarker")
    with pytest.raises(ValueError):
        await run("forget #1")
    assert "NewMarker" in await run("show 2")


@pytest.mark.parametrize("legacy", [True, False])
async def test_delete_tip_invalidates_every_older_number(app, legacy):
    s, run = app
    for tool in ("pnpm", "bun", "npm", "yarn"):
        await s.turn(f"这个项目以后用 {tool} test")
    assert "#A2" in await run("show A1")
    exp = s.project.learning.exp
    if legacy:
        with exp._open(create=True) as db:
            db.execute("DELETE FROM experience WHERE id=4")
            db.execute("DELETE FROM memory_replacement WHERE successor=4")
    else:
        await run("forget-source A4 S4")
        with exp._open() as db:
            assert not db.execute("SELECT * FROM memory_replacement").fetchall()
    for n in range(1, 5):
        with pytest.raises(ValueError, match="不存在"):
            await run(f"show A{n}")


@pytest.mark.parametrize("kind", ["A", "G"])
@pytest.mark.parametrize("op", ["forget", "forget-source"])
async def test_scope_checked_after_waiting_for_write_lock(app, kind, op, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    s, run = app
    await seed(s, run)
    project = s.project
    store = project.learning.exp if kind == "A" else project.learning.shared
    waiting = Event()
    connect = sqlite3.connect

    def observe(path, *args, **kwargs):
        db = connect(path, *args, **kwargs)
        if store.path.name in str(path):
            db.set_trace_callback(lambda sql: waiting.set() if sql == "BEGIN IMMEDIATE" else None)
        return db

    monkeypatch.setattr(sqlite3, "connect", observe)
    args = [op, kind + "1"] + (["S1"] if op == "forget-source" else [])
    with ThreadPoolExecutor(max_workers=1) as pool:
        with connect(store.path) as blocker:
            blocker.execute("BEGIN IMMEDIATE")
            future = pool.submit(project.change, args)
            assert waiting.wait(2)
            if kind == "A":
                git = project.experience.root / ".git"
                git.mkdir()
                (git / "HEAD").write_text("other")
            else:
                Project(s.cfg).change(["share", "off"])
        with pytest.raises(ValueError, match="分支|共享"):
            future.result(timeout=3)
    with store._open() as db:
        assert db.execute("SELECT count(*) FROM experience").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM memory_source").fetchone()[0] == 1


async def test_batch_rolls_back_when_second_target_fails(app):
    s, run = app
    await seed(s, run)
    exp = s.project.learning.exp
    with exp._open(create=True) as db:
        db.execute("""CREATE TRIGGER abort_delete BEFORE DELETE ON handoff
                      BEGIN SELECT RAISE(ABORT, 'blocked'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        await run("forget A1 T1")
    assert "pnpm" in await run("show A1")
    assert "S1" in await run("show A1")
    assert "蓝色" in await run("show T1")


@pytest.mark.parametrize("operation", ["cancel", "done", "forget"])
async def test_late_reminder_cannot_reopen_or_recreate_task(app, operation):
    from yoke.memory_flow import begin_memory, finish_memory

    s, run = app
    text = "下次核对蓝色批次"
    await s.turn(text)
    begin_memory(s, text)
    await run(operation + " T1")
    before = await run("tasks")
    finish_memory(s, text)
    after_idle(s)
    assert before == await run("tasks")
    await s.turn(text)
    assert "待办" in await run("tasks")
