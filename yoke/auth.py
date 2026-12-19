"""Private per-host ChatGPT registrations. No credentials from other apps."""
import asyncio
import fcntl
import json
import os
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from .oauth import (DIRECT, AuthError, TerminalGrantError, authorize, exchange,
                    identity, revoke)


def _valid(account):
    if not isinstance(account, dict):
        return False
    for key in ('client_id', 'subject'):
        if not isinstance(account.get(key), str) or not account[key]:
            return False
    if 'refresh_token' not in account:
        return not any(k in account for k in ('scopes', 'id_token', 'access_token'))
    return (isinstance(account.get('scopes'), list)
            and isinstance(account.get('expires_at'), (float, int))
            and all(isinstance(account.get(k), str) and account[k]
                    for k in ('id_token', 'access_token', 'refresh_token')))


def _clear(account):
    for name in ('access_token', 'id_token', 'refresh_token', 'expires_at', 'scopes'):
        account.pop(name, None)


async def _update(client, account, data, nonce=None):
    try:
        access = data['access_token']
        refresh = data['refresh_token']
        expires = data['expires_in']
        scopes = data.get('scope', ' '.join(account.get('scopes', []))).split()
        if (data['token_type'].lower() != 'bearer' or type(expires) is not int or expires <= 0
                or not isinstance(access, str) or not access or not access.isascii()
                or not access.isprintable() or " " in access
                or not isinstance(refresh, str) or not refresh
                or refresh == account.get('refresh_token')):
            raise ValueError
        if nonce or 'id_token' in data:
            subject = await identity(client, data['id_token'], account['client_id'], nonce)
            if account.get('subject', subject) != subject:
                raise AuthError('ChatGPT account mismatch. Original account unchanged.')
            account.update(subject=subject, id_token=data['id_token'])
    except (KeyError, ValueError, TypeError, AttributeError):
        raise AuthError('Invalid ChatGPT token response.') from None
    account.update(access_token=access, refresh_token=refresh, scopes=scopes,
                   expires_at=time.time() + expires, needs_consent=DIRECT not in scopes)


class Auth:
    def __init__(self, directory=None, *, transport=None):
        self.directory = directory or Path.home() / '.config/yoke/chatgpt'
        self.path = self.directory / 'auth.json'
        self.transport = transport
        self._registration = None

    def _read(self):
        try:
            if self.directory.is_symlink() or self.directory.stat().st_mode & 0o077:
                raise AuthError('ChatGPT credential directory must be private (0700).')
            if self.path.is_symlink() or self.path.stat().st_mode & 0o077:
                raise AuthError('ChatGPT credential file must be private (0600).')
            db = json.loads(self.path.read_text())
            if not (isinstance(db['accounts'], dict) and db['host']
                    and (db['active'] is None or db['active'] in db['accounts'])
                    and all(label == str(i) and _valid(a)
                            for i, (label, a) in enumerate(db['accounts'].items(), 1))):
                raise ValueError
            return db
        except FileNotFoundError:
            return dict(host=uuid.uuid4().urn, accounts={}, active=None)
        except (OSError, KeyError, TypeError, ValueError):
            raise AuthError('Cannot read private ChatGPT credentials.') from None

    def _save(self, db):
        with tempfile.NamedTemporaryFile(dir=self.directory, mode='w', delete_on_close=False) as f:
            json.dump(db, f)
            f.close()
            os.replace(f.name, self.path)

    @asynccontextmanager
    async def _locked(self):
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            if self.directory.is_symlink():
                raise AuthError('Refusing symlinked credential directory.')
            with (self.directory / '.lock').open('a') as lock:
                # Serialize rotating refresh tokens across CLI processes.
                for _ in range(600):
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        await asyncio.sleep(.05)
                else:
                    raise AuthError('Another ChatGPT sign-in is in progress.')
                async with httpx.AsyncClient(transport=self.transport, timeout=10,
                                             trust_env=False, follow_redirects=False) as client:
                    yield self._read(), client
        except OSError:
            raise AuthError('Could not access local ChatGPT session or callback.') from None

    def status(self):
        db = self._read()
        active = db['accounts'].get(db['active'], {})
        return dict(logged_in=bool(active.get('refresh_token')),
                    plan_enabled=DIRECT in active.get('scopes', []),
                    active=db['active'], accounts=list(db['accounts']))

    async def login(self, open_browser=True, new=False, account=None):
        async with self._locked() as (db, client):
            accounts = db['accounts']
            if account is not None and (new or account not in accounts):
                raise AuthError('Select one saved ChatGPT account or add a new one.')
            label = (None if new else account or db['active']) or str(len(accounts) + 1)
            selected = accounts.get(label, {}).copy()
            if not self.path.exists():
                self._save(db)
            for attempt in range(2):
                nonce, form = await authorize(db['host'], selected, open_browser)
                issued = form['client_id']
                if any(a['client_id'] == issued for k, a in accounts.items() if k != label):
                    raise AuthError('Select the existing ChatGPT registration.')
                selected['client_id'] = issued
                try:
                    data = await exchange(client, **form)
                    break
                except TerminalGrantError:
                    if attempt:
                        raise
            _clear(selected)
            await _update(client, selected, data, nonce)
            accounts[label] = selected
            db['active'] = label
            self._save(db)
            self._registration = None
            return self.status()

    async def token(self):
        async with self._locked() as (db, client):
            account = db['accounts'].get(db['active'], {})
            if not account.get('refresh_token'):
                raise AuthError('Sign in with ChatGPT first.')
            registration = account['client_id'], account['subject']
            if self._registration is not None and self._registration != registration:
                raise AuthError('ChatGPT account changed. Restart the session.')
            if DIRECT in account['scopes'] and account['expires_at'] <= time.time() + 60:
                try:
                    data = await exchange(client, grant_type='refresh_token',
                                          client_id=account['client_id'],
                                          refresh_token=account['refresh_token'])
                except TerminalGrantError:
                    _clear(account)
                    self._save(db)
                    raise
                try:
                    await _update(client, account, data)
                except AuthError:
                    # A successful exchange may already have consumed the old token.
                    _clear(account)
                    self._save(db)
                    raise AuthError('Invalid ChatGPT refresh response. Sign in again.') from None
                self._save(db)
            if DIRECT not in account['scopes']:
                raise AuthError('ChatGPT plan usage disabled. Sign in again to enable it.')
            self._registration = registration
            return account['access_token']

    async def logout(self):
        async with self._locked() as (db, client):
            account = db['accounts'].get(db['active'], {})
            if account.get('refresh_token'):
                try:
                    confirmed = await revoke(client, account)
                finally:
                    _clear(account)
                    self._save(db)
                if not confirmed:
                    raise AuthError('Signed out locally. Remote revocation unconfirmed. '
                                    'Disconnect Yoke in ChatGPT Settings.')
