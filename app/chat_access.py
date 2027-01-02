"""Chat-only links are separate from MAX accounts and cannot authorize panel routes."""
import asyncio
import hmac
import secrets
import time
import uuid

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .ai_chat import Chat, ChatRequest, TURBO, _endpoint, warm_turbo


class LinkName(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class ChatAccess:
    def __init__(self, gateway):
        self.gateway = gateway
        self.rooms = {}
        self.warm_task = None
        self.next_warm = 0
        self.install(gateway.control)

    def start(self):
        with self.gateway.db as db:
            db.execute('''CREATE TABLE IF NOT EXISTS chat_links(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
                created REAL NOT NULL, last_seen REAL)''')

    def allowed(self, uid):
        if uid == 'admin':
            return True
        row = self.gateway.db.execute("SELECT enabled FROM modules WHERE uid=? AND module='ai_chat'", (uid,)).fetchone()
        return bool(row and row[0])

    async def revoke(self, uid):
        chat = self.rooms.pop(uid, None)
        if chat is not None:
            await chat.stop()

    async def close(self):
        if self.warm_task is not None:
            self.warm_task.cancel()
            await asyncio.gather(self.warm_task, return_exceptions=True)
        for uid in list(self.rooms):
            await self.revoke(uid)

    def preheat(self):
        # A single opportunistic warm-up for the whole instance, never per guest.
        now = time.monotonic()
        if now < self.next_warm or (self.warm_task and not self.warm_task.done()):
            return
        self.next_warm = now + 60
        try:
            base = _endpoint(None, self.gateway.news.settings)
        except ValueError:
            return
        self.warm_task = asyncio.create_task(warm_turbo(base, self.gateway.root))

    async def resolve(self, request: Request):
        # Resolve at request time, including after a slow POST body. A conversation
        # never holds the MAX account lock while waiting for the model.
        g = self.gateway
        if 'x-user-id' in request.headers:
            raise HTTPException(403, 'Чат доступен только владельцу')
        auth = request.headers.get('authorization', '')
        key = auth[7:] if auth.startswith('Bearer ') else ''
        denied = HTTPException(401, 'Ключ или ссылка недействительны')
        if not key:
            raise denied
        if hmac.compare_digest(key.encode(), g.admin_key.encode()):
            uid, directory = 'admin', g.root
        elif key.startswith('maxchat_'):
            row = g.db.execute('SELECT id,last_seen FROM chat_links WHERE token_hash=?', (g.digest(key),)).fetchone()
            if not row:
                raise denied
            uid, directory = 'link:' + row['id'], g.root / 'chat-links' / row['id']
            if not row['last_seen'] or time.time() - row['last_seen'] >= 60:
                with g.db:
                    g.db.execute('UPDATE chat_links SET last_seen=? WHERE id=?', (time.time(), row['id']))
        else:
            row = g.db.execute('SELECT id FROM users WHERE enabled=1 AND key_hash=?', (g.digest(key),)).fetchone()
            if not row:
                raise denied
            uid = row['id']
            if not self.allowed(uid):
                raise HTTPException(403, 'Доступ к чату выключен администратором')
            directory = g.root / 'users' / uid
        if uid not in self.rooms:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Only the server administrator's local model endpoint is used.
            self.rooms[uid] = Chat(directory, g.news.settings, root=g.root)
        return self.rooms[uid]

    def install(self, api):
        g = self.gateway

        @api.get('/api/admin/chat-links')
        async def links():
            return {'links': [dict(r) for r in g.db.execute(
                'SELECT id,name,created,last_seen FROM chat_links ORDER BY created DESC')]}

        @api.post('/api/admin/chat-links', status_code=201)
        async def create_link(body: LinkName):
            name = body.name.strip()
            if not name:
                raise HTTPException(422, 'Укажите имя для ссылки')
            ident, token = uuid.uuid4().hex, 'maxchat_' + secrets.token_urlsafe(32)
            with g.db:
                g.db.execute('INSERT INTO chat_links(id,name,token_hash,created) VALUES(?,?,?,?)',
                             (ident, name, g.digest(token), time.time()))
            return {'id': ident, 'name': name, 'token': token}

        @api.delete('/api/admin/chat-links/{ident}')
        async def revoke_link(ident: str):
            with g.db:
                if not g.db.execute('DELETE FROM chat_links WHERE id=?', (ident,)).rowcount:
                    raise HTTPException(404, 'Ссылка не найдена')
            await self.revoke('link:' + ident)
            return {'revoked': True}

        @api.get('/api/ai-chat')
        async def history(room=Depends(self.resolve)):
            state = room.state()
            if not state['busy'] and state['model'] == TURBO:
                self.preheat()
            return state

        @api.post('/api/ai-chat')
        async def message(body: ChatRequest, room=Depends(self.resolve)):
            return room.answer(body)

        @api.post('/api/ai-chat/stop')
        async def stop(room=Depends(self.resolve)):
            return await room.stop()

        @api.delete('/api/ai-chat')
        async def clear(room=Depends(self.resolve)):
            return await room.clear()
