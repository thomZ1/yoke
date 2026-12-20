"""Workspace memory and project instruction boundaries."""

import pytest

from yoke.project import Project


def test_memory_limit_and_project_trust_boundary(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    project = tmp_path / "repo"
    leaf = project / "src"
    leaf.mkdir(parents=True)
    (project / ".git").write_text("linked")
    (project / "AGENTS.md").write_text("root")
    (leaf / "AGENTS.md").write_text("normal")
    (leaf / "AGENTS.override.md").write_text("override")
    cfg = dict(workspace=leaf)
    example = Project(cfg)
    assert list(example.rules.values()) == ["root", "override"]
    assert not Project(dict(cfg, project_instructions=False)).rules
    example.change(["add", "Hello"])
    with pytest.raises(ValueError):
        example.change(["add", "字" * 1400])
    assert Project(cfg).notes == "Hello"
    assert not Project(dict(workspace=project)).notes
    (leaf / "AGENTS.override.md").unlink()
    (leaf / "AGENTS.override.md").symlink_to(example.path)
    assert list(Project(cfg).rules.values()) == ["root", "normal"]
    assert example.path.stat().st_mode & 0o077 == 0
