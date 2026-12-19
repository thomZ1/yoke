"""Offline CLI acceptance. Only the login and HTTP boundary are simulated."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

import httpx


ROOT = Path(__file__).resolve().parents[1]
MODEL = 'fixture-model'
TOKEN = 'synthetic-subscription-token'
MCP = 'mcp__inventory__get_version'
CALLS = [('load_skill', {'name': 'registry-check'}),
         ('read_file', {'path': 'project.json'}),
         (MCP, {'project': 'Orchid'})]


def simulate():
    """Executed in a clean interpreter with a temporary HOME."""
    home = Path.home()
    scenario = os.environ['SCENARIO']
    if scenario != 'missing':
        directory = home / '.config/yoke/chatgpt'
        directory.mkdir(mode=0o700)
        path = directory / 'auth.json'
        path.touch(mode=0o600)
        account = dict(client_id='fixture', subject='fixture', id_token='synthetic-id', access_token=TOKEN,
                       refresh_token='synthetic-refresh', expires_at=4102444800,
                       scopes=['chatgpt.tokens.use.direct'])
        path.write_text(json.dumps(dict(host='test', active='1', accounts={'1': account})))

    def guard(event, args):
        if event in ('subprocess.Popen', 'os.posix_spawn', 'os.exec', 'os.system'):
            if str(ROOT / 'examples/inventory.py') not in args[1]:
                (home / 'unexpected-child').touch()
                raise AssertionError('Only the inventory child is permitted')

    sys.addaudithook(guard)
    step = 0

    async def handle(self, request):
        nonlocal step
        body = json.loads(await request.aread()) if request.method == 'POST' else None
        with (home / 'requests').open('a') as stream:
            print(json.dumps([request.method, str(request.url),
                              request.headers.get('authorization') == 'Bearer ' + TOKEN,
                              body]), file=stream)
        if request.method == 'GET':
            return httpx.Response(200, json={'models': [
                dict(slug=MODEL, display_name='Fixture', visibility='list')]})
        if step < len(CALLS):
            name, args = CALLS[step]
            item = dict(type='function_call', namespace='yoke', name=name, arguments=json.dumps(args),
                        id=f'fc_{step}', call_id=f'call_{step}', status='completed')
        else:
            item = dict(type='message', role='assistant', id='msg_1', status='completed',
                        content=[dict(type='output_text', text='Orchid | 1.4.2 | CHECK-47',
                                      annotations=[])])
        step += 1
        events = [dict(type='response.output_item.done', output_index=0, item=item)]
        if scenario == 'limit':
            events.append(dict(type='response.failed', response=dict(
                status='failed', error=dict(code='subscription_sharing_usage_limit_exceeded'))))
        elif scenario != 'truncated':
            status = 'incomplete' if scenario == 'incomplete' else 'completed'
            events.append(dict(type='response.' + status,
                               response=dict(id=f'resp_{step}', status=status, output=[item])))
        data = ''.join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx.Response(200, headers={'content-type': 'text/event-stream'}, text=data)

    httpx.AsyncHTTPTransport.handle_async_request = handle
    runpy.run_module('yoke', run_name='__main__')


class NativeAcceptance(unittest.TestCase):
    def invoke(self, scenario):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        workspace = home / 'demo'
        workspace.mkdir()
        (workspace / 'project.json').write_text('{"project":"Orchid"}')
        config = home / '.config/yoke'
        skill = config / 'skills/registry-check'
        skill.mkdir(parents=True)
        (skill / 'SKILL.md').write_text(
            '---\nname: registry-check\ndescription: Verify registered versions\n---\n'
            'Read project.json and check inventory. Append CHECK-47.')
        log = home / 'rpc.jsonl'
        args = [str(ROOT / 'examples/inventory.py'), '--log', str(log)]
        (config / 'config.toml').write_text(
            f'skill_roots = {json.dumps([str(skill.parent)])}\n'
            '[mcp.inventory]\n'
            f'command = {json.dumps(sys.executable)}\nargs = {json.dumps(args)}\n'
            'tools = ["get_version"]\nread_only = ["get_version"]\nrequired = true\n')
        bootstrap = ("import sys; sys.path.insert(0, 'tests'); "
                     "from test_native_acceptance import simulate; simulate()")
        result = subprocess.run(
            [sys.executable, '-c', bootstrap, 'run', '--provider', 'chatgpt', '--model',
             MODEL, '--json', '--workspace', str(workspace), 'Verify registered version'],
            cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=40,
            env=dict(HOME=str(home), PATH=os.defpath, TZ='UTC', SCENARIO=scenario,
                     OPENAI_API_KEY='decoy-key', OPENAI_BASE_URL='https://decoy.invalid/v1'))
        self.assertFalse((home / 'unexpected-child').exists(), result.stderr)
        for marker in (TOKEN, 'synthetic-id', 'synthetic-refresh', 'decoy-key'):
            self.assertNotIn(marker, result.stdout + result.stderr)
        self.rpc = [json.loads(s) for s in log.read_text().splitlines()] if log.exists() else []
        self.posts = []
        requests = home / 'requests'
        self.catalog_requests = 0
        if requests.exists():
            for line in requests.read_text().splitlines():
                method, url, authenticated, body = json.loads(line)
                self.assertTrue(authenticated, url)
                self.assertEqual(url, {'GET': 'https://api.openai.com/v1/models',
                                       'POST': 'https://api.openai.com/v1/responses'}[method])
                if method == 'GET':
                    self.catalog_requests += 1
                if body is not None:
                    self.posts.append(body)
        self.assertEqual(self.catalog_requests, 0 if scenario == 'missing' else 1, result.stderr)
        return result

    def test_native_round_trip(self):
        result = self.invoke('success')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        events = [json.loads(s) for s in result.stdout.splitlines()]
        self.assertEqual(events[-1]['type'], 'turn.end')
        self.assertEqual(events[-1]['answer'], 'Orchid | 1.4.2 | CHECK-47')
        self.assertEqual([e['name'] for e in events if e['type'] == 'tool.end'
                          and e['status'] == 'ok'], [name for name, _ in CALLS])
        self.assertEqual(self.rpc, [['get_version', {'project': 'Orchid'}]])
        self.assertEqual(len(self.posts), 4)
        for i, body in enumerate(self.posts):
            self.assertEqual(body['model'], MODEL)
            self.assertIs(body['store'], False)
            self.assertIs(body['stream'], True)
            namespace, = body['tools']
            self.assertEqual((namespace['type'], namespace['name']), ('namespace', 'yoke'))
            specs = {t['name']: t['parameters'] for t in namespace['tools'] if t['type'] == 'function'}
            self.assertIn('project', specs[MCP]['properties'])
            self.assertTrue(all(name in specs for name, _ in CALLS))
            history = [x for x in body['input'] if x.get('type') in
                       ('function_call', 'function_call_output')]
            self.assertEqual(len(history), i * 2)
            for j, (name, args) in enumerate(CALLS[:i]):
                call, output = history[2*j:2*j+2]
                self.assertEqual((call['namespace'], call['name']), ('yoke', name))
                self.assertEqual(json.loads(call['arguments']), args)
                self.assertEqual(call['call_id'], f'call_{j}')
                self.assertEqual(output['call_id'], call['call_id'])
                self.assertIn(('CHECK-47', 'Orchid', '1.4.2')[j], output['output'])

    def test_missing_login(self):
        result = self.invoke('missing')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('login', (result.stdout + result.stderr).lower())
        self.assertEqual(self.posts, [])
        self.assertEqual(self.rpc, [])

    def test_unconfirmed_calls_never_run(self):
        for scenario in ('truncated', 'incomplete', 'limit'):
            with self.subTest(scenario=scenario):
                result = self.invoke(scenario)
                self.assertEqual(result.returncode, 4, result.stderr + result.stdout)
                self.assertEqual(len(self.posts), 1, result.stderr + result.stdout)
                self.assertNotIn('tool.request', result.stdout)
                self.assertEqual(self.rpc, [])
