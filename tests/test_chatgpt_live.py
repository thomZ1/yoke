"""Opt-in. Uses the active Yoke ChatGPT session and consumes plan usage."""
import io
import json
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

from yoke import cli
from yoke.auth import Auth

ROOT = Path(__file__).resolve().parents[1]
MODEL = 'gpt-6.3-astra'


@unittest.skipUnless(os.environ.get('YOKE_CHATGPT_TEST') == '1', 'requires explicit live opt-in')
class ChatGPTLive(unittest.TestCase):
    def test_inventory(self):
        auth = Auth()  # Resolve the normal store before isolating configuration.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        workspace = home / 'demo'
        workspace.mkdir()
        project = 'Iris' + secrets.token_hex(5)
        version = f'2.{secrets.randbelow(100)}.{secrets.randbelow(10000)}'
        marker = 'check-' + secrets.token_hex(8)
        (workspace / 'project.json').write_text(json.dumps({'project': project}))
        config = home / '.config/yoke'
        skill = config / 'skills/registry-check'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text(
            '---\nname: registry-check\ndescription: 查询项目登记版本并返回核验标记\n---\n'
            '先用 read_file 读取 project.json 的 project，再以该项目名为 project 参数调用一次 '
            'mcp__inventory__get_version。仅输出一行纯文本，格式为 项目名 | 登记版本 | 核验标记。'
            f'核验标记原样使用 {marker}。')
        log = home / 'rpc.jsonl'
        args = [str(ROOT / 'examples/inventory.py'), '--log', str(log),
                '--project', project, '--version', version]
        (config / 'config.toml').write_text(
            'inherit_codex_preferences = false\n[mcp.inventory]\n'
            f'command = {json.dumps(sys.executable)}\nargs = {json.dumps(args)}\n'
            'tools = ["get_version"]\nread_only = ["get_version"]\nrequired = true\n')
        argv = ['yoke', 'run', '--provider', 'chatgpt', '--model', MODEL, '--json',
                '--workspace', str(workspace),
                '请先加载匹配的技能，然后按流程只读查询工作区项目的登记版本。'
                '按技能要求仅输出项目名、登记版本和核验标记。']
        requests, children = [], []
        handle = httpx.AsyncHTTPTransport.handle_async_request
        spawn = subprocess.Popen.__init__

        async def observe(transport, request):
            url = request.url
            if url.host != 'auth.openai.com':
                if (url.scheme, url.host, request.method, url.path) not in (
                    ('https', 'api.openai.com', 'GET', '/v1/models'),
                    ('https', 'api.openai.com', 'POST', '/v1/responses'),
                ):
                    raise AssertionError('unexpected request destination')
                requests.append(url.path)
            return await handle(transport, request)

        def guard(process, command, *positional, **kwargs):
            children.append(list(command) == [sys.executable, *args])
            if not children[-1]:
                raise AssertionError('unexpected child')
            return spawn(process, command, *positional, **kwargs)

        out = io.StringIO()
        with (patch.dict(os.environ, dict(HOME=str(home), PATH=os.defpath, TZ='UTC'), clear=True),
              patch.object(cli, 'Auth', return_value=auth), patch.object(sys, 'argv', argv),
              patch.object(httpx.AsyncHTTPTransport, 'handle_async_request', observe),
              patch.object(subprocess.Popen, '__init__', guard),
              redirect_stdout(out), redirect_stderr(io.StringIO())):
            code = cli.main()
        events = [json.loads(s) for s in out.getvalue().splitlines()]
        tools = [e['name'] for e in events if e['type'] == 'tool.end' and e['status'] == 'ok']
        print(f'{MODEL} exit={code} requests={requests} inventory_children={children} tools={tools}')
        self.assertEqual(code, 0)
        self.assertEqual(children, [True])
        self.assertEqual(requests, ['/v1/models'] + ['/v1/responses'] * requests.count('/v1/responses'))
        self.assertGreaterEqual(requests.count('/v1/responses'), 3)
        self.assertEqual(tools, ['load_skill', 'read_file', 'mcp__inventory__get_version'])
        self.assertEqual([json.loads(line) for line in log.read_text().splitlines()],
                         [['get_version', {'project': project}]])
        self.assertEqual(events[-1]['type'], 'turn.end')
        expected = f'{project} | {version} | {marker}'
        self.assertTrue(events[-1]['answer'].strip() == expected, 'final answer mismatch')
        print(f'RPCs=1 verified={expected}')
