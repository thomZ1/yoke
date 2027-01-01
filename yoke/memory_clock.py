"""Monotonic per-topic versions. A deletion barrier keeps no label or content."""

import hashlib
import json


def topic(route, branch, facet):
    return hashlib.sha256(json.dumps([route, branch, facet]).encode()).hexdigest()


def action_revision(row):
    fields = ("route", "branch", "facet", "source", "content", "bindings")
    return hashlib.sha256(json.dumps([row[key] for key in fields]).encode()).digest()


def advance(db, route, branch, facet, version):
    """Accept an observation only once, ordered by input time."""
    return db.execute(
        "INSERT INTO experience_clock(topic,version) VALUES(?,?) "
        "ON CONFLICT(topic) DO UPDATE SET version=excluded.version "
        "WHERE excluded.version>experience_clock.version",
        (topic(route, branch, facet), version),
    ).rowcount


def eligible(db, route, branch, facet, version):
    return not db.execute(
        "SELECT 1 FROM experience_clock WHERE topic=? AND version>=?",
        (topic(route, branch, facet), version),
    ).fetchone()
