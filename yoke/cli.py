import argparse
import asyncio
import logging
import json
import os
import shutil
import sys
import tomllib
import uuid
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .auth import Auth, AuthError
from .codex import preferences
from .core import Session, Stop, ToolError, dump
from .local import SkillStore, local_tools


def warn(message):
    print(message, file=sys.stderr)


class Events:
    def __init__(self, machine):
        self.machine = machine
        self.session = uuid.uuid4().hex
        self.seq = self.step = 0
        self.turn = None
        root = Path.home()/'.local/state/yoke'
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = root/'events.jsonl'
        pending = set()
        if self.path.exists():
            with self.path.open() as log:
                for line in log:
                    row = json.loads(line)
                    key = (row['session_id'], row.get('call_id'))
                    if row.get('effect') in ('input','write') and row['type']=='tool.start':
                        pending.add(key)
                    elif row['type']=='tool.end' and row['status']!='unknown_effect':
                        pending.discard(key)
        if pending:
            warn(f'Check {len(pending)} unresolved actions in {self.path} before retrying')

    def __call__(self, event, **data):
        if event == 'turn.start':
            self.turn, self.step = uuid.uuid4().hex, 0
        self.step = data.pop('step', self.step)
        self.seq += 1
        row = dict(type=event, seq=self.seq, session_id=self.session, turn_id=self.turn,
                   step=self.step, at=datetime.now(timezone.utc).isoformat(), **data)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd,'a') as log:
            print(dump({k:v for k,v in row.items() if k!='answer'}), file=log, flush=True)
            if event in ('tool.start','tool.end'):
                os.fsync(log.fileno())
        if self.machine:
            print(dump(row), flush=True)
        elif event == 'turn.end':
            print(data['answer'])
        elif event == 'tool.request':
            warn('→ '+data['name'])


async def prompt(message):
    if not sys.stdin.isatty():
        return (await asyncio.to_thread(sys.stdin.readline)).strip()
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    print(message, end='', file=sys.stderr, flush=True)
    def ready():
        loop.remove_reader(sys.stdin)
        future.set_result(sys.stdin.readline())
    loop.add_reader(sys.stdin, ready)
    try:
        return (await future).strip()
    finally:
        loop.remove_reader(sys.stdin)


def responses(client, model_name):
    async def model(history, specs):
        response = await client.responses.create(model=model_name, input=history, tools=specs,
                                                 store=False, include=['reasoning.encrypted_content'])
        if response.status != 'completed':
            raise Stop(4,'incomplete_response')
        return [item.model_dump(mode='json',exclude_none=True) for item in response.output]
    return model


async def build(cfg, stack, skills):
    from .mcp_bridge import mcp_tools
    from .web import web_tools
    tools = local_tools(cfg['workspace'], skills)
    if cfg.get('web'):
        tools.extend(web_tools(cfg['web']))
    if profile := cfg.get('profile'):
        from .desktop import desktop_tools
        if not cfg.get('vision', False):
            raise ValueError('Set vision=true for an image-capable model')
        tools += desktop_tools(dict(cfg['desktop'][profile], _stack=stack))
    external = await mcp_tools(cfg.get('mcp',{}), stack, warn)
    return tools, external


async def connect_chatgpt(stack, auth):
    import httpx
    from .chatgpt import ChatGPT
    client = await stack.enter_async_context(httpx.AsyncClient(
        timeout=120, trust_env=False, follow_redirects=False))
    return ChatGPT(auth, client)


async def manage(args):
    auth = Auth()
    if args.command == 'login':
        warn('Continue with ChatGPT. Eligible requests use your ChatGPT plan or credits.')
        await auth.login(open_browser=not args.no_browser, new=args.new, account=args.account)
        warn('Manage plan usage in ChatGPT settings.')
    elif args.command == 'models':
        async with AsyncExitStack() as stack:
            model = await connect_chatgpt(stack, auth)
            rows = await model.models()
        print(dump([{'slug': r['slug'], 'display_name': r.get('display_name',r['slug'])} for r in rows]))
        return 0
    elif args.action == 'logout':
        await auth.logout()
    print(dump(auth.status()))
    return 0


