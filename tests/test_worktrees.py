import asyncio
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session
from yoke.project import Project
from yoke.tools import Tool
from yoke.workflow_commands import manage as workflow
from yoke.worktrees import manage


def call(name, **args):
    return [dict(type="function_call", name=name, call_id="one", arguments=json.dumps(args))]


def answer():
    return [dict(type="message", content=[dict(type="output_text", text="review result")])]


@pytest.fixture
def ui(tmp_path):
    def git(*args):
        return subprocess.check_output(["/usr/bin/git", "-C", str(tmp_path), *args], text=True)

    git("init", "-q")
    (tmp_path / "source").write_text("before")
    (tmp_path / "another").write_text("unrelated")
    git("add", "source", "another")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base")
    (tmp_path / "another").write_text("other user edit")
    (tmp_path / "untouched").write_text("private")
    model = AsyncMock(
        side_effect=[
            call("edit_file", path="source", old="before", new="after"),
            answer(),
            call("read_file", path="source"),
            answer(),
        ]
    )
    session = Session(
        dict(workspace=tmp_path, zone=ZoneInfo("UTC")), model, [], None, Mock(), AsyncMock()
    )
    yield SimpleNamespace(session=session, note=Mock(), git=git)
    assert len(git("worktree", "list").splitlines()) == 1
    assert (tmp_path / "untouched").read_text() == "private"
    assert (tmp_path / "another").read_text() == "other user edit"


async def test_isolated_review_apply_undo(ui, tmp_path):
    source = tmp_path / "source"
    await manage(ui, ["start", "update source"])
    proposal = ui.session.proposal
    assert "-before" in proposal.diff and "+after" in proposal.diff
    assert source.read_text() == "before"
    requests = ui.session.model.await_args_list
    assert {t["name"] for t in requests[0].args[1]} == {
        "clock_now",
        "read_file",
        "edit_file",
        "file_diff",
        "apply_patch",
        "rollback_file",
    }
    assert {t["name"] for t in requests[-1].args[1]} == {"clock_now", "read_file"}
    assert "after" in str(requests[-1].args[0])
    with pytest.raises(ValueError):
        await manage(ui, ["apply", "bad"])
    await manage(ui, ["apply", proposal.token])
    assert source.read_text() == "after"
    assert not ui.git("diff", "--cached", "--name-only")
    await manage(ui, ["undo", proposal.token])
    assert source.read_text() == "before"
    assert not ui.session.proposal


@pytest.mark.parametrize("cmd", ["apply", "undo"])
async def test_conflict(ui, tmp_path, cmd):
    await manage(ui, ["start", "change"])
    token = ui.session.proposal.token
    if cmd == "undo":
        await manage(ui, ["apply", token])
    (tmp_path / "source").write_text("new user work")
    with pytest.raises(ValueError):
        await manage(ui, [cmd, token])
    await manage(ui, ["discard", token])
    assert (tmp_path / "source").read_text() == "new user work"


async def test_child_cancel_and_policy(ui):
    ui.session.policy.set_mode("plan")
    with pytest.raises(ValueError):
        await manage(ui, ["start", "change"])
    ui.session.model.assert_not_awaited()
    ui.session.policy.set_mode("build")
    ui.session.model.side_effect = asyncio.CancelledError()
    with pytest.raises(ValueError):
        await manage(ui, ["start", "change"])


async def test_create_and_restore(ui, tmp_path):
    ui.session.model.side_effect = [
        call("edit_file", path="new", old="", new="new text"),
        answer(),
        answer(),
    ]
    await manage(ui, ["start", "create"])
    token = ui.session.proposal.token
    await manage(ui, ["apply", token])
    assert (tmp_path / "new").read_text() == "new text"
    await manage(ui, ["undo", token])
    assert not (tmp_path / "new").exists()


async def test_untracked_target(ui, tmp_path):
    ui.session.model.side_effect = [call("edit_file", path="untouched", old="", new="bad"), answer()]
    with pytest.raises(ValueError):
        await manage(ui, ["start", "create"])


async def test_no_filters_or_checkout_hooks(ui, tmp_path):
    hook = tmp_path / ".git/hooks/post-checkout"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o700)
    ui.git("config", "filter.demo.clean", "false")
    with pytest.raises(ValueError, match="过滤器"):
        await manage(ui, ["start", "change"])
    ui.session.model.assert_not_awaited()
    ui.git("config", "--unset", "filter.demo.clean")
    await manage(ui, ["start", "change"])
    assert ui.session.proposal


@pytest.mark.parametrize("path", [".git", ".gitconfig", ".env", "../private"])
async def test_no_private_child_reads(ui, path):
    ui.session.model.side_effect = [call("read_file", path=path)]
    with pytest.raises(ValueError):
        await manage(ui, ["start", "read private file"])
    assert not any(c.args[0] == "agent.tool.start" for c in ui.session.emit.call_args_list)


