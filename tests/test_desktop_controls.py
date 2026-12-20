import tomllib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from yoke import desktop_commands as commands
from yoke.desktop_policy import DesktopPolicy
from yoke.tools import ToolError

APP = "org.demo.App"


def test_cli_persistence_scope(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(commands, "resolve", lambda name: APP)
    config = tmp_path / ".config/yoke/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('# keep\nprovider="local"\n')
    ui = SimpleNamespace(
        args=SimpleNamespace(config=None),
        session=SimpleNamespace(policy=SimpleNamespace(desktop=DesktopPolicy({}))),
        note=Mock(),
    )

    def cmd(line):
        commands.manage_desktop(ui, line.split(), 10)

    def restart():
        return DesktopPolicy(tomllib.loads(config.read_text()).get("computer", {}))

    d = ui.session.policy.desktop
    cmd("allow App control")
    assert d.covers({APP: "control"})
    d.end_turn()
    assert not d.covers({APP: "observe"})
    cmd("mode session")
    cmd("allow App observe")
    d.end_turn()
    assert d.covers({APP: "observe"})
    cmd("mode task")
    assert not d.covers({APP: "observe"})
    cmd("save App observe")
    assert "# keep" in config.read_text() and config.stat().st_mode & 0o077 == 0
    new = restart()
    assert not new.covers({APP: "observe"})
    new.mode = "auto"
    assert new.covers({APP: "observe"})
    with pytest.raises(ToolError):
        new.grant({APP: "control"})
    cmd("forget App")
    assert not restart().saved
    cmd("save App deny")
    assert APP in restart().denied
    cmd("forget App")
    assert not restart().denied
    ui.args.config = config
    with pytest.raises(ValueError):
        cmd("save App control")


def test_noninteractive_auto_does_not_grant_desktop():
    from yoke.desktop_access import decision

    d = DesktopPolicy({"approval": "auto", "apps": {APP: "control"}})
    session = SimpleNamespace(cfg={"_desktop_noninteractive": True}, policy=SimpleNamespace(desktop=d))
    with pytest.raises(ToolError, match="interactive"):
        decision(session, SimpleNamespace(name="desktop_launch"), {}, {"bundle_id": APP}, {})


def test_dynamic_replacement_must_match_fresh_readback():
    from yoke.desktop_review import DesktopChecks, DesktopReview

    checks = DesktopChecks(None)
    field = dict(role="AXTextArea", element_index=4, element_token="old:4")
    checks.elements = [field]
    target = dict(bundle_id=APP, pid=33, window_id=2)
    args = dict(value="demo66", element_token="old:4")
    with pytest.raises(ToolError):
        DesktopReview("id", dict(args, expect={"value": "demo6"}), target, checks)
    review = DesktopReview("id", args, target, checks)
    data = dict(structuredContent=dict(target, snapshot_id="fresh"))
    name = "mcp__computer-use__get_window_state"
    checks.elements = [dict(field, value="demo6")]
    assert not review.matches(name, target, data)
    checks.elements = [dict(field, value="demo66")]
    assert review.matches(name, target, data)
