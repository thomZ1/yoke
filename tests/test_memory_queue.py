"""Revocation before dispatch, during transport and before result commit."""

import asyncio
import json
import time
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from idle_history import after_idle

from yoke.chatgpt import ChatGPT
from yoke.memory_flow import begin_memory
from yoke.memory_guard import branch_key
from yoke.providers import compatible

BUILD = "项目默认构建使用 OldBuild"
DEPLOY = "项目默认部署到 EastZone"
PAIR = BUILD + "\n" + DEPLOY


def vote(*indices):
    text = json.dumps(dict(facts=[dict(index=i, replaces=None) for i in indices]))
    return [dict(type="message", role="assistant", content=[dict(type="output_text", text=text)])]


@pytest.fixture
def open_session(memory_session):
    def create(provider="A"):
        return memory_session(".", None, provider=provider, response=vote(0))

    return create


def queue(session, text=PAIR):
    learning = session.project.learning
    if not learning.state()[0]:
        session.project.change(["learn", "on"])
        learning.exp.learn("build", BUILD, branch="no-git", version=time.time_ns(), source="构建约定")
    begin_memory(session, text)
    with patch.object(learning, "start"):
        learning.finish(session, text)
        after_idle(session)
    return learning


def only_deploy(prompt):
    assert json.loads(prompt[1]["content"]) == dict(
        evidence=[dict(index=0, facet="deploy", quote=DEPLOY)], prior=[]
    )


@pytest.mark.parametrize("legacy", [True, False])
async def test_forget_prunes_pending_and_survives_restart(open_session, legacy):
    s, other = open_session(), open_session("B")
    learning = queue(s)
    queue(other)
    if legacy:
        with learning.exp._open(create=True) as db:
            db.execute("UPDATE learning_queue SET evidence=?", (PAIR,))
    s.project.change(["forget", "A1"])
    with learning.exp._open() as db:
        batch, foreign = db.execute("SELECT evidence FROM learning_queue ORDER BY version").fetchall()
        assert BUILD not in batch[0] and DEPLOY in batch[0] and BUILD in foreign[0]
    fresh = open_session()
    await fresh.project.learning._run(fresh)
    only_deploy(fresh.model.await_args.args[0])
    assert DEPLOY in fresh.project.change(["list"])
    queue(fresh, BUILD)
    await fresh.project.learning._run(fresh)
    assert BUILD in fresh.project.change(["list"])


async def test_held_claim_rechecks_correction_and_wrong_feedback(open_session):
    s = open_session()
    learning = queue(s)
    claim = learning._claim()
    queue(s, "项目构建改用 NewBuild")
    await learning._process(s, claim)
    only_deploy(s.model.await_args.args[0])
    await learning._run(s)
    assert "NewBuild" in s.project.change(["list"])
    queue(s)
    claim = learning._claim()
    learning.exp.feedback("3", "wrong", {3})
    await learning._process(s, claim)
    assert BUILD not in str(s.model.await_args) and DEPLOY in str(s.model.await_args)


@pytest.mark.parametrize("indices", [(0,), (1,), (0, 1)])
async def test_in_flight_reply_keeps_original_index_map(open_session, indices):
    s = open_session()
    learning = queue(s)

    async def during_send(*args):
        open_session().project.change(["forget", "A1"])
        return vote(*indices)

    s.model.side_effect = during_send
    await learning._run(s)
    assert s.model.await_count == 1 and BUILD in str(s.model.await_args)
    listing = s.project.change(["list"])
    assert BUILD not in listing and (DEPLOY in listing) == (1 in indices)


async def test_legacy_unknown_evidence_skipped_with_reason(open_session):
    s = open_session()
    learning = queue(s)
    with learning.exp._open(create=True) as db:
        db.execute("UPDATE learning_queue SET evidence=?", (PAIR + "\nunknown",))
    s.project.change(["forget", "A1"])
    with learning.exp._open() as db:
        assert not db.execute("SELECT evidence FROM learning_queue").fetchone()[0]
    await learning._run(s)
    s.model.assert_not_awaited()
    s.emit.assert_any_call("memory.learning", status="skipped", reason="unverified_evidence")
    assert learning._claim() is None


