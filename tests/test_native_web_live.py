"""Opt in to two ChatGPT web requests using the existing Yoke login."""
import os

import httpx
import pytest

from yoke.auth import Auth
from yoke.chatgpt import ChatGPT
from yoke.web import web_tools


@pytest.mark.skipif(os.getenv('YOKE_CHATGPT_WEB_TEST')!='1', reason='needs ChatGPT plan web access')
async def test_direct_search_and_verified_summary():
    async with httpx.AsyncClient(trust_env=False,timeout=90) as client:
        model = ChatGPT(Auth(),client)
        model.select(os.getenv('YOKE_MODEL','gpt-6.3-astra'))
        search, fetch = web_tools(dict(_hosted=model,fetch_hosts=['www.python.org']))
        row = await search.handler('site:www.python.org/downloads/release/python-3120 Python 3.12.0',5)
        url = 'https://www.python.org/downloads/release/python-3120/'
        hit = next(h for h in row['results'] if h['url']==url)
        result = await fetch.handler(hit['id'])
        assert result['url']==url and result['kind']=='model_summary'
        assert '3.12.0' in result['text'] and '2023' in result['text']
