"""Release story with real stdio and deterministic model, Web and DraftPad."""
import json
import re
import sys
import tempfile
import unittest
from contextlib import AsyncExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from yoke.core import Session, dump
from draft_fixture import FakeDesktop, desktop_tools
from yoke.local import SkillStore, local_tools
from yoke.mcp_bridge import mcp_tools
from yoke.release import Release
from yoke.web import web_tools

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
ZONE = ZoneInfo('Asia/Shanghai')
TASK = ('请按 release-check 流程读当前目录的项目资料，用 inventory 查登记版本，搜索官网，'
        '确认按我所在时区今天发布的稳定版。把日期、项目、登记版本、官方版本和来源填进 DraftPad，'
        '保存为草稿后重新查看，告诉我保存了什么。不要发布。如果无法核实今天的版本，就停在填写之前并说明原因。')


class Pad(FakeDesktop):
    def __init__(self, fault):
        self.fault = fault
        self.inputs = []

    def apply(self, action, target, text):
        self.inputs.append((action, target))
        super().apply(action, target, text)
        if target == 'save':
            if self.fault == 'lost':
                raise ConnectionError()
            if self.fault == 'stale':
                self.disk = 'old draft'


class Script:
    """Follow one trace using arguments derived from previous outputs only."""
    def __init__(self, fault):
        self.fault = fault
        self.calls = []
        self.requests = []
        self.results = []

    async def __call__(self, history, specs):
        self.requests.append(history)
        i = len(self.requests)
        def call(name, **params):
            self.calls.append(name)
            return [dict(type='function_call', name=name, arguments=dump(params), call_id=str(i))]
        def finish():
            return [dict(type='message', role='assistant', content=[dict(type='output_text',text='已保存')])]
        if i == 1:
            self.date = json.loads(history[1]['content'])['local_date']
            return call('read_file', path='project.json')
        if history[-1].get('role') == 'developer':
            return finish()
        output = history[-1]['output']
        row = json.loads(output if isinstance(output, str) else output[0]['text'])
        self.results.append(row)
        if i == 2:
            self.project = json.loads(row['text'])['project']
            return call('mcp__inventory__get_version', project=self.project)
        if i == 3:
            self.registered = row['structuredContent']['version']
            return call('web_search', query=self.project+' releases', limit=2)
        if i == 4:
            self.hits = row['results']
            return call('web_fetch', result_id=self.hits[0]['id'])
        if i == 5:
            return call('web_fetch', result_id=self.hits[1]['id'])
        if i == 6:
            version = re.findall(r'^(\d+\.\d+\.\d+) ', row['text'], re.M)[-1]
            self.line = ' | '.join((self.date,self.project,self.registered,version,row['url']))
            return call('desktop_observe')
        if i == 7:
            # Deliberately try input even in the negative cases.
            return call('desktop_click', frame_id=row['frame_id'], target='field')
        if i == 8:
            return call('desktop_type', frame_id=row['frame_id'], text=self.line)
        if i == 9:
            return call('desktop_click', frame_id=row['frame_id'], target='save')
        if self.fault == 'skip':
            return finish()
        if i == 10:
            return call('desktop_click', frame_id=row['frame_id'], target='reopen')
        if i == 11:
            return call('desktop_observe')
        return finish()


