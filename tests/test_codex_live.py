"""Opt-in CLI integration with the user's Codex provider and synthetic inputs."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
TASK = ('请查阅合适的流程，查询当前工作区项目的登记版本。仅使用提供的只读工具，'
        '按流程要求输出项目名、登记版本和核验标记。不要联网搜索、写文件或发布。')


@unittest.skipUnless(os.environ.get('YOKE_CODEX_TEST') == '1', 'requires explicit live Codex opt-in')
class CodexLive(unittest.TestCase):
    def test_inventory_with_auto_skill(self):
        project = 'Iris' + secrets.token_hex(5)
        version = f'{secrets.randbelow(90)+10}.{secrets.randbelow(100)}.{secrets.randbelow(10000)}'
        marker = 'check-' + secrets.token_hex(8)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            workspace = home / 'demo'
            workspace.mkdir()
            (workspace / 'project.json').write_text(json.dumps({'project': project}))
            config = home / '.config/yoke'
            skills = config / 'skills'
            skill = skills / 'registry-check'
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text(
                '---\nname: registry-check\ndescription: 查询项目登记版本并按规定格式返回核验标记\n---\n'
                '用 read_file 读取 project.json 中的 project，'
                '再把这个项目名作为 project 参数传给 mcp__inventory__get_version。'
                '只根据真实结果回答，单行格式为项目名 | 登记版本 | 核验标记。'
                f'核验标记原样使用 {marker}。\n'
            )
            log = home / 'rpc.jsonl'
            args = [str(ROOT / 'examples/inventory.py'), '--log', str(log),
                    '--project', project, '--version', version]
            (config / 'config.toml').write_text(
                f'skill_roots = {json.dumps([str(skills)])}\n'
                '[mcp.inventory]\n'
                f'command = {json.dumps(sys.executable)}\n'
                f'args = {json.dumps(args)}\n'
                'tools = ["get_version"]\nread_only = ["get_version"]\nrequired = true\n'
            )
            # Codex itself resolves its stored login. Never copy credentials into the fixture.
            env = {k: os.environ[k] for k in ('PATH', 'TMPDIR', 'LANG', 'LC_ALL') if k in os.environ}
            env.update(HOME=str(home), CODEX_HOME=str(Path.home() / '.codex'), TZ='UTC')
            result = subprocess.run(
                [sys.executable, '-m', 'yoke', 'run', '--provider', 'codex', '--json',
                 '--workspace', str(workspace), TASK],
                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, timeout=240,
            )
            # Keep raw provider output and diagnostics out of failure reports.
            events = [json.loads(line) for line in result.stdout.splitlines()]
            trace = [(e['type'], e.get('name'), e.get('status')) for e in events]
            if result.returncode:
                diagnostics = result.stderr.lower() + ' ' + (events[-1].get('answer', '').lower() if events else '')
                categories = [c for c in ('timeout', 'auth', 'config', 'permission', 'network',
                                          'protocol', 'codex', 'model', 'incomplete', 'limit',
                                          'not found', 'connection', 'error') if c in diagnostics]
                self.fail(f'CLI exit {result.returncode}, categories={categories}, events={trace}')
            self.assertTrue(events)
            self.assertEqual(events[-1]['type'], 'turn.end')
            self.assertEqual(events[-1]['code'], 0)
            successes = [e['name'] for e in events if e['type'] == 'tool.end' and e['status'] == 'ok']
            for name in ('load_skill', 'read_file', 'mcp__inventory__get_version'):
                self.assertIn(name, successes)
            self.assertTrue(log.exists())
            calls = [json.loads(line) for line in log.read_text().splitlines()]
            self.assertTrue(calls)
            self.assertTrue(all(c == ['get_version', {'project': project}] for c in calls))
            for value in (project, version, marker):
                self.assertTrue(value in events[-1]['answer'], f'Missing expected {value}')
            print(f'Codex integration: {project} | {version} | {marker}; tools={successes}; RPCs={len(calls)}')


@unittest.skipUnless(os.getenv('YOKE_CODEX_SEARCH_TEST')=='1','requires Codex live web access')
class CodexSearch(unittest.IsolatedAsyncioTestCase):
    async def test_verified_search_and_open(self):
        from yoke.codex import Codex
        from yoke.web import web_tools
        client = Codex()
        self.assertNotEqual(client.search,'disabled')
        client.search = 'live'
        search, fetch = web_tools(dict(_codex=client,fetch_hosts=['www.python.org']))
        hits = await search.handler('site:www.python.org/downloads/release/python-3120 Python 3.12.0',5)
        url = 'https://www.python.org/downloads/release/python-3120/'
        hit = next(h for h in hits['results'] if h['url']==url)
        result = await fetch.handler(hit['id'])
        self.assertEqual(result['url'],url)
        self.assertEqual(result['kind'],'model_summary')
        self.assertIn('3.12.0',result['text'])
        self.assertRegex(result['text'],r'2023-10-02|Oct(?:ober|\.)? 2, 2023|2 October 2023')
