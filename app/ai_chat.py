"""Private per-account chat with a local Ollama server."""
import asyncio
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Literal

import aiohttp
import anyio
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator
from starlette.responses import StreamingResponse

TURBO, FAST, DEEP = 'qwen2.5:1.5b', 'qwen2.5:3b', 'qwen3:8b'
PROFILE = 'ai-chat-cpu.json'
DOCKER, LOOPBACK = 'http://ollama:11434', 'http://127.0.0.1:11434'
HEARTBEAT_SECONDS = 15


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    model: Literal['qwen2.5:1.5b', 'qwen2.5:3b', 'qwen3:8b'] = TURBO
    revision: int = Field(ge=0, strict=True)

    @field_validator('message')
    @classmethod
    def clean(cls, value):
        if not value.strip():
            raise ValueError('Введите сообщение')
        return value.strip()


def _endpoint(override, settings):
    url = override if override is not None else os.environ.get('AI_CHAT_OLLAMA')
    if url is None:
        # News URLs are editable by the user. Never send a conversation to a custom URL.
        news_url = getattr(settings(), 'ollama', None)
        return news_url if news_url in (DOCKER, LOOPBACK) else DOCKER
    url = url.rstrip('/')
    if url == DOCKER:
        return url
    match = re.fullmatch(r'http://(127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})', url)
    if not match or not 1 <= int(match[2]) <= 65535:
        raise ValueError('Недопустимый адрес локального сервера')
    return url.replace('localhost', '127.0.0.1')


def _threads(root):
    """Only the administrator's chat benchmark can set the common CPU profile."""
    try:
        profile = json.loads((root / PROFILE).read_text(encoding='utf-8'))
        if isinstance(profile, dict) and profile.get('model') == TURBO:
            count = profile.get('threads')
            if type(count) is int and 0 <= count <= 256:
                return count
    except (ValueError, OSError):
        pass
    return 0


def _runner(model, threads):
    if model == TURBO:
        context, predict = 4096, 224
    elif model == FAST:
        context, predict = 4096, 512
    else:
        context, predict = 8192, 4096
    options = {'num_ctx': context, 'num_predict': predict}
    if model == TURBO and threads:
        options['num_thread'] = threads
    return {'model': model, 'keep_alive': '1h' if model == TURBO else '30m',
            'think': model == DEEP, 'options': options}


def _payload(body, history, threads=0):
    runner = _runner(body.model, threads)
    options = runner['options']
    deep = body.model == DEEP
    turbo = body.model == TURBO
    system = 'Отвечай на языке пользователя. Если не знаешь ответ, скажи об этом.'
    if turbo:
        system = ('Отвечай на языке вопроса. Сразу дай точный ответ в 1–3 предложениях, '
                  'если не просят подробнее. Не выдумывай факты.')
    elif not deep:
        system += ' Пиши кратко и по существу.'
    # Reserve room for the reply. Estimate previous turns conservatively by UTF-8 bytes.
    remaining = options['num_ctx'] - options['num_predict'] - 192 - len(body.message.encode())
    start = len(history)
    # Keep a stable runner size even for pasted articles. Bound prefill, not user input.
    if turbo:
        remaining = min(remaining, 2048)
    while start >= 2 and (not turbo or len(history) - start < 4):
        remaining -= sum(len(m['content'].encode()) + 16 for m in history[start-2:start])
        if remaining < 0:
            break
        start -= 2
    messages = [{'role': 'system', 'content': system}]
    messages.extend({'role': m['role'], 'content': m['content']} for m in history[start:])
    messages.append({'role': 'user', 'content': body.message})
    return {**runner, 'messages': messages, 'stream': True}


