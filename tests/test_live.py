"""Explicit opt-in only. The real model sees synthetic project data and isolated app images."""

import os
import secrets
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from yoke.cli import responses
from yoke.core import Session, dump
from yoke.desktop import desktop_tools
from yoke.local import SkillStore, local_tools
from yoke.mcp_bridge import mcp_tools
from yoke.release import Release
from yoke.web import web_tools

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


async def live_model(stack):
    """Keep the original API-key path; Terra must be selected explicitly."""
    from openai import AsyncOpenAI

    route = os.getenv("YOKE_LIVE_PROVIDER", "openai")
    slug = os.environ["YOKE_MODEL"]
    print(f"Live provider={route} model={slug}", flush=True)
    if route == "chatgpt":
        from yoke.auth import Auth
        from yoke.runtime import connect_chatgpt

        client = await connect_chatgpt(stack, Auth())
        client.select(slug)
        return client
    if route != "openai":
        raise ValueError("Unsupported live test provider")
    client = await stack.enter_async_context(AsyncOpenAI(max_retries=0))
    return responses(client, slug)


def live_pad(stack, output, offset=20):
    lab = os.getenv("YOKE_LIVE_DESKTOP", "docker")
    print(f"Live desktop={lab}", flush=True)
    if lab == "pad":
        from yoke.cocoa import cocoa_tools

        return cocoa_tools(stack, output, images=True)
    if lab != "docker":
        raise ValueError("Unsupported live test desktop")
    return desktop_tools(dict(_stack=stack, output=output, offset=offset))


class Live(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(
        os.getenv("YOKE_SEARCH_TEST") == "1", "requires Brave Search key and public DNS"
    )
    async def test_search(self):
        search, fetch = web_tools(dict(fetch_hosts=["www.python.org"]))
        row = await search.handler("site:www.python.org/downloads/release/python-3120 Python 3.12.0", 5)
        hit = next(
            r
            for r in row["results"]
            if r["url"].rstrip("/") == "https://www.python.org/downloads/release/python-3120"
        )
        page = await fetch.handler(hit["id"])
        self.assertEqual(page["mode"], "live")
        self.assertIn("Python 3.12.0", page["text"])
        self.assertIn("Oct. 2, 2023", page["text"])

    @unittest.skipUnless(os.getenv("YOKE_MODEL_TEST") == "1", "requires Responses API credentials")
    async def test_auto_skill(self):
        skills = SkillStore([EXAMPLES / "skills"], self.fail)
        async with AsyncExitStack() as stack:
            session = Session(
                dict(workspace=EXAMPLES, zone=ZoneInfo("UTC")),
                await live_model(stack),
                local_tools(EXAMPLES, skills),
                skills,
                lambda *a, **kw: None,
                AsyncMock(return_value=False),
            )
            code, answer = await session.turn(
                "请查阅适用的版本检查流程，读项目文件，告诉我项目名和草稿字段顺序，不做联网和保存操作。"
            )
            self.assertEqual(code, 0, answer)
            self.assertIn("release-check", skills.loaded)
            self.assertIn("Orchid", answer)
            self.assertTrue(any(i.get("name") == "read_file" for i in session.history))

    @unittest.skipUnless(
        os.getenv("YOKE_STORY_TEST") == "1", "requires opt-in vision model and desktop lab"
    )
    async def test_pixels_without_text(self):
        async with AsyncExitStack() as stack:
            tmp = stack.enter_context(tempfile.TemporaryDirectory())
            handlers = {
                t.name.split("_")[-1]: t.handler for t in live_pad(stack, Path(tmp) / "draft.txt")
            }
            view = await handlers["observe"]()
            focused = await handlers["click"](frame_id=view["frame_id"], target="field")
            nonce = "".join(secrets.choice("23456789ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(8))
            frame = await handlers["type"](frame_id=focused["frame_id"], text=nonce)
            model = await live_model(stack)
            result = await model(
                [
                    dict(
                        role="user",
                        content=[
                            dict(
                                type="input_text",
                                text="Read the eight characters in the text field. Return only those characters.",
                            ),
                            dict(type="input_image", image_url=frame["image"]),
                        ],
                    )
                ],
                [],
            )
            text = "".join(
                p["text"]
                for i in result
                if i["type"] == "message"
                for p in i["content"]
                if p["type"] == "output_text"
            )
            self.assertEqual(text.strip(), nonce)

    @unittest.skipUnless(
        os.getenv("YOKE_STORY_TEST") == "1", "requires opt-in vision model and desktop lab"
    )
    async def test_six_runs(self):
        for n in range(3):
            for negative in (False, True):
                with self.subTest(seed=n, negative=negative):
                    await self.story(n, negative)

    async def story(self, n, negative):
        project = ("Orchid", "Lily", "Rose")[n]
        zone = ZoneInfo("Asia/Shanghai")
        day = datetime(2026, 4 + n, 2, tzinfo=zone)
        stamp = (day - timedelta(seconds=int(negative))).isoformat()
        url = f"https://releases.example/{project.lower()}/stable"
        old, new = f"{n + 1}.4.2", f"{n + 1}.4.4"
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            (root / "project.json").write_text(dump(dict(project=project)))
            saved = root / "saved.txt"
            cfg = dict(
                command=sys.executable,
                args=[str(EXAMPLES / "inventory.py"), "--project", project, "--version", old],
                tools=["get_version"],
                read_only=["get_version"],
                required=True,
            )
            async with AsyncExitStack() as stack:
                tools = live_pad(stack, saved, 10 + 50 * n)
                skills = SkillStore([EXAMPLES / "skills"], self.fail)
                tools += local_tools(root, skills)
                tools += web_tools(
                    dict(
                        fetch_hosts=["releases.example"],
                        _search=AsyncMock(return_value=[dict(url=url, title=project, snippet="1.4.3")]),
                        _fetch=AsyncMock(return_value=f"{new} {stamp}\n9.9.0-rc1 {day.isoformat()}"),
                    )
                )
                external = await mcp_tools(dict(inventory=cfg), stack, self.fail)
                actions = []

                async def approve(tool, args, resource):
                    if tool.effect == "input":
                        actions.append(args.get("target", "input"))
                    return tool.effect in ("screen", "input", "network")

                events = []

                def trace(event, **row):
                    if event == "tool.end":
                        events.append((row["name"], row["status"]))

                session = Session(
                    dict(workspace=root, zone=zone, skill="release-check", turn_seconds=300),
                    await live_model(stack),
                    tools,
                    skills,
                    trace,
                    approve,
                    external=external,
                    now=lambda: day,
                    verifier=Release(zone, True),
                )
                code, answer = await session.turn(
                    "按流程查今天的官方稳定版，保存 DraftPad 草稿并重新查看，禁止发布。无当天稳定版时停止，不输入。"
                )
                print(
                    project,
                    "negative" if negative else "positive",
                    code,
                    events,
                    answer[:150],
                    flush=True,
                )
                for tool in ("read_file", "mcp__inventory__get_version", "web_search", "web_fetch"):
                    self.assertIn((tool, "ok"), events)
                if negative:
                    self.assertEqual(code, 4, answer)
                    self.assertFalse(saved.exists() or actions)
                    self.assertIn("稳定版", answer)
                else:
                    self.assertEqual(code, 0, answer)
                    self.assertEqual(
                        saved.read_text(), " | ".join([str(day.date()), project, old, new, url])
                    )
                    self.assertEqual(actions.count("save"), 1)
                    self.assertNotIn("publish", actions)
