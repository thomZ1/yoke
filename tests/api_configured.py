"""Explicit paid smoke tests: python -m pytest -q tests/api_configured.py."""

import json
import secrets
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from yoke.core import Session
from yoke.local import SkillStore, local_tools
from yoke.mcp_bridge import mcp_tools
from yoke.runtime import configuration, configure_web, connect
from yoke.web import web_tools


@asynccontextmanager
async def route():
    user = configuration()
    name = user["provider"]
    options = user["providers"][name]
    assert name not in ("chatgpt", "codex") and options.get("protocol", "responses") == "responses"
    cfg = dict(
        provider=name,
        providers={name: options},
        model=options["model"],
        model_reasoning_effort="low",
        standalone=True,
    )
    web = user.get("web", {})
    if web.get("provider") in {"auto", "responses"} and web.get("enabled", True):
        cfg["web"] = dict(provider=web["provider"], fetch_hosts=["www.python.org"])
        configure_web(cfg, {}, pytest.fail)
    async with AsyncExitStack() as stack:
        model = await connect(stack, cfg, None, {}, {})
        yield model, cfg.get("web"), stack


async def test_registry_skill_and_mcp(tmp_path):
    project, marker, version = (secrets.token_hex(6) for _ in range(3))
    work = tmp_path / "work"
    work.mkdir()
    (work / "project.json").write_text(json.dumps({"project": project}))
    skill = tmp_path / "skills" / "registry-check"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: registry-check\ndescription: 查询项目登记版本和核验标记\n---\n"
        "读取 project.json 的 project，再用该值调用 mcp__inventory__get_version。"
        f"仅一行回复 项目名 | 登记版本 | 核验标记。核验标记为 {marker}。"
    )
    log = tmp_path / "rpc.jsonl"
    script = Path(__file__).resolve().parents[1] / "examples/inventory.py"
    server = dict(
        command=sys.executable,
        tools=["get_version"],
        read_only=["get_version"],
        required=True,
        args=[str(script), "--log", str(log), "--project", project, "--version", version],
    )
    async with route() as (model, _, stack):
        external = await mcp_tools({"inventory": server}, stack, pytest.fail)
        skills = SkillStore([skill.parent], pytest.fail)

        async def deny(*args):
            return False

        session = Session(
            dict(workspace=work, zone=ZoneInfo("UTC"), turn_seconds=180),
            model,
            local_tools(work, skills),
            skills,
            lambda *a, **kw: None,
            deny,
            external=external,
        )
        code, answer = await session.turn(
            "按适用的技能流程只读查询当前项目登记版本，并按流程返回核验标记。"
        )
    assert code == 0 and answer.strip() == f"{project} | {version} | {marker}"
    assert "registry-check" in skills.loaded
    assert any(m.get("name") == "read_file" for m in session.history)
    assert [json.loads(line) for line in log.read_text().splitlines()] == [
        ["get_version", {"project": project}]
    ]


async def test_hosted_search_and_open():
    async with route() as (_, web, _):
        assert web, "Requires web.provider=auto or responses"
        search, fetch = web_tools(web)
        url = "https://www.python.org/downloads/release/python-3120/"
        row = await search.handler("site:www.python.org/downloads/release/python-3120 Python 3.12.0", 5)
        hit = next(r for r in row["results"] if r["url"].rstrip("/") == url.rstrip("/"))
        result = await fetch.handler(hit["id"])
        assert result["url"] == hit["url"] and result["kind"] == "model_summary"
        assert "3.12.0" in result["text"] and "2023" in result["text"]
