"""Run a real Yoke CLI session with a disposable project and local Codex login."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(prefix='yoke-demo-') as tmp:
    home = Path(tmp)
    workspace = home/'work'
    workspace.mkdir()
    (workspace/'project.json').write_text('{"project":"Python"}')
    cfg = home/'.config/yoke'
    skill = cfg/'skills/check-registered-release'
    skill.mkdir(parents=True)
    (skill/'SKILL.md').write_text('''---
name: check-registered-release
description: 核对项目登记版本的官方发布日期。
---
先读取 project.json，用项目名调用 inventory 的 get_version。
再调用 web_search，查询格式为 site:www.python.org/downloads/release/python-<版本去掉点> Python <登记版本>。
使用 web_fetch 打开对应稳定版官方公告，核对发布日期。只引用实际打开的 URL。
''')
    inventory = Path(__file__).resolve().with_name('inventory.py')
    args = [str(inventory),'--project','Python','--version','3.12.0','--log',str(home/'rpc')]
    (cfg/'config.toml').write_text(f'''provider = "codex"
[mcp.inventory]
command = {json.dumps(sys.executable)}
args = {json.dumps(args)}
tools = ["get_version"]
read_only = ["get_version"]
required = true
[web]
provider = "codex"
mode = "live"
fetch_hosts = ["www.python.org"]
''')
    env = dict(os.environ,HOME=tmp,CODEX_HOME=os.environ.get('CODEX_HOME',str(Path.home()/'.codex')))
    task = '请查阅适用流程，核对当前项目登记版本的官方发布日期。列出项目、版本、日期和官网链接。'
    result = subprocess.run([sys.executable,'-m','yoke','run','--workspace',str(workspace),task],env=env)
    if result.returncode:
        raise SystemExit(result.returncode)
    events = [json.loads(line) for line in (home/'.local/state/yoke/events.jsonl').read_text().splitlines()]
    calls = [e['name'] for e in events if e['type']=='tool.end' and e['status']=='ok']
    expected = {'read_file','load_skill','mcp__inventory__get_version','web_search','web_fetch'}
    if not expected.issubset(calls) or not (home/'rpc').exists():
        raise SystemExit('Incomplete chain: '+str(calls))
    print('Verified tools:', ' → '.join(calls))
