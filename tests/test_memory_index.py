"""Local experience storage. No model, network, external database or real HOME."""

import json
import sqlite3
import time

import pytest

from yoke import memory_index
from yoke.experience import Experience
from yoke.memory_guard import branch_key, digest


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "workspace"
    root.mkdir()
    return Experience(root)


def learn(store, content, facet="test", version=None, **kwargs):
    return store.learn(
        facet,
        content,
        source="用户约定",
        branch=branch_key(store.root),
        version=version if version is not None else time.time_ns(),
        **kwargs,
    )


def test_atomic_versions_and_replay(store):
    first = learn(store, "pnpm test", version=101)
    assert learn(store, "pnpm test", version=102) == first
    assert store.recent("no-git") == [
        {"id": first, "facet": "test", "source": "用户约定", "content": "pnpm test"}
    ]
    with pytest.raises(RuntimeError), store._open(create=True) as db:
        learn(store, "bun test", version=103, db=db)
        raise RuntimeError
    assert store.recall("pnpm") and not store.recall("bun")
    second = learn(store, "bun test", version=103)
    assert second != first
    assert learn(store, "old", version=102) is None
    assert not store.recall("pnpm", preferred=(first,))
    assert "pnpm" not in store.change(["list"])
    assert store.recall("bun")[0]["id"] == second
    with pytest.raises(ValueError):
        store.change(["confirm", str(first)])
    with store._open(create=True) as db:
        assert store.retire("test", branch="no-git", version=104, db=db)
    assert not store.recall("bun")
    assert learn(store, "bun test", version=103) is None
    assert learn(store, "yarn test", version=104)
    with store._open(create=True) as db:
        assert not store.retire("test", branch="no-git", version=103, db=db)
    assert store.recall("yarn")


@pytest.mark.parametrize("action", ["wrong", "forget", "expiry"])
def test_old_jobs_never_resurrect(store, action, monkeypatch):
    version = time.time_ns()
    ident = learn(store, "orchid", version=version)
    replay = time.time_ns()
    if action == "expiry":
        monkeypatch.setattr("yoke.experience.time.time", lambda: 1e11)
        replay = version
    elif action == "wrong":
        store.feedback(str(ident), "wrong", [ident])
    else:
        store.change(["forget", str(ident)])
    assert learn(store, "orchid", version=replay) is None
    with pytest.raises(ValueError):
        store.change(["confirm", str(ident)])
    assert not store.recall("orchid")
    assert not store.recent("no-git")
    if action == "forget":
        assert "orchid" not in store.change(["list"])
        with store._open() as db:
            assert db.execute("SELECT count(*) FROM experience").fetchone()[0] == 0
            assert "orchid" not in db.execute("SELECT topic FROM experience_clock").fetchone()[0]
            if memory_index._available(db):
                assert not db.execute(
                    "SELECT rowid FROM experience_fts WHERE experience_fts MATCH 'orchid'"
                ).fetchall()


def test_branch_provider_and_guard_isolation(store):
    git = store.root / ".git"
    git.mkdir()
    head = git / "HEAD"
    head.write_text("ref: refs/heads/a")
    store.route = "first"
    old = branch_key(store.root)
    ident = learn(store, "orchid", facet="language")
    assert store.preferences(old) == store.recall("orchid")
    store.route = "second"
    assert not store.recall("orchid") and not store.preferences(old)
    assert "orchid" not in store.change(["list"])
    with pytest.raises(ValueError):
        store.change(["forget", str(ident)])
    learn(store, "violet", facet="language")
    store.route = "first"
    assert not store.recall("violet")
    head.write_text("ref: refs/heads/b")
    assert not store.recall("orchid") and not store.recent(old)
    assert store.learn("language", "late", source="用户约定", branch=old, version=time.time_ns()) is None
    learn(store, "lavender", facet="language")
    assert not store.recall("late")
    head.write_text("ref: refs/heads/a")
    assert store.recall("orchid") and not store.recall("lavender")
    with pytest.raises(ValueError, match="疑似凭据"):
        learn(store, "password=orchid")


