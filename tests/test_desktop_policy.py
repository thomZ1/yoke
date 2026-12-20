import pytest

from yoke import desktop_policy as dp
from yoke.tools import ToolError

APP = "org.example.editor"
TARGET = dict(bundle_id=APP, pid=42, launched="abc", window_id=13)
FIELD = dict(element_token="s1:1", role="AXTextArea")
ARGS = dict(element_token="s1:1", value="abc")


def test_task_lifetime_and_window_binding():
    policy = dp.DesktopPolicy({})
    apps = {APP: "control", "org.example.reader": "observe"}
    assert policy.mode == "task"
    assert policy.decide("list_windows", {}, TARGET) == "ask"
    policy.grant(apps)
    assert policy.covers(apps)
    assert policy.decide("desktop_launch", {}, TARGET) == "allow"
    assert policy.decide("get_window_state", {}, TARGET) == "allow"
    assert policy.decide("set_value", ARGS, TARGET, FIELD) == "allow"
    for changed in ({"pid": 1}, {"window_id": 1}, {"launched": "new"}):
        assert policy.decide("get_window_state", {}, TARGET | changed) == "ask"
        assert policy.decide("set_value", ARGS, TARGET | changed, FIELD) == "ask"
    policy.edited(TARGET | {"window_id": 1})
    assert policy.decide("hotkey", {"keys": ["cmd", "s"]}, TARGET) == "ask"
    policy.edited(TARGET)
    assert policy.decide("hotkey", {"keys": ["cmd", "s"]}, TARGET) == "allow"
    policy.end_turn()
    assert not policy.windows and not policy.covers(apps)


def test_sensitive_and_unidentified_controls():
    policy = dp.DesktopPolicy({})
    policy.grant({APP: "control"})
    policy.decide("get_window_state", {}, TARGET)
    for element in (None, FIELD | {"element_token": "s1:2"}, FIELD | {"role": "AXButton"}):
        assert policy.decide("set_value", ARGS, TARGET, element) == "ask"
    assert policy.decide("click", {"x": 1, "y": 2}, TARGET) == "ask"
    assert policy.decide("set_value", ARGS, TARGET, FIELD | {"label": "密码"}) == "deny"
    assert policy.decide("hotkey", {"keys": ["cmd", "delete"]}, TARGET) == "ask"
    assert policy.decide("type_text", ARGS | {"text": "send\n", "literal": True}, TARGET, FIELD) == "ask"


def test_session_and_revoke():
    policy = dp.DesktopPolicy({"approval": "session"})
    policy.grant({APP: "observe"})
    policy.end_turn()
    assert policy.covers({APP: "observe"})
    assert not policy.covers({APP: "control"})
    assert policy.decide("get_window_state", {}, TARGET) == "allow"
    assert policy.decide("set_value", ARGS, TARGET, FIELD) == "deny"
    policy.revoke(APP)
    assert not policy.covers({APP: "observe"})
    policy.grant({APP: "navigate"})
    policy.decide("get_window_state", {}, TARGET)
    assert policy.decide("press_key", {"key": "left"}, TARGET) == "allow"
    assert policy.decide("press_key", {"key": "enter"}, TARGET) == "deny"
    policy.reset()
    assert not policy.grants


def test_denial_atomic_and_saved_rules():
    policy = dp.DesktopPolicy(
        {"approval": "auto", "apps": {APP: {"access": "observe", "approval": "always_allow"}}}
    )
    assert policy.covers({APP: "observe"})
    with pytest.raises(ToolError):
        policy.grant({APP: "control"})
    policy.remember(APP, "deny")
    for blocked in (
        APP,
        "com.apple.Terminal",
        "com.microsoft.VSCode",
        "com.apple.systempreferences",
        "com.apple.Safari",
    ):
        with pytest.raises(ToolError):
            policy.grant({"org.example.ok": "observe", blocked: "control"})
        assert not policy.grants
    assert policy.decide("list_windows", {}, TARGET) == "deny"
    policy.forget(APP)
    policy.remember(APP, "navigate")
    policy.reset()
    assert policy.covers({APP: "observe"})
    policy.mode = "task"
    assert not policy.covers({APP: "observe"})
    policy.mode = "always"
    policy.grant({APP: "observe"})
    assert policy.decide("get_window_state", {}, TARGET) == "ask"


def test_lock_and_budgets(tmp_path, monkeypatch):
    original = dp.os.open
    with monkeypatch.context() as patch:
        patch.setattr(dp.os, "open", lambda path, *a: original(tmp_path / "lock", *a))
        first = dp.DesktopPolicy({"max_actions": 1})
        second = dp.DesktopPolicy({"task_timeout_sec": 1})
        first.claim()
        with pytest.raises(ToolError, match="budget"):
            first.claim()
        with pytest.raises(ToolError, match="lock"):
            second.claim()
        first.end_turn()
        second.claim()
        patch.setattr(dp, "monotonic", lambda: second.start + 1)
        with pytest.raises(ToolError, match="budget"):
            second.claim()
        second.reset()
        assert second.count == 0


@pytest.mark.parametrize("role", ["AXTab", "AXScrollBar", "AXSplitter", "AXDisclosureTriangle"])
def test_navigation_click(role):
    policy = dp.DesktopPolicy({})
    policy.grant({APP: "navigate"})
    policy.decide("get_window_state", {}, TARGET)
    element = dict(role=role, element_token="s2:1")
    click = dict(element_token="s2:1")
    assert policy.decide("click", click, TARGET, element) == "allow"
    for other in (
        {"action": "open"},
        {"button": "right"},
        {"count": 2},
        {"x": 1},
        {"element_token": "s2:2"},
    ):
        assert policy.decide("click", click | other, TARGET, element) == "deny"
    assert policy.decide("click", click, TARGET, element | {"label": "发送"}) == "deny"


@pytest.mark.parametrize("apps", [[], {"com.apple.Terminal": "control"}, {APP: {"access": "invalid"}}])
def test_invalid_config(apps):
    with pytest.raises(ValueError):
        dp.DesktopPolicy({"apps": apps})
