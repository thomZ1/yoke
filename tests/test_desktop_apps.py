"""Metadata, grant resources and window isolation without opening the desktop."""

import plistlib
from types import SimpleNamespace

import jsonschema
import pytest

from yoke import desktop_apps, desktop_mcp, imports
from yoke.tools import Tool, ToolError


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop_apps, "_roots", lambda: [tmp_path])
    monkeypatch.setattr(desktop_apps.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))

    def put(name, identifier):
        d = tmp_path / (name + ".app") / "Contents"
        d.mkdir(parents=True)
        (d / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": identifier}))

    put("Test Pad", "org.demo.Pad")
    put("Reader", "org.demo.Reader")
    return put


async def test_exact_grants_and_no_launch_arguments(installed):
    search, request, launch = desktop_apps.app_tools()
    assert await search.handler(query="paD") == {
        "apps": [dict(name="Test Pad", bundle_id="org.demo.Pad")]
    }
    apps = [dict(app="Test Pad", access="control"), dict(app="org.demo.Reader", access="observe")]
    assert request.prepare(apps=apps) == {
        "apps": {"org.demo.Pad": "control", "org.demo.Reader": "observe"}
    }
    with pytest.raises(ToolError):
        request.prepare(apps=[apps[0], apps[0]])
    assert launch.prepare(app="reader") == {"bundle_id": "org.demo.Reader"}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"app": "Reader", "args": ["--fake"]}, launch.schema)
    with pytest.raises(ToolError):
        launch.prepare(app="../Reader")
    installed("Reader Copy", "org.demo.Reader")
    with pytest.raises(ToolError):
        desktop_apps.resolve("org.demo.Reader")


def test_unsigned_and_forged_config_rejected(installed, monkeypatch):
    assert not imports.dynamic_desktop({"mcp": {"computer-use": {"_dynamic": True}}})
    with pytest.raises(ToolError):
        desktop_apps.verify("org.demo.Pad", "/unrelated.app")
    monkeypatch.setattr(desktop_apps.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=1))
    with pytest.raises(ToolError):
        desktop_apps.resolve("Reader")


async def test_window_boundaries(monkeypatch):
    def target(apps, pid, window):
        return dict(pid=pid, bundle_id="org.demo.Pad", launched="today", window_id=window)

    monkeypatch.setattr(desktop_mcp, "_target", target)

    async def send(pid):
        rows = [dict(pid=pid, window_id=i, title=str(i)) for i in (123, 456)]
        return {"structuredContent": {"windows": rows}, "content": ["other window"]}

    scope = desktop_mcp.WindowScope(None, {"org.demo.Pad": 123})

    def restricted(name):
        return scope.restrict(
            name, Tool(name, name, {"properties": {"pid": {}, "window_id": {}}}, "input", send)
        )

    listing = restricted("list_windows")
    result = await listing.handler(pid=11)
    assert result["content"] == []
    assert result["structuredContent"]["windows"] == [dict(pid=11, window_id=123, title="123")]
    with pytest.raises(ToolError, match="outside"):
        restricted("get_window_state").prepare(pid=11, window_id=456)