def test_fts_prefix_and_fallback_are_only_candidate_selectors(store, monkeypatch):
    config = store.root / "project.toml"
    config.write_text("one")
    files = {"project.toml": digest(store.root, "project.toml")}
    ident = learn(store, "Orchid-Bluebird 编译步骤", verified=files)
    for i in range(10):
        learn(store, f"item {i}", facet=f"other{i}")
    assert len(store.recent("no-git")) == 8
    assert not any(row["id"] == ident for row in store.recent("no-git"))
    with store._open() as db:
        if memory_index._available(db):
            assert (
                db.execute(
                    "SELECT rowid FROM experience_fts WHERE experience_fts MATCH 'blueb*'"
                ).fetchone()[0]
                == ident
            )
    for query in ("how to find BLUEB", "编译", "Ｂｌｕｅｂｉｒｄ", "rchi", "译"):
        assert store.recall(query)[0]["id"] == ident
    assert "Orchid-Bluebird" in store.change(["search", "find", "blueb"])
    config.write_text("two")
    assert not store.recall("blueb") and "来源已变化" in str(store.audit())
    with pytest.raises(ValueError):
        learn(store, "stale", verified=files)
    with monkeypatch.context() as no_index:
        no_index.setattr(memory_index, "_available", lambda db: False)
        assert not store.recall("blueb")
        config.write_text("one")
        assert store.recall("find blueb")[0]["id"] == ident
        cold = learn(store, "Marigold", facet="fallback")
    assert store.recall("find mari")[0]["id"] == cold


def test_manual_candidate_never_activated_or_replaced(store):
    store.change(["propose", "用户偏好", "我偏好中文"], facet="language")
    assert learn(store, "英文", facet="language") is None
    assert "候选" in store.change(["list"])
    assert not store.recall("中文") and not store.preferences("no-git")
    store.change(["confirm", "1"])
    assert learn(store, "英文", facet="language") is None
    assert store.recall("中文") and not store.recall("英文")
    with store._open(create=True) as db:
        assert not store.retire("language", branch="no-git", version=time.time_ns(), db=db)
    assert store.recall("中文")


def test_migration_limits_and_deliveries(store):
    store.path.parent.mkdir(parents=True, mode=0o700)
    store.path.touch(mode=0o600)
    with sqlite3.connect(store.path) as db:
        db.execute(
            "CREATE TABLE experience(id INTEGER PRIMARY KEY,source TEXT,content TEXT,expires REAL)"
        )
        db.execute("INSERT INTO experience VALUES (1,'legacy','old',NULL)")
    assert store.recent("no-git") == []
    assert not store.recall("old")
    ids = [learn(store, "Sage " + "中" * 250 + str(i), facet=f"label{i}") for i in range(5)]
    assert not store.recall("old")
    store.change(["confirm", "1"])
    assert store.recall("old")
    with store._open() as db:
        expires = db.execute("SELECT expires FROM experience WHERE id=?", (ids[0],)).fetchone()[0]
    store.delivered([ids[0], ids[0]])
    assert "已送达 1" in store.change(["list"])
    with store._open() as db:
        row = db.execute("SELECT * FROM experience WHERE id=?", (ids[0],)).fetchone()
        assert row["expires"] == expires and row["last_used"]
    items = store.recall("Sage")
    assert items[0]["id"] == ids[0]
    assert len(items) <= 3 and len(json.dumps(items, ensure_ascii=False).encode()) <= 2048


def test_missing_index_does_not_hide_preexisting_rows(store):
    store.change(["propose", "历史", "LegacyOrchid"])
    store.change(["confirm", "1"])
    prior = learn(store, "Freesia")
    with store._open(create=True) as db:
        db.execute("DROP TABLE IF EXISTS experience_fts")
    assert store.recall("LegacyOrchid")[0]["id"] == 1
    assert store.recall("Freesia")[0]["id"] == prior
    new = learn(store, "Magnolia", facet="language")
    assert store.recall("Magnolia")[0]["id"] == new
    assert store.recall("Freesia")[0]["id"] == prior
    assert store.recall("LegacyOrchid")[0]["id"] == 1
    store.change(["forget", str(prior)])
    assert not store.recall("Freesia")


def test_json_and_search_metacharacters_are_data(store, monkeypatch):
    text = json.dumps({"cmd": "pnpm run Orchid-Gold", "revision": "４２"}, ensure_ascii=False)
    ident = learn(store, text)
    queries = [
        text,
        '{"cmd":"pnpm"}',
        'orchid* OR ("NOT"',
        "路径：gold",
        "{}",
        '" : ^ * ( )',
        'x" AND NOT () --',
        "42",
        "NEAR(gold, 7)",
        " ".join(f"arg{i}" for i in range(128)) + " pnpm",
    ]
    indexed = [store.recall(query) for query in queries]
    assert [items[0]["id"] if items else None for items in indexed] == [
        ident,
        ident,
        ident,
        ident,
        None,
        None,
        None,
        ident,
        ident,
        ident,
    ]
    with monkeypatch.context() as no_index:
        no_index.setattr(memory_index, "_available", lambda db: False)
        assert [store.recall(query) for query in queries] == indexed


def test_corrupted_old_source_metadata_fails_closed(store):
    ident = learn(store, "原始记录")
    with store._open(create=True) as db:
        db.execute("UPDATE experience SET bindings='{' WHERE id=?", (ident,))
    assert not store.recall("原始记录")
    assert "来源不可核验" in str(store.audit())
