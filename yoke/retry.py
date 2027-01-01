"""Transport recovery for stateless model inference, before dispatching any tools."""

import asyncio

import httpx

from .tools import Stop


def check_limit(size, limit, emit):
    if limit is not None and size > limit:
        emit("context.limit", bytes=size, limit_bytes=limit)
        raise Stop(5, "context_limit")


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
            report_usage(emit, model, data.get("usage"))
            return data


def report_usage(emit, model, usage):
    """Only actual nonnegative counts. Missing fields mean unknown, never zero."""
    counts = {}
    if isinstance(usage, dict):
        for key in (
            "input_tokens",
            "output_tokens",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
        ):
            value = usage.get(key)
            if type(value) is int and value >= 0:
                counts[key] = value
        for field, key in (
            ("input_tokens_details", "cached_tokens"),
            ("output_tokens_details", "reasoning_tokens"),
            ("prompt_tokens_details", "cached_tokens"),
            ("completion_tokens_details", "reasoning_tokens"),
        ):
            details = usage.get(field)
            value = details.get(key) if isinstance(details, dict) else None
            if type(value) is int and value >= 0:
                counts[key] = value
    emit("model.usage", model=model, **counts)


def accumulate_usage(groups, row):
    """Keep constant space per purpose. Cached and reasoning counts are subsets."""
    purpose = row.get("purpose", "main")
    stats = groups.setdefault(purpose, dict(known=0, calls=0, total=0))
    stats.update(last=row, calls=stats["calls"] + 1)
    incoming = row.get("input_tokens", row.get("prompt_tokens"))
    outgoing = row.get("output_tokens", row.get("completion_tokens"))
    if incoming is not None:
        stats["input"] = stats.get("input", 0) + incoming
    total = row.get("total_tokens")
    if total is None and incoming is not None and outgoing is not None:
        total = incoming + outgoing
    if total is not None:
        stats["total"] += total
        stats["known"] += 1