def choose_provider(requested, api_ready, status):
    if requested is None:
        # Existing API-key installations keep working. Never change billing on logout.
        return 'openai' if api_ready and not (status.get('accounts') or status['logged_in']) else 'chatgpt'
    if requested not in ('chatgpt','openai','responses','codex'):
        raise ValueError('Unknown provider')
    return 'openai' if requested=='responses' else requested


async def select_model(model, requested, prefs, cfg):
    models = await model.models()
    if not models:
        raise ValueError('No eligible ChatGPT models for this account')
    slugs = {m['slug'] for m in models}
    if requested and requested not in slugs:
        raise ValueError('Model unavailable for this account. Run yoke models.')
    preferred = prefs.get('model')
    slug = requested or (preferred if preferred in slugs else models[0]['slug'])
    effort = cfg.get('model_reasoning_effort') or (prefs.get('model_reasoning_effort') if slug==preferred else None)
    model.select(slug, effort)
    warn(f'ChatGPT plan · {slug}')


async def start(args):
    if args.command in ('login','auth','models'):
        return await manage(args)
    path = Path.home()/'.config/yoke/config.toml'
    cfg = tomllib.loads(path.read_text()) if path.exists() else {}
    machine = args.json
    key = os.getenv('OPENAI_API_KEY')
    model_name = args.model or cfg.get('model') or os.getenv(cfg.get('model_env','YOKE_MODEL'))
    requested = args.provider or cfg.get('provider')
    auth = Auth()
    status = auth.status() if requested in (None,'chatgpt') else {}
    provider = choose_provider(requested, key and model_name, status)
    web = cfg.get('web',{})
    search = web.get('provider', 'brave') if web else None
    prefs = preferences() if provider=='chatgpt' and cfg.get('inherit_codex_preferences',True) else {}
    if search not in (None, 'codex', 'chatgpt', 'brave'):
        raise ValueError('Unknown web provider')
    if provider=='chatgpt' and search=='codex':
        raise ValueError('Set web.provider="chatgpt" for direct search, or remove [web].')
    if search=='chatgpt' and provider!='chatgpt':
        raise ValueError('Direct ChatGPT search requires provider="chatgpt".')
    if search=='chatgpt' and prefs.get('web_search')=='disabled':
        raise ValueError('Inherited web search is disabled')
    if provider=='codex' or search=='codex':
        from .codex import Codex
        codex = Codex()
        if args.desktop and provider=='codex':
            raise ValueError('Desktop images require a direct provider')
        if args.model and provider=='codex':
            codex.model = args.model
        if search=='codex':
            if codex.search=='disabled':
                raise ValueError('Codex web search is disabled')
            codex.search = web.get('mode',codex.search)
            if codex.search not in ('live','cached','indexed'):
                raise ValueError('Unsupported Codex web mode')
            web['_hosted'] = codex
        cfg.setdefault('turn_seconds',420)
    if search in ('codex','chatgpt'):
        cfg.setdefault('tool_seconds',90)
    root = args.workspace.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Invalid workspace')
    zone = args.timezone or cfg.get('timezone') or os.getenv('TZ')
    if not zone:
        try:
            zone = str(Path('/etc/localtime').resolve()).split('zoneinfo/')[1]
        except IndexError:
            zone = 'UTC'
            warn('Using UTC')
    cfg.update(zone=ZoneInfo(zone), workspace=root, skill=args.skill, profile=args.desktop)
    skills = SkillStore([Path(p).expanduser() for p in cfg.get('skill_roots', ['~/.config/yoke/skills'])], warn)
    if args.command == 'doctor':
        preferred = model_name or prefs.get('model') if provider=='chatgpt' else model_name
        print(dump(dict(provider=provider, model=codex.model if provider=='codex' else preferred,
                        chatgpt=status.get('plan_enabled',False), timezone=zone,
                        skills=list(skills.index()), mcp=list(cfg.get('mcp',{})), search=search,
                        docker=bool(shutil.which('docker')))))
        return 0
    if args.command == 'skills':
        print(dump(skills.index()))
        return 0
    if args.skill and args.skill not in skills.index():
        raise ValueError('Skill unavailable')
    async with AsyncExitStack() as stack:
        if provider=='chatgpt' and args.command!='tools':
            if not status.get('logged_in') or not status.get('plan_enabled'):
                raise ValueError('ChatGPT plan authorization required. Run yoke login.')
            model = await connect_chatgpt(stack, auth)
            await select_model(model, model_name, prefs, cfg)
            if search=='chatgpt':
                web['_hosted'] = model
        tools, external = await build(cfg, stack, skills)
        if args.command == 'tools':
            for t in [*tools,*external]:
                print(t.name, t.source, t.effect)
            print('clock_now builtin read')
            return 0
        if provider=='codex':
            model = codex
        elif provider=='openai':
            if not key or not model_name:
                raise ValueError('Set OPENAI_API_KEY and YOKE_MODEL')
            from openai import AsyncOpenAI
            client = await stack.enter_async_context(AsyncOpenAI(api_key=key, max_retries=0))
            model = responses(client, model_name)
        async def approve(tool, params, resource):
            if machine or not sys.stdin.isatty():
                return False
            note = ' (send screenshot to model)' if tool.effect in ('screen','input') else ''
            return await prompt(f'{tool.name}{note} {dump(params)} {dump(resource)} [y/N] ') == 'y'

        verifier = None
        if args.skill == 'release-check':
            if not any(t.name=='mcp__inventory__get_version' for t in external):
                raise ValueError('inventory.get_version is required')
            if web.get('_hosted'):
                raise ValueError('release-check requires original HTML, not hosted page summaries')
            if not cfg.get('web') or not os.getenv(cfg['web'].get('api_key_env','BRAVE_SEARCH_API_KEY')):
                raise ValueError('Search credentials required')
            from .release import Release
            verifier = Release(cfg['zone'], bool(args.desktop))
        session = Session(cfg, model, tools, skills, Events(machine), approve,
                          external=external, verifier=verifier)
        if args.command == 'run':
            return (await session.turn(args.text))[0]
        while text := await prompt('yoke> '):
            if text == '/exit':
                break
            if (await session.turn(text))[0] == 130:
                return 130
        return 0


