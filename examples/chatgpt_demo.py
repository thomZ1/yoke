"""Direct ChatGPT → Yoke Skill, workspace, stdio MCP and hosted search demo."""
import asyncio
import json
import sys
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path
from zoneinfo import ZoneInfo

from yoke.auth import Auth
from yoke.cli import Events, build, connect_chatgpt, preferences, prompt, select_model, warn
from yoke.core import Session, Stop, dump
from yoke.local import SkillStore


async def demo():
    with tempfile.TemporaryDirectory(prefix='yoke-example-') as tmp:
        root = Path(tmp)
        skill = root/'skills'/'release-date'
        skill.mkdir(parents=True)
        (skill/'SKILL.md').write_text('''---
name: release-date
description: 核对项目登记版本的官方发布日期
---
读取 project.json，通过 inventory 的 get_version 查询登记版本。
使用 web_search，查询格式为 site:www.python.org/downloads/release/python-<版本去掉点> Python <版本>。
用 web_fetch 查看对应正式版的官网公告。回答项目名、版本、发布日期和 URL。
''')
        (root/'project.json').write_text('{"project":"Python"}')
        log = root/'inventory.jsonl'
        script = Path(__file__).resolve().with_name('inventory.py')
        inventory = dict(command=sys.executable,required=True,
                         args=[str(script),'--project','Python','--version','3.12.0','--log',str(log)],
                         tools=['get_version'],read_only=['get_version'])
        events = Events(False)
        calls = []

        def emit(event,**data):
            events(event,**data)
            if event=='tool.end' and data['status']=='ok':
                calls.append(data['name'])

        async def approve(tool,args,resource):
            return (sys.stdin.isatty() and tool.effect=='network' and
                    await prompt(f'{tool.name} {dump(resource or args)} [y/N] ')=='y')

        async with AsyncExitStack() as stack:
            model = await connect_chatgpt(stack,Auth())
            prefs = preferences()
            if prefs.get('web_search')=='disabled':
                raise Stop(2,'Web search disabled')
            await select_model(model,None,prefs,{})
            cfg = dict(workspace=root,zone=ZoneInfo('Asia/Shanghai'),tool_seconds=90,turn_seconds=360,
                       mcp={'inventory':inventory},web=dict(_hosted=model,fetch_hosts=['www.python.org']))
            skills = SkillStore([root/'skills'],warn)
            tools, external = await build(cfg,stack,skills)
            session = Session(cfg,model,tools,skills,emit,approve,external=external)
            code, answer = await session.turn('请加载适用的流程，查当前项目登记版本的官方发布日期，附来源链接。')
        if code:
            return code
        expected = {'read_file','load_skill','mcp__inventory__get_version','web_search','web_fetch'}
        if not (expected.issubset(calls) and log.exists() and
                json.loads(log.read_text().splitlines()[0])==['get_version',{'project':'Python'}] and
                'https://www.python.org/downloads/release/python-3120/' in answer):
            raise Stop(4,'Unverified result')
        print('Verified:', ' → '.join(calls))
        return 0


if __name__=='__main__':
    try:
        sys.exit(asyncio.run(demo()))
    except Stop as error:
        warn(error.reason)
        sys.exit(error.code)
