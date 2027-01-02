"""Private chat tests using a disposable Ollama-compatible loopback service."""
import asyncio
from contextlib import asynccontextmanager
import json
import stat
from types import SimpleNamespace

from aiohttp import web
from fastapi import HTTPException
from pydantic import ValidationError
import pytest

from app import ai_chat
from app.ai_chat import Chat, ChatRequest, DEEP, FAST, TURBO


@asynccontextmanager
async def ollama(handler):
    app = web.Application()
    app.router.add_post('/api/chat', handler)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, '127.0.0.1', 0).start()
        yield f'http://127.0.0.1:{runner.addresses[0][1]}'
    finally:
        await runner.cleanup()


async def collect(response):
    return [json.loads(chunk) async for chunk in response.body_iterator]


def test_answer_modes_streaming_private_history_and_revision(tmp_path, monkeypatch):
    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:1')
    monkeypatch.setenv('NO_PROXY', '')
    requests = []

    async def handler(request):
        data = await request.json()
        requests.append(data)
        if data['model'] in (FAST, TURBO):
            return web.json_response({'message': {'content': 'Результат'}, 'done': True})
        events = [{'message': {'thinking': 'private one'}}, {'message': {'thinking': 'private two'}},
                  {'message': {'content': '<thi'}}, {'message': {'content': 'nk>private three</th'}},
                  {'message': {'content': 'ink>От'}}, {'message': {'content': 'вет'}, 'done': True, 'done_reason': 'length'}]
        return web.Response(text='\n'.join(json.dumps(e) for e in events))

    async def run():
        async with ollama(handler) as endpoint:
            chat = Chat(tmp_path, lambda: None, endpoint)
            body = ChatRequest(message='  Привет!  ', revision=0)
            assert chat.state()['model'] == TURBO
            response = chat.answer(body)
            assert chat.state()['busy']
            with pytest.raises(HTTPException) as busy:
                chat.answer(body)
            assert busy.value.status_code == 409
            events = await collect(response)
            assert events[-1].pop('first_ms') >= 0
            assert events == [{'delta': 'Результат'}, {'done': True, 'revision': 1, 'truncated': False}]
            with pytest.raises(HTTPException) as stale:
                chat.answer(body)
            assert stale.value.status_code == 409
            response = chat.answer(ChatRequest(message='Дальше', model=DEEP, revision=1))
            events = await collect(response)
            assert events[-1].pop('first_ms') >= 0
            assert events == [{'thinking': True}, {'delta': 'От'}, {'delta': 'вет'},
                                               {'done': True, 'revision': 2, 'truncated': True}]
            assert [(r['model'], r['think'], r['options']['num_ctx']) for r in requests] == [
                (TURBO, False, 4096), (DEEP, True, 8192)]
            assert all(r['stream'] and 'tools' not in r for r in requests)
            assert [r['keep_alive'] for r in requests] == ['1h', '30m']
            assert [m['content'] for m in requests[1]['messages'][1:]] == ['Привет!', 'Результат', 'Дальше']
            assert 'private' not in chat.path.read_text()
            assert stat.S_IMODE(chat.path.stat().st_mode) == 0o600
            assert Chat(tmp_path, lambda: None).state() == chat.state()
            assert not Chat(tmp_path / 'other', lambda: None).state()['messages']
            assert [m['content'] for m in chat.state()['messages']] == ['Привет!', 'Результат', 'Дальше', 'Ответ']
            cleared = await chat.clear()
            assert cleared['revision'] == 3 and not cleared['messages']
            assert Chat(tmp_path, lambda: None).state() == cleared
    asyncio.run(run())


