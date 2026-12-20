"""Summarize one audit session without printing event contents or estimating prices."""

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path


def tokens(row):
    total = row.get("total_tokens")
    if type(total) is int and total >= 0:
        return total
    for a, b in (("input_tokens", "output_tokens"), ("prompt_tokens", "completion_tokens")):
        if all(type(row.get(k)) is int and row[k] >= 0 for k in (a, b)):
            return row[a] + row[b]


def summarize(path, session_id):
    counts = Counter()
    first = last = None
    total = None
    with path.open() as events:
        for line in events:
            row = json.loads(line)
            if row["session_id"] != session_id:
                continue
            last = datetime.fromisoformat(row["at"])
            first = first or last
            kind = row["type"]
            counts[kind] += 1
            if kind == "policy.decision" and row.get("decision") == "deny":
                counts["denials"] += 1
            if kind == "approval" and row.get("allowed") is False:
                counts["refused"] += 1
            if kind == "model.usage" and (n := tokens(row)) is not None:
                counts["known"] += 1
                total = (total or 0) + n
    if first is None:
        raise ValueError("Session not found")
    return dict(
        elapsed_seconds=round((last - first).total_seconds(), 3),
        tools_started=counts["tool.start"] + counts["agent.tool.start"],
        approvals=counts["approval"],
        approvals_refused=counts["refused"],
        policy_denials=counts["denials"],
        retries=counts["model.retry"],
        usage_events=counts["model.usage"],
        usage_with_tokens=counts["known"],
        reported_tokens=total,
        cost=None,  # Yoke does not log billing amounts.
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    parser.add_argument("session_id")
    args = parser.parse_args()
    try:
        print(json.dumps(summarize(args.events, args.session_id)))
    except (OSError, ValueError, KeyError, TypeError):
        parser.error("Unreadable audit log, malformed event or unknown session")
