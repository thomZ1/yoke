"""Explicit opt-in only. The real model sees synthetic project data."""

import os
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from yoke.cli import responses
from yoke.core import Session
from yoke.local import SkillStore, local_tools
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
