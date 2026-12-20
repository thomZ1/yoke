"""Transport recovery for stateless model inference, before dispatching any tools."""

import asyncio

import httpx

from .tools import Stop


def recovery(model, options):
    retries = options.get("retries", 0)
    fallback = options.get("fallback_model")
    if type(retries) is not int or not 0 <= retries <= 3:
        raise ValueError("provider retries must be 0–3")
    if fallback is not None and (
        not isinstance(fallback, str) or not fallback.strip() or fallback == model
    ):
        raise ValueError("Expected a different fallback_model on this provider")
    return [model] * (retries + 1) + ([fallback] if fallback else [])


async def infer(send, models, emit):
    for index, model in enumerate(models):
        try:
            data = await send(model)
        except (httpx.TimeoutException, Stop) as error:
            reason = error.reason if isinstance(error, Stop) else "timeout"
            if reason not in {"provider_http_429", "provider_http_503", "timeout"} or index + 1 == len(
                models
            ):
                raise
            emit("model.retry", reason=reason, attempt=index + 2, model=models[index + 1])
            await asyncio.sleep(0.5 * 2**index)
        else:
            usage = data.get("usage") or {}
            counts = (
                {
                    k: v
                    for k, v in usage.items()
                    if k
                    in (
                        "input_tokens",
                        "output_tokens",
                        "prompt_tokens",
                        "completion_tokens",
                        "total_tokens",
                    )
                    and type(v) is int
                }
                if isinstance(usage, dict)
                else {}
            )
            emit("model.usage", model=model, **counts)
            return data
