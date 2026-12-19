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
    assert config["web"]["_hosted_results"]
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


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://wow.blizzard.cn/news/24315820/index.html", True),
        ("http://wow.blizzard.cn/", False),
        ("https://127.0.0.1/", False),
        ("https://intranet.local/", False),
        ("https://localhost/", False),
        ("https://wiki.internal/", False),
        ("https://example.org:8888/", False),
        ("https://user:pw@public.com/", False),
    ],
)
async def test_hosted_fetch_uses_returned_https_only(url, expected):
    from unittest.mock import AsyncMock

    from yoke.tools import ToolError
    from yoke.web import web_tools

    model = Mock(
        search="live",
        lookup=AsyncMock(return_value=[dict(url=url, title="title")]),
        extract=AsyncMock(return_value="ok"),
    )
    cfg = dict(provider="chatgpt")
    configure_web(cfg, {}, pytest.fail)
    cfg["web"]["_hosted"] = model
    search, fetch = web_tools(cfg["web"])
    rid = (await search.handler("query", 1))["results"][0]["id"]
    with pytest.raises(ToolError):
        await fetch.handler("forged")
    if expected:
        assert fetch.prepare(rid) == url
        assert (await fetch.handler(rid))["text"] == "ok"
        model.extract.assert_awaited_once_with(url)
    else:
        with pytest.raises(ToolError):
            await fetch.handler(rid)
        model.extract.assert_not_awaited()
    cfg["web"]["fetch_hosts"] = ["www.python.org"]
    search, fetch = web_tools(cfg["web"])
    rid = (await search.handler("query", 1))["results"][0]["id"]
    with pytest.raises(ToolError):
        await fetch.handler(rid)
