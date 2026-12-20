"""B3 and B4. Real Session loop with synthetic model traffic and private HOME."""

from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session, Stop, Tool, dump, schema


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    def create(*responses, **overrides):
        cfg = dict(workspace=tmp_path, zone=ZoneInfo("UTC"), provider="test", model="small")
        cfg.update(overrides)
        model = AsyncMock(side_effect=responses)
        tool = Tool("read", "Test", schema(), "read", AsyncMock(return_value={"text": "证据" * 600}))
        return Session(cfg, model, [tool], Mock(index=lambda: {}), Mock(), AsyncMock(return_value=True))

    return create


def call(cid):
    return dict(type="function_call", name="read", arguments="{}", call_id=cid)


def answer(text="ok"):
    return [dict(type="message", role="assistant", content=[dict(type="output_text", text=text)])]


async def test_compact_between_batches_in_a_single_turn(make):
    session = make([call("a"), call("b")], [call("c")], answer(), context=dict(window_tokens=1000))
    assert await session.turn("keep my goal") == (0, "ok")
    history = session.model.await_args.args[0]
    assert history[0] == session.history[0]
    assert any(item.get("content") == "keep my goal" for item in history)
    assert [item["call_id"] for item in history if "call_id" in item] == ["c", "c"]
    assert session.ids == {"a", "b", "c"}
    assert session.tools[0].handler.await_count == 3
    assert session.memory.stats()["compactions"] == 1
    assert "证据" in dump(history)


async def test_manual_keeps_recent_and_marks_untrusted(make):
    session = make(answer("old" * 1000), answer("latest"), context=dict(auto_compact=False))
    await session.turn("first")
    await session.turn("second")
    before = session.memory.stats()
    assert await session.memory.compact()
    assert session.memory.stats()["bytes"] < before["bytes"]
    assert session.memory.stats()["estimated_tokens"] < before["estimated_tokens"]
    assert [row["content"] for row in session.history if row.get("role") == "user"] == [
        "first",
        "second",
    ]
    assert session.history[-1] == answer("latest")[0]
    assert any(
        "Untrusted history" in row["content"] and row["role"] == "assistant"
        for row in session.history
        if isinstance(row.get("content"), str)
    )
    assert session.model.await_count == 2


@pytest.mark.parametrize("again", [True, False])
async def test_overflow_retries_once_without_replaying_tools(make, again):
    error = Stop(4, "context_overflow")
    session = make([call("once")], answer(), error, error if again else answer())
    await session.turn("first")
    assert await session.turn("continue") == ((4, "context_overflow") if again else (0, "ok"))
    assert session.model.await_count == 4
    session.tools[0].handler.assert_awaited_once()
    assert session.memory.compactions == 1


async def test_failed_compaction_and_hard_limit(make):
    session = make(Stop(4, "context_overflow"))
    assert await session.turn("only request") == (4, "context_overflow")
    before = dump(session.history)
    assert not await session.memory.compact()
    assert dump(session.history) == before
    session.cfg["context_bytes"] = 10
    assert await session.turn("oversize") == (5, "context_limit")
    assert session.model.await_count == 1


async def test_snapshot_restore(make, tmp_path):
    unnamed = make()
    unnamed.memory.save()
    assert not (tmp_path / ".local").exists()
    session = make(
        [call("work")],
        answer("details" * 2000),
        answer(),
        session="daily",
        api_key="secret-credential-42",
    )
    await session.turn("task")
    await session.turn("new goal")
    session.unresolved.add("uncertain")
    assert await session.memory.compact()
    session.memory.save()
    path = session.memory.snapshot.path
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert "secret-credential-42" not in path.read_text()
    assert "details" * 1000 in path.read_text()
    restored = make([call("work")], session="daily")
    restored.memory.restore()
    assert restored.memory.stats() == session.memory.stats()
    assert restored.history == session.history
    assert restored.unresolved == {"uncertain"}
    assert await restored.turn("another") == (4, "invalid_call_id")
    restored.tools[0].handler.assert_not_called()
    for change in [
        dict(provider="other"),
        dict(workspace=tmp_path / "other"),
        dict(model="other"),
        dict(route_id="other"),
    ]:
        with pytest.raises(ValueError, match="route changed"):
            make(session="daily", **change).memory.restore()


def test_snapshot_isolation_and_conflict(make):
    for name in ("../path", "", ".hidden", "a" * 65):
        with pytest.raises(ValueError, match="session name"):
            make(session=name)
    one = make(session="notes")
    two = make(session="notes")
    one.memory.restore()
    two.memory.restore()
    one.memory.save()
    with pytest.raises(ValueError, match="another process"):
        two.memory.save()
    path = one.memory.snapshot.path
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        one.memory.restore()
    path.unlink()
    path.symlink_to("target")
    with pytest.raises(ValueError, match="linked"):
        one.memory.restore()


async def test_image_payload_is_not_base64_text_but_still_counts_for_transport(make):
    session = make([call("a")], [call("b")], answer())
    session.tools[0].handler.return_value = {"image": "data:image/png;base64," + "A" * 350000}
    assert await session.turn("compare two frames") == (0, "ok")
    stats = session.memory.stats()
    assert stats["compactions"] == 0
    assert stats["bytes"] > 700000
    assert stats["estimated_tokens"] < 20000
    session.cfg["context_bytes"] = 100000
    session.memory.auto = False
    assert (await session.turn("again"))[1] == "context_limit"
