"""Compaction policy through real Session turns, with offline model responses."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session, Tool, dump, schema
from yoke.providers import responses


def answer(text="ok"):
    return [dict(type="message", role="assistant", content=[dict(type="output_text", text=text)])]


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    def build(model, **context):
        cfg = dict(
            workspace=tmp_path, zone=ZoneInfo("UTC"), provider="test", model="gpt-5.4", context=context
        )
        tool = Tool("read", "Read", schema(), "read", AsyncMock(return_value={"text": "evidence"}))
        return Session(cfg, model, [tool], Mock(index=lambda: {}), Mock(), AsyncMock())

    return build


async def test_auto_off_omits_native_on_wire_but_allows_manual_compact(session):
    def reply(text):
        item = Mock()
        item.model_dump.return_value = answer(text)[0]
        return SimpleNamespace(status="completed", output=[item])

    client = Mock()
    client.responses.create = AsyncMock(side_effect=[reply("x" * 5000), reply("ok")])
    model = responses(client, "gpt-5.4")
    s = session(model, native_compact_threshold=8000, auto_compact=False)
    await s.turn("first")
    assert await s.turn("second") == (0, "ok")
    assert all("context_management" not in req.kwargs for req in client.responses.create.await_args_list)
    assert "context_management" not in s.memory.prepare().payload
    assert not s.memory.compactions and await s.memory.compact()
    assert "Untrusted history" in dump(s.history)
    assert client.responses.create.await_count == 2


async def test_switch_off_consumes_previous_native_marker_without_requesting_more(session):
    markers = [
        dict(type="configuration_update", id="cfg"),
        dict(type="compaction", encrypted_content="opaque"),
    ]
    model = AsyncMock(side_effect=[answer("x" * 5000) + markers, answer(), answer()])
    model.responses_route = "sdk"
    s = session(model, native_compact_threshold=8000)
    assert (await s.turn("goal"))[0] == 0
    await s.memory.toggle_auto()
    assert await s.turn("continue") == (0, "ok")
    history = model.await_args.args[0]
    assert [
        item for item in history if item.get("type") in ("configuration_update", "compaction")
    ] == markers
    assert "x" * 5000 not in dump(history) and "Untrusted history" not in dump(history)
    await s.memory.toggle_auto()
    assert await s.turn("finish") == (0, "ok")
    assert [req.kwargs.get("compact_threshold") for req in model.await_args_list] == [8000, None, 8000]
    assert s.memory.compactions == 1


async def test_switch_off_cancels_background_and_stops_automatic_summary(session):
    started = asyncio.Event()

    async def reply(history, specs):
        if not specs:
            started.set()
            await asyncio.Event().wait()
        await asyncio.wait_for(started.wait(), 1)
        return answer()

    model = AsyncMock(side_effect=[answer("x" * 10000)])
    s = session(model, semantic_compact=True)
    await s.turn("goal")
    s.memory.window = int(s.memory.prepare().weight / (3 * 0.60))
    model.side_effect = reply
    assert await s.turn("continue") == (0, "ok")
    _, task = s.memory.job
    await s.memory.toggle_auto()
    assert task.cancelled() and s.memory.job is None
    s.memory.window = 500
    model.side_effect = [answer()]
    assert await s.turn("finish") == (0, "ok")
    assert s.memory.compactions == 0 and model.await_count == 4


async def test_hard_limit_can_shrink_later_turn_without_losing_last_batch(session):
    batch = [
        dict(type="reasoning", encrypted_content="opaque"),
        dict(type="function_call", name="read", arguments="{}", call_id="a"),
        dict(type="function_call", name="read", arguments="{}", call_id="b"),
    ]
    model = AsyncMock(side_effect=[batch, answer(), answer("x" * 12500), answer()])
    s = session(model, keep_recent_turns=1, semantic_compact=True)
    s.cfg["context_bytes"] = 8000
    assert await s.turn("read evidence") == (0, "ok")
    evidence = [i for i in s.history if "call_id" in i or i.get("type") == "reasoning"]
    assert (await s.turn("report"))[0] == 0
    assert await s.turn("continue") == (0, "ok")
    history = model.await_args.args[0]
    assert (
        len(evidence) == 5
        and [i for i in history if "call_id" in i or i.get("type") == "reasoning"] == evidence
    )
    assert "x" * 12500 not in dump(history)
    assert model.await_count == 4 and s.tools[0].handler.await_count == 2
    assert s.memory.stats()["bytes"] < 8000
