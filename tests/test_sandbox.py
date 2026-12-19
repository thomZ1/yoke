"""Direct Seatbelt checks, independent of model, shell policy and terminal."""

import os
import subprocess
from unittest.mock import patch

import pytest

from yoke import sandbox
from yoke.tools import ToolError


def test_no_unsandboxed_fallback(tmp_path):
    with patch.object(sandbox, "available", return_value=False), pytest.raises(ValueError):
        sandbox.argv(tmp_path, tmp_path, "true")


def test_hardlink_preflight(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.touch()
    (root / "link").hardlink_to(outside)
    with (
        patch.object(sandbox, "available", return_value=True),
        pytest.raises(ToolError, match="hard-linked"),
    ):
        sandbox.argv(root, tmp_path, "true")


@pytest.mark.skipif(
    not sandbox.available() or os.getenv("YOKE_SHELL_TEST") != "1",
    reason="requires explicit macOS sandbox opt-in",
)
def test_native_path_boundaries(tmp_path):
    root = tmp_path / 'Project "(test)"'
    scratch = tmp_path / "tmp"
    root.mkdir()
    scratch.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("unchanged")
    (root / "alias").symlink_to(outside)
    (root / ".venv").mkdir()
    (root / ".venv" / "marker").hardlink_to(outside)
    (root / ".EnV.local").write_text("unchanged")

    def run(command):
        return subprocess.run(
            sandbox.argv(root, scratch, command),
            cwd=root,
            env=dict(PATH="/opt/homebrew/bin:/usr/bin:/bin", HOME=str(scratch), TMPDIR=str(scratch)),
            capture_output=True,
            timeout=6,
        )

    ok = run("python3 -c 'import unittest;print(123)' > data && cat data")
    assert ok.returncode == 0 and ok.stdout == b"123\n", ok.stderr
    for target in ("../outside", "alias", ".venv/marker", ".EnV.local"):
        assert run(f"cat {target}").returncode != 0
        assert run(f"echo other > {target}").returncode != 0
    assert outside.read_text() == (root / ".EnV.local").read_text() == "unchanged"


def test_command_review_and_workspace_identity(tmp_path, monkeypatch):
    from yoke.shell import shell_tool

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sandbox, "available", lambda: True)
    assert shell_tool(tmp_path) is None
    root = tmp_path / "project"
    root.mkdir()
    shell = shell_tool(root)
    for command in ("", "x" * 4097, "echo \x1b[1m", "echo \u202e"):
        with pytest.raises(ToolError):
            shell.prepare(command)
    assert str(root) in shell.prepare("echo ok")
    root.rename(tmp_path / "old")
    root.mkdir()
    with pytest.raises(ToolError, match="changed"):
        shell.prepare("echo ok")


@pytest.mark.skipif(
    not sandbox.available() or os.getenv("YOKE_SHELL_TEST") != "1",
    reason="requires explicit macOS sandbox opt-in",
)
def test_protect_yoke_directories_inside_workspace(tmp_path, monkeypatch):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    for parent, folder in ((".config", "yoke"), (".local", "state/yoke")):
        project = tmp_path / parent
        marker = project / folder / "marker"
        marker.parent.mkdir(parents=True)
        marker.write_text("protected")
        result = subprocess.run(
            sandbox.argv(project, scratch, f"cat {folder}/marker"),
            cwd=project,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            capture_output=True,
            timeout=6,
        )
        assert result.returncode and not result.stdout and b"not permitted" in result.stderr.lower()
