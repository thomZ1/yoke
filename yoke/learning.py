"""Opt-in memory owned by a workspace and model route. No agent tools or transcript scans."""

import asyncio
import hashlib
import json
import sqlite3
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from inspect import getattr_static
from typing import NamedTuple

from . import (
    handoffs,
    memory_clock,
    memory_dispatch,
    memory_extract,
    memory_index,
    memory_queue,
    memory_sessions,
)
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
    memory_sessions.ensure(db)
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
                        db.execute("DELETE FROM learning_turns WHERE route=?", (self.route,))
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
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='learning_turns'").fetchone():
                    queue += db.execute(
                        "SELECT count(*) FROM (SELECT DISTINCT branch,session FROM learning_turns WHERE route=?)",
                        (self.route,),
                    ).fetchone()[0]
        return (
            f"本项目自动学习 {'on' if enabled else 'off'} · 个人偏好共享 {'on' if share else 'off'} · "
            f"召回 {'on' if self.project.recall_enabled else 'off'} · 待提炼 {queue} 个会话\n"
            "仅当前工作区与服务地址 · 空闲 6 小时后由其他主会话启动提炼，可能产生模型用量 · /memory tasks · /memory list"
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

    def touch(self, session, capture):
        with self.exp._open(create=True) as db:
            if capture.applicable(self.exp, _state(db, self.route)):
                memory_sessions.record(db, session, capture.scope, capture.version, None)

    def finish(self, session, text):
        capture = getattr(session, "_capture", None)
        if not capture:
            return bool(self.state()[0])
        with self.exp._open(create=True) as db:
            settings = _state(db, self.route)
            if not capture.applicable(self.exp, settings):
                return True
            memory_sessions.ensure(db)
            evidence = None
            if not self.exp.guard.sensitive(text) and memory_extract.allowed(text):
                invalid = memory_queue.invalid_facets(self.exp.root, capture.files)
                direct, pending = memory_extract.resolve(text, invalid)
                direct = [f for f in direct if not f.global_scope or capture.sharing(settings)]
                for f in direct + pending:
                    if not f.global_scope and f.correction:
                        self.exp.retire(
                            f.facet,
                            branch=capture.scope[1],
                            version=capture.version,
                            db=db,
                            quote=f.content,
                            source=_source(f),
                            files=memory_queue.bindings(f.facet, capture.files),
                        )
                goals = [] if capture.named else handoffs.reminders(text)
                closed_pending = (
                    not capture.named
                    and handoffs.is_closure(text)
                    and memory_sessions.close_pending(db, session, capture.scope, capture.version)
                )
                if capture.closing and not closed_pending:
                    handoffs.close_target(db, self.exp, capture.closing, capture.version)
                if direct or pending or goals:
                    evidence = dict(
                        quotes=[f.content for f in direct + pending],
                        files=capture.files,
                        goals=goals,
                        goals_checked=True,
                        links=memory_extract.topics(text) if len(goals) == 1 else [],
                        epoch=settings.share_epoch,
                    )
            memory_sessions.record(db, session, capture.scope, capture.version, evidence)
        return True

    def record_repair(self, session, branch, test, fact, files):
        import time

        self.exp.guard.require_safe(fact)
        with self.exp._open(create=True) as db:
            if not _state(db, self.route).enabled or branch != branch_key(self.exp.root):
                raise ValueError
            memory_sessions.record(
                db,
                session,
                (self.route, branch),
                time.time_ns(),
                dict(repair=test, fact=fact, files=files),
            )

    def release(self, session):
        try:
            return self._release(session)
        except _ERRORS:
            session.emit("memory.learning", status="unavailable", reason="project_store")
            return False

    def _release(self, session):
        branch = branch_key(self.exp.root)
        if not branch:
            return
        with self.exp._open(create=True) as db:
            settings = _state(db, self.route)
            if not settings.enabled:
                return
            _setup(db)
            skipped = db.execute(
                "DELETE FROM learning_queue WHERE route=? AND session IS NULL", (self.route,)
            ).rowcount
            learned = []
            evicted = False
            personal = []
            sessions = {}
            versions, due = memory_sessions.due(db, session, (self.route, branch))
            for row in due:
                sessions.setdefault(row["session"], []).append(row)
            for rows in sessions.values():
                ids, shared, overflow = self._publish(db, branch, rows, settings)
                learned.extend(ids)
                personal.extend(shared)
                evicted |= bool(overflow)
                versions.append(rows[-1]["version"])
            ready = [
                v
                for v in versions
                if db.execute("SELECT 1 FROM learning_queue WHERE version=?", (v,)).fetchone()
            ]
        if skipped:
            session.emit("memory.learning", status="skipped", reason="unverified_evidence")
        if evicted:
            session.emit("memory.learning", status="skipped", reason="queue_full")
        if learned:
            session.emit("memory.learned", ids=learned, mode="background")
        for capture, facts in personal:
            try:
                ids = self._save_shared(capture, facts)
            except _Paused:
                session.emit("memory.learning", status="skipped", reason="sharing_changed")
            except _ERRORS:
                session.emit("memory.learning", status="unavailable", reason="personal_store")
            else:
                if ids:
                    session.emit("memory.learned", ids=ids, mode="background")
        return ready

    def _publish(self, db, branch, rows, settings):
        latest = {}
        ids = []
        for row in rows:
            data = json.loads(row["evidence"])
            files = data["files"]
            db.execute("DELETE FROM learning_turns WHERE version=?", (row["version"],))
            if "repair" in data:
                if not memory_queue.invalid_facets(self.exp.root, files):
                    ident = self.exp.learn(
                        "repair:" + data["repair"],
                        data["fact"],
                        source="已验证修复",
                        branch=branch,
                        db=db,
                        version=row["version"],
                        verified=files,
                    )
                    if ident:
                        ids.append(f"A{ident}")
                continue
            direct, pending = memory_extract.resolve(
                "\n".join(data["quotes"]), memory_queue.invalid_facets(self.exp.root, files)
            )
            scope = (self.route, branch)
            handoffs.save_reminders(
                db,
                scope,
                data["goals"],
                data["links"],
                row["version"],
                legacy=not data.get("goals_checked"),
            )
            for f in direct + pending:
                if f.global_scope and (not settings.share or data["epoch"] != settings.share_epoch):
                    continue
                key = f.global_scope, f.facet
                latest.pop(key, None)
                latest[key] = (f, row["version"], files, f in pending)
        origins = {}
        queued = []
        personal = []
        for f, version, files, needs_model in latest.values():
            if f.global_scope:
                personal.append((_Capture(scope, version, settings, files, None, False), [f]))
            elif needs_model:
                queued.append(f)
                origins[f.facet] = (version, files)
            else:
                ids.extend(self._apply(db, [f], branch, version, files, origin="background"))
        overflow = False
        if queued:
            overflow = memory_queue.enqueue(
                db,
                self.route,
                branch,
                rows[-1]["version"],
                queued,
                {},
                origins=origins,
                session_id=rows[0]["session"],
            )
        return ids, personal, overflow

    def start(self, session):
        if session.cfg.get("_child") or self.worker and not self.worker.done():
            return
        if not self.state()[0]:
            return
        self.worker = asyncio.create_task(self._run(session))

    def _claim(self, versions=None):
        with self.exp._open(create=True) as db:
            if _state(db, self.route).enabled and (branch := branch_key(self.exp.root)):
                _upgrade_topics(db, self.route)
                return memory_queue.claim(db, self.route, branch, versions)

    async def _run(self, session):
        try:
            versions = self.release(session)
            while versions and (row := self._claim(versions)) is not None:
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
                ids = []
                origins = json.loads(row["origins"] or "{}")
                for f in facts:
                    version, bound = origins.get(f.facet, (row["version"], files))
                    ids.extend(self._apply(db, [f], row["branch"], version, bound, origin="background"))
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