async def warm_turbo(base, root):
    """Best-effort load while the user is typing. Don't evict another loaded model."""
    try:
        timeout = aiohttp.ClientTimeout(total=45, connect=3)
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.get(base + '/api/ps', allow_redirects=False) as response:
                if response.status != 200 or (await response.json())['models'] != []:
                    return
            payload = {**_runner(TURBO, _threads(root)), 'messages': [], 'stream': False}
            async with session.post(base + '/api/chat', json=payload, allow_redirects=False) as response:
                await response.read()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
        # A regular send still makes its own attempt and provides an actionable error.
        return


class Chat:
    def __init__(self, directory: Path, settings, endpoint=None, *, root=None):
        self.path = Path(directory) / 'ai-chat.json'
        self.root = Path(root) if root is not None else self.path.parent
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.settings, self.endpoint = settings, endpoint
        self._active = None
        self._data = {'model': TURBO, 'revision': 0, 'messages': []}
        if self.path.is_file():
            self._data = json.loads(self.path.read_text(encoding='utf-8'))
            # Switch old chats once, without rewriting history or bumping its revision.
            if self._data.pop('format', 1) == 1:
                self._data['model'] = TURBO

    def state(self):
        return {**self._data, 'models': [TURBO, FAST, DEEP], 'busy': self._active is not None}

    def _save(self, model, messages):
        state = {'model': model, 'revision': self._data['revision'] + 1, 'messages': messages[-100:]}
        fd, temp = tempfile.mkstemp(prefix='.ai-chat-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as file:
                json.dump({'format': 2, **state}, file, ensure_ascii=False)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, self.path)
        finally:
            Path(temp).unlink(missing_ok=True)
        self._data = state

    def answer(self, body: ChatRequest):
        if self._active is not None:
            raise HTTPException(409, 'Дождитесь ответа или остановите генерацию.')
        if body.revision != self._data['revision']:
            raise HTTPException(409, 'История изменилась. Обновите чат.')
        self._active = _Reply(self, body)
        return self._active

    async def stop(self):
        if self._active is not None:
            self._active.cancel()
        return self.state()

    async def clear(self):
        await self.stop()
        self._save(self._data['model'], [])
        return self.state()


class _VisibleText:
    """Also suppress legacy <think> blocks split across arbitrary token boundaries."""
    def __init__(self):
        self.pending = ''
        self.hidden = False
        self.thinking = False

    def feed(self, text):
        text = self.pending + text
        self.pending = ''
        visible = []
        while text:
            marker = '</think>' if self.hidden else '<think>'
            found = re.search(marker, text, re.IGNORECASE | re.ASCII)
            if not found:
                for size in range(min(len(text), len(marker)-1), 0, -1):
                    if text[-size:].lower() == marker[:size]:
                        self.pending, text = text[-size:], text[:-size]
                        break
                if not self.hidden:
                    visible.append(text)
                break
            if not self.hidden:
                visible.append(text[:found.start()])
                self.thinking = True
            self.hidden = not self.hidden
            text = text[found.end():]
        return ''.join(visible)


def _line(event):
    return (json.dumps(event, ensure_ascii=False) + '\n').encode()


