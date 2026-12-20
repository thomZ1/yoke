import base64
import sqlite3
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session
from yoke.memory_guard import digest
from yoke.project import Project
from yoke.workflow_commands import manage


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "src"
    root.mkdir()
    return Project(dict(workspace=root, memory={"secret_prefixes": ["demo-internal-"]}))


def session(project, **extra):
    cfg = dict(workspace=project.experience.root, zone=ZoneInfo("UTC"), _project=project)
    cfg.update(extra)
    return Session(cfg, AsyncMock(return_value=[]), [], None, Mock(), AsyncMock())


@pytest.mark.parametrize(
    "value",
    [
        "password=sample",
        "ｐａｓｓｗｏｒｄ＝sample",
        "口令：sample",
        "tok\u200ben=sample",
        "demo-internal-test",
        "密钥%3Dsample",
        "'api_' + 'key=sample'",
        base64.b64encode(b"password=sample").decode(),
    ],
)
def test_reject_before_disk(project, value):
    for args in (["add", value], ["propose", "human", value], ["propose", value, "fact"]):
        with pytest.raises(ValueError, match="凭据") as error:
            project.change(args)
        assert value not in str(error.value)
    assert not project.path.exists() and not project.experience.path.exists()


async def test_old_database_quarantine_and_migration(project):
    project.change(["add", "old"])
    project.path.write_text("password=synthetic")
    path = project.experience.path
    path.touch(mode=0o600)
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE experience(id INTEGER PRIMARY KEY, source TEXT, content TEXT, expires REAL)"
        )
        db.executemany(
            "INSERT INTO experience VALUES(?,?,?,?)",
            [
                (1, "password=synthetic", "Orchid", time.time() + 600),
                (2, "src/app.py", "Orchid old", time.time() + 600),
                (3, "team", "Orchid allowed", time.time() + 600),
            ],
        )
    for args in ([], ["list"], ["search", "Orchid"], ["audit"]):
        assert "synthetic" not in project.change(args)
    assert "#1 疑似凭据" in project.change(["audit"])
    assert "#2 旧来源" in project.change(["audit"])
    with pytest.raises(ValueError, match="凭据"):
        project.change(["confirm", "1"])
    s = session(project)
    await s.begin("Orchid")
    await s.memory.request([])
    sent = s.model.await_args.args[0][0]["content"]
    assert "synthetic" not in sent and "Orchid old" not in sent and "Orchid allowed" in sent
    assert "synthetic" not in project.change(["forget", "1"])
    project.change(["propose", "team", "new"])
    assert "#2 旧来源" in project.change(["audit"])
    assert "synthetic" in project.path.read_text()
    project.change(["clear"])
    assert not project.path.exists()


async def test_recheck_before_each_model_request(project):
    path = project.experience.root / "app.py"
    path.write_text("before")
    project.change(["add", "ManualMarker"])
    project.change(["propose", "file:app.py", "Orchid VersionMarker"])
    project.change(["confirm", "1"])
    s = session(project)
    await s.begin("Orchid")
    await s.memory.request([])
    first = s.model.await_args.args[0][0]["content"]
    assert "VersionMarker" in first and "ManualMarker" in first
    path.write_text("after!")
    await s.memory.request([])
    assert "VersionMarker" not in s.model.await_args.args[0][0]["content"]
    assert "来源已变化" in project.change(["audit"])
    with pytest.raises(ValueError, match="已变化"):
        project.change(["confirm", "1"])
    project.change(["recall", "off"])
    await s.memory.request([])
    assert "ManualMarker" not in s.model.await_args.args[0][0]["content"]
    project.change(["recall", "on"])
    await s.memory.request([])
    refreshed = s.model.await_args.args[0][0]["content"]
    assert "ManualMarker" in refreshed and "VersionMarker" not in refreshed
    path.unlink()
    assert not project.experience.recall("Orchid")
    path.symlink_to(project.path)
    assert not project.experience.recall("Orchid")


@pytest.mark.parametrize("source", ["../x.py", "file:/etc/hosts", ".env", "missing.py", "file:"])
def test_unverifiable_source(project, source):
    with pytest.raises(ValueError, match="不可核验"):
        project.change(["propose", source, "safe"])
    assert not project.experience.path.exists()


async def test_capture_and_worker_check_both_files(project, tmp_path):
    root = project.experience.root
    tree = tmp_path / "tree"
    tree.mkdir()
    for folder in [root, tree]:
        (folder / "demo.py").write_text("one")
        (folder / "test.py").write_text("verified")
    s = session(project)
    s.proposal = SimpleNamespace(
        published=True,
        after={"demo.py": None},
        token="demo-internal-test",
        verified_test="test.py",
        verified_sources={k: digest(root, k) for k in ["demo.py", "test.py"]},
    )
    ui = SimpleNamespace(session=s, note=Mock())
    with pytest.raises(ValueError, match="凭据"):
        await manage(ui, "memory", ["capture"])
    assert not project.experience.path.exists()
    s.proposal.token = "reference"
    await manage(ui, "memory", ["capture"])
    project.change(["confirm", "1"])
    child = session(
        project, workspace=tree, _child=True, _project=None, _verified_memory=(project, "demo")
    )
    await child.begin("goal")
    assert "reference" in child.history[0]["content"]
    (tree / "demo.py").write_text("changed")
    await child.memory.request([])
    assert "reference" not in child.model.await_args.args[0][0]["content"]
    (root / "test.py").write_text("changed")
    assert not project.experience.recall("demo")
    with pytest.raises(ValueError, match="已变化"):
        await manage(ui, "memory", ["capture"])
