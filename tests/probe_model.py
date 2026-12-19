"""Blind tool selection probe. Feed a fresh external evaluator each printed request as JSON."""
import asyncio
import json
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from yoke.core import Session, dump
from yoke.local import SkillStore, local_tools


async def probe():
    calls = []
    async def model(history, specs):
        print(dump(dict(input=history, tools=specs)), flush=True)
        items = json.loads(input())
        calls.extend(i['name'] for i in items if i['type']=='function_call')
        return items

    async def deny(*_):
        return False

    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base/'project'
        root.mkdir()
        name = secrets.token_hex(5)
        (root/'project.json').write_text(dump(dict(project=name)))
        for title, description, content in [
            ('release-check','核对项目版本，按规定顺序填写发布草稿。','Read project.json. Draft format: date | project | registered | stable | url.'),
            ('book-check','核对图书资料的可用性。','unrelated')]:
            path = base/'skills'/title
            path.mkdir(parents=True)
            (path/'SKILL.md').write_text(f'---\nname: {title}\ndescription: {description}\n---\n{content}')
        skills = SkillStore([base/'skills'], print)
        session = Session(dict(workspace=root, zone=ZoneInfo('Asia/Shanghai')), model,
                          local_tools(root,skills),skills,lambda *a,**kw:None, deny)
        code, answer = await session.turn('按适用的版本检查流程，读取当前项目名，并用英文原字段名列出草稿的字段顺序。不要联网或保存。')
        assert code==0 and skills.loaded=={'release-check'} and 'read_file' in calls
        assert name in answer
        fields = 'date project registered stable url'.split()
        indices = [answer.lower().index(s) for s in fields]
        assert indices==sorted(indices)
        print(dump(dict(code=code, calls=calls, answer=answer, verified=True)))


if __name__=='__main__':
    asyncio.run(probe())
