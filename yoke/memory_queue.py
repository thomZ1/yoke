"""Per-topic observation clocks and the ordered evidence they protect.

Every mutation uses the caller's write transaction. The clock retains only a
hash after revocation. A queued turn can lose individual fragments even while
leased, so neither a claim nor an earlier prompt authorizes a later write.
"""

import json
import time

from . import memory_clock
from .memory_extract import BATCH_SIZE, REQUEST_TIMEOUT
from .memory_guard import digest
from .memory_topics import TESTS

_BOUND = {*TESTS, "package", "ci", "build", "lint"}
_ROUNDS = 2
BATCH_TIMEOUT = _ROUNDS * REQUEST_TIMEOUT


class Unverified(Exception):
    """Legacy evidence cannot be attributed safely."""


def ensure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS learning_queue (
        version INTEGER PRIMARY KEY, route TEXT NOT NULL, branch TEXT NOT NULL,
        evidence TEXT NOT NULL, files TEXT NOT NULL, attempts INTEGER DEFAULT 0,
        lease INTEGER DEFAULT 0)""")
    columns = {r[1] for r in db.execute("PRAGMA table_info(learning_queue)")}
    if "session" not in columns:
        db.execute("ALTER TABLE learning_queue ADD COLUMN session TEXT")
    if "origins" not in columns:
        db.execute("ALTER TABLE learning_queue ADD COLUMN origins TEXT")
    for name in ("batch_size", "sends_left", "deadline", "queued_at"):
        if name not in columns:
            db.execute(f"ALTER TABLE learning_queue ADD COLUMN {name} INTEGER")


def clear(db, route):
    db.execute("DELETE FROM learning_queue WHERE route=?", (route,))


def count(db, route):
    return db.execute("SELECT count(*) FROM learning_queue WHERE route=?", (route,)).fetchone()[0]


def advance(db, route, branch, facet, version):
    """Reserve a newer observation and remove superseded evidence atomically."""
    changed = memory_clock.advance(db, route, branch, facet, version)
    if changed and db.execute("SELECT 1 FROM sqlite_master WHERE name='learning_queue'").fetchone():
        _discard(db, route, branch, facet, version)
    return changed


def _eligible(db, route, branch, version, parts):
    return [
        (facet, quote)
        for facet, quote in parts
        if memory_clock.eligible(db, route, branch, facet, version)
    ]


def _encode(parts):
    return json.dumps(parts, ensure_ascii=False)


def _decode(text):
    """Accept legacy newline evidence only if every clause round-trips exactly."""
    from .memory_extract import staged

    if not isinstance(text, str) or len(text) > 4096:
        return []
    if text.startswith("[["):
        try:
            parts = json.loads(text)
            raw = "\n".join(quote for _, quote in parts)
        except (TypeError, ValueError, RecursionError):
            return []
    else:
        parts, raw = None, text
    checked = [[f.facet, f.content] for f in staged(raw)]
    if "\n".join(quote for _, quote in checked) != raw or (parts is not None and parts != checked):
        return []
    return checked


def _discard(db, route, branch, facet, version):
    rows = db.execute(
        "SELECT * FROM learning_queue WHERE route=? AND branch=? AND version<=?",
        (route, branch, version),
    ).fetchall()
    for row in rows:
        parts = _decode(row["evidence"])
        keep = [p for p in parts if p[0] != facet]
        if parts and not keep:
            db.execute("DELETE FROM learning_queue WHERE version=?", (row["version"],))
        elif not parts or keep != parts:
            # A revoked slot must not pull the next batch into an exhausted budget.
            if size := dict(row).get("batch_size"):
                db.execute(
                    "UPDATE learning_queue SET batch_size=? WHERE version=?",
                    (sum(p[0] != facet for p in parts[:size]), row["version"]),
                )
            # Leave an empty marker for opaque evidence so the worker can report the skip.
            db.execute(
                "UPDATE learning_queue SET evidence=? WHERE version=?",
                (_encode(keep) if keep else "", row["version"]),
            )


def capture_files(root, facets):
    """File-dependent facets share the manifest snapshot. Other facts are independent."""
    files = {}
    if not _BOUND.isdisjoint(facets):
        for name in ("package.json", "pyproject.toml", "Cargo.toml", "go.mod"):
            try:
                (root / name).lstat()
                files[name] = digest(root, name)
            except FileNotFoundError:
                continue
    return files


def bindings(facet, files):
    return files if facet in _BOUND else {}


def invalid_facets(root, files):
    if files is not None:
        try:
            if all(digest(root, name) == expected for name, expected in files.items()):
                return set()
        except (OSError, ValueError):
            pass
    return _BOUND


def enqueue(db, route, branch, version, pending, files, *, origins=None, session_id=None):
    parts = _eligible(db, route, branch, version, [(f.facet, f.content) for f in pending])
    if origins:
        parts = [(k, q) for k, q in parts if memory_clock.eligible(db, route, branch, k, origins[k][0])]
    if not parts:
        return
    db.execute(
        "INSERT INTO learning_queue(version,route,branch,evidence,files,queued_at,origins,session) VALUES(?,?,?,?,?,?,?,?)",
        (
            version,
            route,
            branch,
            _encode(parts),
            json.dumps(files),
            time.time_ns(),
            json.dumps(origins or {}),
            session_id,
        ),
    )
    return db.execute(
        """DELETE FROM learning_queue WHERE route=? AND version NOT IN
           (SELECT version FROM learning_queue WHERE route=? ORDER BY version DESC LIMIT 16)""",
        (route, route),
    ).rowcount


def claim(db, route, branch, versions=None):
    ensure(db)  # Also upgrade pending work before the first settings change.
    now = time.time_ns()
    db.execute(
        "DELETE FROM learning_queue WHERE route=? AND coalesce(queued_at,version)<?",
        (route, now - 86400 * 10**9),
    )
    return db.execute(
        """UPDATE learning_queue SET lease=?, batch_size=coalesce(batch_size,?),
           deadline=coalesce(deadline,?) WHERE version=(
           SELECT version FROM learning_queue WHERE route=? AND branch=? AND session IS NOT NULL AND lease<?
           AND (? IS NULL OR version IN (?,?)) ORDER BY version LIMIT 1)
           RETURNING version, route, branch, lease, attempts, files, deadline, origins""",
        (
            now + 60 * 10**9,
            BATCH_SIZE,
            now + BATCH_TIMEOUT * 10**9,
            route,
            branch,
            now,
            1 if versions is not None else None,
            *((list(versions or []) + [None, None])[:2]),
        ),
    ).fetchone()


def seconds_left(job):
    return (job["deadline"] - time.time_ns()) / 10**9


def reserve_send(db, job, attempt_limit):
    """Reserve the first attempt before auth, then debit each transport retry."""
    allowance = (_ROUNDS - job["attempts"]) * attempt_limit
    changed = db.execute(
        """UPDATE learning_queue SET sends_left=coalesce(sends_left,?)-1
           WHERE version=? AND lease=? AND deadline>? AND (sends_left IS NULL OR sends_left>0)""",
        (allowance, job["version"], job["lease"], time.time_ns()),
    )
    if not changed.rowcount:
        raise ValueError("提炼批次已过期或次数已用完")


def retryable(db, job):
    if job["attempts"] + 1 >= _ROUNDS:
        return False
    row = db.execute(
        """SELECT 1 FROM learning_queue WHERE version=? AND lease=? AND deadline>?
           AND (sends_left IS NULL OR sends_left>0)""",
        (job["version"], job["lease"], time.time_ns()),
    ).fetchone()
    return row is not None


def current(db, root, job):
    """Recheck ownership, old-client clocks and file dependencies on each use."""
    row = db.execute(
        "SELECT evidence,batch_size FROM learning_queue WHERE version=:version AND route=:route "
        "AND branch=:branch AND lease=:lease AND files=:files",
        dict(job),
    ).fetchone()
    if not row:
        return [], {}
    parts = _decode(row["evidence"])
    if not parts:
        raise Unverified
    parts = _eligible(db, job["route"], job["branch"], job["version"], parts[: row["batch_size"]])
    try:
        files = json.loads(job["files"])
        if not isinstance(files, dict):
            raise Unverified
    except (ValueError, TypeError, RecursionError):
        raise Unverified from None
    origins = json.loads(job["origins"] or "{}")
    live = []
    for facet, quote in parts:
        version, bound = origins.get(facet, (job["version"], files))
        if memory_clock.eligible(
            db, job["route"], job["branch"], facet, version
        ) and facet not in invalid_facets(root, bound):
            live.append((facet, quote))
    return live, files


def complete(db, job, *, discard=False):
    """Keep unsent fragments under their original timestamp and restart the retry budget."""
    row = db.execute(
        "SELECT evidence,batch_size FROM learning_queue WHERE version=? AND lease=?",
        (job["version"], job["lease"]),
    ).fetchone()
    if not row:
        return
    remaining = [] if discard else _decode(row["evidence"])[row["batch_size"] :]
    if remaining:
        db.execute(
            """UPDATE learning_queue SET evidence=?, lease=0, attempts=0,
               batch_size=NULL, sends_left=NULL, deadline=NULL WHERE version=? AND lease=?""",
            (_encode(remaining), job["version"], job["lease"]),
        )
        return
    db.execute("DELETE FROM learning_queue WHERE version=? AND lease=?", (job["version"], job["lease"]))


def release(db, job, *, failed=False):
    db.execute(
        "UPDATE learning_queue SET lease=0, attempts=attempts+? WHERE version=? AND lease=?",
        (int(failed), job["version"], job["lease"]),
    )


def resume(db, scope, session_id, now):
    """Revoke a leased vote when its source is resumed. Keep only outstanding quotes."""
    rows = db.execute(
        "SELECT * FROM learning_queue WHERE route=? AND branch=? AND session=?",
        (*scope, session_id),
    ).fetchall()
    for row in rows:
        by_turn = {}
        origins = json.loads(row["origins"])
        for facet, quote in _decode(row["evidence"]):
            stamp, files = origins[facet]
            entry = by_turn.setdefault(
                stamp, dict(files=files, quotes=[], goals=[], links=[], epoch=None)
            )
            entry["quotes"].append(quote)
        db.execute("DELETE FROM learning_queue WHERE version=?", (row["version"],))
        for stamp, evidence in by_turn.items():
            db.execute(
                "INSERT INTO learning_turns VALUES(?,?,?,?,?,?)",
                (*scope, session_id, now, stamp, json.dumps(evidence, ensure_ascii=False)),
            )
