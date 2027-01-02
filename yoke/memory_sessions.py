"""Local, unsearchable evidence pending a later session's startup."""

import hashlib
import json
import time

from . import memory_queue

HOUR = 3600 * 10**9


def identity(session):
    if label := session.cfg.get("session"):
        return hashlib.sha256(label.encode()).hexdigest()
    return session.conversation_id


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS learning_turns (
        route TEXT NOT NULL, branch TEXT NOT NULL, session TEXT NOT NULL,
        touched INTEGER NOT NULL, version INTEGER PRIMARY KEY, evidence TEXT NOT NULL)""")


def record(db, session, scope, version, evidence):
    ensure(db)
    memory_queue.ensure(db)
    key = (*scope, identity(session))
    now = time.time_ns()
    memory_queue.resume(db, scope, identity(session), now)
    db.execute(
        "UPDATE learning_turns SET touched=? WHERE route=? AND branch=? AND session=?", (now, *key)
    )
    if evidence:
        db.execute(
            "INSERT INTO learning_turns VALUES(?,?,?,?,?,?)",
            (*key, now, version, json.dumps(evidence, ensure_ascii=False)),
        )
        old = db.execute(
            """DELETE FROM learning_turns WHERE route=? AND (branch,session) NOT IN
            (SELECT branch,session FROM learning_turns WHERE route=? GROUP BY branch,session
             ORDER BY max(touched) DESC, max(version) DESC LIMIT 16)""",
            (scope[0], scope[0]),
        )
        overflow = db.execute(
            """DELETE FROM learning_turns WHERE version IN
            (SELECT version FROM learning_turns WHERE route=? AND branch=? AND session=?
             ORDER BY version DESC LIMIT -1 OFFSET 128)""",
            key,
        )
        if old.rowcount or overflow.rowcount:
            session.emit("memory.learning", status="skipped", reason="queue_full")


def due(db, session, scope):
    ensure(db)
    now = time.time_ns()
    db.execute("DELETE FROM learning_turns WHERE route=? AND touched<?", (scope[0], now - 240 * HOUR))
    memory_queue.resume(db, scope, identity(session), now)
    db.execute(
        "UPDATE learning_turns SET touched=? WHERE route=? AND branch=? AND session=?",
        (now, *scope, identity(session)),
    )
    carried = [
        row[0]
        for row in db.execute(
            """SELECT version FROM learning_queue WHERE route=? AND branch=? AND lease<?
           ORDER BY version LIMIT 2""",
            (*scope, now),
        )
    ]
    rows = db.execute(
        """SELECT * FROM learning_turns
        WHERE route=? AND branch=? AND session IN (
          SELECT session FROM learning_turns WHERE route=? AND branch=? AND session!=?
          GROUP BY session HAVING max(touched)<=?
          ORDER BY max(touched) DESC, max(version) DESC LIMIT ?
        ) ORDER BY version""",
        (*scope, *scope, identity(session), now - 6 * HOUR, 2 - len(carried)),
    ).fetchall()
    return carried, rows


def close_pending(db, session, scope, version):
    """Do not apply a completion in this conversation to a different published task."""
    items = []
    for row in db.execute(
        "SELECT version,evidence FROM learning_turns WHERE route=? AND branch=? AND session=? AND version<?",
        (*scope, identity(session), version),
    ):
        data = json.loads(row["evidence"])
        if data.get("goals"):
            items.append((row["version"], data))
    if len({g for _, item in items for g in item["goals"]}) > 1:
        return True  # Ambiguous. Never guess a target.
    for stamp, data in items:
        if data["quotes"]:
            data.update(goals=[], links=[])
            db.execute("UPDATE learning_turns SET evidence=? WHERE version=?", (json.dumps(data), stamp))
        else:
            db.execute("DELETE FROM learning_turns WHERE version=?", (stamp,))
    return bool(items)


def forget(db, route, branch, facet):
    """Remove a forgotten project observation while preserving unrelated evidence."""
    if (
        not branch
        or not db.execute("SELECT 1 FROM sqlite_master WHERE name='learning_turns'").fetchone()
    ):
        return
    from .memory_extract import resolve

    rows = db.execute(
        "SELECT version,evidence FROM learning_turns WHERE route=? AND branch=?", (route, branch)
    ).fetchall()
    for version, raw in rows:
        data = json.loads(raw)
        if "repair" in data:
            if facet != "repair:" + data["repair"]:
                continue
        else:
            direct, pending = resolve("\n".join(data["quotes"]))
            remove = {f.content for f in direct + pending if not f.global_scope and f.facet == facet}
            if not remove:
                continue
            data["quotes"] = [q for q in data["quotes"] if q not in remove]
            if data["quotes"] or data["goals"]:
                db.execute(
                    "UPDATE learning_turns SET evidence=? WHERE version=?",
                    (json.dumps(data, ensure_ascii=False), version),
                )
                continue
        db.execute("DELETE FROM learning_turns WHERE version=?", (version,))
