"""Hosted search uses only the selected Responses route, without a subscription."""

import json
from contextlib import AsyncExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from yoke.chatgpt import HostedSearch
from yoke.runtime import configure, configure_web, connect
from yoke.tools import Stop, ToolError
from yoke.web import web_tools


@pytest.mark.parametrize("search_provider", ["auto", "responses"])
@pytest.mark.parametrize("provider,stream", [("lab", True), ("lab", False), ("openai", False)])
async def test_standalone_hosted_search(tmp_path, monkeypatch, provider, stream, search_provider):
    path = tmp_path / "config.toml"
    path.write_text(f'''standalone = true
provider = "{provider}"
[providers.{provider}]
model = "fixture"
model_reasoning_effort = "low"
base_url = "https://provider.invalid/v1"
api_key_env = "TEST_API_KEY"
stream = {str(stream).lower()}
[web]
provider = "{search_provider}"
''')
    monkeypatch.setenv("TEST_API_KEY", "fixture")
    args = SimpleNamespace(
        config=path,
        desktop=None,
        provider=None,
        model=None,
        workspace=tmp_path,
        timezone="UTC",
        skill=None,
    )
    cfg, status, prefs = configure(args, None, pytest.fail)
    assert cfg["tool_seconds"] == 90
    url, query = "https://example.org/", "示例"
    row = dict(url=url, title="Example", snippet="Found")
    source = dict(type="url", url="https://example.com/")
    search = dict(
        type="web_search_call",
        id="ws",
        status="completed",
        results=[row],
        action=dict(type="search", query=query, sources=[source]),
    )
    opened = dict(search, action=dict(type="open_page", url=url))
    message = dict(
        type="message",
        role="assistant",
        id="msg",
        status="completed",
        content=[dict(type="output_text", text="Facts", annotations=[])],
    )
    replies = [[search], [opened, message], [search]]
    bodies = []

    async def send(client, request, **kwargs):
        assert str(request.url) == "https://provider.invalid/v1/responses"
        assert request.headers["authorization"] == "Bearer fixture"
        bodies.append(json.loads(request.content))
        data = dict(
            id="resp",
            object="response",
            created_at=1,
            model="fixture",
            status="completed",
            output=replies.pop(0),
        )
        if stream:
            event = dict(type="response.completed", response=data)
            return httpx.Response(200, text=f"data: {json.dumps(event)}\n\n", request=request)
        return httpx.Response(200, json=data, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    async with AsyncExitStack() as stack:
        model = await connect(stack, cfg, None, status, prefs)
        lookup, fetch = web_tools(cfg["web"])
        found = (await lookup.handler(query, 2))["results"]
        assert found[0] == dict(row, id=found[0]["id"]) and found[1]["url"] == source["url"]
        model.effort = "high"
        assert (await fetch.handler(found[0]["id"]))["text"] == "Facts"
        with pytest.raises(Stop, match="incomplete_response"):
            await model([dict(role="user", content="private")], [])
    for payload, value, effort in zip(bodies[:2], [query, url], ["low", "high"], strict=True):
        assert payload["store"] is False and payload["model"] == "fixture"
        assert payload["reasoning"] == {"effort": effort}
        assert payload["tools"] == [dict(type="web_search", external_web_access=True)]
        assert payload["include"] == ["web_search_call.results", "web_search_call.action.sources"]
        rules, user = payload["input"]
        assert rules["role"] == "developer" and user == dict(role="user", content=value)
    assert bodies[-1]["tools"] == []
    assert bodies[-1].get("include") == (
        ["reasoning.encrypted_content"] if provider == "openai" else None
    )


@pytest.mark.parametrize("provider,expected", [("chatgpt", "chatgpt"), ("lab", "responses")])
def test_auto_search_follows_current_provider(provider, expected):
    web = dict(provider="auto", fetch_original=True, fetch_hosts=["example.org"])
    cfg = dict(provider=provider, providers=dict(lab=dict(protocol="responses")), web=web.copy())
    configure_web(cfg, {}, pytest.fail)
    assert cfg["web"] == dict(web, provider=expected, _hosted_results=True)
    assert cfg["tool_seconds"] == 90


@pytest.mark.parametrize(
    "provider,options,prefs",
    [
        ("chatgpt", {}, dict(web_search="disabled")),
        ("codex", dict(protocol="responses"), {}),
        ("local", dict(protocol="chat_completions"), {}),
        ("lab", dict(model="fixture"), {}),
    ],
)
def test_auto_search_never_falls_back(provider, options, prefs):
    providers = {provider: options, "other": dict(protocol="responses")}
    cfg = dict(provider=provider, providers=providers, web=dict(provider="auto"))
    configure_web(cfg, prefs, pytest.fail)
    assert "web" not in cfg and "tool_seconds" not in cfg


def test_fixed_chatgpt_search_rejects_inherited_disable():
    cfg = dict(provider="chatgpt", web=dict(provider="chatgpt"))
    with pytest.raises(ValueError, match="Inherited web search is disabled"):
        configure_web(cfg, dict(web_search="disabled"), pytest.fail)


@pytest.mark.parametrize("provider", ["chatgpt", "codex", "local"])
def test_responses_search_inactive_on_other_routes(provider):
    cfg = dict(
        provider=provider,
        web=dict(provider="responses"),
        providers=dict(local=dict(protocol="chat_completions")),
    )
    warnings = []
    configure_web(cfg, {}, warnings.append)
    assert "web" not in cfg and warnings


@pytest.mark.parametrize("search", ["responses", "auto"])
def test_disabled_search(search):
    cfg = dict(
        provider="lab",
        providers=dict(lab=dict(protocol="responses")),
        web=dict(provider=search, enabled=False),
    )
    configure_web(cfg, {}, pytest.fail)
    assert "web" not in cfg


async def test_unverified_actions():
    call = dict(type="web_search_call", status="completed", action=dict(type="search", query="test"))
    for items in (
        [call, call],
        [dict(call, status="incomplete")],
        [dict(call, action=None)],
        [dict(call, action=dict(type="search", query="other"))],
        [call, dict(type="function_call")],
    ):
        with pytest.raises(ToolError):
            await HostedSearch(AsyncMock(return_value=items)).lookup("test", 1)


async def test_explicit_original_fetch_never_uses_summary(monkeypatch):
    hosted = SimpleNamespace(
        search="hosted",
        lookup=AsyncMock(
            return_value=[
                dict(title="OK", url="https://example.org/path"),
                dict(title="Other", url="https://other.example.org/"),
            ]
        ),
        extract=AsyncMock(),
    )
    with pytest.raises(ValueError):
        web_tools(dict(_hosted=hosted, fetch_original=True))
    search, fetch = web_tools(dict(_hosted=hosted, fetch_original=True, fetch_hosts=["example.org"]))
    rows = (await search.handler("name", 2))["results"]
    with pytest.raises(ToolError):
        await fetch.handler(rows[1]["id"])
    monkeypatch.setattr("yoke.web.request", lambda url: "<p>source</p>")
    assert (await fetch.handler(rows[0]["id"]))["text"].strip() == "source"
    hosted.extract.assert_not_awaited()


def test_original_page_refuses_reserved_proxy_addresses(monkeypatch):
    from yoke.web import request

    connect = AsyncMock()
    monkeypatch.setattr("yoke.web.socket.create_connection", connect)
    monkeypatch.setattr(
        "yoke.web.socket.getaddrinfo",
        lambda *a, **kw: [
            (None, None, None, None, ("198.18.2.35", 443)),
        ],
    )
    with pytest.raises(ToolError, match="非公网地址") as exc:
        request("https://example.org/doc")
    assert exc.value.code == "denied"
    connect.assert_not_called()
