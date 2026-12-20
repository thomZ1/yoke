"""Provider selection and settings are resolved without account or network access."""

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from yoke.cli import main
from yoke.config import configuration, route_config
from yoke.runtime import configure


def options(tmp_path, **kwargs):
    return SimpleNamespace(
        workspace=tmp_path,
        config=tmp_path / "route.toml",
        timezone="UTC",
        skill=None,
        desktop=None,
        provider=None,
        model=None,
        effort=None,
        **kwargs,
    )


@pytest.mark.parametrize(
    "text,field",
    [
        ("providers = []", "providers"),
        ("[providers]\nalpha = false", "providers.alpha"),
        ('provider = ""', "provider"),
        ('[web]\nenabled = "false"', "web.enabled"),
        ("mcp = []", "mcp"),
        ('[mcp_servers.alpha]\nrequired = "false"\ncommand = "demo"', "required"),
    ],
)
def test_malformed_routes_fail_before_discovery(tmp_path, text, field):
    args = options(tmp_path)
    args.config.write_text(text)
    with pytest.raises(ValueError, match=field):
        route_config(args)


def test_explicit_file_and_saved_route_one_read(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("YOKE_MODEL", "from-env")
    args = options(tmp_path, mode="plan", sandbox="strict")
    default = tmp_path / ".config/yoke/config.toml"
    default.parent.mkdir(parents=True)
    default.write_text("invalid")
    args.config.write_text("""standalone=true
default_provider="beta"
provider="alpha"
[providers.alpha]
model="from-file"
model_reasoning_effort="high"
[providers.beta]
model="second"
[terminal]
mode="build"
sandbox="workspace"
""")
    saved = dict(standalone=True, provider="alpha", model="from-saved", effort="medium")
    args.effort = "low"
    with patch("yoke.config.configuration", wraps=configuration) as load:
        cfg, _, _ = configure(args, None, pytest.fail, saved_route=saved)
        load.assert_called_once_with(args.config)
    assert (cfg["provider"], cfg["model"], cfg["model_reasoning_effort"]) == (
        "alpha",
        "from-saved",
        "low",
    )
    assert cfg["terminal"] == {"mode": "plan", "sandbox": "strict"}
    args.provider, args.model = "beta", "manual"
    cfg, _, _ = configure(args, None, pytest.fail, saved_route=saved)
    assert (cfg["provider"], cfg["model"]) == ("beta", "manual")


def test_explicit_config_chat_shortcut(tmp_path, monkeypatch):
    path = tmp_path / "custom.toml"
    launch = AsyncMock(return_value=0)
    monkeypatch.setattr("yoke.cli.start", launch)
    monkeypatch.setattr(sys, "argv", ["yoke", "--config", str(path), "--standalone"])
    assert main() == 0
    args = launch.await_args.args[0]
    assert (args.command, args.config, args.standalone) == ("chat", path, True)
