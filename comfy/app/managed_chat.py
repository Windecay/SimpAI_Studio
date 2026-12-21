import asyncio
import ipaddress
import os
import time
from contextvars import ContextVar
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

from app import chat


turn = ContextVar('managed_chat_turn', default=None)


async def authorized_turn():
    current = turn.get()
    if current:
        credentials = current[0]
        if await chat.PromptServer.instance.managed_chat.verify(*credentials) == credentials[0]:
            return current
    raise PermissionError('Chat requires a valid Studio session')


class ManagedChat:
    def __init__(self, server):
        self.server = server
        self.port = int(os.environ.pop('SIMPAI_CHAT_AUTH_PORT'))
        self.secret = os.environ.pop('SIMPAI_CHAT_AUTH_SECRET')
        self.cookie = f'simpai_chat_{self.port}'
        self.pending = {}
        self.expected_sockets = {}

    @staticmethod
    def _loopback(remote):
        try:
            return bool(remote and ipaddress.ip_address(remote).is_loopback)
        except ValueError:
            return False

    async def verify(self, ticket, ua, local):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
                async with client.post(f'http://127.0.0.1:{self.port}/verify', allow_redirects=False,
                                       headers={'Authorization': 'Bearer ' + self.secret},
                                       json={'ticket': ticket, 'user_agent': ua, 'loopback': local}) as response:
                    if response.status == 200:
                        result = await response.json()
                        if result.get('role') in ('local', 'admin') and result.get('session'):
                            return result['session']
        except (aiohttp.ClientError, TimeoutError, ValueError):
            pass
        return None

    async def authorize(self, request, entry=False):
        ua = request.headers.get('User-Agent', '')
        local = self._loopback(request.remote)
        ticket = request.query.get('p') if entry else None
        session = request.cookies.get(self.cookie, '')
        if ticket:
            result = await self.verify(ticket, ua, local)
            if result:
                return result
        if session:
            result = await self.verify(session, ua, local)
            if result == session:
                return session
        if entry and local:
            return await self.verify('', ua, True)
        return None

    async def index(self, request):
        session = await self.authorize(request, entry=True)
        if not session:
            raise web.HTTPForbidden(text='请从 Studio 重新进入工作流')
        response = (web.HTTPFound(location='./') if 'p' in request.query else
                    web.FileResponse(os.path.join(self.server.web_root, 'index.html')))
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.set_cookie(self.cookie, session, httponly=True, secure=request.secure, samesite='Lax')
        return response

    async def require(self, request, sid=None):
        origin = request.headers.get('Origin')
        if origin and urlsplit(origin).netloc != request.host:
            raise web.HTTPForbidden()
        session = await self.authorize(request)
        if not session:
            raise web.HTTPForbidden()
        if sid is not None:
            metadata = self.server.sockets_metadata.get(sid)
            if metadata is not None:
                if metadata.get('chat_session') != session:
                    raise web.HTTPForbidden()
            else:
                now = time.monotonic()
                self.expected_sockets = {key: value for key, value in self.expected_sockets.items() if value[1] > now}
                self.expected_sockets[sid] = (session, now + 120)
        return session

    def claim_socket(self, sid, session):
        expected = self.expected_sockets.pop(sid, None)
        if expected is not None:
            if expected[1] <= time.monotonic() or session != expected[0]:
                raise web.HTTPForbidden()
        existing = self.server.sockets_metadata.get(sid, {}).get('chat_session')
        if existing and existing != session:
            raise web.HTTPForbidden()

    def on_socket_connected(self, sid, session):
        if not session:
            return
        for waiter in self.pending.values():
            if waiter.client_id == sid and waiter.session == session:
                self.server.send_sync('chat.waiting', dict(waiter.payload), sid)

    async def visible_history(self, request, history):
        if not history:
            return history
        if request.cookies.get(self.cookie) and await self.authorize(request):
            return history
        return {pid: record for pid, record in history.items()
                if not any(node.get('class_type') in ('Chat', 'ChatInput')
                           for node in record['prompt'][2].values())}

    async def cancel(self, request, pid):
        waiter = self.pending.get(pid)
        if waiter is None:
            return False
        if await self.require(request) != waiter.session:
            raise web.HTTPForbidden()
        if self.pending.get(pid) is not waiter:
            return False
        self.finish(pid)
        return True

    def finish(self, prompt_id):
        waiter = self.pending.pop(prompt_id, None)
        if waiter is None:
            return
        waiter.timeout.cancel()
        chat.waiters.pop(waiter.payload['request_id'], None)
        self.server.send_sync('chat.input_closed', {k: waiter.payload[k] for k in ('prompt_id', 'request_id', 'node_id')}, waiter.client_id)
        if not waiter.answered.is_set():
            self.server.send_sync('executing', {'node': None, 'prompt_id': prompt_id}, waiter.client_id)

    def waiting_filenames(self):
        return [waiter.payload['filename'] for waiter in self.pending.values()]

    def prepare(self, item, session, request):
        credentials = (session, request.headers.get('User-Agent', ''), self._loopback(request.remote))
        _, pid, graph, extra, targets, sensitive = item
        sid = extra['client_id']
        inputs = [key for key, node in graph.items() if node['class_type'] == 'ChatInput']
        if not inputs:
            sensitive['_studio_chat'] = (credentials, None, None)
            return False
        chats = [key for key, node in graph.items() if node['class_type'] == 'Chat' and key in targets]
        matches = []
        for key in chats:
            node = graph[key]
            link = node['inputs'].get('text')
            if isinstance(link, list) and link and link[0] in graph and graph[link[0]]['inputs'].get('prompt') == [inputs[0], 0]:
                matches.append((key, link[0], node['inputs'].get('filename')))
        if len(inputs) != 1 or len(chats) != 1 or len(matches) != 1:
            raise web.HTTPBadRequest(text='请连接一组 Chat Input → Generate Text → Chat')
        node_id, generator, filename = matches[0]
        if self.server.prompt_queue.get_prompt_item(pid) is not None:
            raise web.HTTPConflict(text='任务已存在')
        if pid in self.pending or len(self.pending) >= 32:
            raise web.HTTPConflict(text='等待输入的任务重复或过多')
        try:
            waiter = chat.Waiter(pid, sid, node_id, inputs[0], generator, filename)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc
        waiter.session = session
        waiter.credentials = credentials
        waiter.item = item
        waiter.timeout = asyncio.get_running_loop().call_later(900, self.finish, pid)
        self.pending[pid] = waiter
        chat.waiters[waiter.payload['request_id']] = waiter
        self.server.send_sync('chat.waiting', dict(waiter.payload), sid)
        return True

    def enqueue(self, waiter, text):
        item = waiter.item
        item[5]['_studio_chat'] = (waiter.credentials, waiter.payload['input_node_id'], text)
        if self.server.prompt_queue.put_if_absent(item) is not None:
            self.finish(item[1])
            raise web.HTTPConflict(text='任务已存在')
        return item[1]
