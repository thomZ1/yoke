"""Additional checks for context, native app boundaries and capability revocation."""

from types import SimpleNamespace

import pytest

from yoke.mac_documents import document_tools
from yoke.mac_native import native_tools
from yoke.policy import Policy
from yoke.project import Project
from yoke.tools import ToolError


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


def test_project_open_only_visible_files(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    doc = root / "read.txt"
    doc.write_text("fixture")
    (root / "link.txt").symlink_to(doc)
    tool, *_ = document_tools(dict(workspace=root, computer=dict(apps=["TextEdit", "Finder"])))
    assert tool.prepare("Finder", ".")["path"] == str(root.resolve())
    assert tool.prepare("TextEdit", "read.txt")["path"] == str(doc.resolve())
    for app, path in [
        ("TextEdit", "link.txt"),
        ("Finder", ".."),
        ("Finder", "read.txt"),
        ("TextEdit", ".private.txt"),
        ("TextEdit", "x.py"),
        ("Unexpected", "."),
    ]:
        with pytest.raises(ToolError):
            tool.prepare(app, path)


async def test_settings_title_only_and_input_denied(monkeypatch):
    from yoke import mac_native

    def rpc(req):
        if req["op"] == "windows":
            return dict(pid=26, windows=[dict(window_id=8)])
        if req["op"] == "status":
            return dict(accessibility=True)
        assert req["op"] == "observe"
        return dict(
            pid=26,
            window_id=8,
            stamp="test",
            controls=[
                dict(role="AXWindow", label="Settings"),
                dict(role="AXStaticText", label="secret"),
            ],
        )

    monkeypatch.setattr(mac_native, "rpc", rpc)
    app = "System Settings"
    cfg = dict(native=True, enabled=True, apps=[app], title_only=[app])
    tools = {t.name: t for t in native_tools(cfg, True)}
    obs = tools["computer_window_observe"]
    with pytest.raises(ToolError):
        obs.prepare(app, 8, True)
    obs.prepare(app, 8, False)
    result = await obs.handler(app, 8, False)
    assert "Screenshots are disabled" in result["visibility"]
    assert "Screenshots forbidden for: System Settings" in obs.description
    assert "secret" not in str(result) and result["helper_permissions"]["accessibility"]
    with pytest.raises(ToolError, match="read-only"):
        tools["computer_window_act"].prepare(result["frame_id"], "key", 0, "return", 0, 0, 0, 0)


def test_disabling_plugin_revokes_previous_window_grants():
    grants = {("observe", "test"), "git status"}
    s = SimpleNamespace(
        cfg={"_grants": grants}, tools=native_tools(dict(native=True, enabled=True), False)
    )
    policy = Policy(s)
    policy.toggle_plugin("computer")
    assert grants == {"git status"}