@pytest.mark.parametrize('action', ['stop', 'clear', 'disconnect'])
def test_cancel_pending_stream_and_heartbeat(tmp_path, monkeypatch, action):
    monkeypatch.setattr(ai_chat, 'HEARTBEAT_SECONDS', .02)

    async def run():
        ended, disconnect, waiting = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def handler(request):
            response = web.StreamResponse()
            await response.prepare(request)
            await response.write(b'{"message":{"content":"partial"}}\n')
            for _ in range(300):
                if request.transport is None or request.transport.is_closing():
                    ended.set()
                    break
                await asyncio.sleep(.01)
            return response

        async def receive():
            await disconnect.wait()
            return {'type': 'http.disconnect'}

        async def send(message):
            nonlocal started
            if message.get('body'):
                event = json.loads(message['body'])
                if event == {'delta': 'partial'}:
                    started = True
                if started and event == {'waiting': True}:
                    waiting.set()

        started = False
        async with ollama(handler) as endpoint:
            chat = Chat(tmp_path, lambda: None, endpoint)
            response = chat.answer(ChatRequest(message='Тест', revision=0))
            task = asyncio.create_task(response({'type':'http', 'asgi':{'spec_version':'2.4'}}, receive, send))
            await asyncio.wait_for(waiting.wait(), timeout=3)
            if action == 'disconnect':
                disconnect.set()
            else:
                await getattr(chat, action)()
            await asyncio.wait_for(task, timeout=3)
            await asyncio.wait_for(ended.wait(), timeout=3)
            assert not chat.state()['busy'] and not chat.state()['messages']
            assert chat.state()['revision'] == int(action == 'clear')
            assert not chat.path.exists() or 'partial' not in chat.path.read_text()
    asyncio.run(run())


def test_error_paths_never_save_or_return_hidden_content(tmp_path):
    async def run():
        responses = [
            web.Response(status=307, headers={'Location': '/api/chat'}),
            web.Response(status=404, text='private'),
            web.json_response({'message': {'content': 'incomplete'}}),
            web.json_response({'error': 'private'}),
            web.json_response({'message': {'thinking': 'private'}, 'done': True}),
            web.json_response({'message': {'tool_calls': ['private']}, 'done': True}),
        ]

        async def handler(request):
            return responses.pop(0)

        async with ollama(handler) as endpoint:
            chat = Chat(tmp_path, lambda: None, endpoint)
            before = chat.state()
            for _ in range(len(responses)):
                events = await collect(chat.answer(ChatRequest(message='Тест', model=FAST, revision=0)))
                assert 'error' in events[-1] and 'private' not in str(events)
                assert chat.state() == before and not chat.path.exists()
    asyncio.run(run())


def test_bounded_context_and_last_fifty_pairs(tmp_path):
    async def run():
        history = [{'role': role, 'content': str(n)*512, 'created': n}
                   for n in range(50) for role in ['user', 'assistant']]

        async def handler(request):
            messages = (await request.json())['messages']
            assert 2 < len(messages) < 102 and messages[1]['role'] == 'user'
            assert messages[-2]['content'] == history[-1]['content']
            return web.json_response({'message':{'content':'Ок'}, 'done':True})

        async with ollama(handler) as endpoint:
            chat = Chat(tmp_path, lambda: None, endpoint)
            chat._save(FAST, history)
            events = await collect(chat.answer(ChatRequest(message='Последнее', model=FAST, revision=1)))
            assert events[-1]['done']
            saved = chat.state()['messages']
            assert len(saved) == 100 and saved[:-2] == history[2:]
    asyncio.run(run())


def test_only_trusted_local_endpoints_and_valid_models(monkeypatch):
    monkeypatch.delenv('AI_CHAT_OLLAMA', raising=False)
    for url in ('https://untrusted.invalid', 'http://127.0.0.1:80', 'http://ollama:11434@other'):
        assert ai_chat._endpoint(None, lambda: SimpleNamespace(ollama=url)) == ai_chat.DOCKER
    assert ai_chat._endpoint(None, lambda: SimpleNamespace(ollama=ai_chat.LOOPBACK)) == ai_chat.LOOPBACK
    monkeypatch.setenv('AI_CHAT_OLLAMA', 'http://127.0.0.1:11435')
    assert ai_chat._endpoint(None, lambda: None) == 'http://127.0.0.1:11435'
    monkeypatch.setenv('AI_CHAT_OLLAMA', 'https://other.invalid')
    with pytest.raises(ValueError):
        ai_chat._endpoint(None, lambda: None)
    for params in [{'message':'  '}, {'message':'a'*4001}, {'model':'other'}, {'revision':-1}]:
        with pytest.raises(ValidationError):
            ChatRequest(**dict({'message':'Привет', 'revision':0}, **params))


