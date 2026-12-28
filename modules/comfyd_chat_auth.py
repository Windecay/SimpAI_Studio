"""In-process authority for managed Comfy Chat entry tickets and sessions."""

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from modules.identity_session import resolve_session

_ENTRY_TTL = 3600
_SESSION_TTL = 8 * 3600
_LIMIT = 1024
_server = None
_start_lock = threading.Lock()


@dataclass
class _Grant:
    ua_hash: str
    expires: float
    credential: str = field(default='', repr=False)
    loopback_only: bool = False
    redeemed: bool = False
    shareable: bool = False


class _Authority:
    def __init__(self):
        self.lock = threading.Lock()
        self.grants = {}
        self.token = None
        self.admin = None

    def _refresh(self):
        import shared
        # access_mode.get_access_mode falls back to local on identity errors.
        token = shared.token
        admin = token.get_admin_did()
        if not isinstance(admin, str) or admin == 'Unknown' or admin != admin.strip():
            raise ValueError('Unavailable Studio identity')
        if self.token is not token or self.admin != admin:
            self.grants.clear()
            self.token, self.admin = token, admin
        now = time.monotonic()
        for key in [k for k, g in self.grants.items() if g.expires <= now]:
            del self.grants[key]

    def _authorized(self, grant):
        if not self.admin:
            return True
        result = resolve_session(self.token, grant.credential, grant.ua_hash)
        return (result['status'] == 'valid' and result['did'] == self.admin
                and self.token.is_guest(self.admin) is False and self.token.is_admin(self.admin) is True)

    def _store(self, grant):
        if len(self.grants) >= _LIMIT:
            del self.grants[next(iter(self.grants))]
        key = secrets.token_urlsafe(32)
        self.grants[key] = grant
        return key

    def issue(self, state, *, shareable=False):
        with self.lock:
            self._refresh()
            ua_hash = state['ua_hash']
            if not isinstance(ua_hash, str) or len(ua_hash) != 64:
                return ''
            grant = _Grant(ua_hash, time.monotonic() + _ENTRY_TTL, shareable=bool(shareable))
            if self.admin:
                if state['user'].get_did() != self.admin:
                    return ''
                grant.credential = state['__session']
                if not grant.credential or not self._authorized(grant):
                    return ''
            return self._store(grant)

    def verify(self, ticket, user_agent, loopback):
        if not isinstance(ticket, str) or not isinstance(user_agent, str) or not isinstance(loopback, bool):
            return None
        ua_hash = hashlib.sha256(user_agent.encode('utf-8')).hexdigest()
        with self.lock:
            self._refresh()
            if not ticket and loopback and not self.admin:
                grant = _Grant(ua_hash, 0, loopback_only=True)
            else:
                grant = self.grants.get(ticket)
                if not grant or (not grant.shareable and grant.ua_hash != ua_hash) or (grant.loopback_only and not loopback):
                    return None
                if not self._authorized(grant):
                    del self.grants[ticket]
                    return None
            if grant.shareable:
                if not grant.redeemed:
                    grant.redeemed = True
                    grant.expires = time.monotonic() + _SESSION_TTL
            elif not grant.redeemed:
                self.grants.pop(ticket, None)
                grant.redeemed = True
                grant.expires = time.monotonic() + _SESSION_TTL
                ticket = self._store(grant)
            return {'role': 'admin' if self.admin else 'local', 'session': ticket}


class _Handler(BaseHTTPRequestHandler):
    timeout = 3

    def log_message(self, *args):
        pass

    def send_error(self, code, message=None, explain=None):
        super().send_error(403)

    def do_POST(self):
        result = None
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if (self.path == '/verify' and 0 < size <= 16384
                    and secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + self.server.secret)):
                result = self.server.authority.verify(**json.loads(self.rfile.read(size)))
        except Exception:
            result = None
        body = json.dumps(result or {}).encode('utf-8')
        self.send_response(200 if result else 403)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def ensure_chat_auth():
    global _server
    with _start_lock:
        if _server is None:
            server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
            server.secret = secrets.token_urlsafe(32)
            server.authority = _Authority()
            threading.Thread(target=server.serve_forever, daemon=True, name='ComfydChatAuth').start()
            _server = server
        os.environ['SIMPAI_CHAT_AUTH_PORT'] = str(_server.server_port)
        os.environ['SIMPAI_CHAT_AUTH_SECRET'] = _server.secret


def issue_entry_ticket(state, *, shareable=False):
    try:
        return _server.authority.issue(state, shareable=shareable) if _server else ''
    except Exception:
        return ''
