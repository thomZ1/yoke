"""Synthetic OpenAI endpoints and browser. No external network or credentials."""
import asyncio
import base64
import hashlib
import json
import os
import time
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from yoke.auth import Auth, AuthError
from yoke.oauth import DIRECT, DYNAMIC, ISSUER, RESOURCE, SCOPE


@pytest.fixture
def provider(monkeypatch, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    attempts = []
    info = dict(attempts=attempts, refreshes=[], claims={}, reply={})

    async def listen(callback, host, port):
        assert (host, port) == ('127.0.0.1', 0)
        server = AsyncMock()
        sock = Mock()
        sock.getsockname.return_value = (host, 54321)
        server.sockets = [sock]
        info.update(callback=callback, loop=asyncio.get_running_loop())
        return server

    def browser(url):
        params = dict(parse_qsl(urlsplit(url).query))
        attempts.append(params)
        callback = params['redirect_uri']
        assert callback.startswith('http://127.0.0.1:')

        def submit(fields):
            if os.getenv('YOKE_TEST_LOOPBACK') == '1':
                with httpx.Client(trust_env=False) as client:
                    response = client.get(callback, params=fields)
                    return f'{response.status_code} {response.reason_phrase}'.encode()
            target = urlsplit(callback).path + '?' + urlencode(fields)
            reader, writer = AsyncMock(), Mock()
            reader.readline.return_value = f'GET {target} HTTP/1.1\r\n'.encode()
            handler = info['callback'](reader, writer)
            asyncio.run_coroutine_threadsafe(handler, info['loop']).result(timeout=2)
            return writer.write.call_args.args[0]

        assert b'400 Bad Request' in submit({'state': 'wrong'})
        query = dict(state=params['state'], code='test-code')
        if params['client_id'] == DYNAMIC:
            query['client_id'] = info.get('issued', 'client1')
        query.update(info['reply'])
        assert b'200 OK' in submit(query)
        return True

    def server(request):
        path = request.url.path
        assert request.url.host == 'auth.openai.com'
        if path == '/.well-known/jwks.json':
            return httpx.Response(200, json={'keys': [dict(jwk, kid='key')]})
        if path == '/.well-known/openid-configuration':
            return httpx.Response(200, json={'revocation_endpoint':
                                             ISSUER + '/api/accounts/oauth/revoke'})
        form = dict(parse_qsl(request.content.decode()))
        if path == '/api/accounts/oauth/revoke':
            info['revoked'] = form
            return httpx.Response(info.get('revoke', 200))
        assert path == '/api/accounts/oauth/token'
        assert form['resource'] == RESOURCE and 'client_secret' not in form
        if form['grant_type'] == 'refresh_token':
            info['refreshes'].append(form)
            assert 'scope' not in form
            if 'error' in info:
                return httpx.Response(400, json={'error': info['error']})
            return httpx.Response(200, json=dict(access_token='renewed', token_type='Bearer',
                                                 refresh_token=info.get('rotation', 'rotated'), expires_in=3600))
        params = attempts[-1]
        assert form['client_id'] != DYNAMIC
        assert form['redirect_uri'] == params['redirect_uri']
        digest = hashlib.sha256(form['code_verifier'].encode()).digest()
        assert base64.urlsafe_b64encode(digest).decode().rstrip('=') == params['code_challenge']
        now = int(time.time())
        claims = dict(iss=ISSUER, aud=form['client_id'], sub='subject', iat=now,
                      exp=now + 600, nonce=params['nonce'])
        claims.update(info['claims'])
        token = jwt.encode(claims, key, algorithm='RS256', headers={'kid': 'key'})
        info['id'] = token
        return httpx.Response(200, json=dict(id_token=token, access_token='private-access',
                                             refresh_token='private-refresh', token_type='Bearer',
                                             scope=info.get('scope', SCOPE), expires_in=10))

    if os.getenv('YOKE_TEST_LOOPBACK') != '1':
        monkeypatch.setattr('asyncio.start_server', listen)
    monkeypatch.setattr('webbrowser.open', browser)
    info['browser'] = browser
    return Auth(tmp_path / 'private', transport=httpx.MockTransport(server)), info


async def test_accounts_and_rotation(provider, capsys):
    auth, info = provider
    assert not auth.status()['logged_in'] and not auth.directory.exists()
    assert (await auth.login())['plan_enabled']
    initial = info['attempts'][0]
    assert initial['agent_name_hint'] == 'Yoke'
    assert initial['client_id'] == DYNAMIC
    assert auth.path.stat().st_mode & 0o777 == 0o600
    assert auth.directory.stat().st_mode & 0o777 == 0o700
    assert await asyncio.gather(auth.token(), auth.token()) == ['renewed'] * 2
    assert len(info['refreshes']) == 1
    assert info['refreshes'][0]['refresh_token'] == 'private-refresh'
    await auth.logout()
    assert info['revoked'] == dict(client_id='client1', token='rotated',
                                  token_type_hint='refresh_token')
    assert 'rotated' not in auth.path.read_text() and not auth.status()['logged_in']
    await auth.login()
    returning = info['attempts'][-1]
    assert returning['client_id'] == 'client1' and 'agent_name_hint' not in returning
    assert 'id_token_hint' not in returning
    assert returning['ext_agent_host_id'] == initial['ext_agent_host_id']
    old_token = info['id']
    info['issued'] = 'client2'
    await auth.login(new=True)
    assert auth.status()['active'] == '2'
    await auth.login(account='1')
    assert auth.status()['accounts'] == ['1', '2']
    assert 'id_token_hint' not in info['attempts'][-1]
    visible = capsys.readouterr().err + json.dumps(auth.status())
    assert 'authorize?' not in visible and old_token not in visible and 'private-' not in visible


@pytest.mark.parametrize('claim,value', [('sub', 'other'), ('iss', 'wrong'), ('aud', 'wrong'),
                                         ('nonce', 'wrong'), ('exp', 1)])
async def test_reject_identity_change(provider, claim, value):
    auth, info = provider
    await auth.login()
    snapshot = auth.path.read_bytes()
    info['claims'][claim] = value
    with pytest.raises(AuthError):
        await auth.login()
    assert snapshot == auth.path.read_bytes()


async def test_decline_and_missing_grant(provider):
    auth, info = provider
    for reply in [dict(error='access_denied'), dict(client_id='')]:
        info['reply'] = reply
        with pytest.raises(AuthError):
            await auth.login()
        assert 'id' not in info
    info.update(scope='openid', reply={})
    status = await auth.login()
    assert status['logged_in'] and not status['plan_enabled']
    with pytest.raises(AuthError, match='disabled'):
        await auth.token()
    info['scope'] = DIRECT
    await auth.login()
    assert info['attempts'][-1]['prompt'] == 'consent'
    info['reply'] = dict(client_id='other')
    with pytest.raises(AuthError, match='callback'):
        await auth.login()


async def test_refresh_errors(provider):
    auth, info = provider
    await auth.login()
    info['error'] = 'server_error'
    with pytest.raises(AuthError):
        await auth.token()
    assert auth.status()['logged_in']
    info['error'] = 'invalid_grant'
    with pytest.raises(AuthError):
        await auth.token()
    assert not auth.status()['logged_in']
    assert auth.status()['accounts'] == ['1']


async def test_logout_failed_revocation(provider):
    auth, info = provider
    await auth.login()
    info['revoke'] = 400
    with pytest.raises(AuthError, match='unconfirmed'):
        await auth.logout()
    assert not auth.status()['logged_in']
    assert info['id'] not in auth.path.read_text()


async def test_manual_sign_in(provider, capsys, monkeypatch):
    auth, info = provider
    monkeypatch.setattr('webbrowser.open', Mock(side_effect=AssertionError))
    task = asyncio.create_task(auth.login(open_browser=False))
    async with asyncio.timeout(2):
        while not (output := capsys.readouterr().err):
            await asyncio.sleep(.01)
    url = output.split()[-1]
    assert url.startswith(ISSUER + '/api/accounts/authorize?')
    await asyncio.to_thread(info['browser'], url)
    assert (await task)['logged_in']


async def test_credentials_fail_closed(provider):
    auth, _ = provider
    await auth.login()
    auth.path.chmod(0o644)
    with pytest.raises(AuthError, match='private'):
        await auth.token()
    auth.path.chmod(0o600)
    auth.path.write_text('invalid credentials')
    with pytest.raises(AuthError, match='Cannot read'):
        await auth.login()


@pytest.mark.parametrize('rotation', [None, '', 'private-refresh'])
async def test_invalid_rotation_requires_login(provider, rotation):
    auth, info = provider
    await auth.login()
    info['rotation'] = rotation
    with pytest.raises(AuthError, match='Sign in again'):
        await auth.token()
    assert not auth.status()['logged_in']
    assert 'private-refresh' not in auth.path.read_text()


async def test_account_pinned_for_session(provider):
    auth, info = provider
    await auth.login()
    await auth.token()
    info['issued'] = 'client2'
    other = Auth(auth.directory, transport=auth.transport)
    await other.login(new=True)
    with pytest.raises(AuthError, match='account changed'):
        await auth.token()
    assert len(info['refreshes']) == 1
    await auth.login(account='2')
    assert await auth.token() == 'renewed'
