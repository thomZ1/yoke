"""Private, opt-in snapshots. Preserve paired tool outputs even across a crash."""

import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from .discovery import search_output
from .skill_history import migrate_legacy


class Snapshot:
    @staticmethod
    def _path(label):
        if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", label):
            raise ValueError("Invalid session name")
        return Path.home() / ".local/state/yoke/sessions" / f"{label}.json"

    def __init__(self, cfg):
        self.path = self._path(cfg["session"])
        binding = [
            str(Path(cfg["workspace"]).resolve()),
            cfg["provider"],
            cfg["model"],
            cfg.get("route_id"),
        ]
        self.binding = hashlib.sha256(json.dumps(binding).encode()).hexdigest()
        self.archive = []
        self.origins = {}
        self.revision = None

    @classmethod
    def step_matches(cls, label, owner, goal, index, step):
        """A reminder can only point at the saved, resolved step of its owner."""
        path = cls._path(label)
        revision = cls._check_file(path)
        if not revision:
            return False
        state = json.loads(path.read_text())
        task = state.get("task") or {}
        return (
            state["unresolved"] == []
            and task.get("_handoff") == owner
            and task["goal"] == goal
            and len(task["evidence"]) == index
            and task["steps"][index] == step
            and cls._check_file(path) == revision
        )

    def _check(self):
        return self._check_file(self.path)

    @staticmethod
    def _check_file(path):
        root = path.parent
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or root.stat().st_mode & 0o077:
            raise ValueError("Session directory must be private")
        if path.is_symlink():
            raise ValueError("Refusing linked session")
        if not path.exists():
            return None
        info = path.stat()
        if not path.is_file() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise ValueError("Session file must be private")
        return info.st_ino, info.st_mtime_ns

    def restore(self, session):
        revision = self._check()
        if not revision:
            return 0
        state = json.loads(self.path.read_text())
        if state.get("binding") != self.binding:
            raise ValueError("Session workspace or model route changed")
        # Use today's system instructions and catalogue. Never dispatch old calls.
        session.history[1:] = state["history"]
        if not state.get("skill_tags"):
            migrate_legacy(session.history)
        session.ids = set(state["ids"])
        session.unresolved = set(state["unresolved"])
        self.origins = state.get("origins", {})
        session.task = state.get("task")
        self.archive = state["archive"]
        self.revision = revision
        return len(self.archive)

    def save(self, session, inflight=None):
        # A killed process cannot finish its current batch. Close each outstanding
        # call in the on-disk copy only. A possible write freezes subsequent writes.
        unresolved = session.unresolved | getattr(session, "uncertain", set())
        if inflight:
            unresolved.add(inflight)
        history = session.history[1:]
        for cid, call in getattr(session, "pending", {}).items():
            if call.get("type") == "tool_search_call":
                history.append(search_output(call))
                continue
            error = "unknown_effect" if cid in unresolved else "interrupted"
            history.append(
                dict(
                    type="function_call_output",
                    call_id=cid,
                    output=json.dumps(dict(ok=False, error=error)),
                )
            )
        origin = getattr(session.emit, "session", None)
        if isinstance(origin, str):
            self.origins = {cid: self.origins.get(cid, origin) for cid in unresolved}
        state = dict(
            origins=self.origins,
            task=session.task,
            binding=self.binding,
            history=history,
            skill_tags=True,
            archive=self.archive,
            ids=sorted(session.ids),
            unresolved=sorted(unresolved),
        )
        self._check()
        root = self.path.parent
        with (root / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self._check() != self.revision:
                raise ValueError("Session changed in another process")
            with tempfile.NamedTemporaryFile(dir=root, mode="w", delete_on_close=False) as file:
                json.dump(state, file, ensure_ascii=False, allow_nan=False)
                file.flush()
                os.fsync(file.fileno())
                os.replace(file.name, self.path)
            self.revision = self._check()