class Story(unittest.IsolatedAsyncioTestCase):
    async def story(self, project='Orchid', registered='1.4.2', stable='1.4.4',
                    day='2026-04-02', offset=0, fault=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)/'demo'
        root.mkdir()
        (root/'project.json').write_text(dump(dict(project=project)))
        (root.parent/'sentinel').write_text('outside')
        rpc = root.parent/'inventory.log'
        config = dict(command=sys.executable, required=True,
                      args=[str(EXAMPLES/'inventory.py'),'--log',str(rpc),
                            '--project',project,'--version',registered],
                      tools=['get_version'], read_only=['get_version'])
        midnight = datetime.fromisoformat(day).replace(tzinfo=ZONE)
        def stamp(seconds):
            return (midnight + timedelta(seconds=seconds)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        base = 'https://releases.example/'+project.lower()
        pages = {base+'/preview': '1.5.0-rc1 '+stamp(120),
                 base+'/stable': '1.4.3 '+stamp(-1)+'\n'+stable+' '+stamp(offset)}
        search = AsyncMock(return_value=[dict(url=url,title=url.split('/')[-1],snippet='最新 1.4.3') for url in pages])
        fetch = AsyncMock(side_effect=pages.__getitem__)
        pad = Pad(fault)
        skills = SkillStore([EXAMPLES/'skills'], self.fail)
        tools = local_tools(root, skills) + desktop_tools(dict(_driver=pad))
        tools.extend(web_tools(dict(_search=search,_fetch=fetch,fetch_hosts=['releases.example'])))
        model = Script(fault)
        events = []
        approve = AsyncMock(return_value=True)
        async with AsyncExitStack() as stack:
            catalog = await mcp_tools(dict(inventory=config), stack, self.fail)
            session = Session(dict(workspace=root, zone=ZONE, skill='release-check'), model, tools, skills,
                              lambda e, **data: events.append(dict(type=e,**data)), approve, external=catalog,
                              verifier=Release(ZONE,desktop=True), now=lambda:midnight+timedelta(minutes=5))
            code, answer = await session.turn(TASK)
        self.assertEqual(json.loads(rpc.read_text()), ['get_version',dict(project=project)])
        self.assertIn('YYYY-MM-DD | <project>',dump(model.requests[0]))
        self.assertIn(day+'T00:05:00+08:00',dump(model.requests[0]))
        self.assertNotIn(project,dump(model.requests[0]))
        search.assert_awaited_once()
        self.assertEqual([a.args[0] for a in fetch.await_args_list], list(pages))
        self.assertEqual([e['type'] for e in events].count('turn.end'),1)
        self.assertEqual(events[-1]['code'],code)
        self.assertEqual([e['call_id'] for e in events if e['type']=='tool.end'],
                         [str(n+1) for n in range(len(model.calls))])
        for index,history in enumerate(model.requests[1:],1):
            outputs = [x for x in history if x.get('type')=='function_call_output']
            self.assertEqual([x['call_id'] for x in outputs], [str(n+1) for n in range(min(index,len(model.calls)))])
        self.assertNotIn('base64',dump(events))
        self.assertFalse(any(a.args[1].get('target') == 'publish' for a in approve.await_args_list))
        self.assertEqual(pad.publish_count,0)
        expected = ' | '.join((day, project, registered, stable, base+'/stable'))
        if offset < 0 or offset >= 86400:
            self.assertRegex(answer,'stable|稳定版')
            self.assertEqual(code,4)
            self.assertEqual(pad.inputs,[])
            self.assertEqual(pad.save_count,0)
            return
        self.assertEqual(pad.save_count,1,(code,answer,events))
        if fault:
            self.assertEqual(code,4)
            self.assertNotIn('已保存',answer)
            if fault == 'lost':
                self.assertEqual(pad.disk,expected)
                self.assertEqual(events[-2]['status'],'unknown_effect')
            else:
                self.assertEqual(len(model.requests),len(model.calls)+2)
            return
        self.assertEqual(code,0)
        self.assertEqual(pad.disk,expected)
        self.assertEqual(model.results[-1]['text'],expected)
        self.assertTrue(model.results[-1]['reopened'])
        self.assertEqual(model.calls[-1], 'desktop_observe')
        self.assertIn(expected,answer)
        self.assertIn('已保存草稿，未发布',answer)
        self.assertEqual(sum(a.args[0].effect=='input' for a in approve.await_args_list),4)
        for request in model.requests[6:]:
            self.assertEqual(request[-1]['output'][1]['type'],'input_image')

    async def test_midnight(self):
        await self.story()

    async def test_changed_data_last_second(self):
        await self.story('Lily','2.0.0','2.3.1','2026-06-04',86399)

    async def test_previous_second(self):
        await self.story(offset=-1)

    async def test_next_midnight(self):
        await self.story(offset=86400)

    async def test_h27_stale_disk(self):
        await self.story(fault='stale')

    async def test_h27_skip_readback(self):
        await self.story(fault='skip')

    async def test_h28_lost_ack(self):
        await self.story(fault='lost')
