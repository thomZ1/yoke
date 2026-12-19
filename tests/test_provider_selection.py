"""Selection, credential isolation and CLI management without a live account."""

import json
import os
from unittest.mock import AsyncMock, patch

import pytest

from yoke.cli import choose_provider, main, select_model
from yoke.core import ToolError
from yoke.local import SkillStore, local_tools


@pytest.mark.parametrize(
    "api,status,expected",
    [
        (False, {"logged_in": False}, "chatgpt"),
        (True, {"logged_in": False, "accounts": []}, "openai"),
        (True, {"logged_in": True}, "chatgpt"),
        (True, {"logged_in": False, "accounts": ["1"]}, "chatgpt"),
    ],
)
def test_no_implicit_billing_change(api, status, expected):
    assert choose_provider(None, api, status) == expected
    for name in ("chatgpt", "codex", "openai", "responses"):
        assert choose_provider(name, api, status) == ("openai" if name == "responses" else name)


async def test_account_catalog_priority():
    class Client:
        async def models(self):
            return [{"slug": "one"}, {"slug": "two"}]

        def select(self, slug, effort):
            self.picked = slug, effort

    client = Client()
    prefs = dict(model="two", model_reasoning_effort="high")
    await select_model(client, None, prefs, {})
    assert client.picked == ("two", "high")
    await select_model(client, "one", prefs, {})
    assert client.picked == ("one", None)
    await select_model(client, None, dict(model="private", model_reasoning_effort="high"), {})
    assert client.picked == ("one", None)
    with pytest.raises(ValueError):
        await select_model(client, "private", prefs, {})


def test_preference_only_no_codex_required(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    monkeypatch.delenv("YOKE_MODEL", raising=False)
    (tmp_path / "config.toml").write_text('model="custom"\n[mcp_servers.no]\ncommand="untrusted"')
    with patch("sys.argv", ["yoke", "doctor", "--provider", "chatgpt"]):
        assert main() == 0
    doctor = json.loads(capsys.readouterr().out)
    assert doctor["model"] == "custom" and not doctor["mcp"]
    with patch("sys.argv", ["yoke", "auth", "status"]):
        assert main() == 0
    assert not json.loads(capsys.readouterr().out)["logged_in"]
    assert not (tmp_path / ".config").exists()


async def test_credentials_not_readable_as_tool_input(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".codex"))
    read = local_tools(tmp_path, SkillStore([], pytest.fail))[0]
    for folder in (".config/yoke/chatgpt", ".codex"):
        directory = tmp_path / folder
        directory.mkdir(parents=True)
        path = directory / "auth.json"
        path.write_text("private")
        alias = tmp_path / directory.name
        alias = alias.with_name(alias.name + "-copy")
        os.link(path, alias)
        for candidate in (path, alias):
            with pytest.raises(ToolError, match="private"):
                await read.handler(path=str(candidate.relative_to(tmp_path)))


def test_auth_commands_do_not_launch_mcp(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = tmp_path / ".config/yoke"
    cfg.mkdir(parents=True)
    (cfg / "config.toml").write_text("not a config")
    with patch("yoke.cli.Auth") as constructor, patch("yoke.cli.build", side_effect=AssertionError):
        auth = constructor.return_value
        auth.status.return_value = {"logged_in": True, "plan_enabled": True}
        auth.login = AsyncMock()
        auth.logout = AsyncMock()
        with patch("sys.argv", ["yoke", "login", "--no-browser", "--account", "1"]):
            assert main() == 0
        auth.login.assert_awaited_once_with(open_browser=False, new=False, account="1")
        with patch("sys.argv", ["yoke", "auth", "logout"]):
            assert main() == 0
        auth.logout.assert_awaited_once()
        fake = AsyncMock()
        fake.models.return_value = [dict(slug="one", display_name="One", internal="sensitive")]
        capsys.readouterr()
        with patch("yoke.cli.connect_chatgpt", return_value=fake), patch("sys.argv", ["yoke", "models"]):
            assert main() == 2
            fake.models.assert_not_awaited()
            (cfg / "config.toml").write_text("")
            assert main() == 0
        assert json.loads(capsys.readouterr().out) == [dict(slug="one", display_name="One")]
