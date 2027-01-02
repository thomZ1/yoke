"""A source batch has one budget through prompt rebuilds and queue handoffs."""

import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from idle_history import after_idle

from yoke import memory_queue
from yoke.chatgpt import ChatGPT
from yoke.memory_flow import begin_memory
from yoke.providers import compatible

DEPLOY = "项目默认部署到 EastZone"
BUILD = "项目默认构建使用 OldBuild"


def record(session, text):
    learning = session.project.learning
    with patch.object(learning, "start"):
        begin_memory(session, text)
        learning.finish(session, text)
        after_idle(session)
    return learning


def success():
    vote = dict(type="output_text", text='{"facts":[{"index":0,"replaces":null}]}')
    item = dict(type="message", role="assistant", content=[vote])
    return httpx.Response(200, json=dict(status="completed", output=[item]))


@pytest.mark.parametrize("change", ["none", "language", "forget"])
async def test_503_budget_survives_rebuild_and_restart(memory_session, change):
    s, other = memory_session(), memory_session()
    s.project.change(["learn", "on"])
    learning = s.project.learning
    if change == "forget":
        learning.exp.learn("build", BUILD, branch="no-git", version=time.time_ns(), source="构建约定")
        record(s, BUILD + "。" + DEPLOY)
    else:
        record(s, DEPLOY)
    requests = []

    def serve(request):
        requests.append(request.content)
        if len(requests) > 7:
            return success()
        if change == "language":
            record(other, "以后用中文" if len(requests) % 2 else "以后用英文")
        if change == "forget" and len(requests) == 1:
            other.project.change(["forget", "A1"])
        return httpx.Response(503, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        s.model = compatible(client, "https://mock.invalid", "test", "responses", options={"retries": 1})
        assert await learning._process(s, learning._claim())
        assert len(requests) == (3 if change == "forget" else 2)
        fresh = memory_session()
        fresh.model = s.model
        await fresh.project.learning._run(fresh)
    assert len(requests) == 4
    assert len(set(requests)) == (2 if change == "forget" else 1)
    for index, raw in enumerate(requests):
        prompt = json.loads(raw)["input"]
        assert DEPLOY in str(prompt)
        assert (BUILD in str(prompt)) == (index == 0 and change == "forget")
    listing = s.project.change(["list"])
    assert BUILD not in listing and DEPLOY not in listing
    assert learning._claim() is None


async def test_old_prior_survives_unrelated_recent_records(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    learning = s.project.learning
    old = "项目默认部署到 WestZone"
    for facet in ("deploy", "branch", "language", "build", "docs", "ci", "package", "lint", "test"):
        quote = old if facet == "deploy" else f"项目默认 {facet}"
        learning.exp.learn(facet, quote, branch="no-git", version=time.time_ns(), source="约定")
    record(s, DEPLOY)
    await learning._run(s)
    data = json.loads(s.model.await_args.args[0][-1]["content"])
    assert data["prior"] == [dict(id=1, facet="deploy", quote=old)]


async def test_expired_first_batch_keeps_tail_after_revocation(memory_session, monkeypatch):
    s = memory_session()
    s.project.change(["learn", "on"])
    learning = s.project.learning
    learning.exp.learn("build", BUILD, branch="no-git", version=time.time_ns(), source="构建约定")
    text = "。".join(
        [
            BUILD,
            DEPLOY,
            "项目默认静态检查用 ruff",
            "项目默认分支是 trunk",
            "数据库默认用 sqlite",
            "项目默认依赖管理用 uv",
            "文档默认用 sphinx",
        ]
    )
    record(s, text)
    first = learning._claim()
    assert await learning._process(s, first)  # malformed reply releases the first lease
    assert s.model.await_count == 1
    memory_session().project.change(["forget", "A1"])
    monkeypatch.setattr(memory_queue, "time", SimpleNamespace(time_ns=lambda: first["deadline"] + 1))
    retry = learning._claim()
    assert retry["deadline"] == first["deadline"]
    assert await learning._process(s, retry)
    assert s.model.await_count == 1
    tail = learning._claim()
    assert tail["version"] == first["version"] and tail["deadline"] > first["deadline"]
    assert tail["attempts"] == 0
    with learning.exp._open() as db:
        parts, _ = memory_queue.current(db, learning.exp.root, tail)
    assert parts == [("docs", "文档默认用 sphinx")]


async def test_old_pending_queue_and_distinct_sources(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    learning = record(s, DEPLOY)
    record(s, DEPLOY)
    with learning.exp._open(create=True) as db:
        for column in ("sends_left", "deadline", "batch_size"):
            db.execute(f"ALTER TABLE learning_queue DROP COLUMN {column}")
        db.execute(
            "UPDATE learning_queue SET attempts=1 WHERE version=(SELECT min(version) FROM learning_queue)"
        )
    fresh = memory_session()
    await fresh.project.learning._run(fresh)
    assert fresh.model.await_count == 3  # one old attempt, two for a different source
    assert learning._claim() is None


async def test_rebuilds_during_auth_are_bounded_even_before_http(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    learning = s.project.learning
    old = "项目默认部署到 WestZone"
    learning.exp.learn("deploy", old, branch="no-git", version=time.time_ns(), source="部署约定")
    record(s, DEPLOY)
    auth, transport = AsyncMock(), AsyncMock(return_value=success())

    async def refresh():
        if auth.token.await_count <= 4:
            s.project.change(["recall", "off" if s.project.recall_enabled else "on"])
        return "mock"

    auth.token.side_effect = refresh
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        s.model = ChatGPT(auth, client)
        s.model.select("test")
        await learning._run(s)
    assert auth.token.await_count == 2
    transport.assert_not_awaited()
    assert learning._claim() is None
