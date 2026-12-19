"""Optional verification for the release-check example, outside the agent loop."""
import json
import re
from datetime import datetime

from .core import ToolError


class Release:
    def __init__(self, zone, desktop=False):
        self.zone, self.desktop = zone, desktop

    def reset(self, day):
        self.day = day
        self.current = None
        self.project = self.registered = self.line = self.saved = self.confirmed = None
        self.results = set()

    def before(self, name, args):
        if name == 'write_file':
            raise ToolError('denied','No file writes in release workflow')
        if name.startswith('desktop_') and name!='desktop_observe':
            if not self.line:
                raise ToolError('verification_required','Need verified stable release before input',True)
            if name=='desktop_type' and args['text']!=self.line:
                raise ToolError('denied','Unexpected draft contents')
            if args.get('target')=='save' and self.current!=self.line:
                raise ToolError('denied','Check draft before saving')

    def record(self,name,args,data):
        if name=='read_file' and args['path']=='project.json':
            self.project = json.loads(data['text'])['project']
            self.registered = self.line = None
        elif name=='mcp__inventory__get_version':
            row = data['structuredContent']
            if self.project and self.project==args['project']==row['project']:
                self.registered = row['version']
                self.line = None
        elif name=='web_search':
            self.results.update(r['id'] for r in data['results'])
        elif name=='web_fetch' and self.registered and args['result_id'] in self.results:
            for version,stamp in re.findall(r'(?<![\w.-])v?(\d+\.\d+\.\d+)[ \t]+(\d{4}-\d\d-\d\dT[\d:]+(?:Z|[+-]\d\d:\d\d))',data['text']):
                if str(datetime.fromisoformat(stamp).astimezone(self.zone).date())==self.day:
                    self.line = ' | '.join([self.day,self.project,self.registered,version,data['url']])
        elif name.startswith('desktop_'):
            self.current = data['text']
            if args.get('target')=='save':
                self.saved = self.current if data['saved'] else None
            if name=='desktop_observe' and data['reopened'] and data['saved'] and data['save_count']==1:
                self.confirmed = self.current

    def failure(self):
        return '未核实当天稳定版，未填写草稿' if not self.line else '草稿状态未确认，请核对'

    def finish(self):
        if self.line and not self.desktop:
            return self.line
        if self.line and self.saved==self.confirmed==self.line:
            return self.line+'（已保存草稿，未发布）'
