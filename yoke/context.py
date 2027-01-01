"""Bound request history without changing tool execution or replaying a step."""

import asyncio
from copy import copy, deepcopy
from dataclasses import dataclass
from inspect import getattr_static

from . import compaction, memory_dispatch, skill_history
from .discovery import Selection, replay
from .memory_flow import record_recall
from .results import replay_results
from .retry import check_limit
from .sessions import Snapshot
from .tasks import request_history
from .tools import Stop, dump


@dataclass
class Request:
    history: list
    specs: list
    size: int
    weight: int
    payload: dict
    blocks: tuple
    selection: Selection


def _tool_groups(view):
    """Individual top-level schemas, excluding provider wrappers and replayed history."""
    selection = view.selection
    catalog = getattr(selection, "deferred", selection.table)
    groups = {}
    for tool in catalog.values():
        if tool.source.startswith("mcp:"):
            group = groups.setdefault(tool.source, dict(sent=0, available=0, bytes=0))
            group["available"] += 1
    for spec in view.payload.get("tools", []):
        for item in spec["tools"] if spec.get("type") == "namespace" else [spec]:
            name = item.get("function", item).get("name")
            if item.get("type") == "tool_search" or (
                name == "search_tools" and selection.mode == "portable"
            ):
                source = "search"
            else:
                tool = selection.table.get(name)
                source = tool.source if tool else "builtin"
            group = groups.setdefault(source, dict(sent=0, available=0, bytes=0))
            group["bytes"] += len(dump(item).encode())
            group["sent"] += 1
    return groups


