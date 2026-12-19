"""Reasoning controls at the request boundary. No credentials or external services."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from yoke.effort import set_effort
from yoke.providers import compatible, responses
from yoke.runtime import configure, select_model
from yoke.tools import Stop


def test_configuration_order(tmp_path):
    cfg = tmp_path / "config.toml"
    base = 'provider="lab"\nmodel_reasoning_effort="low"\n[providers.lab]\nmodel="tiny"\n'
    args = SimpleNamespace(
        config=cfg,
        desktop=None,
        provider=None,
        model=None,
        workspace=tmp_path,
        timezone="UTC",
        skill=None,
        effort=None,
    )
    cfg.write_text(base)
    assert configure(args, None, pytest.fail)[0]["model_reasoning_effort"] == "low"
    cfg.write_text(base + 'model_reasoning_effort="medium"\n')
    assert configure(args, None, pytest.fail)[0]["model_reasoning_effort"] == "medium"
    args.effort = "max"
    assert configure(args, None, pytest.fail)[0]["model_reasoning_effort"] == "max"
    args.effort = "invalid"
    with pytest.raises(ValueError, match="思考强度"):
        configure(args, None, pytest.fail)


async def test_default_clears_inherited_effort():
    client = SimpleNamespace(models=AsyncMock(return_value=[dict(slug="abc")]))
    client.select = lambda slug, level: setattr(client, "effort", level)
    cfg = dict(model_reasoning_effort="default")
    await select_model(client, None, dict(model="abc", model_reasoning_effort="high"), cfg)
    assert client.effort is None
    session = SimpleNamespace(cfg=cfg, model=client)
    set_effort(session, "xhigh")
    assert client.effort == "xhigh"


async def test_sdk_dynamic_effort():
    create = AsyncMock(return_value=SimpleNamespace(status="completed", output=[]))
    model = responses(SimpleNamespace(responses=SimpleNamespace(create=create)), "abc", "high")
    session = SimpleNamespace(model=model, cfg={})
    await model([], [])
    assert create.call_args.kwargs["reasoning"] == dict(effort="high")
    set_effort(session, "default")
    await model([], [])
    assert "reasoning" not in create.call_args.kwargs


@pytest.mark.parametrize("chat,deepseek", [(False, False), (False, True), (True, False), (True, True)])
async def test_compatible_wire(chat, deepseek):
    bodies = []

    def respond(request):
        bodies.append(json.loads(request.content))
        choice = dict(finish_reason="stop", message=dict(content="OK"))
        return httpx.Response(200, json=dict(choices=[choice], status="completed", output=[]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        protocol = "chat_completions" if chat else "responses"
        model = compatible(client, "https://provider.invalid", "abc", protocol, deepseek)
        session = SimpleNamespace(
            cfg={"provider": "lab", "providers": {"lab": {"efforts": ["high"]}}}, model=model
        )
        set_effort(session, "high")
        with pytest.raises(ValueError, match="思考强度"):
            set_effort(session, "low")
        await model([], [])
        assert session.cfg["model_reasoning_effort"] == "high"
        if chat:
            assert bodies[0]["reasoning_effort"] == "high"
        else:
            assert bodies[0]["reasoning"] == {"effort": "high"}
        set_effort(session, "default")
        await model([], [])
        assert set(bodies[1]).isdisjoint({"reasoning", "reasoning_effort"})


@pytest.mark.parametrize("finish", [True, False])
async def test_custom_stream_requires_final_confirmation(finish):
    call = dict(type="function_call", name="clock_now", call_id="f1", arguments="{}")

    def respond(request):
        payload = json.loads(request.content)
        assert payload["store"] is False and payload["stream"] is True
        assert payload["reasoning"] == {"effort": "medium"}
        events = [
            dict(type="response.output_item.added", item=call),
            dict(type="response.output_item.done", item=call),
        ]
        if finish:
            events.append(dict(type="response.completed", response=dict(status="completed", output=[])))
        return httpx.Response(
            200, text="".join("data: " + json.dumps(event) + "\n\n" for event in events)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = compatible(
            client, "https://provider.invalid", "abc", "responses", stream=True, effort="medium"
        )
        progress = []
        model.progress = progress.append
        if finish:
            assert await model([], []) == [call]
        else:
            with pytest.raises(Stop, match="incomplete_response"):
                await model([], [])
        assert progress


async def test_deepseek_chat_tool_follow_up():
    requests = []
    call = dict(type="function", id="call", function=dict(name="probe", arguments="{}"))
    message = dict(role="assistant", content="Checking", reasoning_content="fixture", tool_calls=[call])

    def respond(request):
        requests.append(json.loads(request.content))
        choice = dict(finish_reason="tool_calls", message=message)
        return httpx.Response(200, json=dict(choices=[choice]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = compatible(
            client, "https://provider.invalid", "abc", "chat_completions", True, effort="high"
        )
        items = await model([], [])
        result = dict(type="function_call_output", call_id="call", output="fixture")
        await model(items + [result], [])
        assert requests[1]["messages"][0] == message
        model.effort = "none"
        await model([], [])
        assert requests[-1]["thinking"] == dict(type="disabled")
        assert "reasoning_effort" not in requests[-1]
