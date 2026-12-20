import json

import pytest

from scripts.acceptance_metrics import summarize


def test_metrics(tmp_path):
    path = tmp_path / "events.jsonl"

    def emit(kind, second=0, session_id="a", **data):
        with path.open("a") as log:
            row = dict(type=kind, session_id=session_id, at=f"2026-01-01T00:00:{second:02}+00:00")
            print(json.dumps(dict(row, **data)), file=log)

    emit("model.usage", session_id="b", total_tokens=999)
    with pytest.raises(ValueError):
        summarize(path, "a")
    emit("model.usage", private="secret")
    assert summarize(path, "a")["reported_tokens"] is None
    emit("model.usage", input_tokens=3, output_tokens=5)
    emit("model.usage", prompt_tokens=6, completion_tokens=2)
    emit("model.usage", total_tokens=10, input_tokens=7, output_tokens=3)
    emit("tool.start")
    emit("agent.tool.start")
    emit("approval", allowed=False)
    emit("policy.decision", decision="deny")
    emit("model.retry", 5)
    emit("tool.start", 9, "b")
    assert summarize(path, "a") == dict(
        elapsed_seconds=5,
        tools_started=2,
        approvals=1,
        approvals_refused=1,
        policy_denials=1,
        retries=1,
        usage_events=4,
        usage_with_tokens=3,
        reported_tokens=26,
        cost=None,
    )
