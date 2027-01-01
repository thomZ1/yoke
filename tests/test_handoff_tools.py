"""A selected reminder must still be valid when each tool starts."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from yoke.core import Tool, schema


def call(cid, name="shell"):
    args = dict(command="demo") if name == "shell" else {}
    return dict(type="function_call", name=name, arguments=json.dumps(args), call_id=cid)


@pytest.fixture
async def saved(memory_session):
    other = memory_session()
    other.project.change(["learn", "on"])
    assert await other.turn("以后用 pnpm test，下次核对蓝色批次") == (0, "ok")
    return other


def pending_turn(session, *calls):
    handler = AsyncMock(return_value=dict(result="ran"))
    session.tools.append(Tool("shell", "Write stub", schema(command=str), "write", handler))
    session.model.side_effect = [list(calls), session.model.return_value]
    return handler


def outputs(session):
    assert not session.pending and not session.unresolved and not session.uncertain
    rows = [r for r in session.history if r.get("type") == "function_call_output"]
    assert [r["call_id"] for r in rows] == [
        r["call_id"] for r in session.history if r.get("type") == "function_call"
    ]
    return [json.loads(r["output"]) for r in rows]


@pytest.mark.parametrize("query", ["继续 T1", "继续"])
@pytest.mark.parametrize(
    "change,reason",
    [
        ("cancel", "已取消"),
        ("done", "已完成"),
        ("forget", "不存在"),
        ("restart", "变化"),
        ("recall", "范围"),
        ("branch", "范围"),
        ("unrelated", None),
    ],
)
async def test_waiting_for_approval(saved, memory_session, query, change, reason):
    s = memory_session()
    s.memory.fork("approval")
    write = pending_turn(s, call("a"), call("b"))
    waiting, resume = asyncio.Event(), asyncio.Event()

    async def approve(*args):
        waiting.set()
        await resume.wait()
        return "session"

    s.approve.side_effect = approve
    async with asyncio.timeout(5):
        turn = asyncio.create_task(s.turn(query))
        await waiting.wait()
        if change == "unrelated":
            saved.project.change(["forget", "A1"])
            assert await saved.turn("下次核对绿色批次") == (0, "ok")
        elif change == "recall":
            s.project.change(["recall", "off"])
            s.project.change(["recall", "on"])
        elif change == "branch":
            git = s.cfg["workspace"] / ".git"
            git.mkdir()
            (git / "HEAD").write_text("ref: refs/heads/new")
        elif change == "restart":
            saved.project.change(["cancel", "T1"])
            assert await saved.turn("下次核对蓝色批次") == (0, "ok")
        else:
            saved.project.change([change, "T1"])
            assert await saved.turn("下次核对绿色批次") == (0, "ok")
        resume.set()
        code, answer = await turn

    s.approve.assert_awaited_once()
    if reason:
        assert code == 3 and reason in answer
        write.assert_not_awaited()
        assert not s.policy.grants
        assert [r["error"] for r in outputs(s)] == ["skipped", "skipped"]
        assert not any(c.args[0] in ("tool.start", "grant.created") for c in s.emit.call_args_list)
        s.model.assert_awaited_once()
        assert await s.turn("普通问题") == (0, "ok")
    else:
        assert (code, answer) == (0, "ok")
        assert write.await_count == 2 and s.policy.grants == {"demo"}
        assert all(r["ok"] for r in outputs(s))
    s.memory.save()
    restored = memory_session()
    restored.memory.snapshot = type(s.memory.snapshot)(s.cfg)
    restored.memory.restore()
    assert not restored.unresolved and restored.history[1:] == s.history[1:]


@pytest.mark.parametrize("when", ["before_tool", "first_call", "unrelated"])
async def test_recheck_each_action_after_hooks_and_previous_call(saved, memory_session, when):
    s = memory_session()
    read = AsyncMock(return_value=dict(value="ok"))
    s.tools.append(Tool("probe", "Read stub", schema(), "read", read))
    write = pending_turn(s, call("first"), call("next", "probe"), call("last"))
    s.approve.return_value = "session"

    async def before(event, *args):
        if event == when:
            saved.project.change(["cancel", "T1"])

    async def first(**kwargs):
        if when == "first_call":
            saved.project.change(["cancel", "T1"])
            assert await saved.turn("下次核对绿色批次") == (0, "ok")
        else:
            (s.cfg["workspace"] / "package.json").write_text("updated")
        return dict(result="ran")

    write.side_effect = first
    s.cfg["_hooks"] = AsyncMock()
    s.cfg["_hooks"].emit.side_effect = before
    code, answer = await s.turn("继续")
    if when == "unrelated":
        assert (code, answer) == (0, "ok")
        assert write.await_count == 2 and read.await_count == 1
        assert all(r["ok"] for r in outputs(s))
    else:
        assert code == 3 and "已取消" in answer
        n = int(when == "first_call")
        assert write.await_count == s.approve.await_count == n
        read.assert_not_awaited()
        assert [r["ok"] for r in outputs(s)] == [True] * n + [False] * (3 - n)


async def test_hook_blocks_unapproved_read(saved, memory_session):
    s = memory_session()
    read = AsyncMock(return_value={})
    s.tools.append(Tool("probe", "Read stub", schema(), "read", read))
    pending_turn(s, call("read", "probe"))

    async def cancel(event, *args):
        if event == "before_tool":
            saved.project.change(["cancel", "T1"])

    s.cfg["_hooks"] = AsyncMock()
    s.cfg["_hooks"].emit.side_effect = cancel
    code, answer = await s.turn("继续 T1")
    assert code == 3 and "已取消" in answer
    read.assert_not_awaited()
    assert outputs(s)[0]["error"] == "skipped"


async def test_ordinary_tool_does_not_depend_on_stored_tasks(saved, memory_session):
    s = memory_session()
    write = pending_turn(s, call("a"))

    async def approve(*args):
        saved.project.change(["cancel", "T1"])
        saved.project.change(["forget", "A1"])
        return True

    s.approve.side_effect = approve
    assert await s.turn("测试") == (0, "ok")
    write.assert_awaited_once()
    assert outputs(s)[0]["ok"]


async def test_native_search_cancelled_during_catalog_refresh(saved, memory_session):
    s = memory_session()
    s.responses_route = "sdk"
    s.cfg.update(model="gpt-5.4", context=dict(tool_search="native", tool_search_threshold=1))
    s.external = [Tool("probe", "Read stub", schema(), "read", AsyncMock(), "mcp:demo")]
    search = dict(type="tool_search_call", execution="client", call_id="q", arguments={"query": "probe"})
    write = pending_turn(s, search, call("a"))

    async def refresh():
        if s.pending:
            saved.project.change(["cancel", "T1"])
        return s.visible_table()

    s.catalog = refresh
    code, answer = await s.turn("继续")
    assert code == 3 and "已取消" in answer
    assert not any(c.args[0] == "tools.search" for c in s.emit.call_args_list)
    assert s.history[-2]["type"] == "tool_search_output" and not s.history[-2]["tools"]
    assert outputs(s)[0]["error"] == "skipped"
    write.assert_not_awaited()


async def test_lost_selection_cannot_be_replaced_on_next_model_step(saved, memory_session):
    s = memory_session()
    write = pending_turn(s, call("a"))
    s.approve.return_value = True

    async def run(**kwargs):
        saved.project.change(["cancel", "T1"])
        assert await saved.turn("下次核对绿色批次") == (0, "ok")
        s._selection = None
        return dict(result="ran")

    write.side_effect = run
    code, answer = await s.turn("继续")
    assert code == 3 and "范围" in answer
    assert outputs(s)[0]["ok"]
    write.assert_awaited_once()
    s.model.assert_awaited_once()


async def test_cancelled_desktop_request_does_not_grant_access(saved, memory_session, monkeypatch):
    from yoke.desktop_policy import DesktopPolicy

    s = memory_session()
    monkeypatch.setattr("yoke.desktop_policy._lock", lambda: (s.cfg["workspace"] / "lock").open("w"))
    s.policy.desktop = DesktopPolicy(dict(approval="session"))
    handler = AsyncMock(return_value={})
    s.external = [
        Tool(
            "desktop_request",
            "Request access",
            schema(),
            "input",
            handler,
            "mcp:computer-use",
            lambda: dict(apps={"demo.app": "observe"}),
        )
    ]
    s.model.return_value = [call("grant", "desktop_request")]

    async def approve(*args):
        saved.project.change(["cancel", "T1"])
        return True

    s.approve.side_effect = approve
    code, answer = await s.turn("继续 T1")
    assert code == 3 and "已取消" in answer
    s.approve.assert_awaited_once()
    handler.assert_not_awaited()
    assert not s.policy.desktop.grants and s.policy.desktop.lock is None
    assert outputs(s)[0]["error"] == "skipped"
