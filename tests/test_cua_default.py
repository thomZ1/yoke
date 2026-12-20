"""Default macOS desktop policy, without starting a driver."""

import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from yoke import imports
from yoke.runtime import configure


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    pwd = pytest.importorskip("pwd")
    monkeypatch.setattr(pwd, "getpwuid", lambda uid: SimpleNamespace(pw_dir=str(tmp_path)))
    monkeypatch.setattr(sys, "platform", "darwin")
    driver = tmp_path.resolve() / "driver"
    driver.touch(mode=0o700)
    monkeypatch.setattr(imports, "_DRIVER", driver)
    monkeypatch.setattr("importlib.util.find_spec", lambda name: True)
    cfg = tmp_path / ".config/yoke/config.toml"
    cfg.parent.mkdir(parents=True)

    def load(text="", **options):
        cfg.write_text(text)
        args = SimpleNamespace(
            command="chat",
            config=None,
            standalone=True,
            provider="local",
            workspace=tmp_path,
            desktop=None,
            model="test",
            skill=None,
            timezone="UTC",
        )
        warnings = []
        vars(args).update(options)
        return configure(args, None, warnings.append)[0], warnings

    return load


def test_scoped_default(configured):
    cfg, warnings = configured()
    assert not warnings
    server = cfg["mcp"]["computer-use"]
    spec = tomllib.loads(Path("examples/cua.toml").read_text())["mcp_servers"]["computer-use"]
    assert server["args"] == spec["args"]
    assert imports.dynamic_desktop(cfg) and "_apps" not in server
    assert server["tools"] == spec["enabled_tools"] + [
        "scroll",
        "drag",
        "invoke_menu",
        "clipboard_read",
        "clipboard_write",
    ]
    assert "computer" not in cfg and not server.get("required")


def test_absent_driver_does_not_borrow_permissions(configured, monkeypatch):
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    cfg, warnings = configured()
    assert not imports.desktop_mcp(cfg) and warnings
    monkeypatch.setattr(imports, "_DRIVER", imports._DRIVER.with_name("not-installed"))
    cfg, warnings = configured()
    assert not imports.desktop_mcp(cfg) and not warnings and "computer" not in cfg


def test_preserve_disabled_explicit_and_other_platforms(configured, monkeypatch):
    for text in ("[computer]\nenabled=false", "[mcp_servers.computer-use]\nenabled=false"):
        assert not imports.desktop_mcp(configured(text)[0])
    legacy, warnings = configured("[computer]\nenabled=true\nnative=true")
    assert not legacy["computer"]["enabled"] and not imports.desktop_mcp(legacy) and warnings
    cfg, _ = configured('[mcp_servers.computer-use]\ncommand="/opt/custom"')
    assert cfg["mcp"]["computer-use"]["command"] == "/opt/custom"
    assert not imports.desktop_mcp(configured(desktop="lab")[0])
    monkeypatch.setattr(sys, "platform", "linux")
    assert not imports.desktop_mcp(configured()[0])


def test_isolated_home(configured, monkeypatch):
    monkeypatch.setattr("pwd.getpwuid", lambda uid: SimpleNamespace(pw_dir="/other/home"))
    assert not imports.desktop_mcp(configured()[0])


def test_dynamic_driver_and_window_scope(configured):
    cfg, _ = configured('[computer]\ndriver="cua"\nenabled=true\nwindows={"org.example.App"=42}')
    assert imports.dynamic_desktop(cfg)
    assert not cfg["computer"].get("enabled")
    assert cfg["mcp"]["computer-use"]["windows"] == {"org.example.App": 42}
    with pytest.raises(ValueError, match="positive"):
        configured('[computer]\ndriver="cua"\nwindows={"org.example.App"=false}')
