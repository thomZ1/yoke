"""Release validation at the tool-result boundary, without a provider or network."""
import json
import unittest
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from yoke.core import Session, ToolError
from draft_fixture import FakeDesktop, desktop_tools
from yoke.local import SkillStore
from yoke.release import Release


ZONE = ZoneInfo('Asia/Shanghai')
DAY = '2026-04-02'
HOST = 'https://releases.example'
STABLE = HOST + '/orchid/stable'
STAMP = '2026-04-01T16:00:00Z'
ROW = '1.4.4 ' + STAMP


def seed(release):
    release.reset(DAY)
    release.record('read_file', {'path': 'project.json'}, {'text': '{"project":"Orchid"}'})
    release.record('mcp__inventory__get_version', {'project': 'Orchid'},
                   {'structuredContent': {'project': 'Orchid', 'version': '1.4.2'}})


def search(release, url, rid='hit'):
    release.record('web_search', {'query': 'Orchid', 'limit': 1},
                   {'results': [dict(id=rid, url=url, title='Orchid stable', snippet=ROW)]})


def fetch(release, url, text, rid='hit'):
    release.record('web_fetch', {'result_id': rid}, dict(id=rid, url=url, text=text))


class Evidence(unittest.TestCase):
    def setUp(self):
        self.release = Release(ZONE)
        seed(self.release)

    def blocked(self):
        self.assertFalse(self.release.finish())
        with self.assertRaises(ToolError):
            self.release.before('desktop_click', {'target':'field', 'frame_id':'f'})

    def test_h20_project_name_and_zone(self):
        for path, text in (('/orchid/stable', ROW),
                           ('/downloads', 'Orchid stable\n1.4.4 2026-04-02T00:00:00+08:00')):
            with self.subTest(path=path):
                seed(self.release)
                url = HOST + path
                search(self.release, url)
                fetch(self.release, url, text)
                self.assertEqual(self.release.finish(), f'{DAY} | Orchid | 1.4.2 | 1.4.4 | {url}')

    def test_h20_wrong_project_and_preview(self):
        for path, text in (('/lily/stable', ROW), ('/downloads', ROW),
                           ('/downloads', 'BlueOrchid stable\n' + ROW),
                           ('/orchid/preview', 'Orchid\n' + ROW),
                           ('/orchid/stable', 'preview ' + ROW),
                           ('/orchid/stable', 'Lily stable\n' + ROW),
                           ('/orchid/stable', 'Orchid preview\n' + ROW),
                           ('/orchid/stable', '1.4.4-rc1 ' + STAMP)):
            with self.subTest(path=path, text=text):
                seed(self.release)
                url = HOST + path
                search(self.release, url)
                fetch(self.release, url, text)
                self.blocked()

    def test_h20_latest_across_rows_and_pages(self):
        # Publication order differs from semantic version and local clock order.
        search(self.release, STABLE)
        latest = '1.4.5 2026-04-01T23:01:00Z'
        earlier = '2.0.0 2026-04-02T01:00:00+08:00'
        fetch(self.release, STABLE, latest + '\n' + earlier)
        expected = f'{DAY} | Orchid | 1.4.2 | 1.4.5 | {STABLE}'
        self.assertEqual(self.release.finish(), expected)
        archive = HOST + '/downloads'
        search(self.release, archive, 'archive')
        fetch(self.release, archive, 'Orchid stable\n'+earlier, 'archive')
        self.assertEqual(self.release.finish(), expected)

    def test_h21_reject_forged_origin(self):
        search(self.release, STABLE)
        fetch(self.release, STABLE, ROW, 'forged')
        self.blocked()
        fetch(self.release, 'https://different.example/orchid/stable', ROW)
        self.blocked()
        seed(self.release)
        fetch(self.release, STABLE, ROW)
        self.blocked()

    def test_h21_missing_or_broken_timestamp(self):
        for stamp in ('', '2026-04-02', '2026-04-02T00:00:00', '2026-04-01T16:00Z',
                      '2026-04-02T00:00:00+00:99', '2026-04-31T23:00:00Z', '2026-04-01T25:00:00Z', STAMP+'junk'):
            with self.subTest(stamp=stamp):
                seed(self.release)
                search(self.release, STABLE)
                fetch(self.release, STABLE, '1.4.4 '+stamp)
                self.blocked()


class RepeatSave(unittest.IsolatedAsyncioTestCase):
    async def test_h28_lost_ack_then_retry_in_chat(self):
        await self.check_save('lost_ack')

    async def test_h29_start_failure_then_retry_in_chat(self):
        await self.check_save('audit_failure')

    async def check_save(self, fault):
        class LostAck(FakeDesktop):
            def apply(self, action, target, text):
                super().apply(action, target, text)
                if target == 'save' and fault == 'lost_ack':
                    raise ConnectionError()

        pad = LostAck()
        pad.text = 'prepared'
        events = []

        def emit(event, **row):
            if fault == 'audit_failure' and event == 'tool.start' and row['name'] == 'desktop_click':
                raise OSError('disk full')
            events.append((event, row))

        async def model(history, specs):
            cid = str(len(history))
            if history[-1].get('role') == 'user':
                name, args = 'desktop_observe', {}
            else:
                row = json.loads(history[-1]['output'][0]['text'])
                name, args = 'desktop_click', dict(target='save', frame_id=row['frame_id'])
            return [dict(type='function_call', name=name, arguments=json.dumps(args), call_id=cid)]

        session = Session(dict(zone=ZONE, workspace='.', max_steps=2), model,
                          desktop_tools({'_driver':pad}), SkillStore([], self.fail),
                          emit, AsyncMock(return_value=True))
        self.assertEqual((await session.turn('save'))[0],4)
        expected = 'unknown_effect' if fault == 'lost_ack' else 'audit_failure'
        self.assertIn(('tool.end', expected), [(event,row.get('status')) for event,row in events])
        self.assertEqual((await session.turn('save again'))[0], 3 if fault == 'lost_ack' else 4)
        starts = [row['name'] for event, row in events if event == 'tool.start']
        self.assertEqual(starts.count('desktop_observe'), 2)
        self.assertEqual(starts.count('desktop_click'), 1 if fault == 'lost_ack' else 0)
        state = (1, 'prepared', 0) if fault == 'lost_ack' else (0, '', 0)
        self.assertEqual((pad.save_count, pad.disk, pad.publish_count), state)
