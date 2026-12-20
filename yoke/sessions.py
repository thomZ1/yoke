"""Private, opt-in snapshots. Preserve paired tool outputs even across a crash."""

import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path


class Snapshot:
    def __init__(self, cfg):
        label = cfg["session"]
        if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", label):
            raise ValueError("Invalid session name")
        self.path = Path.home() / ".local/state/yoke/sessions" / f"{label}.json"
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

    def _check(self):
        root = self.path.parent
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink() or root.stat().st_mode & 0o077:
            raise ValueError("Session directory must be private")
        if self.path.is_symlink():
            raise ValueError("Refusing linked session")
        if not self.path.exists():
            return None
        info = self.path.stat()
        if not self.path.is_file() or info.st_mode & 0o077 or info.st_nlink != 1:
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
        for cid in getattr(session, "pending", {}):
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
