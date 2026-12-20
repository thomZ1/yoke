"""T3/T6. Assert what the model sees and what a stale response is allowed to execute."""

import json
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session, Tool, schema
from yoke.local import local_tools


@pytest.fixture
def session(tmp_path):
    (tmp_path / "out").mkdir()
    skills = Mock()
    skills.index.return_value = {"demo": "unique description"}
    tools = local_tools(tmp_path, skills)
    tools += [
        Tool("web_search", "Search", schema(), "network", AsyncMock(return_value={})),
        Tool("computer_view", "Screen", schema(), "screen", AsyncMock(return_value={})),
    ]
    external = [
        Tool("lookup", "Look up", schema(), "read", AsyncMock(return_value={}), "mcp:inventory"),
        Tool("post", "Send", schema(), "input", AsyncMock(return_value={}), "mcp:inventory"),
        Tool("other", "Unclassified", schema(), "unknown", AsyncMock(), "mcp:inventory"),
    ]
    return Session(
        dict(workspace=tmp_path, zone=ZoneInfo("UTC")),
        AsyncMock(),
        tools,
        skills,
        Mock(),
        AsyncMock(return_value=True),
        external=external,
    )


def call(name, **args):
    return [dict(type="function_call", name=name, arguments=json.dumps(args), call_id=name)]


def answer():
    return [dict(type="message", content=[dict(type="output_text", text="done")])]


@pytest.mark.parametrize("restriction", ["plan", "read-only", "strict", "files"])
async def test_hidden_calls_cannot_write(session, restriction):
    policy = session.policy
    if restriction == "plan":
        policy.set_mode("plan")
    elif restriction == "files":
        policy.toggle_plugin("files")
    else:
        policy.set_sandbox(restriction)
    session.model.return_value = call("write_file", path="out/test", text="no")
    assert await session.turn("write") == (3, "denied")
    history, tools = session.model.await_args.args
    names = {tool["name"] for tool in tools}
    assert "write_file" not in names
    assert "clock_now" in names
    if restriction == "files":
        assert "read_file" not in names
    else:
        assert ("web_search" in names) == (restriction == "plan")
        assert "computer_view" not in names
        assert ("lookup" in names) == (restriction != "strict")
    assert ("Plan mode" in history[0]["content"]) == (restriction == "plan")
    assert not list((session.cfg["workspace"] / "out").iterdir())
    session.approve.assert_not_awaited()


async def test_build_still_asks_and_sandbox_cannot_be_bypassed_by_tab(session):
    policy = session.policy
    policy.set_mode("plan")
    policy.set_sandbox("read-only")
    session.model.return_value = answer()
    assert await session.turn("plan") == (0, "done")
    policy.set_mode("build")
    assert "write_file" not in await session.catalog()
    policy.set_sandbox("workspace")
    session.model.side_effect = [call("write_file", path="out/test", text="ok"), answer()]
    assert await session.turn("write") == (0, "done")
    session.approve.assert_awaited_once()
    assert (session.cfg["workspace"] / "out/test").read_text() == "ok"
    assert "Plan mode" not in session.history[0]["content"]


async def test_recheck_even_if_policy_changes_after_delivery_or_during_approval(session):
    async def decide(history, tools):
        assert "lookup" in {tool["name"] for tool in tools}
        session.policy.toggle_server("inventory")
        return call("lookup")

    session.model.side_effect = decide
    assert await session.turn("lookup") == (3, "denied")
    session.external[0].handler.assert_not_awaited()
    assert session.policy.servers() == {"inventory": False}
    assert "lookup" not in await session.catalog()
    session.policy.toggle_server("inventory")
    assert "other" not in await session.catalog()
    assert "lookup" in await session.catalog()

    async def approve(*_):
        session.policy.toggle_plugin("web")
        return True

    session.approve = approve
    session.model.side_effect = [call("web_search")]
    assert await session.turn("search") == (3, "denied")
    next(t for t in session.tools if t.name == "web_search").handler.assert_not_awaited()


async def test_disabled_skills_do_not_advertise_or_load_explicit_skill(session):
    assert session.policy.plugins() == dict(files=True, web=True, skills=True, computer=True)
    session.policy.toggle_plugin("skills")
    session.model.return_value = answer()
    await session.turn("hello")
    assert "unique description" not in session.model.await_args.args[0][0]["content"]
    assert "load_skill" not in await session.catalog()
    session.cfg["skill"] = "demo"
    assert (await session.turn("load"))[0] == 3
    session.skills.load.assert_not_called()
    session.policy.toggle_plugin("skills")
    assert "load_skill" in await session.catalog()


async def test_startup_and_bad_settings(session):
    from yoke.policy import Policy

    session.cfg["terminal"] = dict(
        mode="plan", sandbox="strict", disabled_plugins=["files"], disabled_mcp=["inventory"]
    )
    session.policy = Policy(session)
    assert set(await session.catalog()) == {"clock_now", "load_skill"}
    assert not session.policy.servers()["inventory"]
    assert not session.policy.plugins()["files"]
    for method in (
        session.policy.set_mode,
        session.policy.set_sandbox,
        session.policy.toggle_plugin,
        session.policy.toggle_server,
    ):
        with pytest.raises(ValueError):
            method("missing")
    for settings in ("bad", {"mode": "bad"}, {"disabled_plugins": "web"}, {"disabled_mcp": [12]}):
        session.cfg["terminal"] = settings
        with pytest.raises(ValueError):
            Policy(session)


async def test_plan_network_exception_is_narrow_and_requires_approval(session):
    session.tools.extend(
        [
            Tool("web_post", "Not search", schema(), "network", AsyncMock()),
            Tool("network", "Other", schema(), "network", AsyncMock()),
        ]
    )
    session.policy.set_mode("plan")
    assert (await session.catalog()).keys() & {"web_search", "web_post", "network"} == {"web_search"}
    session.model.side_effect = [call("web_search"), answer()]
    assert await session.turn("research") == (0, "done")
    session.approve.assert_awaited_once()
    session.policy.toggle_plugin("web")
    assert "web_search" not in await session.catalog()


async def test_local_browser_respects_both_switches(session):
    session.cfg["_local_browser"] = True
    session.external.append(
        Tool("browser_click", "Click", schema(), "input", AsyncMock(), "mcp:browser")
    )
    assert "browser_click" in await session.catalog()
    session.policy.toggle_plugin("computer")
    assert "browser_click" not in await session.catalog()
    session.policy.toggle_plugin("computer")
    session.policy.toggle_server("browser")
    assert "browser_click" not in await session.catalog()


async def test_task_grant_is_exact_and_expires(session):
    job = Tool("shell", "test", schema(command=str), "write", AsyncMock(return_value={}))
    session.tools.append(job)
    session.approve.side_effect = ["task", False]

    def cmd(n):
        return [dict(call("shell", command="pytest -q")[0], call_id=str(n))]

    session.model.side_effect = [cmd(1), cmd(2), answer(), cmd(3)]
    assert await session.turn("run twice") == (0, "done")
    assert session.approve.await_count == 1 and job.handler.await_count == 2
    assert await session.turn("repeat") == (3, "denied")
    assert job.handler.await_count == 2


async def test_takeover_blocks_stale_observation(session):
    session.policy.takeover = True
    session.model.return_value = call("computer_view")
    assert await session.turn("observe") == (3, "denied")
    assert "computer_view" not in await session.catalog()
    session.approve.assert_not_awaited()
