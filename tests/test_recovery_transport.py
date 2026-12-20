import json

import httpx
import pytest

from yoke.providers import compatible
from yoke.tools import Stop


@pytest.mark.parametrize("fault", [429, 503, "timeout"])
async def test_retry_then_fallback(fault, monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr("yoke.retry.asyncio.sleep", AsyncMock())
    seen = []

    def post(request):
        seen.append(json.loads(request.content)["model"])
        if len(seen) < 3:
            if fault == "timeout":
                raise httpx.ReadTimeout("simulated", request=request)
            return httpx.Response(fault, json={})
        return httpx.Response(
            200, json={"status": "completed", "output": [], "usage": {"total_tokens": 17}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(post)) as c:
        model = compatible(
            c,
            "http://localhost",
            "primary",
            "responses",
            options=dict(retries=1, fallback_model="alternate"),
        )
        events = []
        model.audit = lambda event, **data: events.append((event, data))
        assert await model([], []) == []
        assert seen == ["primary", "primary", "alternate"]
        assert events[-1] == ("model.usage", dict(model="alternate", total_tokens=17))
        assert [e for e, d in events].count("model.retry") == 2


@pytest.mark.parametrize("code,include", [(403, None), (503, ["web_search_call.action.sources"])])
async def test_no_retry_for_denied_or_hosted_tools(code, include):
    attempts = []

    def post(request):
        attempts.append(request)
        return httpx.Response(code, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(post)) as c:
        model = compatible(c, "http://localhost", "primary", "responses", options=dict(retries=2))
        with pytest.raises(Stop):
            await model([], [], include=include)
        assert len(attempts) == 1


def test_verified_scope_across_restarts(tmp_path, monkeypatch):
    from yoke.cli import Events

    monkeypatch.setenv("HOME", str(tmp_path))
    warnings = []
    old = Events(False, warning=warnings.append)
    old("tool.start", call_id="same", effect="write", name="shell")
    new = Events(False, warning=warnings.append)
    new("tool.start", call_id="same", effect="write", name="shell")
    new("task.verified", origin=old.session, call_id="same")
    Events(False, warning=warnings.append)
    assert len(warnings) == 2 and all("Check 1 " in w for w in warnings)
    new("tool.end", call_id="same", status="ok")
    Events(False, warning=warnings.append)
    assert len(warnings) == 2
