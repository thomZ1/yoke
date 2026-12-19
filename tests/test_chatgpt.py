"""Mock the HTTP boundary, including SSE framing and continuation."""

import json
from unittest.mock import AsyncMock

import httpx
import pytest

from yoke.chatgpt import ChatGPT
from yoke.core import Stop, ToolError, output


def stream(*items):
    event = dict(type="response.completed", response=dict(status="completed", output=items))
    return httpx.Response(
        200,
        text=": keepalive\r\n\r\nevent: response.completed\r\ndata: "
        + json.dumps(event)
        + "\r\n\r\ndata: [DONE]\n\n",
    )


def message(text):
    return dict(type="message", role="assistant", content=[dict(type="output_text", text=text)])


@pytest.fixture
async def backend(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://other.invalid")
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    requests, replies = [], []

    def serve(request):
        requests.append(request)
        assert request.headers["authorization"] == f"Bearer login-{len(requests)}"
        assert str(request.url).startswith("https://api.openai.com/v1/")
        return replies.pop(0)

    auth = AsyncMock()
    auth.token.side_effect = [f"login-{i}" for i in range(1, 10)]
    async with httpx.AsyncClient(transport=httpx.MockTransport(serve), follow_redirects=True) as client:
        model = ChatGPT(auth, client)
        model.select("test")
        yield model, requests, replies


async def test_catalog_and_namespace_replay(backend):
    model, requests, replies = backend
    visible = dict(slug="z", display_name="Z", visibility="list")
    second = dict(visible, slug="a")
    reasoning = dict(type="reasoning", encrypted_content="opaque", summary=[])
    call = dict(type="function_call", namespace="yoke", name="read_file", call_id="c", arguments="{}")
    replies.extend(
        [
            httpx.Response(200, json=dict(models=[visible, dict(slug="hidden"), second])),
            stream(reasoning, call),
            stream(message("ok")),
        ]
    )
    assert await model.models() == [visible, second]
    assert requests[0].method == "GET" and requests[0].url.path == "/v1/models"
    model.select("z", "high")
    specs = [dict(type="function", name="read_file", parameters=dict(type="object"))]
    history = [dict(role="developer", content="Use available tools"), dict(role="user", content="read")]
    items = await model(history, specs)
    assert items == [reasoning, call]
    history += items + [output("c", dict(text="test"))[0]]
    assert await model(history, specs) == [message("ok")]
    assert requests[-1].method == "POST" and requests[-1].url.path == "/v1/responses"
    body = json.loads(requests[-1].content)
    assert body == dict(
        model="z",
        input=history,
        tools=[dict(type="namespace", name="yoke", description="Yoke tools", tools=specs)],
        reasoning=dict(effort="high"),
        stream=True,
        store=False,
        include=["reasoning.encrypted_content"],
    )


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(307, headers={"Location": "https://other.invalid"}),
        httpx.Response(401, text="private"),
        httpx.Response(200, text='data: {"type":"response.output_item.done"}\n\ndata: [DONE]\n\n'),
        httpx.Response(200, text="data: private\n\n"),
        *(
            httpx.Response(200, text=f'data: {{"type":"{kind}","message":"private"}}\n\n')
            for kind in ("response.failed", "response.incomplete", "error")
        ),
        stream(dict(type="function_call", namespace="other", name="read_file")),
        stream(dict(type="web_search_call")),
        stream(dict(type="message", content=[dict(type="output_text")])),
        stream(dict(type="message", status="incomplete", content=[])),
    ],
)
async def test_no_partial_dispatch_or_leaks(backend, reply):
    model, requests, replies = backend
    replies.append(reply)
    with pytest.raises(Stop) as exc:
        await model([], [])
    assert exc.value.code == 4 and "private" not in exc.value.reason
    assert len(requests) == 1


