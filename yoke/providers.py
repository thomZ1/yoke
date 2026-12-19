"""API and loopback providers. Every model receives (history, tools) and returns a list of items."""

import os
from urllib.parse import urlsplit

import httpx

from .tools import Stop


def choose_provider(requested, api_ready, status):
    if requested is None:
        # Don't silently change billing if a login expires.
        registered = status.get("accounts") or status["logged_in"]
        return "openai" if api_ready and not registered else "chatgpt"
    return "openai" if requested == "responses" else requested


def responses(client, model_name):
    """OpenAI SDK path, including encrypted reasoning for stateless follow-up."""

    async def model(history, specs):
        from openai import APIStatusError

        try:
            result = await client.responses.create(
                model=model_name,
                input=history,
                tools=specs,
                store=False,
                include=["reasoning.encrypted_content"],
            )
        except APIStatusError as exc:
            if exc.code == "context_length_exceeded":
                raise Stop(4, "context_overflow") from None
            raise
        if result.status != "completed":
            raise Stop(4, "incomplete_response")
        return [item.model_dump(mode="json", exclude_none=True) for item in result.output]

    return model


def _messages(history):
    """Group parallel function calls into a single assistant message for Chat Completions."""
    messages = []
    for item in history:
        kind = item.get("type")
        if kind == "function_call":
            if not messages or "tool_calls" not in messages[-1]:
                messages.append(dict(role="assistant", content=None, tool_calls=[]))
            fn = dict(name=item["name"], arguments=item["arguments"])
            messages[-1]["tool_calls"].append(dict(id=item["call_id"], type="function", function=fn))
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
    return messages


def _items(choice):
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
    return items


def compatible(client, url, model, protocol, deepseek=False):
    """Translate at the network boundary. Never forward OpenAI-only include fields."""
    chat = protocol == "chat_completions"
    endpoint = url + ("/chat/completions" if chat else "/responses")

    async def request(history, specs):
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
        try:
            response = await client.post(endpoint, json=payload)
        except httpx.ConnectError:
            if urlsplit(url).hostname in ("localhost", "127.0.0.1", "::1"):
                raise Stop(4, "未连上本地模型服务，请检查服务是否运行及 base_url 端口。") from None
            raise
        if not response.is_success:
            try:
                code = response.json()["error"]["code"]
            except (KeyError, ValueError, TypeError):
                code = None
            if code in ("context_length_exceeded", "context_window_exceeded"):
                raise Stop(4, "context_overflow")
            raise Stop(4, f"provider_http_{response.status_code}")
        data = response.json()
        if chat:
            return _items(data["choices"][0])
        items = data["output"]
        if data.get("status") != "completed" or any(
            i.get("status", "completed") != "completed"
            or i["type"] not in ("message", "reasoning", "function_call")
            for i in items
        ):
            raise Stop(4, "incomplete_response")
        return items

    return request


async def api_model(stack, cfg):
    name, model = cfg["provider"], cfg["model"]
    options = cfg.get("providers", {}).get(name, {})
    if not model:
        raise ValueError("Set a model with --model or providers.<name>.model")
    protocol = options.get("protocol", "responses")
    if protocol not in ("responses", "chat_completions"):
        raise ValueError("Unsupported provider protocol")
    url = options.get("base_url", "")
    env = options.get("api_key_env")
    if name == "deepseek":
        url = url or "https://api.deepseek.com"
        env = env or "DEEPSEEK_API_KEY"
    if name == "openai":
        url = url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1"
        env = env or "OPENAI_API_KEY"
    if not url:
        raise ValueError("Configure base_url for this provider")
    url = url.rstrip("/")
    parsed = urlsplit(url)
    loopback = parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or (parsed.scheme != "https" and not loopback)
    ):
        raise ValueError("Use HTTPS or a loopback endpoint")
    if not env and not loopback:
        raise ValueError("Only a loopback model can omit api_key_env")
    key = os.getenv(env) if env else None
    if env and not key:
        raise ValueError(f"Set {env} for {name}")
    cfg["route_id"] = [protocol, url, env]
    if name == "openai" and protocol == "responses":
        from openai import AsyncOpenAI

        sdk = AsyncOpenAI(
            api_key=key,
            base_url=url,
            max_retries=0,
            http_client=httpx.AsyncClient(follow_redirects=False),
        )
        return responses(await stack.enter_async_context(sdk), model)

    client = await stack.enter_async_context(
        httpx.AsyncClient(
            headers={"Authorization": "Bearer " + key} if key else {},
            trust_env=False,
            timeout=120,
            follow_redirects=False,
        )
    )
    return compatible(client, url, model, protocol, name == "deepseek")
