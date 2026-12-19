"""Sign in with ChatGPT for an open-source public client."""
import asyncio
import base64
import hashlib
import secrets
import sys
import webbrowser
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt

ISSUER = 'https://auth.openai.com'
RESOURCE = 'https://api.openai.com/v1'
DYNAMIC = 'dynamic_agent_client'
DIRECT = 'chatgpt.tokens.use.direct'
SCOPE = f'openid profile email offline_access resource.invoke {DIRECT}'
CALLBACK = '/auth/callback'


class AuthError(Exception):
    pass


class TerminalGrantError(AuthError):
    pass


async def authorize(host, account, open_browser):
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    result = asyncio.get_running_loop().create_future()

    async def callback(reader, writer):
        valid = False
        try:
            line = await asyncio.wait_for(reader.readline(), 5)
            method, target, _ = line.decode('ascii').split()
            uri = urlsplit(target)
            fields = parse_qs(uri.query, keep_blank_values=True)
            if (method == 'GET' and uri.path == CALLBACK and fields.get('state') == [state]
                    and not result.done() and all(len(v) == 1 for v in fields.values())):
                result.set_result({k: v[0] for k, v in fields.items()})
                valid = True
        except (TimeoutError, OSError, ValueError):
            pass
        finally:
            status = '200 OK' if valid else '400 Bad Request'
            writer.write((f'HTTP/1.1 {status}\r\nContent-Type: text/plain\r\n'
                          'Cache-Control: no-store\r\nConnection: close\r\n\r\n'
                          'Return to Yoke to check sign-in.').encode())
            writer.close()

    async with await asyncio.start_server(callback, '127.0.0.1', 0) as server:
        port = server.sockets[0].getsockname()[1]
        redirect = f'http://127.0.0.1:{port}{CALLBACK}'
        client_id = account.get('client_id', DYNAMIC)
        params = dict(client_id=client_id, ext_agent_host_id=host, response_type='code',
                      resource=RESOURCE, redirect_uri=redirect, scope=SCOPE, state=state,
                      nonce=nonce, code_challenge_method='S256',
                      code_challenge=challenge.decode().rstrip('='))
        if client_id == DYNAMIC:
            params['agent_name_hint'] = 'Yoke'
        elif account.get('needs_consent'):
            params['prompt'] = 'consent'
        url = ISSUER + '/api/accounts/authorize?' + urlencode(params)
        if not open_browser or not await asyncio.to_thread(webbrowser.open, url):
            print('Continue with ChatGPT (open locally, do not share):', url, file=sys.stderr)
        try:
            reply = await asyncio.wait_for(result, 300)
        except TimeoutError:
            raise AuthError('ChatGPT sign-in timed out.') from None

    issued = reply.get('client_id', client_id)
    if 'error' in reply:
        raise AuthError('ChatGPT authorization declined or failed.')
    if (not issued or issued == DYNAMIC or not reply.get('code')
            or reply.get('iss', ISSUER) != ISSUER
            or client_id not in (DYNAMIC, issued)):
        raise AuthError('Invalid ChatGPT authorization callback.')
    return nonce, dict(grant_type='authorization_code', code=reply['code'],
                       client_id=issued, code_verifier=verifier, redirect_uri=redirect)


async def exchange(client, **form):
    try:
        response = await client.post(ISSUER + '/api/accounts/oauth/token',
                                     data=dict(form, resource=RESOURCE))
    except httpx.HTTPError:
        raise AuthError('ChatGPT token exchange failed. Retry later.') from None
    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        if response.status_code == 200 and form['grant_type'] == 'refresh_token':
            raise TerminalGrantError('Invalid ChatGPT refresh response. Sign in again.') from None
        raise AuthError('ChatGPT token exchange failed. Retry later.') from None
    if response.status_code in (400, 401):
        error = data.get('error')
        if isinstance(error, dict):
            error = error.get('code')
        if error in ('invalid_grant', 'invalid_refresh_token', 'token_expired',
                     'refresh_token_expired', 'refresh_token_invalidated', 'refresh_token_reused'):
            raise TerminalGrantError('ChatGPT authorization expired. Sign in again.')
    if response.status_code != 200:
        raise AuthError(f'ChatGPT token exchange failed (HTTP {response.status_code}).')
    return data


async def identity(client, token, client_id, nonce):
    try:
        keys = (await client.get(ISSUER + '/.well-known/jwks.json')).raise_for_status().json()
        kid = jwt.get_unverified_header(token)['kid']
        key = jwt.PyJWKSet.from_dict(keys)[kid].key
        claims = jwt.decode(token, key, algorithms=['RS256'], audience=client_id,
                            issuer=ISSUER, options={'require': ['exp', 'sub', 'iat']})
        if (not claims['sub'] or (nonce and claims.get('nonce') != nonce)
                or claims.get('azp', client_id) != client_id):
            raise ValueError
        return claims['sub']
    except (httpx.HTTPError, jwt.PyJWTError, KeyError, ValueError, TypeError, AttributeError):
        raise AuthError('Could not verify ChatGPT identity.') from None


async def revoke(client, account):
    endpoint = None
    for delay in (0, 0.5, 1):
        await asyncio.sleep(delay)
        try:
            if not endpoint:
                discovery = await client.get(ISSUER + '/.well-known/openid-configuration')
                endpoint = discovery.raise_for_status().json()['revocation_endpoint']
                if endpoint != ISSUER + '/api/accounts/oauth/revoke':
                    return False
            response = await client.post(endpoint, data=dict(
                token=account['refresh_token'], token_type_hint='refresh_token',
                client_id=account['client_id']))
            if response.status_code < 500:
                return response.status_code == 200
        except httpx.HTTPError:
            continue
        except (ValueError, KeyError, TypeError):
            return False
    return False
