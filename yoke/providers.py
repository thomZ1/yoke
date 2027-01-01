"""API and loopback providers. Every model receives (history, tools) and returns a list of items."""

from urllib.parse import urlsplit

import httpx

from . import memory_dispatch
from .effort import effort_value
from .protocol import confirmed, management
from .retry import check_limit, report_usage
from .tools import Stop, dump


def choose_provider(requested, api_ready, status):
    if requested is None:
        # Don't silently change billing if a login expires.
        registered = status.get("accounts") or status["logged_in"]
        return "openai" if api_ready and not registered else "chatgpt"
    return "openai" if requested == "responses" else requested


def responses(client, model_name, effort=None):
    """OpenAI SDK path, including encrypted reasoning for stateless follow-up."""

    # Also cover preconfigured SDK clients supplied by embedders.
    memory_dispatch.protect(getattr(client, "_client", None))

    def payload(history, specs, include=None, *, compact_threshold=0):
        return dict(
            model=model_name,
            input=history,
            tools=specs,
            store=False,
            include=include or ["reasoning.encrypted_content"],
            **_reasoning(model.effort),
            **(management(compact_threshold) if include is None else {}),
        )

    async def model(history, specs, include=None, *, compact_threshold=0):
        body = payload(history, specs, include, compact_threshold=compact_threshold)
        return await send_payload(body, model.audit, None, hosted=include is not None)

    async def send_payload(body, audit, limit, *, hosted=False):
        from openai import APIConnectionError, APIStatusError

        try:
            result = await client.responses.create(**body)
        except APIConnectionError as exc:
            # Some SDK versions wrap exceptions raised by HTTPX request hooks.
            if isinstance(exc.__cause__, (Stop, memory_dispatch.Changed)):
                raise exc.__cause__ from None
            raise
        except APIStatusError as exc:
            if exc.code == "context_length_exceeded":
                raise Stop(4, "context_overflow") from None
            raise
        usage = getattr(result, "usage", None)
        if hasattr(usage, "model_dump"):
            usage = usage.model_dump(mode="json")
        report_usage(audit, body["model"], usage)
        items = [item.model_dump(mode="json", exclude_none=True) for item in result.output or []]
        return confirmed(
            result.status,
            items,
            hosted=hosted,
            search=any(t.get("type") == "tool_search" for t in body["tools"]),
            compact="context_management" in body,
        )

    model.send_payload = send_payload
    model.payload = payload
    model.audit = lambda *a, **kw: None
    model.responses_route = "sdk"

    model.effort = effort
    return model


def _messages(history):
    """Group parallel function calls into a single assistant message for Chat Completions."""
    messages = []
    for item in history:
        kind = item.get("type")
        if kind == "function_call":
            if not messages or messages[-1]["role"] != "assistant":
                messages.append(dict(role="assistant", content=None))
            fn = dict(name=item["name"], arguments=item["arguments"])
            messages[-1].setdefault("tool_calls", []).append(
                dict(id=item["call_id"], type="function", function=fn)
            )
        elif kind == "function_call_output":
            if not isinstance(item["output"], str):
                raise Stop(4, "text_only_provider")
            messages.append(dict(role="tool", tool_call_id=item["call_id"], content=item["output"]))
        else:
            role = item["role"]
            content = item["content"]
            if isinstance(content, list):
                content = "".join(piece["text"] for piece in content)
            messages.append(dict(role="system" if role == "developer" else role, content=content))
        if "reasoning_content" in item:
            messages[-1]["reasoning_content"] = item["reasoning_content"]
    return messages


def _items(choice, deepseek=False):
    message = choice["message"]
    calls = message.get("tool_calls") or []
    if choice["finish_reason"] != ("tool_calls" if calls else "stop"):
        raise Stop(4, "incomplete_response")
    items = []
    if message.get("content"):
        items.append(
            dict(
                type="message",
                role="assistant",
                content=[dict(type="output_text", text=message["content"])],
            )
        )
    for call in calls:
        if call["type"] != "function":
            raise Stop(4, "unsupported_tool")
        fn = call["function"]
        items.append(
            dict(type="function_call", call_id=call["id"], name=fn["name"], arguments=fn["arguments"])
        )
    # DeepSeek requires previous assistant reasoning on tool continuations.
    if deepseek and items and isinstance(message.get("reasoning_content"), str):
        items[0]["reasoning_content"] = message["reasoning_content"]
    return items


def _reasoning(effort, chat=False, deepseek=False):
    if not effort:
        return {}
    if chat and deepseek and effort == "none":
        return {"thinking": {"type": "disabled"}}
    return {"reasoning_effort": effort} if chat else {"reasoning": {"effort": effort}}


def _check_status(response):
    if response.is_success:
        return
    try:
        code = response.json()["error"]["code"]
    except (KeyError, ValueError, TypeError):
        code = None
    if code in ("context_length_exceeded", "context_window_exceeded"):
        raise Stop(4, "context_overflow")
    raise Stop(4, f"provider_http_{response.status_code}")