def test_turbo_keeps_short_context_and_preserves_legacy_history(tmp_path):
    history = [{'role': role, 'content': str(n), 'created': n}
               for n in range(50) for role in ['user', 'assistant']]
    saved = {'model': DEEP, 'revision': 50, 'messages': history}
    path = tmp_path / 'ai-chat.json'
    path.write_text(json.dumps(saved))
    chat = Chat(tmp_path, lambda: None)
    state = chat.state()
    assert state['models'] == [TURBO, FAST, DEEP] and state['model'] == TURBO
    assert state['revision'] == 50 and state['messages'] == history
    assert json.loads(path.read_text()) == saved
    prompt = ChatRequest(message='Продолжи', revision=50)
    payload = ai_chat._payload(prompt, history, 5)
    assert payload['think'] is False
    assert payload['options'] == {'num_predict': 224, 'num_ctx': 4096, 'num_thread': 5}
    assert [m['content'] for m in payload['messages'][1:]] == ['48', '48', '49', '49', 'Продолжи']
    long = ChatRequest(message='Я' * 4000, revision=50)
    data = ai_chat._payload(long, history)
    assert len(data['messages']) == 2 and data['messages'][-1]['content'] == long.message
    for model, limit in ((FAST, 512), (DEEP, 4096)):
        data = ai_chat._payload(ChatRequest(message='Вопрос', revision=50, model=model), history, 5)
        assert data['options']['num_predict'] == limit and 'num_thread' not in data['options']
        chat._save(model, history)
        assert Chat(tmp_path, lambda: None).state()['model'] == model


def test_turbo_can_fall_back_once_only_if_missing(tmp_path):
    async def run():
        requests = []
        path = tmp_path / ai_chat.PROFILE
        path.write_text(json.dumps({'model': TURBO, 'threads': 5}))

        async def handler(request):
            data = await request.json()
            requests.append(data)
            if data['model'] == TURBO:
                return web.Response(status=404 if len(requests) == 1 else 503)
            return web.json_response({'message': {'content': 'Результат'}, 'done': True})

        async with ollama(handler) as endpoint:
            chat = Chat(tmp_path / 'user', lambda: None, endpoint, root=tmp_path)
            first = await collect(chat.answer(ChatRequest(message='Привет', revision=0)))
            assert first[-1]['fallback'] and first[-1]['revision'] == 1
            assert first[-1]['first_ms'] >= 0 and chat.state()['model'] == TURBO
            assert [r['model'] for r in requests] == [TURBO, FAST]
            assert requests[0]['options']['num_thread'] == 5 and 'num_thread' not in requests[1]['options']
            path.write_text('broken')
            failed = await collect(chat.answer(ChatRequest(message='Ещё', revision=1)))
            assert '503' in failed[-1]['error'] and len(requests) == 3
            assert 'num_thread' not in requests[-1]['options']
            assert len(chat.state()['messages']) == 2
    asyncio.run(run())


def test_preload_only_when_ollama_is_empty(tmp_path):
    async def run():
        requests, loaded = [], [{'name': 'qwen2.5:7b'}]

        async def ps(request):
            return web.json_response({'models': loaded})

        async def load(request):
            requests.append(await request.json())
            return web.json_response({'done': True})

        app = web.Application()
        app.router.add_get('/api/ps', ps)
        app.router.add_post('/api/chat', load)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            await web.TCPSite(runner, '127.0.0.1', 0).start()
            base = f'http://127.0.0.1:{runner.addresses[0][1]}'
            await ai_chat.warm_turbo(base, tmp_path)
            assert not requests
            loaded.clear()
            await ai_chat.warm_turbo(base, tmp_path)
            assert len(requests) == 1
            assert requests[0]['messages'] == [] and requests[0]['model'] == TURBO
            assert requests[0]['stream'] is False
        finally:
            await runner.cleanup()
    asyncio.run(run())
