"""Resolve a turn's scoped evidence before any write or extraction request."""

import json

import pytest

from yoke import memory_dispatch, memory_extract


async def learn(session, text, *, replaces=None):
    if not session.project.learning.state()[0]:
        session.project.change(["learn", "on"])
    foreground = session.model.return_value
    evidence = []

    async def respond(messages, tools):
        if memory_dispatch.extracting():
            assert not tools
            sent = json.loads(messages[-1]["content"])["evidence"]
            evidence.extend(item["quote"] for item in sent)
            votes = [dict(index=item["index"], replaces=replaces) for item in sent]
            reply = json.dumps(dict(facts=votes))
            return [dict(type="message", content=[dict(type="output_text", text=reply)])]
        return foreground

    session.model.side_effect = respond
    assert await session.turn(text) == (0, "ok")
    if worker := session.project.learning.worker:
        await worker
    return evidence


async def recalled(session, query):
    assert await session.turn(query) == (0, "ok")
    messages, _ = session.model.await_args.args
    return "\n".join(row["content"] for row in messages if row.get("role") == "developer")


@pytest.mark.parametrize(
    "first,last,background",
    [
        ("以后用 pnpm test", "测试改用 bun test", False),
        ("以后用 pnpm test", "测试改用 make check", True),
        ("测试默认用 make verify", "测试改成 bun test", False),
        ("测试默认用 make verify", "测试改用 make check", True),
        ("以后用 pytest，测试换成 bun test", "测试改用 make check", True),
        ("以后用 pytest，默认用 bun test", "测试改用 make check", True),
        ("From now on use pytest", "switch to npm test", False),
    ],
)
async def test_only_final_correction_is_sent_and_recalled(memory_session, first, last, background):
    session = memory_session()
    assert await learn(session, f"{first}，{last}") == ([last] if background else [])
    assert session.model.await_count == 1 + background
    rows = session.project.learning.exp.recent("no-git")
    assert [(r["id"], r["content"]) for r in rows] == [(1, last)]
    body = await recalled(memory_session(), "测试")
    assert last in body and all(part not in body for part in first.split("，"))


@pytest.mark.parametrize(
    "conflict",
    [
        "以后用 pnpm test，默认用 bun test",
        "以后用 pnpm test，测试默认用 make check",
        "测试默认用 make check，测试默认用 make verify",
        "以后用 pytest，测试改用 bun test，测试默认用 make check",
        "以后用 pytest 或者 bun test",
        "以后用 pytest、bun test",
    ],
)
async def test_unordered_alternatives_cannot_displace_current_test(memory_session, conflict):
    session = memory_session()
    await learn(session, "以后用 cargo test")
    deploy = "项目默认部署到 EastZone"
    assert await learn(session, f"{conflict}。{deploy}") == [deploy]
    assert {r["content"] for r in session.project.learning.exp.recent("no-git")} == {
        "以后用 cargo test",
        deploy,
    }
    assert deploy in await recalled(memory_session(), "部署")
    assert "cargo test" in await recalled(memory_session(), "测试")


async def test_late_correction_before_limit_and_sent_order(memory_session):
    deploy = "项目默认部署到 EastZone"
    test = "测试改用 make check"
    many = "。".join(f"测试默认用 make phase{i}" for i in range(8))
    session = memory_session()
    assert await learn(session, f"{many}。{deploy}。{test}") == [deploy, test]
    assert test in await recalled(memory_session(), "测试")


async def test_repeat_and_temporary_correction_do_not_discard_durable_quote(memory_session):
    session = memory_session()
    test = "测试默认用 make check"
    assert await learn(session, f"{test}。{test}。本次测试改用 bun test") == [test]
    assert test in await recalled(memory_session(), "测试")


async def test_project_and_shared_preferences_are_independent(memory_session):
    session = memory_session()
    session.project.change(["share", "on"])
    await learn(session, "所有项目以后用中文。本项目以后用中文。本项目改用英文")
    assert [r["content"] for r in session.project.learning.exp.recent("no-git")] == ["本项目改用英文"]
    assert [r["content"] for r in session.project.learning.shared.recent(None)] == ["所有项目以后用中文"]


@pytest.mark.parametrize("old,accepted", [(None, True), (1, True), (19, False), (True, False)])
async def test_replacement_is_local_but_prior_reference_must_be_valid(memory_session, old, accepted):
    session = memory_session()
    await learn(session, "项目默认部署到 Alpha")
    await learn(session, "项目默认部署到 Beta", replaces=old)
    rows = session.project.learning.exp.recent("no-git")
    expected = (2, "项目默认部署到 Beta") if accepted else (1, "项目默认部署到 Alpha")
    assert [(r["id"], r["content"]) for r in rows] == [expected]


@pytest.mark.parametrize(
    "command",
    ["pytest", "npm run test", "bun test", "go test", "cargo test", "jest", "vitest", "yarn test"],
)
def test_command_detection_tracks_direct_vocabulary(command):
    text = f"以后用{command}跑测试"
    assert memory_extract.direct(text)[0].facet == "test"
    assert memory_extract.test_commands(text) == {command}
    assert not memory_extract.test_commands("my_pytest")