async def test_web_evidence(backend):
    model, requests, replies = backend
    url = "https://example.org/"
    row = dict(url=url, title="Example", snippet="Text")
    search = dict(
        type="web_search_call",
        status="completed",
        action=dict(type="search", queries=["test"]),
        results=[row],
    )
    opened = dict(search, action=dict(type="open_page", url=url))
    replies.extend(
        [
            stream(search),
            stream(search),
            stream(opened, message("Facts")),
            stream(dict(opened, results=[]), message("Unsupported")),
        ]
    )
    assert await model.lookup("test", 1) == [row]
    body = json.loads(requests[0].content)
    assert body["tools"][0]["type"] == "web_search" and "web_search_call.results" in body["include"]
    with pytest.raises(ToolError):
        await model.lookup("another", 1)
    assert await model.extract(url) == "Facts"
    with pytest.raises(ToolError):
        await model.extract(url)


async def test_auth_failure_does_not_try_another_credential(backend):
    from yoke.oauth import AuthError

    model, requests, _ = backend
    model.auth.token.side_effect = AuthError("private")
    with pytest.raises(Stop) as exc:
        await model.models()
    assert exc.value.reason == "chatgpt_auth_failed" and not requests


async def test_sse_done_items_require_confirmed_completion(backend):
    model, _, replies = backend
    first, second = message("one"), message("two")

    def done(index, item):
        return dict(type="response.output_item.done", output_index=index, item=item)

    def reply(*events):
        return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

    terminal = dict(type="response.completed", response=dict(status="completed", output=[]))
    replies.append(reply(done(1, second), done(0, first), terminal))
    assert await model([], []) == [first, second]
    for invalid in (
        reply(done(0, first)),
        reply(done(1, second), terminal),
        reply(done(0, first), done(0, second), terminal),
    ):
        replies.append(invalid)
        with pytest.raises(Stop):
            await model([], [])


async def test_only_explicit_window_errors_allow_recovery(backend):
    model, _, replies = backend
    error = dict(code="context_length_exceeded")
    events = [
        dict(type="response.failed", response=dict(error=error)),
        dict(type="error", code="context_window_exceeded"),
    ]
    replies.extend(
        [
            httpx.Response(400, json=dict(error=error)),
            *(httpx.Response(200, text="data: " + json.dumps(x) + "\n\n") for x in events),
            httpx.Response(400, json=dict(error=dict(code="invalid_request_error"))),
        ]
    )
    for reason in ["context_overflow"] * 3 + ["chatgpt_http_400"]:
        with pytest.raises(Stop) as exc:
            await model([], [])
        assert exc.value.reason == reason


async def test_status_only_stream_progress_never_publishes_partial_text(backend):
    model, _, replies = backend
    updates = []
    model.progress = updates.append
    events = [
        {"type": "response.output_item.added", "item": {"type": "function_call"}},
        {"type": "response.output_text.delta", "delta": "sensitive"},
        {"type": "response.failed"},
    ]
    replies.append(httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events)))
    with pytest.raises(Stop):
        await model([], [])
    assert len(updates) == 2 and "9" in updates[-1]
    assert "sensitive" not in str(updates)


async def test_search_preserves_chinese_and_accepts_only_one_approved_query(backend):
    model, requests, replies = backend
    query = "魔兽世界 无限 中国区 现状 上线 2026 网易"
    quoted = json.dumps(query, ensure_ascii=False)
    row = dict(url="https://example.org/", title="公告", snippet="正文")
    for queries in ([quoted], [query, "extra"], [query + " extra"], []):
        replies.append(
            stream(
                dict(
                    type="web_search_call",
                    status="completed",
                    action=dict(type="search", queries=queries),
                    results=[row],
                )
            )
        )
    assert await model.lookup(query, 5) == [row]
    assert json.loads(requests[0].content)["input"][-1]["content"] == query
    for _ in range(3):
        with pytest.raises(ToolError, match="matching search"):
            await model.lookup(query, 5)


async def test_plan_quota_message(backend):
    model, _, replies = backend
    event = dict(type="error", code="subscription_sharing_usage_limit_exceeded")
    replies.append(httpx.Response(200, text="data: " + json.dumps(event) + "\n\n"))
    with pytest.raises(Stop) as caught:
        await model([], [])
    assert "订阅共享额度" in caught.value.reason and "--standalone" in caught.value.reason
