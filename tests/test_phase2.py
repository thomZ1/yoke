import json
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke import verification as v
from yoke.core import Session
from yoke.local import local_tools
from yoke.project import Project
from yoke.tasks import request_history


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return Project(dict(workspace=tmp_path))


def test_stats(project):
    assert project.change(["stats"]) == "已用 0/4096 字节"
    assert not project.path.exists()
    project.change(["add", "中"])
    project.change(["add", "a"])
    assert project.change(["stats"]) == "已用 5/4096 字节"


def test_experience(project, tmp_path, monkeypatch):
    from yoke import experience

    e = project.experience
    assert not e.recall("Orchid") and not e.path.exists()
    with pytest.raises(ValueError):
        e.change(["propose", "test", "password=abc"])
    project.change(["propose", "lab", "Orchid 的代号是 111"])
    assert not e.recall("Orchid")
    project.change(["confirm", "1", "2"])
    assert experience.Experience(tmp_path).recall("Orchid")[0]["source"] == "lab"
    assert not experience.Experience(tmp_path / "other").recall("Orchid")
    monkeypatch.setattr(experience.time, "time", lambda: 1e11)
    assert not e.recall("Orchid")
    e.change(["forget", "1"])
    assert "111" not in e.change(["list"])


def test_limits(project):
    for i in range(5):
        project.change(["propose", "test", "Orchid", str(i)])
        project.change(["confirm", str(i + 1)])
    assert len(project.experience.recall("Orchid")) == 3
    with pytest.raises(ValueError):
        project.change(["propose", "test", "中" * 1024])


async def test_roles(project, tmp_path):
    from yoke.agents import parallel_tool

    (tmp_path / "a").write_text("hello")

    async def model(history, specs):
        if history[-1].get("role") == "user":
            return [
                dict(
                    type="function_call",
                    call_id="1",
                    name="read_file",
                    arguments=json.dumps(dict(path="a")),
                )
            ]
        return [dict(type="message", content=[dict(type="output_text", text="invented.txt")])]

    s = Session(
        dict(workspace=tmp_path, zone=ZoneInfo("UTC"), _project=project),
        model,
        [t for t in local_tools(tmp_path, None) if t.name == "read_file"],
        None,
        Mock(),
        AsyncMock(),
    )
    s.pending = {}
    run = parallel_tool(s).handler
    s.task = {"remaining": 4}
    result = await run(["first", "second"], ["reviewer", "tester"])
    assert s.task["remaining"] == 2
    with pytest.raises(v.ToolError, match="Not enough task budget"):
        await run(["first"])
    assert [(r["role"], r["evidence"], r["calls"]) for r in result["results"]] == [
        ("reviewer", ["a"], 1),
        ("tester", ["a"], 1),
    ]
    with pytest.raises(v.ToolError):
        await run(["a"], ["unknown"])


@pytest.mark.parametrize("msg", ["", "Ran 0 tests in 1s\n\nOK", "Ran 1 test in 1s\n\nOK (skipped=1)"])
def test_fake_green(msg):
    assert not v._passed(dict(exit_code=0, stderr=msg))


async def test_repair_cap(tmp_path, monkeypatch):
    path = tmp_path / "tests/test_demo.py"
    path.parent.mkdir()
    path.write_text("original")
    monkeypatch.setattr(v.sandbox, "available", lambda: True)
    run = AsyncMock(return_value=dict(exit_code=1, stderr="red"))
    monkeypatch.setattr(v.runner, "run", run)
    repair = AsyncMock()
    with pytest.raises(ValueError, match="red"):
        await v.verify_and_repair(tmp_path, "tests/test_demo.py", repair, Mock())
    assert run.await_count == 2 and repair.await_count == 1
    assert run.call_args.kwargs["read_only"]
    repair.side_effect = lambda _: path.write_text("changed")
    with pytest.raises(ValueError, match="修改"):
        await v.verify_and_repair(tmp_path, "tests/test_demo.py", repair, Mock())


async def test_recall_off_and_forget(project, tmp_path):
    project.change(["propose", "owner", "Orchid tag-123"])
    project.change(["confirm", "1"])
    cfg = dict(workspace=tmp_path, zone=ZoneInfo("UTC"), _project=project)
    s = Session(cfg, AsyncMock(), [], None, Mock(), AsyncMock())
    await s.begin("Orchid")
    assert "tag-123" in str(request_history(s))
    project.change(["recall", "off"])
    await s.begin("Orchid")
    assert "tag-123" not in str(request_history(s))
    project.change(["recall", "on"])
    project.change(["forget", "1"])
    await s.begin("Orchid")
    assert "tag-123" not in str(request_history(s))


def test_private_store_rejects_link(project, tmp_path):
    e = project.experience
    e.path.parent.mkdir(mode=0o700, parents=True)
    target = tmp_path / "unrelated"
    target.write_text("untouched")
    e.path.symlink_to(target)
    with pytest.raises(ValueError):
        e.change(["propose", "a", "hello"])
    assert target.read_text() == "untouched"