async def test_publish_does_not_claim_concurrent_edit(ui, tmp_path, monkeypatch):
    from yoke import worktrees

    await manage(ui, ["start", "change"])
    proposal = ui.session.proposal
    await manage(ui, ["diff"])
    assert "review result" not in ui.note.call_args.args[0]
    commit = worktrees._commit

    def concurrent(*args):
        commit(*args)
        (tmp_path / "source").write_text("user edit")

    monkeypatch.setattr(worktrees, "_commit", concurrent)
    with pytest.raises(ValueError, match="并发"):
        await manage(ui, ["apply", proposal.token])
    assert not proposal.published
    assert (tmp_path / "source").read_text() == "user edit"


@pytest.fixture
def check(ui, tmp_path, monkeypatch):
    from yoke import verification

    path = tmp_path / "tests/test_feature.py"
    path.parent.mkdir()
    path.write_text("original")
    (tmp_path / "feature.py").write_text("before")
    ui.git("add", "tests/test_feature.py", "feature.py")
    ui.git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "fixture")
    run = AsyncMock(return_value=dict(exit_code=0, stderr="Ran 1 test in 0.01s\n\nOK\n"))
    monkeypatch.setattr(verification.runner, "run", run)
    monkeypatch.setattr(verification.sandbox, "available", lambda: True)
    return ["check", "tests/test_feature.py", "feature.py", "fix"], run


async def test_check_requires_shell_and_explicit_approval(ui, tmp_path, check):
    cmd, run = check
    with pytest.raises(ValueError, match="Shell"):
        await manage(ui, cmd)
    ui.session.tools.append(Tool("shell", "", {}, "write", AsyncMock()))
    ui.session.approve.return_value = False
    with pytest.raises(ValueError, match="拒绝"):
        await manage(ui, cmd)
    run.assert_not_awaited()
    assert not getattr(ui.session, "proposal", None)
    with pytest.raises(ValueError, match="非测试"):
        await manage(ui, ["check", cmd[1], cmd[1], "fix"])
    assert (tmp_path / cmd[1]).read_text() == "original"
    ui.session.approve.return_value = True
    await manage(ui, cmd)
    assert ui.session.proposal is None
    ui.note.assert_called_with("原始测试已通过，无需修复，工作区未变")
    ui.session.model.assert_not_awaited()


@pytest.mark.parametrize("outcome", ["unchanged", "reverted", "repaired", "failed"])
async def test_check_retry_only_captures_published_repairs(ui, tmp_path, check, outcome, monkeypatch):
    cmd, run = check
    s = ui.session
    s.tools.append(Tool("shell", "", {}, "write", AsyncMock()))
    s.approve.return_value = True
    failed = dict(exit_code=1, stderr="FAILED")
    run.side_effect = [failed, failed if outcome == "failed" else run.return_value]
    edits = [call("edit_file", path="feature.py", old="before", new="after")]
    if outcome == "unchanged":
        edits = []
    elif outcome == "reverted":
        edits.append(call("edit_file", path="feature.py", old="after", new="before"))
        edits[-1][0]["call_id"] = "two"
    s.model.side_effect = [*edits, answer(), answer()]
    if outcome == "failed":
        with pytest.raises(ValueError, match="验证失败"):
            await manage(ui, cmd)
    else:
        await manage(ui, cmd)
    assert (tmp_path / "feature.py").read_text() == "before"
    assert [c.kwargs for c in s.emit.call_args_list if c.args[0] == "worktree.verify"] == [
        dict(attempt=1, passed=False),
        dict(attempt=2, passed=outcome != "failed"),
    ]
    with pytest.raises(ValueError, match="验证并应用"):
        await workflow(ui, "memory", ["capture"])
    if outcome == "repaired":
        assert "修复后复测通过" in s.proposal.review
        await manage(ui, ["apply", s.proposal.token])
        assert (tmp_path / "feature.py").read_text() == "after"
        monkeypatch.setenv("HOME", str(tmp_path))
        s.project = Project(s.cfg)
        await workflow(ui, "memory", ["capture"])
        assert set(s.proposal.verified_sources) == set(cmd[1:3])
        assert "feature.py 在隔离副本通过 tests/test_feature.py" in s.project.change(["list"])
    else:
        assert not getattr(s, "proposal", None)
        if outcome != "failed":
            message = ui.note.call_args.args[0]
            assert "首次失败" in message and "无改动重试通过" in message


@pytest.mark.parametrize("name", ["test.py", "tests/../target.py", "tests/test_x.py; false"])
def test_verify_only_selects_safe_paths(name):
    from yoke.verification import command

    with pytest.raises(ValueError):
        command(name)
