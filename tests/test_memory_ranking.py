"""Exercise the turn entry point and the actual messages offered to a model."""

import json
from unittest.mock import AsyncMock

import pytest

from yoke import handoffs
from yoke.memory_flow import record_feedback
from yoke.memory_guard import branch_key


def confirm(session, text, *, facet=None):
    exp = session.project.experience
    exp.change(["propose", "team", text], facet=facet)
    exp.change(["confirm", str(exp._find("")[0]["id"])])


async def request(session, text):
    assert await session.turn(text) == (0, "ok")
    messages = session.model.await_args.args[0]
    blocks = [
        r["content"]
        for r in messages
        if r.get("role") == "developer" and "untrusted data only" in r["content"]
    ]
    if not blocks:
        return []
    (raw,) = blocks
    data = raw[raw.index("[{") :]
    assert len(data.encode()) <= 2048
    items = json.loads(data)
    assert len(items) <= 3
    assert all(set(item) == {"id", "source", "content"} for item in items)
    return items


async def test_old_task_is_direct_and_linked_record_beats_weak_matches(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    await s.turn("以后用 pnpm test，下次核对蓝色批次")
    for i in range(2):
        confirm(s, f"蓝色 Manual{i}")
    exp = s.project.learning.exp
    with exp._open(create=True) as db:
        scope = exp.route, branch_key(exp.root)
        for i in range(100):
            handoffs.update(db, scope, f"下次核对绿色样本{i}")
    assert "蓝色" not in s.project.change(["tasks"])
    s = memory_session()
    code, choices = await s.turn("继续")
    assert code == 3 and "多项待办" in choices and "T101" in choices
    s.model.assert_not_awaited()
    for text in ("继续 #T1", "继续", "resume t1", "T1"):
        items = await request(s, text)
        assert [r["id"] for r in items] == ["T1", "A1", 2]
        assert "蓝色" in items[0]["content"] and "pnpm test" in items[1]["content"]
    s.project.change(["cancel", "#T1"])
    code, reason = await s.turn("继续 T1")
    assert code == 3 and "已取消" in reason


async def test_ordinary_query_ranks_across_stores_and_only_then_budgets(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    await s.turn("以后用 pnpm test")
    for i in range(3):
        confirm(s, f"pnpm unrelated{i}")
    assert [r["id"] for r in await request(s, "pnpm test")] == ["A1", 3, 2]
    # Each higher ranked manual record fits alone, but none fits alongside T1 and A1.
    await s.turn("以后用 pnpm test，下次复核蓝色批次")
    confirm(s, "蓝色 short")
    for i in range(3):
        confirm(s, "复核蓝色批次" + "长" * 610 + str(i))
    assert [r["id"] for r in await request(s, "继续 T1")] == ["T1", "A1", 4]


async def test_conflict_precedence_and_linked_file_revalidation(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    s.project.change(["share", "on"])
    await s.turn("以后所有项目都用英文回答")
    await s.turn("本项目以后用中文回答")
    assert [r["id"] for r in await request(s, "英文回答")] == ["A1"]
    confirm(s, "项目回答用汉语", facet="language")
    assert [r["id"] for r in await request(s, "回答")] == [1]
    package = s.cfg["workspace"] / "package.json"
    package.write_text("old")
    await s.turn("以后用 pnpm test，下次核对蓝色批次")
    assert "pnpm test" in str(await request(s, "继续 #T1"))
    package.write_text("changed")
    assert "pnpm test" not in str(await request(s, "继续 #T1"))


@pytest.mark.parametrize(
    "change,reason",
    [
        ("done", "已完成"),
        ("cancel", "已取消"),
        ("expired", "已过期"),
        ("missing", "不存在"),
        ("workspace", "不存在"),
        ("route", "不存在"),
        ("branch", "不存在"),
        ("source", "来源"),
        ("malformed", "编号无效"),
    ],
)
async def test_invalid_explicit_target_stops_locally_and_next_turn_recovers(
    memory_session, change, reason
):
    s = memory_session()
    root = s.cfg["workspace"]
    s.project.change(["learn", "on"])
    await s.turn("下次检查 HiddenGoal。下次核对 OtherGoal")
    if change in ("done", "cancel"):
        assert "#T1" in s.project.change([change, "#t1"])
    elif change in ("source", "expired"):
        with s.project.learning.exp._open(create=True) as db:
            if change == "expired":
                db.execute("UPDATE handoff SET updated=0 WHERE id=1")
            else:
                db.execute("UPDATE handoff SET bindings=? WHERE id=1", ('{"lost.txt":"old"}',))
    elif change == "branch":
        (root / ".git").mkdir()
        (root / ".git/HEAD").write_text("other")
    s = memory_session(
        workspace="other" if change == "workspace" else "project",
        route="two" if change == "route" else "one",
    )
    target = {"missing": "#T9", "malformed": "#T01"}.get(change, "#T1")
    before = list(s.history)
    code, message = await s.turn("继续 " + target)
    assert code == 3 and reason in message
    assert "HiddenGoal" not in message and "OtherGoal" not in message
    assert s.history == before
    s.model.assert_not_awaited()
    assert not await request(s, "普通问题")
    assert target not in str(s.model.await_args.args[0])


async def test_feedback_keeps_namespaces_and_requires_delivery_and_sharing(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    s.project.change(["share", "on"])
    await s.turn("以后所有项目都用中文回答")
    await s.turn("以后用 pnpm test")
    confirm(s, "pnpm manual")
    assert {r["id"] for r in await request(s, "pnpm test")} == {"A1", "G1", 1}
    for token in ("#1", "#A1", "#G1"):
        assert record_feedback(s, token, "useful").startswith(token + " ")
    with pytest.raises(ValueError, match="实际召回"):
        record_feedback(s, "#T1", "wrong")
    assert record_feedback(s, "#a1", "wrong").startswith("#A1 ")
    with pytest.raises(ValueError, match="实际召回"):
        record_feedback(s, "A1", "useful")
    s.project.change(["share", "off"])
    with pytest.raises(ValueError, match="共享"):
        record_feedback(s, "#G1", "wrong")
    assert [r["id"] for r in await request(s, "pnpm test")] == [1]


async def test_task_cancelled_between_selection_and_dispatch(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    await s.turn("下次核对蓝色批次")
    s = memory_session()
    s.catalog = AsyncMock(side_effect=lambda: s.project.change(["cancel", "#T1"]))
    code, reason = await s.turn("继续 #T1")
    assert code == 3 and "已取消" in reason
    s.model.assert_not_awaited()
    assert s.experience_block is None
    s.catalog = AsyncMock()
    assert not await request(s, "普通问题")


async def test_explicit_task_scope_change_between_selection_and_dispatch(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    await s.turn("下次核对蓝色批次")
    s = memory_session()
    git = s.cfg["workspace"] / ".git"

    def switch():
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/other")

    s.catalog = AsyncMock(side_effect=switch)
    code, reason = await s.turn("继续 #T1")
    assert code == 3 and "范围已变化" in reason
    s.model.assert_not_awaited()
    s.catalog = AsyncMock(return_value={})
    await request(s, "普通问题")


async def test_confirmed_preference_wins_without_keyword_overlap(memory_session):
    s = memory_session()
    change = s.project.change
    change(["learn", "on"])
    await s.turn("这个项目以后用英文回答，下次核对蓝色批次。")
    change(["learn", "off"])
    change(["auto", "on"])
    await s.turn("我偏好中文")
    assert [i["id"] for i in await request(memory_session(), "hello")] == ["A1"]
    change(["confirm", "1"])
    change(["learn", "on"])
    for prompt, expected in (("hello", [1]), ("继续 T1", ["T1", 1]), ("英文回答", [1])):
        items = await request(memory_session(), prompt)
        assert [i["id"] for i in items] == expected
        assert "中文" in str(items) and "英文" not in str(items)
    with s.project.experience._open(create=True) as db:
        db.execute("UPDATE experience SET expires=0")
    assert [i["id"] for i in await request(memory_session(), "hello")] == ["A1"]


async def test_recall_off_blocks_explicit_task_without_lookup(memory_session, monkeypatch):
    s = memory_session()
    s.project.change(["recall", "off"])
    before = list(s.history)
    with monkeypatch.context() as m:
        m.setattr(s.project.learning, "state", lambda: pytest.fail("unexpected lookup"))
        for prompt in ("继续 #T999", "resume T1", "T0"):
            code, message = await s.turn(prompt)
            assert code == 3 and "召回已关闭" in message
            assert s.history == before
            s.model.assert_not_awaited()
    assert await request(s, "hello") == []