def _weight(history, size):
    # Base64 bytes count toward the transport limit. Vision models consume image
    # tokens instead, so use a planning allowance of up to 4096 per screenshot.
    for item in history:
        parts = item.get("output", item.get("content"))
        if isinstance(parts, list):
            for part in parts:
                if part.get("type") == "input_image":
                    size -= max(0, len(part["image_url"]) - 4096 * 3)
    return size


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
        self.semantic = cfg.get("semantic_compact", False) and not session.cfg.get("_child")
        self.job = None
        skill_history.bind(session)
        self.snapshot = Snapshot(session.cfg) if session.cfg.get("session") is not None else None

    def save(self, inflight=None):
        if self.snapshot:
            self.snapshot.save(self.session, inflight)

    def checkpoint(self, name):
        s = self.session
        if (
            s.task
            and name not in ("task_step", "load_skill", "search_tools")
            and s.history[-1].get("type") == "function_call_output"
        ):
            recent = s.task.setdefault("recent", [])
            recent.append([name, compaction.excerpt(s.history[-1])])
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

    def _options(self):
        # Workers share a provider but can have different compaction settings.
        if self.session.responses_route and self.native_threshold:
            return dict(compact_threshold=self.native_threshold)
        return {}

    def _payload(self, rows, specs):
        model = self.session.model
        if getattr_static(model, "payload", None):
            return model.payload(rows, specs, **self._options())
        return dict(input=rows, tools=specs)

    def prepare(self, specs=None, history=None):
        """One side-effect-free rendering for /context, cut planning and dispatch."""
        s = self.session
        if history is None and specs is None:
            # Live preview. Selection IDs and the durable history belong to the
            # real turn and must not be changed by opening the status panel.
            s = copy(s)
            s.history = s.history.copy()
            s.refresh_memory()
        # A cut can remove search results or change the preselection. Budget and
        # dispatch the same tool definitions for each candidate history.
        table = s.visible_table()
        selection = Selection(s, table, history)
        if specs is None or any(
            t.get("type") == "tool_search" or t.get("name") == "search_tools" for t in specs
        ):
            specs = selection.specs()
        rows = skill_history.validated(s, s.history if history is None else history)
        rows = replay(s, request_history(s, rows), table, selection.mode)
        rows = replay_results(s, rows)
        payload = self._payload(rows, specs)
        size = len(dump(payload).encode())
        blocks = (*s.rule_blocks, s.experience_block)
        return Request(rows, specs, size, _weight(rows, size), payload, blocks, selection)

    def stats(self, *, detailed=False):
        view = self.prepare()
        tools = len(dump(view.payload.get("tools", [])).encode())
        history = len(dump(view.payload.get("input", view.payload.get("messages", []))).encode())
        images = sum(
            1
            for item in view.history
            if isinstance(parts := item.get("output", item.get("content")), list)
            for part in parts
            if part.get("type") == "input_image"
        )
        stats = dict(
            blocks=[b.describe() for b in view.blocks if b],
            bytes=view.size,
            limit_bytes=self.session.cfg.get("context_bytes", 12_000_000),
            tools_bytes=tools,
            history_bytes=history,
            protocol_bytes=view.size - tools - history,
            image_count=images,
            estimated_tokens=(view.weight + 2) // 3,
            window_tokens=self.window,
            items=len(view.history),
            compactions=self.compactions,
        )

        if detailed:
            stats["tool_groups"] = _tool_groups(view)
            stats["discovery"] = view.selection.mode
            stats["window_configured"] = "window_tokens" in self.session.cfg.get("context", {})
        return stats

    @property
    def native_threshold(self):
        return self.session.native_compact_threshold if self.auto else 0

    async def toggle_auto(self):
        self.auto = not self.auto
        if not self.auto:
            await self.close()

    def _plan(self, view, hard_limit=None, *, native=False):
        s = self.session
        if getattr(s, "pending", None):
            return
        history = s.history
        choices, last_batch = compaction.cuts(history, self.keep, native)
        if not choices:
            return
        pins = compaction.pins(history, native)
        if hard_limit:
            # Keep the batch verbatim without pinning every later answer.
            pins.update((i, history[i]) for i in last_batch)
        # Search matches and skill data must always be revalidated, never quoted
        # in summaries that survive revocation.
        private = {
            row["call_id"]
            for row in history
            if row.get("type") == "function_call" and row.get("name") in ("search_tools", "load_skill")
        }
        target = int(self.window * self.target * 3)
        for cut in choices:
            kept = [pins[i] for i in range(cut) if pins.get(i)]
            old = [
                row
                for i, row in enumerate(history[:cut])
                if i not in pins and row.get("call_id") not in private
            ]
            if len(kept) == cut:
                continue
            tail = history[cut:]
            base = self.prepare(view.specs, kept + tail)
            if base.weight > target and cut != choices[-1]:
                continue
            room = target - base.weight
            if hard_limit:
                room = min(room, hard_limit - base.size - 100)
            budget = max(128, min(4000, room))
            plan = compaction.Prefix(history[:cut], kept, old, budget, native)
            after = self.prepare(view.specs, plan.replacement() + tail).size
            if after < view.size and (not hard_limit or after <= hard_limit):
                return plan

    def _merge(self, plan, specs, text=None):
        """Replace only the frozen prefix. Never replay or overwrite late items."""
        s = self.session
        cut = len(plan.original)
        if getattr(s, "pending", None) or s.history[:cut] != plan.original:
            s.emit("context.conflict")
            return False
        replacement = plan.replacement(text)
        before = self.prepare(specs).size
        after = self.prepare(specs, replacement + s.history[cut:]).size
        if after >= before and text:
            # A verbose handoff must not defeat a smaller local fallback.
            return self._merge(plan, specs)
        if after >= before:
            return False
        if self.snapshot:
            kept = {id(row) for row in plan.retained}
            self.snapshot.archive.append([row for row in plan.original if id(row) not in kept])
        s.history[:cut] = replacement
        self.compactions += 1
        s.emit("context.compact", before_bytes=before, after_bytes=after)
        return True

    def _start(self, plan):
        s = self.session
        frozen = deepcopy(plan)
        limit = min(s.cfg.get("context_bytes", 12_000_000), self.window * 3)
        audit = self._audit("summary")

        async def send(prompt):
            body = self._payload(prompt, [])
            check_limit(len(dump(body).encode()), limit, audit)
            return await self._invoke(body, prompt, [], audit, limit)

        self.job = (
            frozen,
            asyncio.create_task(compaction.summarize(send, frozen, limit)),
        )
        s.emit("context.summary.start")

    async def close(self):
        if self.job:
            _, task = self.job
            self.job = None
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def _consume_native(self, view):
        # A previous response may already contain a handoff when auto is switched off.
        if any(item.get("type") == "compaction" for item in self.session.history):
            if plan := self._plan(view, native=True):
                return self._merge(plan, view.specs)
        return False

    async def compact(self, specs=None):
        """Explicit /compact remains available when automatic compaction is off."""
        view = self.prepare(specs)
        if self._consume_native(view):
            return True
        if self.native_threshold:
            return False
        return await self._compact_local(view)

    async def _compact_local(self, view):
        if not self.job:
            plan = self._plan(view)
            if not plan:
                return False
            if not self.semantic:
                return self._merge(plan, view.specs)
            self._start(plan)
        plan, task = self.job
        try:
            text = await task
        finally:
            self.job = None
        self.session.emit("context.summary.end", fallback=not text)
        return self._merge(plan, view.specs, text)

    def _current(self, specs):
        session = self.session
        if session.project or session.cfg.get("_verified_memory"):
            session.refresh_memory()
        return self.prepare(specs, history=session.history)

    async def request(self, specs=None, *, step=1):
        s = self.session
        view = self._current(specs)
        limit = s.cfg.get("context_bytes", 12_000_000)
        if self._consume_native(view):
            view = self._current(specs)
        local = self.auto and not self.native_threshold
        if local and view.size > limit:
            # Never send an oversized request, even to a summarizer.
            await self.close()
            if plan := self._plan(view, limit):
                self._merge(plan, view.specs)
            view = self._current(specs)
        elif local:
            ratio = max(view.size / max(1, limit), view.weight / (self.window * 3))
            if ratio >= self.threshold or (self.job and self.job[1].done()):
                await self._compact_local(view)
                view = self._current(specs)
            elif self.semantic and not self.job and ratio >= (self.threshold + self.target) / 2:
                if plan := self._plan(view):
                    self._start(plan)
        try:
            return await self._send(view, limit, step)
        except Stop as error:
            if error.reason != "context_overflow" or not local or not await self._compact_local(view):
                raise
            s.emit("context.retry")
            return await self._send(self._current(specs), limit, step)

    def _audit(self, purpose):
        emit = self.session.emit
        attempt = 1
        origin = {}
        if purpose in ("summary", "memory"):
            origin = dict(turn_id=getattr(emit, "turn", None), step=0)

        def audit(event, **data):
            nonlocal attempt
            attempt = data.pop("attempt", attempt)
            emit(event, purpose=purpose, attempt=attempt, **origin, **data)

        return audit

    async def _invoke(self, body, rows, specs, audit, limit):
        s = self.session
        if getattr_static(s.model, "send_payload", None):
            return await s.model.send_payload(body, audit, limit)
        return await s.model(rows, specs, **self._options())

    async def _send(self, view, limit, step):
        s = self.session
        check_limit(view.size, limit, s.emit)
        s.emit("model.request", step=step, tools=len(view.specs), discovery=view.selection.mode)
        audit = self._audit("subagent" if s.cfg.get("_child") else "main")
        with memory_dispatch.foreground(s, view.blocks) as delivered:
            items = await self._invoke(view.payload, view.history, view.specs, audit, limit)
            if delivered(items):
                record_recall(s, view.blocks)
        return items, view.selection
