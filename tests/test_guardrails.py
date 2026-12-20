import json
import os
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

from yoke.cli import Events
from yoke.core import Session, Tool, ToolError, schema
from yoke.local import SkillStore
from yoke.web import request, web_tools


class Guardrails(unittest.IsolatedAsyncioTestCase):
    async def test_h21(self):
        for rows in ([], [{'title':'bad','url':'https://host.test/page'}]):
            search, fetch = web_tools(dict(fetch_hosts=['host.test'],_search=AsyncMock(return_value=rows),
                                           _fetch=AsyncMock(return_value='No date<script>secret</script>')))
            found = await search.handler('query',1)
            self.assertEqual(len(found['results']),len(rows))
            if rows:
                page = await fetch.handler(found['results'][0]['id'])
                self.assertEqual(page['text'],'No date')
            with self.assertRaises(ToolError):
                await fetch.handler('invented')
        with patch.dict('os.environ', {},clear=True):
            with self.assertRaisesRegex(ToolError,'credentials'):
                await web_tools({})[0].handler('test',1)

    async def test_h22(self):
        for url in ['http://a.test/x','https://evil.test/x','https://a.test:8000/x']:
            mock = AsyncMock()
            search, fetch = web_tools(dict(fetch_hosts=['a.test'],_fetch=mock,
                _search=AsyncMock(return_value=[dict(title='test',url=url)])))
            rid = (await search.handler('q',1))['results'][0]['id']
            with self.assertRaises(ToolError):
                await fetch.handler(rid)
            mock.assert_not_called()
        for ip in ('127.0.0.1','::1','10.1.1.1','169.254.0.1'):
            with patch('socket.getaddrinfo',return_value=[(0,0,0,'',(ip,443))]), patch('socket.create_connection') as conn:
                with self.assertRaises(ToolError):
                    request('https://a.test')
                conn.assert_not_called()

    def test_h21_h22_pinned_no_redirect(self):
        for status in (302,429):
            with patch('socket.getaddrinfo',return_value=[(0,0,0,'',('8.8.8.8',443))]), \
                 patch('socket.create_connection') as conn, patch('ssl.create_default_context'), \
                 patch('http.client.HTTPSConnection') as https:
                https.return_value.getresponse.return_value.status = status
                with self.assertRaises(ToolError) as exc:
                    request('https://example.com')
                conn.assert_called_once_with(('8.8.8.8',443),timeout=10)
                self.assertEqual(exc.exception.code, f'http_{status}')

    def test_h28_restart(self):
        with tempfile.TemporaryDirectory() as home, patch('pathlib.Path.home',return_value=Path(home)):
            events = Events(False)
            events('tool.start',call_id='1',effect='write')
            with patch('yoke.events.warn') as warn:
                Events(False)
                warn.assert_called_once()
                events('tool.end',call_id='1',status='ok')
                Events(False)
                warn.assert_called_once()

    def test_h28_process_crash(self):
        with tempfile.TemporaryDirectory() as home:
            env = dict(PATH=os.defpath, HOME=home)
            snippet = """import os
from yoke.cli import Events
emit = Events(False)
emit('turn.start')
emit('tool.start',call_id='c',effect='input',name='desktop_click')
os._exit(17)
"""
            first = subprocess.run([sys.executable,'-c',snippet], env=env, timeout=15)
            self.assertEqual(first.returncode,17)
            restart = subprocess.run([sys.executable,'-c','from yoke.cli import Events; Events(False)'],
                                     env=env,capture_output=True,text=True,timeout=15)
            self.assertEqual(restart.returncode,0)
            self.assertIn('1 unresolved',restart.stderr)
            log = Path(home)/'.local/state/yoke/events.jsonl'
            self.assertEqual([json.loads(l)['type'] for l in log.read_text().splitlines()],
                             ['turn.start','tool.start'])

    async def test_h29_fail_closed(self):
        action = AsyncMock()
        def emit(event, **data):
            if event=='tool.start':
                raise OSError('disk full')
        call = dict(type='function_call',name='write',arguments='{}',call_id='x')
        session = Session(dict(workspace='.',zone=ZoneInfo('UTC')),AsyncMock(return_value=[call]),
                          [Tool('write','test',schema(),'write',action)], SkillStore([], self.fail),
                          emit, AsyncMock(return_value=True))
        code, _ = await session.turn('save')
        self.assertEqual(code,4)
        action.assert_not_called()
