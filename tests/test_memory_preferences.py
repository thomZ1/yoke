"""Check the cross-workspace boundary on input, legacy reads and outgoing requests."""

import time

import pytest

from yoke import memory_extract


@pytest.mark.parametrize(
    "statement,facet",
    [
        ("以后所有项目都用中文回答", "language"),
        ("以后所有项目都用表格回复", "format"),
        ("全部仓库默认用 Markdown 格式输出", "format"),
        ("所有项目回复都要简洁", "detail"),
        ("I prefer English across all projects", "language"),
        ("Always use JSON for all repos", "format"),
        ("In every project, keep answers brief", "detail"),
    ],
)
def test_only_pure_preferences_cross_projects(statement, facet):
    (fact,) = memory_extract.direct(statement)
    assert fact.global_scope and fact.facet == facet and fact.content == statement


@pytest.mark.parametrize(
    "statement",
    [
        "仅本项目用英文而非所有项目",
        "我偏好仅本项目用英文而非所有项目",
        "以后所有项目都用英文并且本项目部署走 BlueHelm",
        "以后所有项目都用英文但不包括本项目",
        "以后所有项目都用英文，仅本项目除外",
        "以后所有项目都用英文，但是本项目除外",
        "以后所有项目都用英文；本项目除外",
        "所有项目以后用英文。\n只限本项目",
        "以后所有项目都用英文。不是所有项目",
        "只在本项目，以后所有项目都用英文",
        "并非如此，所有项目以后都用英文",
        "所有项目以后用英文，还是中文？",
        "以后所有项目都用英文或中文",
        "以后所有项目都用英文？",
        "所有项目英文",
        "I prefer English for this repo instead of all repos",
        "I prefer English across all projects, except this one",
        "I prefer English across all projects. Except this repo.",
        "Not true, I prefer English across all projects",
        "I prefer English across all projects and deploy with BlueHelm",
    ],
)
def test_ambiguous_scope_cannot_replace_shared_value(statement):
    assert not any(f.global_scope for f in memory_extract.direct(statement))
    assert not memory_extract.pending(statement)


async def request(s, text):
    assert await s.turn(text) == (0, "ok")
    return " ".join(
        row["content"] for row in s.model.await_args.args[0] if row.get("role") == "developer"
    )


async def test_only_independent_clauses_can_change_the_personal_store(memory_session):
    origin = memory_session()
    peer = memory_session("peer")
    origin.project.change(["learn", "on"])
    for s in (origin, peer):
        s.project.change(["share", "on"])
    await request(origin, "所有项目以后用中文，本项目部署走 BlueHelm")
    if worker := origin.project.learning.worker:
        await worker
    await request(origin, "仅本项目用英文而非所有项目")
    await request(origin, "以后所有项目都用英文并且本项目部署走 BlueHelm")
    await request(origin, "所有项目改用英文，仅本项目除外")
    prompt = await request(peer, "hello")
    assert "所有项目以后用中文" in prompt and "G1" in prompt
    assert "BlueHelm" not in prompt and "英文" not in prompt
    assert "BlueHelm" not in peer.project.change(["personal", "list"])


@pytest.mark.parametrize(
    "source,quote",
    [
        ("个人偏好", "以后所有项目都用中文并且本项目部署走 BlueHelm"),
        ("个人偏好", "我偏好仅本项目用英文而非所有项目"),
        ("个人偏好", "所有项目默认用列表"),
        ("个人偏好 BlueHelm", "以后所有项目都用中文"),
    ],
)
async def test_legacy_content_is_quarantined_but_still_manageable(memory_session, source, quote):
    store = memory_session().project.learning.shared
    store.learn("language", quote, source=source, branch=None, version=time.time_ns())
    peer = memory_session("peer")
    change = peer.project.change
    change(["share", "on"])
    assert not store.recall("所有项目")
    assert not store.preferences(None)
    for query in ("hello", "所有项目", "BlueHelm"):
        assert "G1" not in await request(peer, query)
    for op in ("personal list", "show G1", "preview G1", "search 所有项目"):
        result = change(op.split())
        assert "#G1" in result and "隔离" in result
        assert quote not in result and "BlueHelm" not in result
    assert "#G1" in change(["forget", "G1"])
    assert "#G1" not in change(["personal", "list"])