async def _stream(client, endpoint, payload, progress):
    from .chatgpt import completed

    async with client.stream("POST", endpoint, json=payload) as response:
        if not response.is_success:
            await response.aread()
            _check_status(response)
        if response.headers.get("content-type", "").startswith("application/json"):
            await response.aread()
            return response.json()
        data = dict(status="completed")
        data["output"] = await completed(response, progress, data)
        return data


def compatible(client, url, model, protocol, deepseek=False, *, effort=None, stream=False, options=None):
    """Translate at the network boundary. Only explicit hosted searches request extra fields."""
    chat = protocol == "chat_completions"
    if type(stream) is not bool or (chat and stream):
        raise ValueError("stream=true requires Responses protocol")
    from .retry import infer, recovery

    memory_dispatch.protect(client)
    models = recovery(model, options or {})
    endpoint = url + ("/chat/completions" if chat else "/responses")

    def build_payload(history, specs, include=None, *, compact_threshold=0):
        if chat:
            tools = [
                dict(type="function", function={k: v for k, v in spec.items() if k != "type"})
                for spec in specs
            ]
            payload = dict(model=model, messages=_messages(history), tools=tools)
        else:
            if deepseek:
                history = [
                    dict(i, role="system") if i.get("role") == "developer" else i for i in history
                ]
            payload = dict(model=model, input=history, tools=specs)
            if include is not None:
                payload["include"] = include
            if not deepseek:
                payload["store"] = False
        payload.update(_reasoning(request.effort, chat, deepseek))
        if stream:
            payload["stream"] = True
        if include is None and request.responses_route:
            payload.update(management(compact_threshold))
            if "context_management" in payload or any(t.get("type") == "tool_search" for t in specs):
                payload["include"] = ["reasoning.encrypted_content"]
        return payload

    async def request(history, specs, include=None, *, compact_threshold=0):
        payload = build_payload(history, specs, include, compact_threshold=compact_threshold)
        return await send_payload(payload, request.audit, None, hosted=include is not None)

    async def send_payload(payload, audit, limit, *, hosted=False):
        try:
            if stream:
                data = await _stream(client, endpoint, payload, request.progress)
                report_usage(audit, model, data.get("usage"))
            else:

                async def send(chosen):
                    body = payload
                    if chosen != payload["model"]:
                        body = dict(payload, model=chosen)
                        check_limit(len(dump(body).encode()), limit, audit)
                    response = await client.post(endpoint, json=body)
                    _check_status(response)
                    return response.json()

                # Hosted tools may have side effects. Never replay them.
                data = await infer(send, [model] if hosted else models, audit)
        except httpx.ConnectError:
            if urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1"):
                raise Stop(4, "未连上本地模型服务，请检查服务是否运行及 base_url 端口。") from None
            raise
        if chat:
            return _items(data["choices"][0], deepseek)
        return confirmed(
            data.get("status"),
            data.get("output"),
            hosted=hosted,
            search=any(t.get("type") == "tool_search" for t in payload["tools"]),
            compact="context_management" in payload,
        )

    request.send_payload = send_payload
    request.attempt_limit = 1 if stream else len(models)
    request.payload = build_payload
    request.responses_route = None if chat or deepseek or len(set(models)) > 1 else "compatible"

    request.effort = effort
    request.progress = None
    request.audit = lambda *a, **kw: None
    return request


async def api_model(stack, cfg):
    name, model = cfg["provider"], cfg["model"]
    options = cfg.get("providers", {}).get(name, {})
    if not model:
        raise ValueError("Set a model with --model or providers.<name>.model")
    protocol = options.get("protocol", "responses")
    if protocol not in ("responses", "chat_completions"):
        raise ValueError("Unsupported provider protocol")
    from .provider_admin import connection

    effort = effort_value(cfg)
    url, env, key = connection(name, options)
    stream = options.get("stream", False)
    timeout = options.get("timeout_sec", 120)
    if type(timeout) is not int or not 1 <= timeout <= 600:
        raise ValueError("provider timeout_sec must be an integer from 1 to 600")
    cfg["route_id"] = [protocol, url, env]
    if (stream or name == "openai" and protocol == "responses") and (
        options.get("retries") or options.get("fallback_model")
    ):
        raise ValueError("retries/fallback_model require a non-streaming compatible provider")
    if name == "openai" and protocol == "responses" and not stream:
        from openai import AsyncOpenAI

        sdk = AsyncOpenAI(
            api_key=key,
            base_url=url,
            max_retries=0,
            timeout=timeout,
            http_client=httpx.AsyncClient(
                follow_redirects=False,
                trust_env=False,
                event_hooks={"request": [memory_dispatch.before_send]},
            ),
        )
        return responses(await stack.enter_async_context(sdk), model, effort)

    client = await stack.enter_async_context(
        httpx.AsyncClient(
            headers={"Authorization": "Bearer " + key} if key else {},
            trust_env=False,
            timeout=timeout,
            follow_redirects=False,
        )
    )
    return compatible(
        client, url, model, protocol, name == "deepseek", effort=effort, stream=stream, options=options
    )