class _Reply(StreamingResponse):
    def __init__(self, chat, body):
        self.chat, self.body_data = chat, body
        self.created = time.time()
        self.started = time.monotonic()
        self.events = asyncio.Queue(maxsize=32)
        self.worker = None
        super().__init__(self._stream(), media_type='application/x-ndjson',
                         headers={'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})

    def cancel(self):
        if self.chat._active is self:
            self.chat._active = None
            if self.worker and not self.worker.done():
                self.worker.cancel()
            if self.events.empty():
                self.events.put_nowait(None)

    async def __call__(self, scope, receive, send):
        # Keep listening for disconnects even during model load and silent reasoning.
        # Starlette's ASGI 2.4 send-only path detects them only on the next write.
        try:
            async with anyio.create_task_group() as group:
                async def stream():
                    try:
                        await self.stream_response(send)
                    except OSError:
                        pass
                    finally:
                        group.cancel_scope.cancel()
                group.start_soon(stream)
                await self.listen_for_disconnect(receive)
                group.cancel_scope.cancel()
        finally:
            self.cancel()

    async def _stream(self):
        if self.chat._active is not self:
            return
        self.worker = asyncio.create_task(self._run())
        answer = []
        first_ms = None
        try:
            while self.chat._active is self:
                try:
                    event = await asyncio.wait_for(self.events.get(), timeout=HEARTBEAT_SECONDS)
                except asyncio.TimeoutError:
                    event = {'waiting': True}
                if self.chat._active is not self or event is None:
                    return
                if 'delta' in event:
                    if first_ms is None and event['delta'].strip():
                        first_ms = round((time.monotonic() - self.started) * 1000)
                    answer.append(event['delta'])
                if event.get('done'):
                    completed = ''.join(answer)
                    if not completed.strip():
                        event = {'error': 'Модель не вернула текст ответа. Попробуйте уточнить вопрос.'}
                    else:
                        pair = [{'role': 'user', 'content': self.body_data.message, 'created': self.created},
                                {'role': 'assistant', 'content': completed, 'created': time.time()}]
                        try:
                            self.chat._save(self.body_data.model, self.chat._data['messages'] + pair)
                            event['revision'] = self.chat._data['revision']
                            event['first_ms'] = first_ms
                        except OSError:
                            event = {'error': 'Не удалось сохранить историю чата.'}
                if 'error' in event or event.get('done'):
                    self.cancel()
                yield _line(event)
        finally:
            self.cancel()

    async def _run(self):
        try:
            await self._generate()
            return
        except asyncio.TimeoutError:
            error = 'Истекло время ожидания ответа Ollama. Попробуйте быстрый режим.'
        except aiohttp.ClientError:
            error = 'Нет связи с локальной Ollama. Проверьте запуск сервиса.'
        except Exception:
            # Never include the request, private reasoning or raw model response in an error.
            error = 'Некорректный ответ локальной Ollama. Проверьте настройки сервера.'
        await self.events.put({'error': error})

    async def _generate(self):
        base = _endpoint(self.chat.endpoint, self.chat.settings)
        history = self.chat._data['messages']
        threads = _threads(self.chat.root) if self.body_data.model == TURBO else 0
        payload = _payload(self.body_data, history, threads)
        timeout = aiohttp.ClientTimeout(total=1200 if payload['think'] else 300, connect=10, sock_read=180)
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            while True:
                async with session.post(base + '/api/chat', json=payload, allow_redirects=False) as response:
                    if response.status == 404 and payload['model'] == TURBO:
                        # Manual updates may not have installed the new weights yet.
                        payload = _payload(self.body_data.model_copy(update={'model': FAST}), history)
                        continue
                    if response.status != 200:
                        error = ('Модель не установлена. Загрузите ' + self.body_data.model + ' в Ollama.'
                                 if response.status == 404 else f'Ollama вернула HTTP {response.status}.')
                        await self.events.put({'error': error})
                        return
                    await self._receive(response, payload['model'] != self.body_data.model)
                    return

    async def _receive(self, response, fallback):
        visible = _VisibleText()
        announced, size = False, 0
        async for raw in response.content:
            if not raw.strip():
                continue
            size += len(raw)
            if size > 4 * 1024**2:
                raise ValueError
            item = json.loads(raw)
            message = item.get('message', {})
            if item.get('error') or message.get('tool_calls') or message.get('role', 'assistant') != 'assistant':
                raise ValueError
            text = visible.feed(message.get('content', ''))
            if item.get('done') is True and not visible.hidden:
                text += visible.pending
            if not announced and (message.get('thinking') or visible.thinking):
                announced = True
                await self.events.put({'thinking': True})
            if text:
                await self.events.put({'delta': text})
            if item.get('done') is True:
                event = {'done': True, 'truncated': item.get('done_reason') == 'length'}
                if fallback:
                    event['fallback'] = True
                await self.events.put(event)
                return
        raise ValueError
