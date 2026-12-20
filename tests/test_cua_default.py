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
    cfg, _ = configured('[mcp_servers.computer-use]\ncommand="/opt/custom"')
    assert cfg["mcp"]["computer-use"]["command"] == "/opt/custom"
    with pytest.raises(ValueError, match="--desktop"):
        configured(desktop="lab")
    monkeypatch.setattr(sys, "platform", "linux")
    assert not imports.desktop_mcp(configured()[0])


def test_isolated_home(configured, monkeypatch):
    monkeypatch.setattr("pwd.getpwuid", lambda uid: SimpleNamespace(pw_dir="/other/home"))
    assert not imports.desktop_mcp(configured()[0])


def test_dynamic_driver_and_window_scope(configured):
    cfg, _ = configured('[computer]\ndriver="cua"\nenabled=true\nwindows={"org.example.App"=42}')
    assert imports.dynamic_desktop(cfg)
    assert cfg["computer"]["enabled"]
    assert cfg["mcp"]["computer-use"]["windows"] == {"org.example.App": 42}
    with pytest.raises(ValueError, match="positive"):
        configured('[computer]\ndriver="cua"\nwindows={"org.example.App"=false}')


@pytest.mark.parametrize(
    "options",
    [
        'app="TextEdit"',
        "enabled=true",
        "native=true",
        "local_apps=true",
        'driver="ax"',
        'driver="cua"\nlocal_apps=true',
        'enabled="false"',
        'allowed_apps=["org.example.Pad"]',
    ],
)
def test_legacy_access_never_converts_to_dynamic_grant(configured, options):
    with pytest.raises(ValueError, match='driver="cua"'):
        configured("[computer]\n" + options)


def test_legacy_profile_requires_migration_even_when_dormant(configured):
    with pytest.raises(ValueError, match="--desktop"):
        configured('[desktop.lab]\napp="DraftPad"')


@pytest.mark.parametrize("change", ["symlink", "non_executable"])
def test_untrusted_driver_path_unavailable(configured, monkeypatch, change):
    driver = imports._DRIVER
    if change == "symlink":
        link = driver.with_name("link")
        link.symlink_to(driver)
        monkeypatch.setattr(imports, "_DRIVER", link)
    else:
        driver.chmod(0o600)
    assert not imports.desktop_mcp(configured()[0])


def test_explicit_file_needs_driver_choice(configured, tmp_path):
    config = tmp_path / ".config/yoke/config.toml"
    assert not imports.desktop_mcp(configured(config=config)[0])
    assert imports.dynamic_desktop(configured('[computer]\ndriver="cua"', config=config)[0])
