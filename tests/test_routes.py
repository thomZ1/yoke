"""Provider configuration, request contracts and negative cases, without accounts."""

import json
from contextlib import AsyncExitStack
from unittest.mock import Mock

import httpx
import pytest

from yoke.providers import api_model, compatible
from yoke.runtime import configure_web
from yoke.tools import Stop


def test_search_defaults_and_disable():
    config = dict(provider="chatgpt")
    configure_web(config, {}, pytest.fail)
    assert config["web"]["provider"] == "chatgpt"
    assert "www.python.org" in config["web"]["fetch_hosts"]
    for config, prefs in [
        (dict(provider="chatgpt"), dict(web_search="disabled")),
        (dict(provider="chatgpt", web=dict(enabled=False)), {}),
        (dict(provider="deepseek"), {}),
    ]:
        configure_web(config, prefs, pytest.fail)
        assert "web" not in config


async def test_deepseek_system_and_reasoning_round_trip():
    calls = []
    reasoning = dict(type="reasoning", content=[dict(type="reasoning_text", text="fixture")])

    def respond(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=dict(status="completed", output=[reasoning]))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        model = compatible(client, "https://example.invalid", "deepseek-v4-pro", "responses", True)
        history = [dict(role="developer", content="rules")]
        items = await model(history, [])
        await model(history + items, [])
        assert calls[1]["input"] == [dict(role="system", content="rules"), reasoning]
        assert history[0]["role"] == "developer"
        assert set(calls[1]) == {"model", "input", "tools"}


@pytest.mark.parametrize(
    "payload",
    [
        dict(status="incomplete", output=[]),
        dict(status="completed", output=[dict(type="function_call", status="in_progress")]),
        dict(status="completed", output=[dict(type="custom_tool_call")]),
    ],
)
async def test_unconfirmed_output_cannot_run(payload):
    client = Mock()

    async def post(*args, **kwargs):
        return httpx.Response(200, json=payload)

    client.post = post
    with pytest.raises(Stop, match="incomplete_response"):
        await compatible(client, "https://example.invalid", "one", "responses")([], [])


@pytest.mark.parametrize(
    "url", ["http://example.invalid", "https://user@example.invalid", "file:///tmp"]
)
async def test_refuse_insecure_provider_url(monkeypatch, url):
    monkeypatch.setenv("TEST_KEY", "test")
    cfg = dict(
        provider="test", model="one", providers=dict(test=dict(base_url=url, api_key_env="TEST_KEY"))
    )
    async with AsyncExitStack() as stack:
        with pytest.raises(ValueError, match="HTTPS"):
            await api_model(stack, cfg)
