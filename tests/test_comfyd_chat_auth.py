import ast
import hashlib
import http.client
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules import comfyd_chat_auth as auth


class ChatAuthTests(unittest.TestCase):
    def setUp(self):
        self.token = Mock()
        self.token.get_admin_did.return_value = 'admin'
        self.token.is_admin.return_value = True
        self.token.is_guest.return_value = False
        self.token.resolve_sstoken.return_value = json.dumps(dict(
            did='admin', status='valid', sstoken='s2_synthetic', expires_in=3600))
        self.shared = SimpleNamespace(token=self.token, sysinfo={'loopback_port': 12345})
        self.enterContext(patch.dict(sys.modules, shared=self.shared))
        self.enterContext(patch.dict(os.environ))
        self.enterContext(patch.object(auth, '_server', None))
        self.state = {'ua_hash': hashlib.sha256(b'browser').hexdigest(), '__session': 's2_synthetic',
                      'user': SimpleNamespace(get_did=lambda: 'admin')}
        auth.ensure_chat_auth()
        self.server = auth._server
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def verify(self, ticket='', ua='browser', loopback=True, status=403, secret=None):
        connection = http.client.HTTPConnection('127.0.0.1', int(os.environ['SIMPAI_CHAT_AUTH_PORT']), timeout=3)
        try:
            body = json.dumps(dict(ticket=ticket, user_agent=ua, loopback=loopback))
            connection.request('POST', '/verify', body, {
                'Authorization': 'Bearer ' + (secret or os.environ['SIMPAI_CHAT_AUTH_SECRET'])})
            response = connection.getresponse()
            self.assertEqual(response.status, status)
            data = json.loads(response.read())
            if status == 403:
                self.assertEqual(data, {})
            return data
        finally:
            connection.close()

    def test_admin_single_use_and_live_recheck(self):
        auth.ensure_chat_auth()
        self.assertIs(auth._server, self.server)
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        self.verify()
        ticket = auth.issue_entry_ticket(self.state)
        self.token.resolve_sstoken.assert_called_once_with('s2_synthetic', self.state['ua_hash'])
        self.verify(ticket, secret='incorrect')
        self.verify(ticket, ua='different')
        result = self.verify(ticket, status=200)
        self.assertEqual(result['role'], 'admin')
        session = result['session']
        self.assertNotIn('s2_synthetic', ticket + session)
        self.verify(ticket)
        self.verify(session, ua='different')
        self.assertEqual(self.verify(session, status=200), result)
        self.assertEqual(self.token.resolve_sstoken.call_count, 3)
        self.token.is_admin.return_value = False
        self.verify(session)
        self.assertFalse(auth.issue_entry_ticket(self.state))
        self.token.is_admin.return_value = True
        self.verify(session)

    def test_reject_guest_mismatch_invalid_and_unavailable(self):
        self.assertFalse(auth.issue_entry_ticket(dict(self.state, user=SimpleNamespace(get_did=lambda: 'guest'))))
        ticket = auth.issue_entry_ticket(self.state)
        self.token.is_guest.return_value = True
        self.verify(ticket)
        self.assertFalse(auth.issue_entry_ticket(self.state))
        self.token.is_guest.return_value = False
        ticket = auth.issue_entry_ticket(self.state)
        self.token.resolve_sstoken.return_value = json.dumps(dict(
            did='other', status='valid', sstoken='s2_synthetic', expires_in=3600))
        self.verify(ticket)
        self.assertFalse(auth.issue_entry_ticket(self.state))
        self.token.resolve_sstoken.return_value = '{"status":"expired"}'
        self.assertFalse(auth.issue_entry_ticket(self.state))
        self.token.get_admin_did.side_effect = RuntimeError()
        self.verify()
        self.assertFalse(auth.issue_entry_ticket(self.state))
        self.shared.token = None
        self.verify()

    def test_local_loopback_scope_and_mode_changes(self):
        old = auth.issue_entry_ticket(self.state)
        self.token.get_admin_did.return_value = ''
        self.verify(old)
        self.verify(loopback=False)
        self.verify(loopback='false')
        self.verify('invalid')
        direct = self.verify(status=200)
        self.assertEqual(direct['role'], 'local')
        self.verify(direct['session'], loopback=False)
        entry = auth.issue_entry_ticket({'ua_hash': self.state['ua_hash']})
        result = self.verify(entry, loopback=False, status=200)
        self.verify(entry)
        self.assertEqual(self.verify(result['session'], loopback=False, status=200), result)
        self.token.get_admin_did.return_value = 'admin'
        self.verify(result['session'])
        self.verify(old)

    def test_limit_and_expiry(self):
        with patch.object(auth, '_LIMIT', 1):
            first = auth.issue_entry_ticket(self.state)
            second = auth.issue_entry_ticket(self.state)
            self.verify(first)
            self.server.authority.grants[second].expires = 0
            self.verify(second)
            session = self.verify(auth.issue_entry_ticket(self.state), status=200)['session']
            self.server.authority.grants[session].expires = 0
            self.verify(session)

    def test_entry_url(self):
        path = Path(__file__).resolve().parents[1] / 'enhanced' / 'topbar.py'
        fn = next(node for node in ast.parse(path.read_text(encoding='utf-8-sig')).body
                  if isinstance(node, ast.FunctionDef) and node.name == 'update_comfyd_url')
        args = SimpleNamespace(listen='localhost', webroot='/studio/prefix/')
        ctx = dict(shared=self.shared, sys=sys, args_manager=SimpleNamespace(args=args), is_local_mode=lambda: False)
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(path), 'exec'), ctx)
        html = ctx['update_comfyd_url'](self.state)
        self.assertIn('http://localhost:12345/studio/prefix/?p=', html)
        self.assertNotIn('s2_synthetic', html)
        self.verify(html.split('?p=')[1].split('"')[0], status=200)
        self.token.is_admin.return_value = False
        self.assertEqual(ctx['update_comfyd_url'](self.state), '')
