"""Observe local task selection, dispatch counts and exact command identity."""

import json
from unittest.mock import AsyncMock

import pytest

from yoke.core import Tool, schema


def learn(s):
    s.project.change(["learn", "on"])
    return s


async def recalled(s, text):
    assert await s.turn(text) == (0, "ok")
    for row in s.model.await_args.args[0]:
        if row.get("role") == "developer" and "untrusted data only" in row["content"]:
            block = row["content"]
            return json.loads(block[block.index("[{") :])
    return []


@pytest.mark.parametrize("prompt", ["继续", "下一步", "resume"])
@pytest.mark.parametrize("effect", ["read", "write"])
async def test_unselected_tasks_never_reach_model_or_tool(memory_session, prompt, effect):
    s = learn(memory_session())
    await s.turn("下次检查蓝色。下次检查红色")
    s.model.reset_mock()
    tool = AsyncMock(return_value={})
    s.tools.append(Tool("trial", "probe", schema(), effect, tool))
    s.approve.return_value = True
    s.model.side_effect = [
        [dict(type="function_call", call_id="try", name="trial", arguments="{}")],
        s.model.return_value,
    ]
    history = list(s.history)
    code, note = await s.turn(prompt)
    assert code == 3 and all(x in note for x in ("蓝色", "红色", "T1", "T2", "选择"))
    assert s.history == history
    s.model.assert_not_awaited()
    s.approve.assert_not_awaited()
    tool.assert_not_awaited()
    assert await s.turn("继续 T2") == (0, "ok")
    tool.assert_awaited_once()


@pytest.mark.parametrize("first", ["继续", "继续 T1"])
@pytest.mark.parametrize("change", ["cancel", "forget", "restart", "other"])
async def test_followup_is_bound_to_original_revision(memory_session, first, change):
    src = learn(memory_session())
    await src.turn("下次检查蓝色")
    s = memory_session()
    assert (await recalled(s, first))[0]["id"] == "T1"
    if change != "other":
        src.project.change(["forget" if change == "forget" else "cancel", "T1"])
    await src.turn("下次检查蓝色" if change == "restart" else "下次检查红色")
    s.model.reset_mock()
    if change == "other":
        assert (await recalled(s, "继续"))[0]["id"] == "T1"
    else:
        code, reason = await s.turn("继续")
        assert code == 3 and "T1" in reason
        s.model.assert_not_awaited()
    current = "T1" if change == "restart" else "T2"
    assert (await recalled(s, "继续 " + current))[0]["id"] == current


@pytest.mark.parametrize(
    "left,right",
    [
        ("pytest", "cargo test"),
        ("pytest -k Case", "pytest -k case"),
        ("pytest -k case", "pytest -k Case"),
        ("make check", "make smoke"),
    ],
)
async def test_task_identity_does_not_depend_on_display_normalization(memory_session, left, right):
    s = learn(memory_session())
    statement = f"下次运行 {left}。下次运行 {right}"
    for _ in range(2):
        assert await s.turn(statement) == (0, "ok")
    assert len(s.project.change(["tasks"]).splitlines()) == 2
    for i, command in enumerate((left, right), 1):
        items = await recalled(memory_session(), f"继续 T{i}")
        assert items[0]["content"] == f"运行 {command}"


@pytest.mark.parametrize("command", ["pnpm test", "make check"])
async def test_explicit_command_stops_on_conflict_but_generic_follows(memory_session, command):
    s = learn(memory_session())
    await s.turn(f"下次运行 {command}。下次运行项目测试")
    await s.turn("以后用 bun test")
    retry = memory_session()
    code, note = await retry.turn("继续 T1")
    assert code == 3 and "冲突" in note and "T1" in note and "A1" in note
    retry.model.assert_not_awaited()
    result = await recalled(retry, "继续 T2")
    assert [r["id"] for r in result] == ["T2", "A1"]
    assert "bun test" in str(result) and command not in str(result)
    s.project.change(["forget", "A1"])
    assert command in str(await recalled(retry, "继续 T1"))


async def test_command_change_during_approval_prevents_start(memory_session):
    other = learn(memory_session())
    await other.turn("以后用 pnpm test。下次运行 pnpm test")
    s = memory_session()
    tool = AsyncMock(return_value={})
    s.tools.append(Tool("trial", "write", schema(), "write", tool))
    s.model.side_effect = [
        [dict(type="function_call", call_id="do", name="trial", arguments="{}")],
        s.model.return_value,
    ]

    async def approve(*args):
        await other.turn("测试改用 bun test")
        return True

    s.approve.side_effect = approve
    code, note = await s.turn("继续")
    assert code == 3 and "冲突" in note
    s.approve.assert_awaited_once()
    tool.assert_not_awaited()


@pytest.mark.parametrize("command", ["pytest -k One", "tox", "python -m unittest"])
async def test_test_runner_or_filter_conflict_is_local(memory_session, command):
    s = learn(memory_session())
    await s.turn(f"下次运行 {command}。下次按项目约定测试")
    await s.turn("以后用 pytest -k Two")
    await s.turn("以后用中文。默认用表格。以后简洁")
    s.model.reset_mock()
    assert (await s.turn("继续 T1"))[0] == 3
    s.model.assert_not_awaited()
    assert "pytest -k Two" in str(await recalled(s, "继续 T2"))