@pytest.mark.parametrize("backend", ["auth", "retry", "queue"])
async def test_delayed_send_rebuilds_prompt_across_auth_and_retries(open_session, backend):
    s = open_session()
    learning = queue(s)
    prompts = []

    def serve(request):
        prompts.append(json.loads(request.content)["input"])
        if len(prompts) == 1 and backend != "auth":
            open_session().project.change(["forget", "A1"])
            return httpx.Response(503, json={})
        result = dict(status="completed", output=vote(0))
        if backend == "auth":
            event = dict(type="response.completed", response=result)
            return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")
        return httpx.Response(200, json=result)

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        if backend == "auth":
            auth = AsyncMock()

            async def refresh():
                if auth.token.await_count == 1:
                    open_session().project.change(["forget", "A1"])
                return "mock"

            auth.token.side_effect = refresh
            s.model = ChatGPT(auth, client)
            s.model.select("test")
        else:
            options = dict(retries=int(backend == "retry"))
            s.model = compatible(client, "https://mock.invalid", "test", "responses", options=options)
        await learning._run(s)
    assert len(prompts) == (1 if backend == "auth" else 2)
    only_deploy(prompts[-1])
    assert DEPLOY in s.project.change(["list"]) and BUILD not in s.project.change(["list"])


async def test_pre_upgrade_job_survives_with_only_a_deletion_clock(open_session):
    s = open_session()
    learning = queue(s)
    s.project.change(["forget", "A1"])
    with learning.exp._open(create=True) as db:
        # The old client advanced the clock but left the original evidence in place.
        db.execute("UPDATE learning_queue SET evidence=?", (PAIR,))
    await learning._run(s)
    only_deploy(s.model.await_args.args[0])
    assert DEPLOY in s.project.change(["list"])


async def test_reclaimed_lease_blocks_stale_worker_and_cleanup(open_session):
    s = open_session()
    learning = queue(s)
    stale = learning._claim()
    with learning.exp._open(create=True) as db:
        db.execute("UPDATE learning_queue SET lease=0")
    current = learning._claim()
    await learning._process(s, stale)
    s.model.assert_not_awaited()
    await learning._process(s, current)
    assert s.model.await_count == 1


async def test_background_stream_does_not_replace_foreground_status(open_session):
    s = open_session()
    learning = queue(s)
    updates = []

    def serve(request):
        events = [
            dict(type="response.output_text.delta", delta="example"),
            dict(type="response.completed", response=dict(status="completed", output=vote(1))),
        ]
        return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events))

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        auth = AsyncMock()
        auth.token.return_value = "mock"
        s.model = ChatGPT(auth, client)
        s.model.select("test")
        s.model.progress = updates.append
        await learning._run(s)
        assert DEPLOY in s.project.change(["list"])
        assert not updates
        await s.model([], [])
        assert len(updates) == 1 and "正在接收回复" in updates[0]


@pytest.mark.parametrize("change", ["forget", "correct", "wrong"])
async def test_late_turn_cannot_reintroduce_old_observations(open_session, change):
    """Hold a real foreground response while a different session changes the same topics."""
    old, other = open_session(), open_session()
    old.project.change(["learn", "on"])
    old.project.change(["recall", "off"])
    learning = old.project.learning
    test = "本项目以后用 pnpm test"
    for facet, quote in (("build", BUILD), ("test", test)):
        learning.exp.learn(facet, quote, branch="no-git", version=time.time_ns(), source="约定")

    started, resume = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await resume.wait()
        return vote()

    old.model.side_effect = delayed
    with patch.object(learning, "start"):
        turn = asyncio.create_task(old.turn(PAIR + "\n" + test))
        await asyncio.wait_for(started.wait(), 2)
        if change == "forget":
            other.project.change(["forget", "A1", "A2"])
        elif change == "wrong":
            for n in (1, 2):
                other.project.learning.exp.feedback(str(n), "wrong", {n})
        else:
            queue(other, "项目构建改用 NewBuild\n以后改用 bun test")
        resume.set()
        assert (await turn)[0] == 0

    fresh = open_session()
    await fresh.project.learning._run(fresh)
    prompts = [call.args[0] for call in fresh.model.await_args_list]
    assert BUILD not in str(prompts)
    only_deploy(prompts[0])
    listing = fresh.project.change(["list"])
    assert BUILD not in listing and test not in listing and DEPLOY in listing
    if change == "correct":
        assert "NewBuild" in listing and "bun test" in listing

    queue(fresh, BUILD + "\n" + test)
    await fresh.project.learning._run(fresh)
    listing = fresh.project.change(["list"])
    assert BUILD in listing and test in listing


