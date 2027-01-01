"""Transport-level revocation on foreground requests. No network or live accounts."""

import json
import time
from unittest.mock import AsyncMock

import httpx
import openai
import pytest

from yoke.chatgpt import ChatGPT
from yoke.core import Tool, schema
from yoke.providers import compatible, responses

URL = "https://mock.invalid/v1"
ANSWER = dict(type="message", role="assistant", content=[dict(type="output_text", text="ok")])


def reply(*items):
    return httpx.Response(200, json=dict(status="completed", output=items))


def recalls(session):
    return [c.kwargs["ids"] for c in session.emit.call_args_list if c.args[0] == "memory.recall"]


@pytest.fixture
async def saved(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    assert await s.turn("以后用 pnpm test，下次核对蓝色批次") == (0, "ok")
    return s


async def test_cancel_during_login_stops_first_attempt(saved, memory_session):
    s = memory_session()
    auth = AsyncMock()

    async def login():
        saved.project.change(["cancel", "T1"])
        return "fake"

    auth.token.side_effect = login
    post = AsyncMock(return_value=reply(ANSWER))
    async with httpx.AsyncClient(transport=httpx.MockTransport(post)) as client:
        s.model = ChatGPT(auth, client)
        s.model.select("test")
        code, text = await s.turn("继续 #T1")
    auth.token.assert_awaited_once()
    assert code == 3 and "已取消" in text
    post.assert_not_awaited()
    assert not recalls(s)


@pytest.mark.parametrize(
    "protocol,change",
    [
        ("responses", "forget"),
        ("chat_completions", "forget"),
        ("responses", "replace"),
        ("responses", "rewrite"),
        ("responses", "recall"),
        ("responses", "unchanged"),
    ],
)
async def test_retry_checks_original_delivery_once(saved, memory_session, protocol, change, monkeypatch):
    s = memory_session()
    bodies = []
    monkeypatch.setattr("yoke.retry.asyncio.sleep", AsyncMock())

    async def serve(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            if change == "forget":
                saved.project.change(["forget", "A1"])
            if change == "replace":
                assert await saved.turn("以后改用 bun test") == (0, "ok")
            if change == "rewrite":
                with saved.project.learning.exp._open(create=True) as db:
                    db.execute("UPDATE experience SET content='测试已改写' WHERE id=1")
            if change == "recall":
                s.project.change(["recall", "off"])
                s.project.change(["recall", "on"])
            return httpx.Response(503)
        return reply(ANSWER)

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        s.model = compatible(client, URL, "test", protocol, options=dict(retries=1))
        code, text = await s.turn("测试")
    assert "pnpm test" in str(bodies[0])
    assert any(c.args[0] == "model.retry" for c in s.emit.call_args_list)
    if change == "unchanged":
        assert (code, text) == (0, "ok") and len(bodies) == 2
        assert recalls(s) == [["A1"]] and "已送达 1" in s.project.change(["list"])
    else:
        assert code == 3 and "记忆" in text and len(bodies) == 1
        assert not recalls(s)


@pytest.mark.parametrize("route", ["sdk", "stream", "chat"])
async def test_recheck_sharing_after_http_auth(saved, memory_session, route):
    saved.project.change(["share", "on"])
    await saved.turn("以后所有项目都用中文回答")
    s = memory_session()
    captured = []

    async def revoke(request):
        captured.append(json.loads(request.content))
        saved.project.change(["share", "off"])

    post = AsyncMock(return_value=reply(ANSWER))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(post), event_hooks={"request": [revoke]}
    ) as client:
        if route == "sdk":
            sdk = openai.AsyncOpenAI(api_key="fake", http_client=client, base_url=URL, max_retries=0)
            s.model = responses(sdk, "test")
        else:
            protocol = "chat_completions" if route == "chat" else "responses"
            s.model = compatible(client, URL, "test", protocol, stream=route == "stream")
        code, text = await s.turn("hello")
    assert len(captured) == 1 and "中文回答" in str(captured)
    assert code == 3 and "记忆" in text and not recalls(s)
    post.assert_not_awaited()


async def test_branch_changed_in_flight_discards_calls_and_allows_new_turn(saved, memory_session):
    s = memory_session()
    tool = AsyncMock()
    s.tools.append(Tool("probe", "Probe", schema(), "read", tool))
    bodies = []

    def serve(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            git = s.cfg["workspace"] / ".git"
            git.mkdir()
            (git / "HEAD").write_text("ref: refs/heads/other")
            return reply(dict(type="function_call", name="probe", arguments="{}", call_id="stale"))
        return reply(ANSWER)

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        s.model = compatible(client, URL, "test", "responses")
        code, text = await s.turn("继续 #T1")
        assert code == 3 and "范围已变化" in text
        assert not recalls(s) and not s.pending and "stale" not in str(s.history)
        assert await s.turn("普通问题") == (0, "ok")
    tool.assert_not_awaited()
    assert len(bodies) == 2 and "蓝色批次" in str(bodies[0]) and "蓝色批次" not in str(bodies[1])


async def test_foreground_progress_and_unrelated_new_candidates(saved, memory_session):
    s = memory_session()
    updates = []

    def serve(request):
        for i in range(4):
            saved.project.change(["propose", "team", f"测试 {i}"])
            saved.project.change(["confirm", str(i + 1)])
        events = [
            dict(type="response.output_text.delta", delta="ok"),
            dict(type="response.completed", response=dict(status="completed", output=[ANSWER])),
        ]
        return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        s.model = compatible(client, URL, "test", "responses", stream=True)
        s.model.progress = updates.append
        assert await s.turn("测试") == (0, "ok")
    assert recalls(s) == [["A1"]] and len(updates) == 1


async def test_project_note_cleared_during_login(memory_session):
    s = memory_session()
    s.project.change(["add", "Marker"])
    auth = AsyncMock()

    async def login():
        memory_session().project.change(["clear"])
        return "fake"

    auth.token.side_effect = login
    post = AsyncMock(return_value=reply(ANSWER))
    async with httpx.AsyncClient(transport=httpx.MockTransport(post)) as client:
        s.model = ChatGPT(auth, client)
        s.model.select("test")
        code, text = await s.turn("hello")
    assert code == 3 and "笔记" in text
    post.assert_not_awaited()


async def test_sdk_rechecks_its_own_attempts(saved, memory_session):
    s = memory_session()
    bodies = []

    def serve(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            saved.project.change(["forget", "A1"])
            return httpx.Response(503, headers={"retry-after-ms": "1"})
        return reply(ANSWER)

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        sdk = openai.AsyncOpenAI(api_key="fake", http_client=client, base_url=URL, max_retries=1)
        s.model = responses(sdk, "test")
        code, text = await s.turn("测试")
    assert code == 3 and "记忆" in text and not recalls(s)
    assert len(bodies) == 1 and "pnpm test" in str(bodies[0])


@pytest.mark.parametrize("action", [True, False])
async def test_deleted_fact_allows_only_plain_reply_and_fresh_evidence(memory_session, action):
    s, other = memory_session(), memory_session()
    other.project.change(["learn", "on"])
    build = "项目默认构建使用 OldBuild"
    deploy = "项目默认部署到 EastZone"
    other.project.learning.exp.learn(
        "build", build, branch="no-git", version=time.time_ns(), source="构建约定"
    )
    tool = AsyncMock()
    s.tools.append(Tool("probe", "Probe", schema(), "read", tool))
    bodies = []

    def serve(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            other.project.change(["forget", "A1"])
            if action:
                return reply(dict(type="function_call", name="probe", arguments="{}", call_id="old"))
            return reply(ANSWER)
        vote = json.dumps(dict(facts=[dict(index=0, replaces=None)]))
        return reply(dict(ANSWER, content=[dict(type="output_text", text=vote)]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        s.model = compatible(client, URL, "test", "responses")
        code, text = await s.turn(build + "\n" + deploy)
        assert "A1" in str(bodies[0]) and not recalls(s)
        tool.assert_not_awaited()
        if action:
            assert code == 3 and "记忆" in text and len(bodies) == 1
        else:
            assert (code, text) == (0, "ok")
            await s.project.learning.worker
            assert len(bodies) == 2 and build not in str(bodies[1]) and deploy in str(bodies[1])
            listing = memory_session().project.change(["list"])
            assert build not in listing and deploy in listing


@pytest.mark.parametrize("query", ["继续 #T1", "继续"])
async def test_cancelled_task_cannot_complete_with_text_only(saved, memory_session, query):
    s = memory_session()

    def serve(request):
        assert "蓝色批次" in str(json.loads(request.content))
        saved.project.change(["cancel", "T1"])
        return reply(ANSWER)

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        s.model = compatible(client, URL, "test", "responses")
        code, text = await s.turn(query)
    assert code == 3 and ("已取消" in text or "记忆" in text)
    assert not recalls(s)
    assert not any(r.get("role") == "assistant" for r in s.history)
