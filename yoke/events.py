"""Append-only audit log of session events, with crash-safe pending-action tracking."""

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .core import dump

UNVERIFIED_EVIDENCE = "旧提炼任务的来源无法核验，已跳过，未发送"


def warn(message):
    print(message, file=sys.stderr)


class Events:
    def __init__(self, machine, observer=None, warning=None):
        self.observer = observer
        self.machine = machine
        self.session = uuid.uuid4().hex
        self.seq = self.step = 0
        self.turn = None
        root = Path.home() / ".local/state/yoke"
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root / "events.jsonl"
        pending = set()
        if self.path.exists():
            with self.path.open() as log:
                for line in log:
                    row = json.loads(line)
                    key = (row["session_id"], row.get("call_id"))
                    if row.get("effect") in ("input", "write") and row["type"] == "tool.start":
                        pending.add(key)
                    elif row["type"] == "task.verified" and row.get("origin"):
                        pending.discard((row["origin"], row["call_id"]))
                    elif row["type"] == "tool.reviewed" or (
                        row["type"] == "tool.end"
                        and row["status"] not in ("unknown_effect", "awaiting_review")
                    ):
                        pending.discard(key)
        if pending:
            (warning or warn)(f"Check {len(pending)} unresolved actions in {self.path} before retrying")

    def __call__(self, event, **data):
        if event == "turn.start":
            self.turn, self.step = uuid.uuid4().hex, 0
        step = data.pop("step", self.step)
        if "turn_id" not in data:
            self.step = step
        self.seq += 1
        row = dict(
            type=event,
            seq=self.seq,
            session_id=self.session,
            turn_id=data.pop("turn_id", self.turn),
            step=step,
            at=datetime.now(timezone.utc).isoformat(),
            **data,
        )
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a") as log:
            print(dump({k: v for k, v in row.items() if k != "answer"}), file=log, flush=True)
            if event in ("tool.start", "tool.end", "tool.reviewed"):
                os.fsync(log.fileno())
        if event == "turn.end":
            self.turn, self.step = None, 0
        if self.observer:
            self.observer(row)
        elif self.machine:
            print(dump(row), flush=True)
        elif event == "turn.end":
            print(data["answer"])
        elif event == "tool.request":
            warn("→ " + data["name"])
        elif event == "memory.learning" and data.get("reason") == "unverified_evidence":
            warn(UNVERIFIED_EVIDENCE)
