"""Provenance contains occurrence metadata and replacement IDs, never a second copy of the text."""

from dataclasses import dataclass


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS memory_source (
        id INTEGER PRIMARY KEY AUTOINCREMENT, record INTEGER NOT NULL,
        captured INTEGER, origin TEXT NOT NULL, expires REAL)""")
    if "expires" not in {r[1] for r in db.execute("PRAGMA table_info(memory_source)")}:
        db.execute("ALTER TABLE memory_source ADD COLUMN expires REAL")
        # Preserve the historical fixed deadline even for records with multiple sources.
        db.execute("""UPDATE memory_source SET expires=(
            SELECT expires FROM experience WHERE id=record AND version IS NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS memory_source_record ON memory_source(record)")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_replacement (
        old INTEGER PRIMARY KEY, successor INTEGER UNIQUE, route TEXT NOT NULL,
        branch TEXT, topic TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS replacement_topic ON memory_replacement(topic,successor)")


LIFETIME = 30 * 86400


def add(db, record, captured, origin, expires=None):
    db.execute(
        "INSERT INTO memory_source(record,captured,origin,expires) VALUES(?,?,?,?)",
        (record, captured, origin, expires),
    )


def reaffirm(db, row, version, origin):
    """A new user statement earns its own deadline. Usage and verification do not."""
    ensure_source(db, row)
    expiry = row["expires"]
    if origin in ("direct", "background"):
        expiry = version / 1e9 + LIFETIME
    add(db, row["id"], version, origin, expiry)
    db.execute(
        "UPDATE experience SET version=?, expires=max(expires,?) WHERE id=?",
        (version, expiry, row["id"]),
    )


def ensure_source(db, row):
    if not db.execute("SELECT 1 FROM memory_source WHERE record=?", (row["id"],)).fetchone():
        add(db, row["id"], row["version"], "legacy", row["expires"])


def retire(db, row, topic):
    db.execute("DELETE FROM memory_source WHERE record=?", (row["id"],))
    db.execute(
        "INSERT INTO memory_replacement(old,route,branch,topic) VALUES(?,?,?,?)",
        (row["id"], row["route"], row["branch"], topic),
    )


def successor(db, topic, ident):
    db.execute(
        "UPDATE memory_replacement SET successor=? WHERE topic=? AND successor IS NULL",
        (ident, topic),
    )


def forget(db, ident):
    db.execute("DELETE FROM memory_source WHERE record=?", (ident,))
    # Remove the whole incoming chain, including predecessors of predecessors.
    db.execute(
        """WITH RECURSIVE chain(id) AS (
             SELECT ? UNION SELECT old FROM memory_replacement JOIN chain ON successor=chain.id
           ) DELETE FROM memory_replacement WHERE successor IN chain""",
        (ident,),
    )


def _has(db, table):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone()


def previous(db, ident):
    if _has(db, "memory_replacement"):
        row = db.execute("SELECT old FROM memory_replacement WHERE successor=?", (ident,)).fetchone()
        return row[0] if row else None


def replacement(db, ident, route, branch):
    if not _has(db, "memory_replacement"):
        return None
    # Older clients could leave a link to an already forgotten successor.
    return db.execute(
        """WITH RECURSIVE chain(old, successor) AS (
             SELECT old,successor FROM memory_replacement WHERE old=? AND route=? AND branch IS ?
             UNION
             SELECT r.old,r.successor FROM memory_replacement r JOIN chain c ON r.old=c.successor
             WHERE r.route=? AND r.branch IS ?
           ) SELECT successor FROM chain WHERE old=? AND EXISTS (
             SELECT 1 FROM chain c LEFT JOIN experience e ON e.id=c.successor
             WHERE c.successor IS NULL OR (e.route=? AND e.branch IS ?)
           )""",
        (ident, route, branch, route, branch, ident, route, branch),
    ).fetchone()


@dataclass(frozen=True)
class Source:
    number: int
    captured: int | None
    origin: str


def sources(db, ident):
    if _has(db, "memory_source"):
        rows = db.execute(
            "SELECT id,captured,origin FROM memory_source WHERE record=? ORDER BY id", (ident,)
        )
        if result := [
            Source(0 if origin == "legacy" else n, stamp, origin) for n, stamp, origin in rows
        ]:
            return result
    return [Source(0, None, "legacy")]


@dataclass(frozen=True)
class Removal:
    number: int
    remaining: int

    def apply(self, db, store, row):
        if not self.remaining:
            store.forget(db, row)
        elif self.number:
            db.execute("DELETE FROM memory_source WHERE record=? AND id=?", (row["id"], self.number))
        else:
            db.execute("DELETE FROM memory_source WHERE record=? AND origin='legacy'", (row["id"],))
        if self.remaining and row["version"] and row["expires"] and not row["wrong"]:
            # Roll back only the deadline, never the anti-replay clock or a correction.
            db.execute(
                """UPDATE experience SET expires=min(expires, coalesce(
                   (SELECT max(expires) FROM memory_source WHERE record=?), expires))
                   WHERE id=?""",
                (row["id"], row["id"]),
            )


def plan(db, ref, number):
    evidence = sources(db, ref.number)
    if not any(item.number == number for item in evidence):
        raise ValueError(f"#{ref} 没有该来源")
    return Removal(number, len(evidence) - 1)
