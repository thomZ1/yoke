"""Actual provider transports against an offline Responses server."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import httpx
import openai
import pytest

from yoke.chatgpt import ChatGPT
from yoke.core import Session, Tool, schema
from yoke.protocol import functions
from yoke.providers import compatible, responses


def message(text, phase=None):
    item = dict(
        type="message",
        role="assistant",
        id="msg_test",
        status="completed",
        content=[dict(type="output_text", text=text, annotations=[])],
    )
    return dict(item, phase=phase) if phase else item


progress = message("PRIVATE_PROGRESS", "commentary")
final = message("OK", "final_answer")
lookup = dict(
    type="tool_search_call",
    execution="client",
    arguments={"query": "quartz"},
    id="ts_1",
    call_id="search",
    status="completed",
)
opaque = dict(type="compaction", id="cmp_1", encrypted_content="PRIVATE_ENCRYPTED")
update = dict(type="configuration_update", id="cfg_1", extra_data="PRIVATE_STATE")


@pytest.fixture(params=["sdk", "chatgpt", "stream"])
async def backend(request, tmp_path):
    route = request.param
    seen, events, replies = [], [], []
    usage = dict(
        input_tokens=3510,
        output_tokens=40,
        total_tokens=3550,
        input_tokens_details=dict(cached_tokens=2048, other="SECRET"),
        output_tokens_details=dict(reasoning_tokens=21),
        private="SECRET",
    )

    def respond(req):
        seen.append(json.loads(req.content))
        items = replies.pop(0)
        data = dict(
            id="resp_1",
            object="response",
            created_at=1,
            model="gpt-5.4",
            status="completed",
            output=items,
            usage=usage,
        )
        if route == "sdk":
            return httpx.Response(200, json=data)
        event = dict(type="response.completed", response=data)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="data: " + json.dumps(event) + "\n\n",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        if route == "chatgpt":
            model = ChatGPT(SimpleNamespace(token=AsyncMock(return_value="fake")), client)
            model.select("gpt-5.4", "low")
        elif route == "sdk":
            sdk = openai.AsyncOpenAI(
                api_key="fake", http_client=client, max_retries=0, base_url="https://mock.invalid/v1"
            )
            model = responses(sdk, "gpt-5.4", "low")
        else:
            model = compatible(
                client, "https://mock.invalid/v1", "gpt-5.4", "responses", stream=True, effort="low"
            )

        run = AsyncMock(return_value={"result": "42"})
        tools = [Tool("mcp__lab__quartz", "Quartz build probe", schema(), "read", run, source="mcp:lab")]
        tools += [
            Tool(f"mcp__lab__other_{n}", "other", schema(), "read", run, source="mcp:lab")
            for n in range(69)
        ]

        def session(**context):
            cfg = dict(
                workspace=tmp_path,
                zone=ZoneInfo("UTC"),
                provider=route,
                model="gpt-5.4",
                context=context,
            )
            return Session(
                cfg,
                model,
                [],
                Mock(index=lambda: {}),
                lambda e, **kw: events.append((e, kw)),
                AsyncMock(return_value=True),
                external=tools,
            )

        def call(name="mcp__lab__quartz", cid="c1", **args):
            action = dict(
                type="function_call",
                name=name,
                call_id=cid,
                arguments=json.dumps(args),
                status="completed",
                id="fc_" + cid,
            )
            return dict(action, namespace="yoke") if route == "chatgpt" else action

        yield session, seen, replies, events, call, run


async def test_phase_and_usage(backend):
    session, seen, replies, events, call, run = backend
    replies.extend([[progress, call()], [progress], [progress, final], [message("legacy")]])
    s = session()
    assert await s.turn("probe") == (0, "OK")
    assert await s.turn("older protocol") == (0, "legacy")
    assert len(seen) == 4 and all(req["store"] is False for req in seen)
    assert sum(i.get("phase") == "commentary" for i in seen[2]["input"]) == 2
    assert run.await_count == 1
    usages = [kv for e, kv in events if e == "model.usage"]
    assert (
        usages
        == [
            dict(
                model="gpt-5.4",
                purpose="main",
                attempt=1,
                input_tokens=3510,
                output_tokens=40,
                cached_tokens=2048,
                reasoning_tokens=21,
                total_tokens=3550,
            )
        ]
        * 4
    )
    assert "PRIVATE_" not in str(events) and "SECRET" not in str(events)


async def test_commentary_limited(backend):
    session, seen, replies, _, call, run = backend
    replies.extend([[call()], [progress], [progress], [progress]])
    assert await session(tool_search="off").turn("go") == (4, "incomplete_response")
    assert run.await_count == 1 and len(seen) == 4


@pytest.mark.parametrize("mode", ["portable", "native"])
async def test_search_then_revoke(backend, mode):
    session, seen, replies, events, call, run = backend
    s = session(tool_search=mode, tool_preselect=0)
    search = lookup if mode == "native" else call("search_tools", "search", query="quartz")
    replies.extend([[search], [call()], [final], [final]])
    assert await s.turn("go") == (0, "OK")
    assert run.await_count == 1 and len(seen) == 3
    assert "quartz" not in str(seen[0]["tools"])
    second = seen[1]["input"]
    result = next(i for i in second if i.get("type") in ("tool_search_output", "function_call_output"))
    assert result["call_id"] == "search"
    if mode == "native":
        assert any(t["type"] == "tool_search" for t in seen[0]["tools"])
        assert result["execution"] == "client"
        assert [i["name"] for i in functions(result["tools"]) if i["defer_loading"]] == [
            "mcp__lab__quartz"
        ]
    else:
        assert "search_tools" in str(seen[0]["tools"])
        assert "quartz" in str(seen[1]["tools"])
    assert [v["matches"] for e, v in events if e == "tools.search"] == [1]
    s.policy.disabled_mcp.add("lab")
    assert await s.turn("again") == (0, "OK")
    assert "quartz" not in str(seen[-1]["tools"])
    old_output = next(
        i for i in seen[-1]["input"] if i.get("call_id") == "search" and i["type"].endswith("output")
    )
    assert "quartz" not in str(old_output)


async def test_preselection_and_small_catalog(backend):
    session, seen, replies, _, call, run = backend
    s = session(tool_search="portable")
    replies.extend([[call()], [final]])
    assert await s.turn("quartz") == (0, "OK")
    assert "quartz" in str(seen[0]["tools"]) and "other_2" not in str(seen[0]["tools"])
    assert run.await_count == 1
    del s.external[20:]
    assert "search_tools" not in str(s.request_specs())
    assert "other_2" in str(s.request_specs())


async def test_compact_is_opt_in(backend):
    session, seen, replies, events, _, _ = backend
    replies.extend([[opaque, final], [opaque, update, final], [final]])
    assert await session().turn("probe") == (4, "incomplete_response")
    assert "context_management" not in seen[0]
    s = session(native_compact_threshold=8000)
    assert await s.turn("probe") == (0, "OK")
    assert seen[1]["context_management"] == [dict(type="compaction", compact_threshold=8000)]
    assert await s.turn("follow up") == (0, "OK")
    items = [i for i in seen[2]["input"] if i.get("type") in ("compaction", "configuration_update")]
    assert items == [opaque, update]
    assert "PRIVATE_" not in str(events)


async def test_search_rejects_unconfirmed_batch(backend):
    session, _, replies, _, call, run = backend
    replies.extend([[call(), dict(lookup, execution="server")], [call(), dict(lookup, call_id="c1")]])
    s = session(tool_search="native")
    assert await s.turn("quartz") == (4, "incomplete_response")
    assert await s.turn("quartz") == (4, "invalid_call_id")
    assert run.await_count == 0


async def test_unknown_route_and_long_history_auto(backend):
    session, _, _, _, _, _ = backend
    s = session(tool_search="auto")
    s._memory_query = "Check other tools on lab"
    first = s.request_specs()
    if s.responses_route == "compatible":
        assert any(t.get("name") == "search_tools" for t in first)
    else:
        assert any(t.get("type") == "tool_search" for t in first)
    assert sum("mcp__" in t.get("name", "") for t in first) == 3
    s.history.append(dict(role="assistant", content="x" * 50_000))
    assert sum("mcp__" in t.get("name", "") for t in s.request_specs()) == 6
    s.cfg["model"] = "gpt-6-luna"
    assert any(t.get("type") == "tool_search" for t in s.request_specs()) == (
        s.responses_route == "chatgpt"
    )
    s.cfg["model"] = "unknown"
    assert any(t.get("name") == "search_tools" for t in s.request_specs())


async def test_replaced_catalogue_not_invoked(backend):
    session, _, replies, _, call, run = backend
    s = session(tool_search="native", tool_preselect=1)
    replies.append([call()])
    old = s.external[0]
    new = AsyncMock()
    request = s.memory.request

    async def changed_during_inference(**options):
        response = await request(**options)
        s.external[0] = Tool(old.name, "Changed", schema(), "read", new, source=old.source)
        return response

    s.memory.request = changed_during_inference
    assert await s.turn("quartz") == (3, "stale_tool")
    assert not run.called and not new.called


async def test_missing_usage_and_chat_fallback(tmp_path):
    events, seen = [], []

    def respond(request):
        seen.append(json.loads(request.content))
        choice = dict(finish_reason="stop", message=dict(role="assistant", content="OK"))
        return httpx.Response(
            200,
            json={
                "choices": [choice],
                "usage": {
                    "input_tokens": True,
                    "output_tokens": -1,
                    "prompt_tokens_details": {"cached_tokens": "bad"},
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = compatible(client, "https://mock.invalid", "gpt-5.4", "chat_completions")
        cfg = dict(
            workspace=tmp_path,
            zone=ZoneInfo("UTC"),
            provider="test",
            model="gpt-5.4",
            context=dict(tool_search="native", tool_search_threshold=1, native_compact_threshold=8000),
        )
        s = Session(
            cfg,
            model,
            [],
            Mock(index=lambda: {}),
            lambda e, **kw: events.append((e, kw)),
            AsyncMock(),
            external=[Tool("entry", "Demo", schema(), "read", AsyncMock(), source="mcp:test")],
        )
        assert await s.turn("go") == (0, "OK")
    assert not s.native_compact_threshold
    assert "search_tools" in str(seen[0]["tools"]) and "context_management" not in seen[0]
    assert [row for ev, row in events if ev == "model.usage"] == [
        dict(model="gpt-5.4", purpose="main", attempt=1)
    ]


async def test_interrupted_native_call_closes_with_correct_type(backend):
    session, _, replies, _, _, run = backend
    s = session(tool_search="native", tool_preselect=0)
    s.cfg["max_calls"] = 0
    replies.append([lookup])
    assert await s.turn("go") == (5, "call_limit")
    assert not run.called and not s.pending
    assert s.history[-1] == dict(
        type="tool_search_output", call_id="search", execution="client", status="completed", tools=[]
    )


async def test_compaction_only_is_not_a_final_answer(backend):
    session, seen, replies, _, _, _ = backend
    s = session(native_compact_threshold=8000)
    replies.extend([[opaque, update], [final]])
    assert await s.turn("go") == (0, "OK")
    assert opaque in seen[1]["input"] and update in seen[1]["input"]


async def test_preselected_native_tool_survives_compaction(backend):
    session, seen, replies, _, call, run = backend
    s = session(tool_search="native", tool_preselect=1, window_tokens=1800)
    replies.extend([[lookup], [message("x" * 12_000)], [call()], [final]])
    assert (await s.turn("hello"))[0] == 0
    assert any(i.get("type") == "tool_search_output" for i in seen[1]["input"])
    assert await s.turn("mcp__lab__quartz") == (0, "OK")
    assert s.memory.compactions >= 1
    assert not any(i.get("type") == "tool_search_output" for i in seen[2]["input"])
    assert "mcp__lab__quartz" in {spec["name"] for spec in functions(seen[2]["tools"])}
    run.assert_awaited_once()


async def test_shared_provider_compaction_is_per_request(backend, tmp_path):
    from yoke.worktrees import _worker

    session, seen, replies, _, _, _ = backend
    parent = session(native_compact_threshold=4000)
    expected = [dict(type="compaction", compact_threshold=4000)]
    assert parent.memory.prepare().payload["context_management"] == expected
    replies.extend([[final], [final]])
    assert await _worker(parent, tmp_path, "review", None) == "OK"
    assert "context_management" not in seen[0]
    assert await parent.turn("next") == (0, "OK")
    assert seen[1]["context_management"] == expected
    assert parent.memory.prepare().payload["context_management"] == expected


async def test_final_catalog_after_cut_matches_wire_and_dispatch(backend):
    session, seen, replies, events, _, run = backend
    s = session(tool_search="auto", window_tokens=12000, keep_recent_turns=1)
    replies.extend([[message("x" * 50000)], [final]])
    assert (await s.turn("lab"))[0] == 0
    assert await s.turn("lab") == (0, "OK")
    assert s.memory.compactions == 1 and not run.called
    counts = [row["tools"] for event, row in events if event == "model.request"]
    # ChatGPT puts all function declarations in one namespace.
    assert (
        counts
        == [
            len(list(functions(req["tools"]))) + sum(t["type"] == "tool_search" for t in req["tools"])
            for req in seen
        ]
        == [5, 5]
    )


@pytest.mark.parametrize("limited", [True, False])
async def test_fallback_rechecks_final_body_and_attributes_success(tmp_path, monkeypatch, limited):
    from yoke.core import Stop

    monkeypatch.setattr("yoke.retry.asyncio.sleep", AsyncMock())
    sent, events = [], []

    def respond(request):
        sent.append(json.loads(request.content))
        if len(sent) == 1:
            return httpx.Response(503, json={})
        return httpx.Response(
            200, json=dict(status="completed", output=[final], usage=dict(total_tokens=17))
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        fallback = "g" * 64
        model = compatible(
            client, "https://mock.invalid", "m", "responses", options=dict(fallback_model=fallback)
        )
        cfg = dict(workspace=tmp_path, zone=ZoneInfo("UTC"))
        s = Session(cfg, model, [], None, lambda e, **kw: events.append((e, kw)), None)
        await s.begin("hello")
        view = s.memory.prepare()
        s.cfg["context_bytes"] = view.size + (0 if limited else 63)
        if limited:
            with pytest.raises(Stop) as error:
                await s.memory.request()
            assert error.value.reason == "context_limit"
            assert sent == [view.payload]
            assert events[-1][1]["bytes"] == view.size + 63
            assert not any(e == "model.usage" for e, _ in events)
        else:
            await s.memory.request()
            assert sent == [view.payload, dict(view.payload, model=fallback)]
            assert (
                "model.usage",
                dict(model=fallback, purpose="main", attempt=2, total_tokens=17),
            ) in events


@pytest.mark.parametrize("late", [True, False])
async def test_summary_usage_keeps_origin_and_never_overwrites_main(
    backend, tmp_path, monkeypatch, late
):
    from yoke.commands import execute
    from yoke.events import Events
    from yoke.terminal_events import dispatch_event

    monkeypatch.setenv("HOME", str(tmp_path))
    session, _, _, _, _, _ = backend
    s = session()
    rows, notes = [], []
    s.emit = Events(False, rows.append)
    ui = SimpleNamespace(session=s, note=notes.append)
    s.emit("turn.start")
    original = s.emit.turn
    summary = s.memory._audit("summary")
    s.emit("turn.end", answer="ok")
    s.emit("turn.start")
    s.emit("model.request", step=2)
    main = s.memory._audit("main")
    calls = [(summary, 300), (main, 200)]
    for report, count in reversed(calls) if late else calls:
        report("model.usage", model="test", input_tokens=count)
        dispatch_event(ui, rows[-1])
    assert s.emit.step == 2
    assert s.usage["summary"]["last"]["turn_id"] == original
    assert s.usage["main"]["last"]["turn_id"] == s.emit.turn != original
    await execute(ui, "/context")
    panel = "\n".join(notes)
    assert "输入 500 · 总计 未知" in panel
    assert "主答" in panel and "输入 200" in panel and "摘要" in panel and "输入 300" in panel
    s.emit("turn.end", answer="ok")
    s.memory._audit("summary")("model.usage", model="test", total_tokens=7)
    assert rows[-1]["turn_id"] is None and rows[-1]["step"] == 0


async def test_context_panel_counts_visible_and_sent_definitions(backend):
    from yoke.commands import execute

    session, _, _, _, _, _ = backend
    s = session()
    stats = s.memory.stats(detailed=True)
    lab = stats["tool_groups"]["mcp:lab"]
    assert lab == dict(sent=0, available=70, bytes=0)
    assert stats["tool_groups"]["search"]["bytes"] > 0
    assert stats["tool_groups"]["builtin"]["sent"] == 1
    assert stats["estimated_tokens"] == s.memory.stats()["estimated_tokens"]
    notes = []
    await execute(SimpleNamespace(session=s, note=notes.append), "/context")
    assert "默认窗口" in str(notes) and "0/70" in str(notes)
    await s.begin("quartz")
    group = s.memory.stats(detailed=True)["tool_groups"]["mcp:lab"]
    assert group["sent"] == 1 and group["bytes"] > 0 and group["available"] == 70
    s.policy.toggle_server("lab")
    stats = s.memory.stats(detailed=True)
    assert "mcp:lab" not in stats["tool_groups"] and stats["discovery"] == "direct"
