"""Opt-in memory owned by a workspace and model route. No agent tools or transcript scans."""

import asyncio
import hashlib
import json
import sqlite3
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from inspect import getattr_static
from typing import NamedTuple

from . import handoffs, memory_clock, memory_dispatch, memory_extract, memory_index, memory_queue
from .experience import Experience
from .memory_guard import branch_key
from .memory_preferences import shared_facet
from .memory_ref import OPERATIONS, numbers

_ERRORS = (OSError, ValueError, sqlite3.Error)
_PREFS = {"language", "format", "detail"}


def _setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS learning (
        route TEXT PRIMARY KEY, enabled INTEGER DEFAULT 0, share INTEGER DEFAULT 0,
        generation INTEGER DEFAULT 0)""")
    if "share_epoch" not in {r[1] for r in db.execute("PRAGMA table_info(learning)")}:
        db.execute("ALTER TABLE learning ADD COLUMN share_epoch INTEGER NOT NULL DEFAULT 0")
    if "topic_schema" not in {r[1] for r in db.execute("PRAGMA table_info(learning)")}:
        db.execute("ALTER TABLE learning ADD COLUMN topic_schema INTEGER DEFAULT 0")
    memory_queue.ensure(db)
    handoffs.ensure(db)


class _Settings(NamedTuple):
    enabled: bool = False
    share: bool = False
    generation: int = 0
    share_epoch: int = 0
    topic_schema: int = 1


def _state(db, route):
    if db and db.execute("SELECT 1 FROM sqlite_master WHERE name='learning'").fetchone():
        row = db.execute("SELECT * FROM learning WHERE route=?", (route,)).fetchone()
        if row:
            return _Settings(
                row["enabled"],
                row["share"],
                row["generation"],
                dict(row).get("share_epoch", 0),
                dict(row).get("topic_schema", 0),
            )
    return _Settings()


@dataclass(frozen=True)
class _Capture:
    scope: tuple[str, str]
    version: int
    settings: _Settings
    files: dict | None
    closing: tuple[int, int, str] | None
    named: bool

    def applicable(self, exp, settings):
        return (
            settings.enabled
            and settings.generation == self.settings.generation
            and self.scope == (exp.route, branch_key(exp.root))
        )

    def sharing(self, settings):
        return (
            self.settings.share and settings.share and self.settings.share_epoch == settings.share_epoch
        )


class _Paused(memory_dispatch.Changed):
    """The current branch cannot authorize this job. Preserve it for a later worker."""


def _source(fact):
    if fact.facet in _PREFS:
        return "个人偏好" if fact.global_scope else "项目偏好"
    return {
        "test": "测试约定",
        "integration_test": "集成测试约定",
        "deploy": "部署约定",
        "build": "构建约定",
        "docs": "文档约定",
        "branch": "分支约定",
        "database": "数据库约定",
        "package": "依赖约定",
        "lint": "检查约定",
        "ci": "持续集成约定",
    }.get(fact.facet, "项目约定")


def _upgrade_topics(db, route):
    """Split unambiguous legacy subjects once, retaining identity, provenance and expiry."""
    if _state(db, route).topic_schema:
        return
    _setup(db)
    rows = db.execute(
        """SELECT * FROM experience WHERE route=? AND branch IS NOT NULL AND version IS NOT NULL
           AND facet IN ('test','language','format','detail') ORDER BY version DESC""",
        (route,),
    ).fetchall()
    for row in rows:
        quote = row["content"]
        facts = [f for group in memory_extract.resolve(quote) for f in group if f.content == quote]
        if len(facts) != 1 or facts[0].global_scope:
            continue
        fact = facts[0]
        targets = {"integration_test", "ci"} if row["facet"] == "test" else {"docs"}
        if fact.facet not in targets:
            continue
        scope = (route, row["branch"], fact.facet)
        if db.execute(
            "SELECT 1 FROM experience WHERE route=? AND branch=? AND facet=?", scope
        ).fetchone():
            continue
        # Do not supersede a newer correction or a deletion at the destination.
        if not memory_clock.advance(db, *scope, row["version"]):
            continue
        source = _source(fact)
        memory_index.remove(db, row)
        db.execute(
            "UPDATE experience SET facet=?,source=?,indexed=0 WHERE id=?",
            (fact.facet, source, row["id"]),
        )
        if row["indexed"]:
            memory_index.add(db, row["id"], source, quote)
    db.execute("UPDATE learning SET topic_schema=1 WHERE route=?", (route,))


class Learning:
    def __init__(self, project, cfg):
        self.project = project
        self.exp = Experience(project.experience.root, project.guard)
        self.exp.path = project.experience.path.with_suffix(".automatic.sqlite3")
        route = json.dumps([cfg.get("provider"), cfg.get("route_id")], sort_keys=True)
        self.route = self.exp.route = hashlib.sha256(route.encode()).hexdigest()
        self.shared = Experience(self.exp.root, project.guard, personal=True)
        self.shared.path = self.exp.path.with_name("personal.sqlite3")
        self.shared.route = self.route
        self.worker = None

    def state(self):
        with self.exp._open() as db:
            return _state(db, self.route)[:3]

    @contextmanager
    def sharing(self, capture=None):
        # Take this read lock only AFTER the personal store grants its write lock.
        # Keep the permission stable until the personal transaction commits.
        with self.exp._open() as db:
            if db:
                db.execute("BEGIN")
            settings = _state(db, self.route)
            if capture and not (capture.applicable(self.exp, settings) and capture.sharing(settings)):
                raise _Paused
            if not settings.share:
                raise ValueError("当前工作区未启用个人偏好共享")
            yield

    def command(self, args):
        op, *parts = args
        if op == "personal":
            if not self.state()[1]:
                raise ValueError("当前工作区未启用个人偏好共享")
            if parts == ["list"]:
                return self.shared.change(parts, prefix="G")
            if parts and parts[0] in OPERATIONS:
                from .memory_manage import manage

                return manage(self.project, parts, personal=True)
            raise ValueError("/memory personal list · personal forget G1")
        if op not in ("learn", "share"):
            return handoffs.manage(self.exp, args)
        if parts:
            if parts not in (["on"], ["off"]):
                raise ValueError(f"/memory {op} on|off")
            with self.exp._open(create=True) as db:
                _setup(db)
                db.execute("INSERT OR IGNORE INTO learning(route) VALUES(?)", (self.route,))
                _upgrade_topics(db, self.route)
                if op == "learn":
                    db.execute(
                        "UPDATE learning SET enabled=:on,generation=generation+1 WHERE route=:route AND enabled!=:on",
                        {"on": parts == ["on"], "route": self.route},
                    )
                    if parts == ["off"]:
                        memory_queue.clear(db, self.route)
                        if self.worker:
                            self.worker.cancel()
                else:
                    db.execute(
                        "UPDATE learning SET share=:on,share_epoch=share_epoch+1 WHERE route=:route AND share!=:on",
                        {"on": parts == ["on"], "route": self.route},
                    )
        enabled, share, _ = self.state()
        queue = 0
        if enabled:
            with self.exp._open() as db:
                queue = memory_queue.count(db, self.route)
        return (
            f"本项目自动学习 {'on' if enabled else 'off'} · 个人偏好共享 {'on' if share else 'off'} · "
            f"召回 {'on' if self.project.recall_enabled else 'off'} · 待提炼 {queue}\n"
            "仅当前工作区与服务地址 · 开启后后台可能调用当前模型，产生用量 · /memory tasks · /memory list"
        )

    def sync_named(
        self, task, *, snapshot=None, start=False, cancel=False, preparing=False, capture=...
    ):
        """Commands use current settings. Tool progress also needs its input-time scope."""
        if not task or not task.get("_handoff") or not self.exp.path.exists():
            return
        branch = branch_key(self.exp.root)
        if not preparing and not branch:
            return
        with self.exp._open(create=True) as db:
            settings = _state(db, self.route)
            if (not preparing and branch != branch_key(self.exp.root)) or (
                start and not settings.enabled
            ):
                return
            publish = settings.enabled and (
                capture is ... or capture is not None and capture.applicable(self.exp, settings)
            )
            handoffs.named(
                db,
                (self.route, branch),
                task,
                self.exp.guard,
                start=start,
                cancel=cancel,
                preparing=preparing,
                pause=not publish,
                snapshot=snapshot,
            )

    def _save_shared(self, capture, facts):
        """Commit all eligible personal facts together, after the project has committed."""
        written = []
        with ExitStack() as permissions, self.shared._open(create=True) as db:
            permissions.enter_context(self.sharing(capture))
            for f in facts:
                if self.exp.guard.sensitive(f.content) or shared_facet(f.content) != f.facet:
                    continue
                ident = self.shared.learn(
                    f.facet, f.content, source=_source(f), branch=None, version=capture.version, db=db
                )
                if ident:
                    written.append(f"G{ident}")
            if capture.scope[1] != branch_key(self.exp.root):
                raise _Paused
        return written

    def _apply(self, db, facts, branch, version, files, *, origin="direct"):
        written = []
        blocked = self.project.experience.manual_facets(branch) if facts else set()
        for f in facts:
            if f.global_scope or self.exp.guard.sensitive(f.content):
                continue
            if f.facet in blocked:
                continue
            bound = memory_queue.bindings(f.facet, files)
            try:
                ident = self.exp.learn(
                    f.facet,
                    f.content,
                    source=_source(f),
                    branch=branch,
                    verified=bound or None,
                    version=version,
                    db=db,
                    origin=origin,
                )
            except ValueError:
                # A manifest may change between the batch check and this last digest.
                if bound and f.facet in memory_queue.invalid_facets(self.exp.root, bound):
                    continue
                raise
            if ident:
                written.append(f"A{ident}")
        return written

    def capture(self, task, text, version):
        """Keep input-time intent separate from mutable settings, tasks and file contents."""
        with self.exp._open() as db:
            settings = _state(db, self.route)
            if not settings.topic_schema and (settings.enabled or self.project.recall_enabled):
                with self.exp._open(create=True) as writable:
                    _upgrade_topics(writable, self.route)
            if not settings.enabled or not (branch := branch_key(self.exp.root)):
                return None
            closing = None if task else handoffs.closing_target(db, self.exp, text)
        try:
            files = memory_queue.capture_files(self.exp.root, memory_extract.topics(text))
        except (OSError, ValueError):
            files = None
        return _Capture((self.route, branch), version, settings, files, closing, task is not None)

    def finish(self, session, text):
        capture = getattr(session, "_capture", None)
        if not capture:
            return bool(self.state()[0])
        if self.exp.guard.sensitive(text) or not memory_extract.allowed(text):
            return True
        scope, version, files = capture.scope, capture.version, capture.files
        branch = scope[1]
        with self.exp._open(create=True) as db:
            settings = _state(db, self.route)
            if not capture.applicable(self.exp, settings):
                return True
            share = capture.sharing(settings)
            invalid = memory_queue.invalid_facets(self.exp.root, files)
            direct, pending = memory_extract.resolve(text, invalid)
            if not capture.named:
                if capture.closing:
                    handoffs.close_target(db, self.exp, capture.closing, version)
                else:
                    handoffs.update(db, scope, text, version=version)
            personal = [f for f in direct if share and f.global_scope]
            local = [f for f in direct if not f.global_scope]
            ids = self._apply(db, local, branch, version, files)
            for f in pending:
                if f.correction:
                    self.exp.retire(
                        f.facet,
                        branch=branch,
                        version=version,
                        db=db,
                        quote=f.content,
                        source=_source(f),
                        files=memory_queue.bindings(f.facet, files),
                    )
            evicted = memory_queue.enqueue(db, *scope, version, pending, files or {})
            ready = memory_queue.ready(db, *scope)
        if personal:
            try:
                ids.extend(self._save_shared(capture, personal))
            except _Paused:
                session.emit("memory.learning", status="skipped", reason="sharing_changed")
            except _ERRORS:
                session.emit("memory.learning", status="unavailable", reason="personal_store")
        if evicted:
            session.emit("memory.learning", status="skipped", reason="queue_full")
        if ids:
            session.emit("memory.learned", ids=ids, mode="direct")
        if ready:
            try:
                self.start(session)
            except _ERRORS:
                session.emit("memory.learning", status="unavailable")
        return True

    def start(self, session):
        if session.cfg.get("_child") or self.worker and not self.worker.done():
            return
        if not self.state()[0]:
            return
        self.worker = asyncio.create_task(self._run(session))

    def _claim(self):
        with self.exp._open(create=True) as db:
            if _state(db, self.route).enabled and (branch := branch_key(self.exp.root)):
                _upgrade_topics(db, self.route)
                return memory_queue.claim(db, self.route, branch)

    async def _run(self, session):
        try:
            while (row := self._claim()) is not None:
                if not await self._process(session, row):
                    break
        except _ERRORS:
            session.emit("memory.learning", status="unavailable")

    def _current(self, db, claim):
        if claim["route"] != self.route or not _state(db, self.route).enabled:
            return [], {}
        if claim["branch"] != branch_key(self.exp.root):
            raise _Paused
        return memory_queue.current(db, self.exp.root, claim)

    def _snapshot(self, session, claim, *, expected=None, reserve=True):
        # BEGIN IMMEDIATE orders authorization against revocations across processes.
        # Release it before invoking the provider, including auth and backoff.
        with self.exp._open(create=True) as db:
            parts, _ = self._current(db, claim)
            prior = []
            if parts and self.project.recall_enabled:
                prior = self.exp.recent(claim["branch"], only={facet for facet, _ in parts})
            batch = memory_extract.prepare(session, "\n".join(q for _, q in parts), prior)
            if memory_queue.seconds_left(claim) <= 0:
                raise TimeoutError
            if expected is not None and batch != expected:
                raise memory_dispatch.Changed
            if reserve and batch[0]:
                memory_queue.reserve_send(db, claim, getattr_static(session.model, "attempt_limit", 1))
            return batch

    async def _extract(self, session, row):
        async with asyncio.timeout(memory_queue.seconds_left(row)):
            while True:
                batch = self._snapshot(session, row)
                retry = False

                def check():
                    # The first attempt is already reserved, even if auth invalidates it.
                    nonlocal retry
                    self._snapshot(session, row, expected=batch, reserve=retry)
                    retry = True

                try:
                    with memory_dispatch.guarded(check):
                        return await memory_extract.infer(session, *batch)
                except _Paused:
                    raise
                except memory_dispatch.Changed:
                    continue

    async def _process(self, session, row):
        """Return false on suspension so this worker cannot immediately reclaim the job."""
        try:
            session.emit("memory.learning", status="started")
            facts = await self._extract(session, row)
            with self.exp._open(create=True) as db:
                # Resolve indices against the SENT snapshot, then intersect by identity.
                live, files = self._current(db, row)
                facts = [f for f in facts if (f.facet, f.content) in live and not f.global_scope]
                memory_queue.complete(db, row)
                ids = self._apply(
                    db,
                    facts,
                    row["branch"],
                    row["version"],
                    files,
                    origin="background",
                )
                if row["branch"] != branch_key(self.exp.root):
                    raise _Paused
        except (_Paused, asyncio.CancelledError) as error:
            with self.exp._open(create=True) as db:
                memory_queue.release(db, row)
            if isinstance(error, asyncio.CancelledError):
                raise
            return False
        except memory_queue.Unverified:
            with self.exp._open(create=True) as db:
                memory_queue.complete(db, row, discard=True)
            session.emit("memory.learning", status="skipped", reason="unverified_evidence")
        except _ERRORS:
            with self.exp._open(create=True) as db:
                if row["branch"] != branch_key(self.exp.root):
                    memory_queue.release(db, row)
                    return False
                retry = memory_queue.retryable(db, row)
                if retry:
                    memory_queue.release(db, row, failed=True)
                else:
                    memory_queue.complete(db, row)
            session.emit("memory.learning", status="retry" if retry else "skipped")
        else:
            if live:
                session.emit("memory.learned", ids=ids, mode="background")
        return True

    async def settle(self, progress):
        """Finish the current extraction before /new opens another worker on this store."""
        worker = self.worker
        if not worker or worker.done():
            return
        progress("正在等待记忆提炼 · 完成后开启新对话")
        # Cancelling the switch must leave the old session and its worker running.
        done, _ = await asyncio.wait({worker}, timeout=memory_queue.BATCH_TIMEOUT)
        if not done:
            raise ValueError("记忆提炼仍在进行，已取消切换，可用 /memory learn 查看")

    async def close(self):
        if self.worker and not self.worker.done():
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)

    def report(self, args):
        messages = [self.project.experience.change(args)]
        if self.exp.path.exists():
            messages.append(self.exp.change(args, prefix="A"))
        if self.state()[1]:
            messages.append(self.shared.change(args, prefix="G"))
        return "\n".join(s for s in messages if s != "暂无相关经验") or "暂无相关经验"

    def delivered(self, refs):
        with suppress(*_ERRORS):
            self.exp.delivered(numbers(refs, "A"))
            self.shared.delivered(numbers(refs, "G"))
