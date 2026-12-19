"""Offline checks for Yoke's Codex adapter."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from yoke.codex import Codex
from yoke.core import Stop, ToolError


class Adapter(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name)/'config.toml').write_text(
            'model="test-model"\nmodel_reasoning_effort="medium"\n[mcp_servers.dummy]\ncommand="untrusted"')
        with patch.dict(os.environ,CODEX_HOME=tmp.name), patch('shutil.which',return_value='/usr/bin/codex'):
            self.client = Codex()

    async def test_schema_and_isolation(self):
        events = [dict(type='item.completed',item=dict(type='agent_message',
            text=json.dumps(dict(name='read_file',arguments='{"path":"test"}',answer='')))),
            dict(type='turn.completed')]
        proc = AsyncMock()
        proc.returncode = 0
        proc.communicate.return_value = ('\n'.join(map(json.dumps,events)).encode(),b'')
        with patch('asyncio.create_subprocess_exec',return_value=proc) as spawn:
            result, = await self.client([dict(role='user',content='private task')],[dict(name='read_file')])
            argv = spawn.call_args.args
            self.assertTrue({'--ignore-user-config','--ephemeral','--output-schema','read-only',
                             'web_search="disabled"','test-model'}.issubset(argv))
            self.assertNotIn('private task',' '.join(argv))
            self.assertNotIn('untrusted',' '.join(argv))
            self.assertEqual(result['name'],'read_file')
            self.assertEqual(result['type'],'function_call')
            proc.communicate.return_value = (b'{"type":"turn.failed"}',b'')
            with self.assertRaises(Stop):
                await self.client([],[])

    async def test_no_invented_evidence(self):
        self.client.run = AsyncMock(return_value=('Fabricated answer',[]))
        with self.assertRaises(ToolError):
            await self.client.lookup('release',2)
        with self.assertRaises(ToolError):
            await self.client.extract('https://www.python.org/')
        self.client.run.return_value = ('wrong origin',[dict(action=dict(type='open_page',url='https://www.python.org/'),
            results=[dict(url='https://elsewhere.example/',title='title')])])
        with self.assertRaises(ToolError):
            await self.client.extract('https://www.python.org/')
