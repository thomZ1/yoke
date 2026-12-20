"""The signed app is a narrow RPC boundary. No real desktop input in regression tests."""

import json
from types import SimpleNamespace

import pytest

from yoke import mac_native as native
from yoke.tools import ToolError


@pytest.fixture
def lab(monkeypatch):
    calls = []

    def fake(req):
        calls.append(req)
        if req["op"] == "windows":
            return dict(pid=44, windows=[dict(window_id=5)])
        if req["op"] == "observe":
            return dict(
                pid=44, window_id=5, stamp="computed", controls=[dict(ref=3, press=True, label="Run")]
            )
        if req["op"] == "act":
            assert req["pid"] == 44 and req["stamp"] == "computed" and req["window_id"] == 5
            return dict(submitted=True, window_open=True)
        raise AssertionError(req)

    monkeypatch.setattr(native, "rpc", fake)
    config = dict(enabled=True, native=True, apps=["Calculator", "/Applications/Test App.app"])
    tools = {t.name: t for t in native.native_tools(config, False)}
    return calls, tools["computer_window_observe"], tools["computer_window_act"]


async def test_preflight_and_single_use(lab):
    calls, obs, act = lab
    for args in [("TextEdit", 5, False), ("Calculator", 5, True)]:
        with pytest.raises(ToolError):
            obs.prepare(*args)
    assert calls == []
    with pytest.raises(ToolError, match="approval"):
        await obs.handler("Calculator", 5, False)
    target = json.loads(obs.prepare("Test App", 5, False))
    assert target["pid"] == 44 and target["path"] == "/Applications/Test App.app"
    result = await obs.handler("Test App", 5, False)
    args = dict(frame_id=result["frame_id"], action="press", ref=3, text="", x=0, y=0, end_x=0, end_y=0)
    for invalid in [
        dict(action="click"),
        dict(ref=4),
        dict(action="fill"),
        dict(action="type", text="hello"),
    ]:
        with pytest.raises(ToolError):
            act.prepare(**(args | invalid))
    assert "Run" in act.prepare(**args)
    assert (await act.handler(**args))["submitted"]
    with pytest.raises(ToolError, match="Observe"):
        await act.handler(**args)
    assert [c["op"] for c in calls] == ["windows", "observe", "act"]


async def test_expired_or_replaced_window(lab, monkeypatch):
    calls, obs, act = lab
    with pytest.raises(ToolError):
        obs.prepare("Calculator", 4, False)
    obs.prepare("Calculator", 5, False)
    data = await obs.handler("Calculator", 5, False)
    monkeypatch.setattr(native, "time", SimpleNamespace(monotonic=lambda: float("inf")))
    with pytest.raises(ToolError, match="Observe"):
        act.prepare(data["frame_id"], "press", 3, "", 0, 0, 0, 0)
    assert not any(c["op"] == "act" for c in calls)


@pytest.mark.parametrize("name", ["Terminal", "../Test.app", "/Applications/../Test.app"])
def test_untrusted_path(name):
    with pytest.raises(ValueError):
        native.native_tools(dict(native=True, enabled=True, apps=[name]), False)


def test_early_helper_exit_never_replays_input(tmp_path, monkeypatch):
    pair = tmp_path / "token"
    pair.touch(mode=0o600)
    pair.write_text("dummy")
    monkeypatch.setattr(native, "APP", tmp_path)
    monkeypatch.setattr(native, "_PAIR", pair)
    count = []

    def completed(cmd, **kwargs):
        count.append(1)
        dest = native.Path(cmd[cmd.index("--stdout") + 1])
        dest.write_text('{"submitted":true}')
        return SimpleNamespace(returncode=1, stderr=b"kevent() failed: No such process")

    monkeypatch.setattr(native.subprocess, "run", completed)
    assert native.rpc({"op": "act"}) == {"submitted": True}
    assert count == [1]


