"""An input cannot change its reminder identity while the model is responding."""

import hashlib

import pytest

from yoke import handoffs, memory_clock, tasks


def start(session, name, goal):
    session.memory.fork(name)
    tasks.command(session, ["start", f"{goal} | 查询数据 | 比较数量"])


def use_legacy_key(session):
    """Reproduce the case-folded key and its clock from an older database."""
    with session.project.learning.exp._open(create=True) as db:
        row = db.execute("SELECT * FROM handoff WHERE id=1").fetchone()
        key = hashlib.sha256(row["goal"].casefold().encode()).hexdigest()
        db.execute("UPDATE handoff SET topic=? WHERE id=1", (key,))
        db.execute("DELETE FROM experience_clock")
        memory_clock.advance(db, row["route"], row["branch"], "handoff:" + key, row["updated"])
        return row["route"], row["branch"]


@pytest.mark.parametrize("kind", ["ordinary", "named", "legacy"])
async def test_forgetting_during_reply_prevents_recreation_but_allows_new_input(memory_session, kind):
    owner, writer = memory_session(), memory_session()
    owner.project.change(["learn", "on"])
    goal = "检查蓝色批次"
    if kind == "ordinary":
        assert await owner.turn("下次" + goal) == (0, "ok")
    else:
        start(owner, "blue", goal)
        if kind == "legacy":
            use_legacy_key(owner)

    async def forget(*args):
        owner.project.change(["forget", "T1"])
        return writer.model.return_value

    writer.model.side_effect = forget
    assert await writer.turn("下次" + goal) == (0, "ok")
    assert "暂无" in memory_session().project.change(["tasks"])
    assert (await memory_session().turn("继续 T1"))[0] == 3
    assert await memory_session().turn("下次" + goal) == (0, "ok")
    if kind != "ordinary":
        tasks.command(owner, ["done", "查完"])
        tasks.command(owner, ["clear"])
    assert owner.project.change(["tasks"]) == f"T2 待办 · {goal}"


@pytest.mark.parametrize("legacy", [False, True])
async def test_named_case_variants_have_independent_steps_and_clocks(memory_session, legacy):
    upper, lower = memory_session(), memory_session()
    upper.project.change(["learn", "on"])
    start(upper, "upper", "运行 pytest -k Case")
    if legacy:
        use_legacy_key(upper)
    start(lower, "lower", "运行 pytest -k case")
    tasks.command(upper, ["done", "查完"])
    listed = lower.project.change(["tasks"])
    assert "T1 待办 · 运行 pytest -k Case → 比较数量" in listed
    assert "T2 待办 · 运行 pytest -k case → 查询数据" in listed
    upper.project.change(["forget", "T1"])
    tasks.command(lower, ["done", "查完"])
    assert lower.project.change(["tasks"]) == "T2 待办 · 运行 pytest -k case → 比较数量"


async def test_named_and_ordinary_redeclarations_keep_one_id_and_replace_ownership(memory_session):
    owner, writer = memory_session(), memory_session()
    writer.project.change(["learn", "on"])
    assert await writer.turn("下次检查蓝色批次") == (0, "ok")
    start(owner, "owner", "检查蓝色批次")
    assert writer.project.change(["tasks"]) == "T1 待办 · 检查蓝色批次 → 查询数据"
    assert await writer.turn("下次检查蓝色批次") == (0, "ok")
    tasks.command(owner, ["done", "查完"])
    tasks.command(owner, ["clear"])
    assert writer.project.change(["tasks"]) == "T1 待办 · 检查蓝色批次"


def test_legacy_forget_only_blocks_the_same_goal_route_and_branch(memory_session):
    owner = memory_session()
    owner.project.change(["learn", "on"])
    start(owner, "upper", "检查 Case")
    route, branch = use_legacy_key(owner)
    exp = owner.project.learning.exp
    with exp._open(create=True) as db:
        before = db.execute("SELECT updated FROM handoff").fetchone()[0] + 1
    owner.project.change(["forget", "T1"])
    with exp._open(create=True) as db:
        for scope in ((route, branch), (route, "different"), ("other", branch)):
            handoffs.update(db, scope, "下次检查 Case。下次检查 case", version=before)
        rows = db.execute("SELECT route,branch,goal FROM handoff").fetchall()
    assert {tuple(row) for row in rows} == {
        (route, branch, "检查 case"),
        (route, "different", "检查 Case"),
        (route, "different", "检查 case"),
        ("other", branch, "检查 Case"),
        ("other", branch, "检查 case"),
    }
