"""Derived search index. Only the experience table can authorize a read."""

import re
import unicodedata


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def terms(text):
    result = set()
    for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text):
        if word.isascii() or len(word) == 1:
            result.add(word)
        else:
            result.update(word[i : i + 2] for i in range(len(word) - 1))
    return result


def _tokens(text):
    # Preserve the original substring scoring, including Chinese bigrams,
    # one-character searches and partial identifiers. No raw prose in FTS.
    tokens = terms(text)
    for word in re.findall(r"[a-z0-9\u3400-\u9fff]+", text):
        tokens.update(word)
        tokens.update(word[i : i + 2] for i in range(len(word) - 1))
    return " ".join(sorted(tokens))


def _available(db):
    return db.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='experience_fts'").fetchone()


def add(db, ident, source, content):
    if not _available(db):
        return
    if not _exists(db):
        db.execute("CREATE VIRTUAL TABLE experience_fts USING fts5(tokens, detail=none)")
        # Older unindexed records remain searchable via the normal table.
        db.execute("UPDATE experience SET indexed=0 WHERE indexed=1")
    db.execute(
        "INSERT INTO experience_fts(rowid,tokens) VALUES (?,?)",
        (ident, _tokens(normalize(source + " " + content))),
    )
    db.execute("UPDATE experience SET indexed=1 WHERE id=?", (ident,))


def remove(db, row):
    if row["indexed"] and _exists(db):
        # Never report a successful deletion while an index copy is left behind.
        db.execute("DELETE FROM experience_fts WHERE rowid=?", (row["id"],))


def prefixes(words):
    return tuple(w for w in words if len(w) >= 3 and w.isascii() and not w.isdigit())


def candidates(db, query, words, preferred):
    """SQL fragment for candidate IDs only. Fall back to the pre-index scan."""
    if not words or len(words) > 96 or not _available(db) or not _exists(db):
        return "", []
    first = re.search(r"[a-z0-9\u3400-\u9fff]{1,2}", query)
    tokens = words | {first.group()}
    # words are normalized alphanumerics, not user-supplied MATCH expressions.
    starts = prefixes(words)
    match = " OR ".join(f'"{word}"*' if word in starts else f'"{word}"' for word in sorted(tokens))
    query = "indexed=0 OR id IN (SELECT rowid FROM experience_fts WHERE experience_fts MATCH ?)"
    params = [match]
    if preferred:
        query += " OR id IN (" + ",".join("?" for _ in preferred) + ")"
        params.extend(preferred)
    return "(" + query + ")", params