@pytest.mark.parametrize(
    "when", ["foreground", "queued", "auth", "in_flight", "commit", "missing", "unsafe"]
)
async def test_manifest_invalidates_only_its_own_fragment(open_session, tmp_path, monkeypatch, when):
    package = tmp_path / "package.json"
    if when == "unsafe":
        package.symlink_to(tmp_path / "absent")
    else:
        package.write_text("v1")
    s = open_session()
    s.project.change(["learn", "on"])
    learning = s.project.learning
    text = PAIR + "\n以后用 pnpm test"
    begin_memory(s, text)
    if when == "foreground":
        package.write_text("v2")
    with patch.object(learning, "start"):
        learning.finish(s, text)
        after_idle(s)
    if when == "queued":
        package.write_text("v2")
    if when == "missing":
        package.unlink()
    if when == "commit":
        learn = learning.exp.learn

        def changed_before_write(*args, **kwargs):
            package.write_text("v2")
            return learn(*args, **kwargs)

        monkeypatch.setattr(learning.exp, "learn", changed_before_write)
    prompts = []

    async def auth_token():
        if when == "auth":
            package.write_text("v2")
        return "mock"

    def serve(request):
        prompts.append(json.loads(request.content)["input"])
        if when in ("in_flight", "commit"):
            if when == "in_flight":
                package.write_text("v2")
            selected = vote(0, 1)
        else:
            selected = vote(0)
        event = dict(type="response.completed", response=dict(status="completed", output=selected))
        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        auth = AsyncMock()
        auth.token.side_effect = auth_token
        s.model = ChatGPT(auth, client)
        s.model.select("test")
        await learning._run(s)
    assert len(prompts) == 1
    if when in ("in_flight", "commit"):
        assert BUILD in str(prompts) and DEPLOY in str(prompts)
    else:
        only_deploy(prompts[0])
    with learning.exp._open() as db:
        contents = {r[0] for r in db.execute("SELECT content FROM experience")}
    assert DEPLOY in contents and BUILD not in contents
    assert ("以后用 pnpm test" in contents) == (when not in ("foreground", "unsafe"))
    assert "待提炼 0" in s.project.change(["learn"])


@pytest.mark.parametrize("when", ["auth", "in_flight", "error"])
async def test_branch_suspends_lease_and_preserves_live_evidence(open_session, tmp_path, when):
    s = open_session()
    git = tmp_path / ".git"
    git.mkdir()
    head = git / "HEAD"
    head.write_text("main")
    s.project.change(["learn", "on"])
    learning = s.project.learning

    learning.exp.learn(
        "build", BUILD, branch=branch_key(tmp_path), version=time.time_ns(), source="约定"
    )
    queue(s)
    s.project.change(["forget", "A1"])
    prompts = []

    async def auth_token():
        if when == "auth":
            head.write_text("other")
        return "mock"

    def serve(request):
        prompts.append(json.loads(request.content)["input"])
        head.write_text("other")
        if when == "error":
            return httpx.Response(503)
        event = dict(type="response.completed", response=dict(status="completed", output=vote(0)))
        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
        auth = AsyncMock()
        auth.token.side_effect = auth_token
        s.model = ChatGPT(auth, client)
        s.model.select("test")
        await asyncio.wait_for(learning._run(s), 2)
    assert len(prompts) == (0 if when == "auth" else 1)
    for prompt in prompts:
        only_deploy(prompt)
    with learning.exp._open() as db:
        row = db.execute("SELECT lease,attempts,evidence FROM learning_queue").fetchone()
        assert row and row["lease"] == row["attempts"] == 0 and BUILD not in row["evidence"]
    assert learning._claim() is None
    if when == "auth":
        # Only a turn in the original branch wakes this paused job.
        fresh = s
        fresh.model = AsyncMock(return_value=vote(0))
        assert (await fresh.turn("hello"))[0] == 0
        assert learning.worker is None
        head.write_text("main")
        assert (await fresh.turn("hello"))[0] == 0
        await learning.worker
    else:
        head.write_text("main")
        fresh = open_session()
        await fresh.project.learning._run(fresh)
    only_deploy(fresh.model.await_args.args[0])
    assert DEPLOY in fresh.project.change(["list"]) and "待提炼 0" in fresh.project.change(["learn"])
