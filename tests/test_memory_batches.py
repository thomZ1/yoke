"""The extraction allowance limits each request, not a correction's effect."""

import json
import time
from unittest.mock import patch

import pytest
from idle_history import after_idle

from yoke import memory_dispatch, memory_queue
from yoke.memory_flow import begin_memory

OTHERS = [
    "项目默认部署到 EastZone",
    "项目构建默认用 make",
    "项目默认静态检查用 ruff",
    "项目默认分支是 trunk",
    "数据库默认用 sqlite",
    "项目默认依赖管理用 uv",
    "文档默认用 sphinx",
    "持续集成默认用 circle",
]
CORRECTION = "测试改用 make check"


async def prepare(s, text):
    s.project.change(["learn", "on"])
    await s.turn("以后用 pnpm test")
    learning = s.project.learning
    with patch.object(learning, "start"):
        assert await s.turn(text) == (0, "ok")
    return learning


def model(s, calls, *, fail=False, skip=False):
    async def vote(messages, tools):
        if not memory_dispatch.extracting():
            return s.model.return_value
        assert not tools
        data = json.loads(messages[-1]["content"])
        calls.append([f["quote"] for f in data["evidence"]])
        assert len(calls[-1]) <= 6 and "pnpm test" not in str(data)
        if fail and CORRECTION in calls[-1]:
            raise ValueError("synthetic failure")
        selected = [] if skip else [dict(index=i, replaces=None) for i in range(len(calls[-1]))]
        answer = json.dumps(dict(facts=selected))
        return [dict(type="message", content=[dict(type="output_text", text=answer)])]

    s.model.side_effect = vote


@pytest.mark.parametrize("count", [5, 6, 8])
@pytest.mark.parametrize("response", ["ok", "empty", "fail"])
async def test_correction_survives_budget_and_failed_votes(memory_session, count, response):
    s = memory_session()
    quotes = OTHERS[:count] + [CORRECTION]
    learning = await prepare(s, "。".join(quotes))
    assert "已停用" in s.project.change(["show", "A1"])
    calls = []
    model(s, calls, fail=response == "fail", skip=response == "empty")
    await learning._run(s)
    assert CORRECTION in calls[0] and set(sum(calls, [])) == set(quotes)
    assert len(calls) == 1 + (count >= 6) + (response == "fail")
    with learning.exp._open() as db:
        assert not memory_queue.count(db, learning.route)
    contents = s.project.change(["list"])
    if response == "ok":
        assert all(text in contents for text in quotes)
    elif response == "fail" and count >= 6:
        assert all(text in contents for text in calls[-1])
    fresh = memory_session()
    assert await fresh.turn("测试") == (0, "ok")
    payload = str(fresh.model.await_args.args[0])
    assert "pnpm test" not in payload
    assert ("make check" in payload) == (response == "ok")


async def test_unsent_keeps_version_across_restart_and_newer_replacement(memory_session):
    s = memory_session()
    learning = await prepare(s, "。".join(OTHERS + [CORRECTION]))
    calls = []
    model(s, calls)
    row = learning._claim()
    assert await learning._process(s, row)
    with learning.exp._open() as db:
        remaining = db.execute("SELECT * FROM learning_queue").fetchone()
        assert remaining["version"] == row["version"] and remaining["lease"] == 0
        assert OTHERS[-1] in remaining["evidence"] and CORRECTION not in remaining["evidence"]
    fresh = memory_session()
    model(fresh, calls)
    await fresh.turn("持续集成改用 Jenkins")
    await fresh.project.learning.worker
    assert "circle" not in str(calls) and "Jenkins" in str(calls)
    assert "sphinx" in str(calls) and "sphinx" in fresh.project.change(["list"])


@pytest.mark.parametrize(
    "toggles,accept", [([], True), (["on"], True), (["off"], False), (["off", "on"], False)]
)
async def test_only_real_switches_invalidate_capture(memory_session, toggles, accept):
    s = memory_session()
    change = memory_session().project.change
    change(["learn", "on"])

    async def reply(*args):
        for state in toggles:
            change(["learn", state])
        return s.model.return_value

    s.model.side_effect = reply
    assert await s.turn("以后用 pnpm test。下次核对蓝色批次") == (0, "ok")
    assert ("蓝色批次" in change(["tasks"])) == accept
    assert ("pnpm test" in change(["list"])) == accept


def test_eviction_is_visible(memory_session):
    s = memory_session()
    s.project.change(["learn", "on"])
    learning = s.project.learning
    with patch.object(learning, "start"):
        for i in range(17):
            text = f"项目默认部署到 zone{i}"
            begin_memory(s, text)
            learning.finish(s, text)
            after_idle(s)
            with patch("time.time_ns", return_value=time.time_ns() + 6 * 3600 * 10**9):
                assert learning._claim() is not None  # keep each transport busy
    s.emit.assert_called_once_with("memory.learning", status="skipped", reason="queue_full")
    with learning.exp._open() as db:
        assert memory_queue.count(db, learning.route) == 16


@pytest.mark.parametrize(
    "query,expected",
    [
        ("项目测试用什么命令？只答命令，不执行。", CORRECTION),
        ("What is the project test command?", CORRECTION),
        ("项目的部署目标呢？", OTHERS[0]),
        ("项目怎么运行单测？", CORRECTION),
        ("项目默认数据库是？", OTHERS[4]),
        ("项目测试和部署各用什么？", (CORRECTION, OTHERS[0])),
        ("如何构建这个项目？", OTHERS[1]),
        ("项目默认分支叫什么？", OTHERS[3]),
    ],
)
async def test_named_topic_survives_generic_project_matches(memory_session, query, expected):
    s = memory_session()
    s.project.change(["learn", "on"])
    s.project.change(["share", "on"])
    await s.turn("所有项目以后都用中文")
    learning = await prepare(s, "。".join(OTHERS[:6] + [CORRECTION]))
    model(s, [])
    await learning._run(s)
    fresh = memory_session()
    assert await fresh.turn(query) == (0, "ok")
    block = next(
        m["content"]
        for m in fresh.model.await_args.args[0]
        if m.get("role") == "developer" and "untrusted data only" in m["content"]
    )
    items = json.loads(block[block.index("[{") :])
    assert len(items) <= 3
    expected = (expected,) if isinstance(expected, str) else expected
    assert {item["content"] for item in items[: len(expected)]} == set(expected)
    assert "pnpm test" not in block