def main():
    logging.getLogger('mcp').addHandler(logging.NullHandler())
    logging.getLogger('mcp').propagate = False
    parser = argparse.ArgumentParser(prog='yoke')
    commands = parser.add_subparsers(dest='command', required=True)
    login = commands.add_parser('login', help='Continue with ChatGPT')
    login.add_argument('--no-browser', action='store_true')
    account = login.add_mutually_exclusive_group()
    account.add_argument('--new', action='store_true')
    account.add_argument('--account', metavar='LABEL')
    commands.add_parser('auth').add_argument('action', choices=['status','logout'])
    commands.add_parser('models', help='List eligible ChatGPT models')
    for name in ('run','chat','doctor','skills','tools'):
        sub = commands.add_parser(name)
        sub.add_argument('--workspace', type=Path, default=Path.cwd())
        sub.add_argument('--timezone')
        sub.add_argument('--provider', choices=['chatgpt','openai','responses','codex'])
        sub.add_argument('--model')
        sub.add_argument('--desktop')
        sub.add_argument('--skill')
        sub.add_argument('--json', action='store_true')
        if name=='run':
            sub.add_argument('text')
        if name in ('skills','tools'):
            sub.add_argument('action', choices=['list'])
    try:
        return asyncio.run(start(parser.parse_args()))
    except KeyboardInterrupt:
        return 130
    except Stop as stop:
        warn(stop.reason)
        return stop.code
    except (ValueError, KeyError, ToolError, OSError, TypeError, AuthError) as exc:
        warn('Configuration or I/O error: '+str(exc))
        return 2
