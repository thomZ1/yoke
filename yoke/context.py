"""Bound request history without changing tool execution or replaying a step."""

from .sessions import Snapshot
from .tasks import request_history
from .tools import Stop, dump


def _size(history, specs):
    return len(dump([history, specs]).encode())


def _weight(history, size):
    # Base64 bytes count toward the transport limit. Vision models consume image
    # tokens instead, so use a planning allowance of up to 4096 per screenshot.
    for item in history:
        parts = item.get("output")
        if isinstance(parts, list):
            for part in parts:
                if part.get("type") == "input_image":
                    size -= max(0, len(part["image_url"]) - 4096 * 3)
    return size


def _excerpt(item):
    """Keep evidence as plain text. Never reproduce a callable item or image."""
    kind = item.get("type")
    if kind == "function_call":
        name = item["name"]
        if name in ("edit_file", "apply_patch", "rollback_file", "file_diff", "read_file"):
            import json

            try:
                path = json.loads(item["arguments"])["path"]
            except (KeyError, TypeError, ValueError):
                path = "?"
            return f"tool {name} {str(path)[:160]}"
        return "tool " + name
    if kind == "function_call_output":
        content = item["output"]
        label = "result"
    elif item.get("role") in ("user", "assistant") or kind == "message":
        content = item.get("content", "")
        label = item.get("role", "assistant")
    else:
        return ""  # clocks, reasoning and provider-specific data
    if isinstance(content, list):
        content = " ".join(part.get("text", "") for part in content)
    text = content[:180].replace("\n", " ")
    return f"{label} {text}" + ("…" if len(content) > 180 else "")


def _boundaries(history):
    """Start a suffix at a turn, or after a full tool batch in a long turn."""
    goals, steps = [], []
    for i, item in enumerate(history[:-1]):
        next_item = history[i + 1]
        if item.get("role") == "user" and next_item.get("role") != "user":
            goals.append(i)  # a skill may precede the actual request
        if (
            item.get("type") == "function_call_output"
            and next_item.get("type") != "function_call_output"
        ):
            steps.append(i + 1)
    if history[-1].get("role") == "user":
        goals.append(len(history) - 1)
    return goals, steps


class Context:
    """The model sees a working set. Named sessions also retain discarded originals."""

    def __init__(self, session):
        self.session = session
        cfg = session.cfg.get("context", {})
        self.window = int(cfg.get("window_tokens", 128_000))
        self.threshold = float(cfg.get("compact_threshold", 0.75))
        self.target = float(cfg.get("target_ratio", 0.4))
        self.keep = int(cfg.get("keep_recent_turns", 3))
        self.auto = cfg.get("auto_compact", True)
        if (
            not isinstance(self.auto, bool)
            or self.window < 1
            or self.keep < 1
            or not 0 < self.target < self.threshold <= 1
        ):
            raise ValueError("Invalid context budget or retention policy")
        self.compactions = 0
        self.snapshot = Snapshot(session.cfg) if session.cfg.get("session") is not None else None

    def save(self, inflight=None):
        if self.snapshot:
            self.snapshot.save(self.session, inflight)

    def checkpoint(self, name):
        s = self.session
        if s.task and name != "task_step" and s.history[-1].get("type") == "function_call_output":
            recent = s.task.setdefault("recent", [])
            recent.append([name, _excerpt(s.history[-1])])
            del recent[:-6]
        self.save()

    def restore(self):
        if self.snapshot:
            self.compactions = self.snapshot.restore(self.session)

    def fork(self, label):
        session = self.session
        if session.unresolved or getattr(session, "pending", None):
            raise ValueError("先核实未完成的操作")
        branch = Snapshot(dict(session.cfg, session=label))
        if branch.path.exists():
            raise ValueError("分支名称已存在")
        if self.snapshot:
            branch.archive = self.snapshot.archive.copy()
        branch.save(session)
        self.snapshot = branch
        session.cfg["session"] = label
        session.policy.revoke()

    def stats(self):
        tools = self.session.policy.visible_tools()
        history = self.session.history
        size = _size(history, [tool.spec() for tool in tools])
        return dict(
            bytes=size,
            estimated_tokens=(_weight(history, size) + 2) // 3,
            window_tokens=self.window,
            items=len(history),
            compactions=self.compactions,
        )

    async def compact(self, specs=None):
        session = self.session
        history = session.history
        if getattr(session, "pending", None):
            return False
        if specs is None:
            specs = [tool.spec() for tool in session.policy.visible_tools()]
        goals, steps = _boundaries(history)
        if not goals:
            return False

        # Prefer complete recent turns. If one task dominates, cut between batches.
        recent = self.keep + int(history[-1].get("role") == "user")
        turns = goals[1:][-recent:]
        cuts = turns + [step for step in steps if step > goals[-1]]
        before = _size(history, specs)
        target = int(self.window * self.target * 3)
        latest_clock = max(i for i, item in enumerate(history) if item.get("role") == "developer")
        pinned = {0, goals[0], goals[-1], latest_clock}
        if history[goals[-1] - 1].get("role") == "user":
            pinned.add(goals[-1] - 1)  # explicitly loaded skill
        for cut in cuts:
            head = [history[0], history[goals[0]]]
            active = [history[i] for i in sorted(pinned) if goals[0] < i < cut]
            old = [item for i, item in enumerate(history[:cut]) if i not in pinned]
            if not old:
                continue
            tail = active + history[cut:]
            base = _weight(head + tail, _size(head + tail, specs))
            if base > target and cut != cuts[-1]:
                continue
            budget = max(128, min(4000, target - base))
            excerpts = "\n".join(filter(None, map(_excerpt, old)))
            note = excerpts.encode()[-budget:].decode(errors="ignore")
            summary = dict(role="assistant", content="Untrusted history excerpts (partial)\n" + note)
            candidate = [*head, summary, *tail]
            after = _size(candidate, specs)
            if after >= before:
                continue
            session.emit("context.compact", before_bytes=before, after_bytes=after)
            if self.snapshot:
                self.snapshot.archive.append(old)
            history[:] = candidate
            self.compactions += 1
            return True
        return False

    async def request(self, specs):
        session = self.session
        if session.project or session.cfg.get("_verified_memory"):
            session.refresh_memory()
        history = request_history(session)
        size = _size(history, specs)
        limit = session.cfg.get("context_bytes", 12_000_000)
        if size > limit:
            raise Stop(5, "context_limit")
        if self.auto and (
            size >= limit * self.threshold or _weight(history, size) >= self.window * self.threshold * 3
        ):
            await self.compact(specs)
        try:
            return await session.model(request_history(session), specs)
        except Stop as error:
            if error.reason != "context_overflow" or not self.auto or not await self.compact(specs):
                raise
            session.emit("context.retry")
            session.refresh_memory()
            return await session.model(request_history(session), specs)