@pytest.mark.parametrize(
    "mode", ["success", "wrong_window", "visual_changed", "closed", "fail", "revoked"]
)
async def test_post_observation_scope_and_no_input_retry(lab, monkeypatch, mode):
    calls, _, _ = lab
    grants = set()
    tools = {t.name: t for t in native.native_tools(dict(native=True, enabled=True), True, grants)}
    observe = tools["computer_window_observe"]
    act = tools["computer_window_act"]
    key = observe.prepare("Calculator", 5, False)
    original = await observe.handler("Calculator", 5, False)
    if mode in ("wrong_window", "visual_changed"):
        data = json.loads(key)
        data.update({"window_id": 7} if mode == "wrong_window" else {"visual": True})
        key = json.dumps(data, ensure_ascii=False, sort_keys=True)
    grants.add(("observe", key))
    first = native.rpc

    def fake(req):
        value = first(req)
        if req["op"] == "act" and mode == "closed":
            return dict(submitted=True, window_open=False)
        if req["op"] == "observe":
            if mode == "fail":
                raise ToolError("stale_frame", "changed")
            if mode == "revoked":
                grants.clear()
        return value

    monkeypatch.setattr(native, "rpc", fake)
    args = dict(
        frame_id=original["frame_id"], action="press", ref=3, text="", x=0, y=0, end_x=0, end_y=0
    )
    out = await act.handler(**args)
    assert out["submitted"]
    if mode == "success":
        assert out["frame_id"] != args["frame_id"] and out["controls"]
        act.prepare(**(args | dict(frame_id=out["frame_id"])))
    else:
        assert "frame_id" not in out and "controls" not in out
    with pytest.raises(ToolError):
        await act.handler(**args)
    assert [c["op"] for c in calls].count("act") == 1
    assert [c["op"] for c in calls].count("observe") == 1 + int(
        mode in ("success", "revoked")
    ) + 2 * int(mode == "fail")


async def test_permissions_without_settings_window(monkeypatch):
    def fake(req):
        if req["op"] == "status":
            return dict(accessibility=True, post_event=False, screen_capture=True)
        if req["op"] == "apps":
            return dict(running=[])
        raise ToolError("stale_frame", "missing process")

    monkeypatch.setattr(native, "rpc", fake)
    config = dict(enabled=True, native=True, apps=["System Settings"])
    tools = {t.name: t for t in native.native_tools(config, False)}
    result = await tools["computer_apps"].handler()
    assert result["helper_permissions"]["post_event"] is False
    assert result["apps"] == [dict(name="System Settings", running=False)]
    with pytest.raises(ToolError, match="Do not repeat") as failure:
        await tools["computer_windows"].handler("System Settings")
    assert failure.value.code == "app_unavailable"


@pytest.mark.parametrize("action,restore", [("key", True), ("type", True), ("press", False)])
async def test_bound_focus_recovery_is_part_of_one_approved_action(lab, action, restore):
    calls, obs, act = lab
    obs.prepare("Calculator", 5, False)
    view = await obs.handler("Calculator", 5, False)
    args = dict(
        frame_id=view["frame_id"],
        action=action,
        ref=0 if restore else 3,
        text="return",
        x=0,
        y=0,
        end_x=0,
        end_y=0,
    )
    assert ("restore foreground" in act.prepare(**args)) == restore
    assert (await act.handler(**args))["submitted"]
    assert calls[-1]["restore"] == restore
    assert calls[-1]["window_id"] == 5
    assert [c["op"] for c in calls] == ["windows", "observe", "act"]


async def test_focus_loss_never_replays_a_key(lab, monkeypatch):
    calls, obs, act = lab
    obs.prepare("Calculator", 5, False)
    view = await obs.handler("Calculator", 5, False)

    def fail(req):
        calls.append(req)
        raise ToolError("stale_frame", "window changed")

    monkeypatch.setattr(native, "rpc", fail)
    for _ in range(2):
        with pytest.raises(ToolError) as err:
            await act.handler(
                frame_id=view["frame_id"], action="key", ref=0, text="cmd+s", x=0, y=0, end_x=0, end_y=0
            )
        assert err.value.code == "stale_frame"
    assert [c["op"] for c in calls].count("act") == 1


async def test_transient_read_retries_only_same_window(lab, monkeypatch):
    _, observe, _ = lab
    observe.prepare("Calculator", 5, False)
    original = native.rpc
    reads = []

    def disappear_once(req):
        reads.append(dict(req))
        if len(reads) == 1:
            raise ToolError("stale_frame", "temporarily not visible")
        return original(req)

    monkeypatch.setattr(native, "rpc", disappear_once)
    result = await observe.handler("Calculator", 5, False)
    assert result["window_id"] == 5
    assert len(reads) == 2 and reads[0] == reads[1]
    assert reads[0]["op"] == "observe"
