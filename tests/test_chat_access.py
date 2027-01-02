import asyncio
import json
from fastapi.testclient import TestClient
import pytest

from app.ai_chat import _Reply
from app.gateway import Gateway
from app.main import create_app
from test_api import KEY, HEADERS


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    # No Docker DNS lookup or accidental access to a developer's real Ollama.
    monkeypatch.setenv('AI_CHAT_OLLAMA', 'http://127.0.0.1:1')


def auth(token):
    return {'Authorization': 'Bearer ' + token}


def chat_app(path):
    return Gateway(create_app, path, KEY, run_scheduler=False)


async def echo(reply):
    await reply.events.put({'delta': 'Ответ ' + reply.body_data.message})
    await reply.events.put({'done': True, 'truncated': False})


def test_link_access_history_revocation_and_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(_Reply, '_generate', echo)
    endpoint = '/api/ai-chat'
    links = '/api/admin/chat-links'
    with TestClient(chat_app(tmp_path)) as c:
        assert c.get(endpoint).status_code == 401
        assert c.get(links).status_code == 401
        assert c.get('/chat').status_code == 200
        assert 'id="panel-admin"' not in c.get('/chat').text
        assert c.post(links, headers=HEADERS, json={'name':'  '}).status_code == 422
        a, b = [c.post(links, headers=HEADERS, json={'name':name}).json() for name in ['Тест', 'Гость']]
        h, other = auth(a['token']), auth(b['token'])
        for path in [links, '/api/admin/users', '/api/admin/news', '/api/status',
                     '/api/whoami', '/api/news', '/api/saved-messages', '/api/logs']:
            assert c.get(path, headers=h).status_code == 401, path
        assert c.post(links, headers=h, json={'name':'x'}).status_code == 401
        assert c.get(endpoint, headers={**h, 'X-User-ID':'admin'}).status_code == 403
        assert c.get(endpoint, headers=h).json()['model'] == 'qwen2.5:1.5b'
        data = {'revision':0,'message':'приватное сообщение'}
        assert c.post(endpoint, headers=h, json=dict(data, model='cloud:model')).status_code == 422
        response = c.post(endpoint, headers=h, json=data)
        assert response.status_code == 200
        assert json.loads(response.text.splitlines()[-1])['revision'] == 1
        assert c.post(endpoint, headers=h, json=data).status_code == 409
        assert c.get(endpoint, headers=other).json()['messages'] == []
        assert c.get(endpoint, headers=HEADERS).json()['messages'] == []
        listing = c.get(links, headers=HEADERS)
        assert len(listing.json()['links']) == 2
        for sensitive in [a['token'], b['token'], data['message']]:
            assert sensitive not in listing.text
            assert sensitive.encode() not in (tmp_path/'users.sqlite').read_bytes()
            assert sensitive.encode() not in (tmp_path/'diagnostics.sqlite').read_bytes()
    with TestClient(chat_app(tmp_path)) as c:
        assert c.get(endpoint, headers=h).json()['messages'][0]['content'] == data['message']
        assert c.delete(endpoint, headers=h).json()['messages'] == []
        assert c.delete(links+'/'+a['id'], headers=HEADERS).status_code == 200
        assert c.get(endpoint, headers=h).status_code == 401
        assert c.post(endpoint, headers=h, json=data).status_code == 401
        assert c.get(endpoint, headers=other).status_code == 200


def test_separate_chat_module_and_personal_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(_Reply, '_generate', echo)
    with TestClient(chat_app(tmp_path)) as c:
        user = c.post('/api/admin/users', headers=HEADERS,json={'name':'Вася'}).json()
        h, uid = auth(user['api_key']), user['user']['id']
        managed = dict(HEADERS, **{'X-User-ID': uid})
        grant = '/api/admin/users/' + uid + '/modules/ai-chat'
        assert c.get('/api/ai-chat', headers=h).status_code == 403
        assert c.get('/api/admin/chat-links', headers=h).status_code == 403
        assert c.patch(grant, headers=h, json={'enabled':True}).status_code == 403
        assert c.patch(grant, headers=HEADERS, json={'enabled':True}).status_code == 200
        assert c.get('/api/whoami', headers=h).json()['modules'] == {'news':False, 'ai_chat':True}
        assert c.get('/api/ai-chat', headers=managed).status_code == 403
        assert not c.get('/api/whoami', headers=managed).json()['modules']['ai_chat']
        assert c.post('/api/ai-chat', headers=h,json={'message':'hello','revision':0}).status_code==200
        assert c.get('/api/news', headers=h).status_code == 403
        assert c.get('/api/ai-chat', headers=HEADERS).json()['messages'] == []
        assert c.patch(grant, headers=HEADERS, json={'enabled':False}).status_code == 200
        assert c.get('/api/ai-chat', headers=h).status_code == 403


def test_stop_and_revoke_while_generating(tmp_path, monkeypatch):
    import threading
    started = threading.Event()
    async def hang(reply):
        started.set()
        await asyncio.sleep(10)
    monkeypatch.setattr(_Reply, '_generate', hang)
    with TestClient(chat_app(tmp_path)) as c:
        a = c.post('/api/admin/chat-links', headers=HEADERS,json={'name':'Test'}).json()
        h = auth(a['token'])
        for stop in (True, False):
            started.clear()
            worker = threading.Thread(target=lambda: c.post('/api/ai-chat', headers=h,
                                        json={'message':'hello','revision':0}))
            worker.start()
            assert started.wait(timeout=4)
            assert c.get('/api/ai-chat', headers=h).json()['busy']
            if stop:
                assert not c.post('/api/ai-chat/stop', headers=h).json()['busy']
                assert c.get('/api/ai-chat', headers=h).json()['messages'] == []
            else:
                assert c.delete('/api/admin/chat-links/'+a['id'], headers=HEADERS).status_code == 200
                assert c.get('/api/ai-chat', headers=h).status_code == 401
            worker.join(timeout=3)
            assert not worker.is_alive()


def test_warmup_is_shared_and_never_awaited_by_guest(tmp_path, monkeypatch):
    import threading
    started, cancelled = threading.Event(), threading.Event()
    calls = []

    async def warm(base, root):
        calls.append(root)
        started.set()
        try:
            await asyncio.sleep(30)
        finally:
            cancelled.set()

    monkeypatch.setattr('app.chat_access.warm_turbo', warm)
    with TestClient(chat_app(tmp_path)) as c:
        assert c.get('/api/ai-chat').status_code == 401 and not calls
        token = c.post('/api/admin/chat-links', headers=HEADERS, json={'name':'Гость'}).json()['token']
        assert not c.get('/api/ai-chat', headers=auth(token)).json()['busy']
        assert started.wait(timeout=2) and not cancelled.is_set()
        assert c.get('/api/ai-chat', headers=HEADERS).json()['messages'] == []
        assert calls == [tmp_path]
    assert cancelled.is_set()
