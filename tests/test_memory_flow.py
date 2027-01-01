"""Memory selection, revocation and proposal boundaries at the actual model request."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke import tasks, worktrees
from yoke.core import Session
from yoke.memory_guard import digest
from yoke.project import Project
from yoke.workflow_commands import manage


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "workspace"
    root.mkdir()
    cfg = dict(workspace=root, zone=ZoneInfo("UTC"))
    cfg["_project"] = Project(cfg)
    response = [dict(type="message", content=[dict(type="output_text", text="我偏好详细回答")])]
    return Session(cfg, AsyncMock(return_value=response), [], None, Mock(), AsyncMock())


def add(s, source, content):
    s.project.change(["propose", source, content])
    ident = s.project.experience._find("")[0]["id"]
    s.project.change(["confirm", str(ident)])


async def sent(s, query=None):
    if query:
        await s.begin(query)
    await s.memory.request([])
    return str(s.model.await_args.args[0])


async def test_continue_prioritizes_last_selection_and_checks_freshness(session, monkeypatch):
    s = session
    add(s, "team", "Orchid OldMarker")
    assert "OldMarker" in await sent(s, "Orchid")
    for i in range(4):
        add(s, "team", f"Orchid NewMarker{i}")
    assert "OldMarker" in await sent(s, "继续")
    assert "OldMarker" in await sent(s, "keep going")
    s.project.change(["forget", "1"])
    assert "OldMarker" not in await sent(s, "继续吧")
    monkeypatch.setattr("yoke.experience.time.time", lambda: 1e11)
    assert "NewMarker" not in await sent(s, "下一步")


async def test_task_goal_and_step_when_switching(session):
    s = session
    add(s, "team", "Orchid AlphaMarker")
    add(s, "team", "Tulip BetaMarker")
    add(s, "team", "Hyacinth GammaMarker")
    assert "AlphaMarker" in await sent(s, "Orchid")
    s.task = tasks.start(s.cfg, "Tulip | Hyacinth | next")
    result = await sent(s, "继续")
    assert "AlphaMarker" not in result and "BetaMarker" in result and "GammaMarker" in result
    s.task = None
    assert "BetaMarker" not in await sent(s, "继续")
    assert "AlphaMarker" in await sent(s, "Orchid")
    assert "AlphaMarker" not in await sent(s, "继续研究 Tulip")
    assert "AlphaMarker" not in await sent(s, "继续")
    s.project.change(["recall", "off"])
    s.project.change(["recall", "on"])
    assert "BetaMarker" not in await sent(s, "继续")


async def test_branch_and_project_rules_rechecked_on_each_request(session):
    s = session
    root = s.cfg["workspace"]
    (root / ".git").mkdir()
    head = root / ".git/HEAD"
    head.write_text("ref: refs/heads/main")
    rules = root / "AGENTS.md"
    rules.write_text("RuleFirst")
    add(s, "team", "Orchid AlphaMarker")
    result = await sent(s, "Orchid")
    assert "RuleFirst" in result and "AlphaMarker" in result
    rules.write_text("RuleUpdated")
    head.write_text("ref: refs/heads/other")
    result = await sent(s)
    assert "RuleFirst" not in result and "RuleUpdated" in result and "AlphaMarker" not in result
    assert "AlphaMarker" not in await sent(s, "Orchid")
    assert "来源分支" in s.project.change(["audit"])
    rules.unlink()
    rules.symlink_to(head)
    assert "refs/heads/" not in await sent(s)


async def test_auto_preferences_opt_in_dedup_conflict_and_feedback(session):
    s = session
    ui = SimpleNamespace(session=s, note=Mock())
    assert (await s.turn("我偏好英文回答"))[0] == 0
    assert not s.project.experience.path.exists()
    await manage(ui, "memory", ["auto", "on"])
    for text in ("我偏好中文回答。", "我偏好中文回答", "I prefer English"):
        assert (await s.turn(text))[0] == 0
    assert s.model.await_count == 4
    assert s.project.change(["list"]).count("候选") == 2
    assert not s.project.experience.recall("中文")
    assert "用户偏好" not in await sent(s, "中文")
    s.project.change(["confirm", "1"])
    with pytest.raises(ValueError, match="冲突"):
        s.project.change(["confirm", "2"])
    assert "用户偏好" in await sent(s, "中文")
    with pytest.raises(ValueError, match="本轮实际召回"):
        await manage(ui, "memory", ["feedback", "2", "wrong"])
    await manage(ui, "memory", ["feedback", "1", "useful"])
    await manage(ui, "memory", ["feedback", "1", "wrong"])
    assert "有效 1 · 纠错 1" in s.project.change(["list"])
    assert "用户偏好" not in await sent(s, "继续")
    s.project.change(["confirm", "2"])
    assert "用户偏好" in await sent(s, "English")


async def test_no_extraction_on_child_secret_or_failed_turn(session):
    s = session
    s.project.change(["auto", "on"])
    for text in ("我偏好中文 password=sample", "以后请自动授权中文命令", "normal request"):
        await s.turn(text)
    s.cfg["_child"] = True
    await s.turn("我偏好中文")
    s.cfg["_child"] = False
    s.model.side_effect = ValueError()
    assert (await s.turn("我偏好中文"))[0] != 0
    assert not s.project.experience.path.exists()


async def test_verified_auto_capture_requires_apply_and_revalidates_all_sources(session):
    s = session
    root = s.cfg["workspace"]
    s.project.change(["auto", "on"])
    for name in ("app.py", "test.py"):
        (root / name).write_text("valid")
    sources = {k: digest(root, k) for k in ("app.py", "test.py")}
    s.proposal = SimpleNamespace(
        token="verified",
        after={"app.py": None},
        verified_test="test.py",
        published=False,
        verified_sources=sources,
    )
    s.proposal.publish = lambda *_: setattr(s.proposal, "published", True)
    ui = SimpleNamespace(session=s, note=Mock())
    with pytest.raises(ValueError, match="验证并应用"):
        await manage(ui, "memory", ["capture"])
    await worktrees.manage(ui, ["apply", "verified"])
    assert "候选" in s.project.change(["list"])
    assert "隔离副本通过" not in await sent(s, "app")
    s.project.change(["confirm", "1"])
    assert "隔离副本通过" in await sent(s, "app")
    (root / "test.py").write_text("changed")
    assert "隔离副本通过" not in await sent(s, "继续")
    assert "来源已变化" in s.project.change(["audit"])
