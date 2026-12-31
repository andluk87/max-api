import asyncio
import json
import stat
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from fastapi.testclient import TestClient

from app.yandex_ai import KeyStore, complete, normalize_response
from app.news import News, Settings
from app.gateway import Gateway
from app.main import create_app
from test_api import KEY, HEADERS


def response(text, status='ALTERNATIVE_STATUS_FINAL'):
    return {'result': {'alternatives': [{'status':status,'message':{'role':'assistant','text':text}}]}}


def test_key_store_private_and_replaceable(tmp_path):
    store = KeyStore(tmp_path)
    assert not store.configured()
    with pytest.raises(ValueError):
        store.read()
    store.save('test-private-api-key')
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert store.read() == 'test-private-api-key'
    store.save('second-key')
    assert store.read() == 'second-key'
    store.delete()
    assert not store.configured()


@pytest.mark.parametrize('wrapped',[True,False])
def test_normalize_cloud_response(wrapped):
    payload = response('{"title":"Погода","summary":"Снег"}')
    result = normalize_response(payload if wrapped else payload['result'])
    assert result['provider'] == 'yandex' and result['done_reason'] == 'stop'
    assert json.loads(result['response'])['title'] == 'Погода'


def test_cloud_rejects_partial_and_filtered_outputs():
    with pytest.raises(ValueError,match='завершение'):
        normalize_response(response('partial','ALTERNATIVE_STATUS_PARTIAL'))
    with pytest.raises(ValueError,match='фильтром'):
        normalize_response(response('','ALTERNATIVE_STATUS_CONTENT_FILTER'))
    assert normalize_response(response('{}','ALTERNATIVE_STATUS_TRUNCATED_FINAL'))['done_reason'] == 'length'


def test_yandex_request_auth_schema_and_no_error_secret_leak(tmp_path,monkeypatch):
    async def run():
        received = []
        async def handler(request):
            received.append((dict(request.headers),await request.json()))
            if len(received) == 2:
                return web.json_response({'message':'sensitive-test-key'},status=403)
            return web.json_response(response('{"status":"ok"}'))
        app = web.Application()
        app.router.add_post('/completion',handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner,'127.0.0.1',0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        monkeypatch.setattr('app.yandex_ai.ENDPOINT',f'http://127.0.0.1:{port}/completion')
        try:
            schema = {'type':'object'}
            result = await complete('sensitive-test-key','folder-1','aliceai-llm','Верни JSON',schema,64)
            assert result['response'] == '{"status":"ok"}'
            headers, body = received[0]
            assert headers['Authorization'] == 'Api-Key sensitive-test-key'
            assert headers['x-folder-id'] == 'folder-1'
            assert headers['x-data-logging-enabled'] == 'false'
            assert body['modelUri'] == 'gpt://folder-1/aliceai-llm'
            assert body['jsonSchema']['schema'] == schema
            assert body['completionOptions']['maxTokens'] == '64'
            assert 'sensitive-test-key' not in json.dumps(body)
            with pytest.raises(ValueError,match='HTTP 403') as caught:
                await complete('sensitive-test-key','folder-1','aliceai-llm','test',schema,64)
            assert 'sensitive-test-key' not in str(caught.value)
        finally:
            await runner.cleanup()
    asyncio.run(run())


def test_cloud_summary_uses_selected_provider_without_ollama(tmp_path,monkeypatch):
    async def run():
        n = News(tmp_path)
        n.put('settings',Settings(provider='yandex',yandex_folder_id='folder-1').model_dump())
        n.yandex_key.save('test-key')
        text = 'В воскресенье на Чукотке ожидается снег. '*8
        cloud = AsyncMock(return_value={'provider':'yandex','response':json.dumps({'title':'Погода','summary':text})})
        monkeypatch.setattr('app.news.yandex_complete',cloud)
        n.request = AsyncMock(side_effect=AssertionError('Ollama should not be called'))
        result = await n.generate({'title':'Погода','text':text,'hashtags':['#Погода']})
        assert result['summary'] == text.strip()
        assert result['hashtags'] == ['#Погода']
        assert cloud.call_args.args[:3] == ('test-key','folder-1','aliceai-llm')
        cloud.assert_awaited_once()
        n.request.assert_not_awaited()
        await n.close()
    asyncio.run(run())


def test_yandex_credentials_are_tenant_isolated_and_never_returned(tmp_path,monkeypatch):
    gateway = Gateway(create_app,tmp_path,KEY,run_scheduler=False)
    with TestClient(gateway) as client:
        user = client.post('/api/admin/users',headers=HEADERS,json={'name':'Cloud reader'}).json()
        uid = user['user']['id']
        uh = {'Authorization':'Bearer '+user['api_key']}
        assert client.put('/api/news/yandex-key',headers=uh,json={'key':'user-test-secret'}).status_code == 403
        client.patch('/api/admin/users/'+uid+'/modules/news',headers=HEADERS,json={'enabled':True})
        assert client.put('/api/news/yandex-key',headers=uh,json={'key':'user-test-secret'}).json() == {'configured':True}
        assert client.get('/api/news',headers=uh).json()['yandex_key_configured'] is True
        assert client.get('/api/news',headers=HEADERS).json()['yandex_key_configured'] is False
        client.put('/api/news/settings',headers=uh,json={'provider':'yandex','yandex_folder_id':'user-folder'})
        fake = AsyncMock(return_value={'provider':'yandex','response':'{"status":"ok"}','done_reason':'stop'})
        monkeypatch.setattr('app.news.yandex_complete',fake)
        tested = client.post('/api/news/ai',headers=uh)
        assert tested.status_code == 200 and tested.json()['provider'] == 'yandex'
        assert fake.call_args.args[:3] == ('user-test-secret','user-folder','aliceai-llm')
        for path in ['/api/news','/api/logs']:
            assert 'user-test-secret' not in client.get(path,headers=uh).text
        assert 'user-test-secret' not in client.get('/api/admin/users',headers=HEADERS).text
        client.delete('/api/news/yandex-key',headers=uh)
        assert client.get('/api/news',headers=uh).json()['yandex_key_configured'] is False
        assert client.post('/api/news/ai',headers=uh).status_code == 422
        assert fake.await_count == 1


def test_provider_and_folder_validation():
    with pytest.raises(ValueError):
        Settings(provider='unknown')
    with pytest.raises(ValueError):
        Settings(yandex_folder_id='folder\r\nheader: value')


@pytest.fixture
def yandex_connect(tmp_path, monkeypatch):
    cloud = AsyncMock(return_value=normalize_response(response('{"status":"ok"}')))
    monkeypatch.setattr('app.news.yandex_complete', cloud)
    request, publish, send = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(News, 'request', request)
    monkeypatch.setattr(News, 'publish', publish)
    monkeypatch.setattr(News, 'send', send)
    with TestClient(Gateway(create_app, tmp_path, KEY, run_scheduler=False)) as client:
        yield client, cloud
    request.assert_not_awaited()
    publish.assert_not_awaited()
    send.assert_not_awaited()


def test_yandex_connect_isolated_check_save_and_reuse(yandex_connect, tmp_path):
    client, cloud = yandex_connect
    path = '/api/news/yandex-connect'
    secret = 'test-secret-key'
    body = {'folder_id':' folder-1 ', 'model':' aliceai-llm ', 'key':'  '+secret+'\n'}
    account = client.post('/api/admin/users', headers=HEADERS, json={'name':'Reader'}).json()
    uid = account['user']['id']
    user = {'Authorization':'Bearer '+account['api_key']}
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, headers=user, json=body).status_code == 403
    grant = '/api/admin/users/'+uid+'/modules/news'
    assert client.patch(grant, headers=HEADERS, json={'enabled':True}).status_code == 200
    assert client.post(path, headers={**user, 'X-User-ID':'admin'}, json=body).status_code == 403
    cloud.assert_not_awaited()

    original = Settings(enabled=True, paused=True, model='local-model', hourly=3, excluded=['спорт']).model_dump()
    assert client.put('/api/news/settings', headers=user, json=original).status_code == 200
    directory = tmp_path/'users'/uid
    reuse = {'folder_id':'folder-2', 'model':'yandexgpt/latest'}
    for payload, folder, model in [(body, 'folder-1', 'aliceai-llm'), (reuse, 'folder-2', 'yandexgpt/latest')]:
        cloud.reset_mock()
        result = client.post(path, headers=user, json=payload)
        assert result.status_code == 200
        assert result.json()['provider'] == 'yandex' and result.json()['configured'] is True
        assert result.json()['checked'] is True
        cloud.assert_awaited_once()
        assert cloud.await_args.args[:3] == (secret, folder, model)
        assert cloud.await_args.args[-1] == 64
        assert KeyStore(directory).read() == secret
        state = client.get('/api/news', headers=user)
        assert state.json()['settings'] == {**original, 'provider':'yandex', 'yandex_folder_id':folder, 'yandex_model':model}
        assert state.json()['yandex_key_configured'] is True
        assert not state.json()['deliveries'] and not state.json()['queue']
        for reply in [result, state, client.get('/api/logs', headers=user), client.get('/api/admin/users', headers=HEADERS)]:
            assert secret not in reply.text
        assert secret.encode() not in (directory/'news.sqlite').read_bytes()

    admin = client.get('/api/news', headers=HEADERS).json()
    assert admin['settings']['provider'] == 'ollama' and not admin['yandex_key_configured']
    assert client.post(path, headers=HEADERS, json=reuse).status_code == 422
    cloud.assert_awaited_once()


def test_yandex_connect_requires_folder_and_key_before_check(yandex_connect, tmp_path):
    client, cloud = yandex_connect
    data = {'model':'aliceai-llm', 'key':'test-secret-key'}
    for body in [{'folder_id':'folder-1', 'model':'aliceai-llm'}, data,
                 {**data, 'folder_id':'   '}, {**data, 'folder_id':'bad/folder'},
                 {**data, 'folder_id':'folder-1', 'model':'gpt://folder-2/yandexgpt/latest'}]:
        result = client.post('/api/news/yandex-connect', headers=HEADERS, json=body)
        assert result.status_code == 422
        assert data['key'] not in result.text
    cloud.assert_not_awaited()
    assert not KeyStore(tmp_path).configured()
    assert client.get('/api/news', headers=HEADERS).json()['settings'] == Settings().model_dump()


def test_yandex_connect_with_console_url_and_model_uri_without_check(yandex_connect, tmp_path):
    client, cloud = yandex_connect
    data = {'folder_id':'https://console.yandex.cloud/folders/folder-1',
            'model':'gpt://folder-1/yandexgpt/latest', 'key':'Api-Key test-secret-key', 'check':False}
    result = client.post('/api/news/yandex-connect', headers=HEADERS, json=data)
    assert result.status_code == 200 and result.json()['checked'] is False
    cloud.assert_not_awaited()
    assert KeyStore(tmp_path).read() == 'test-secret-key'
    state = client.get('/api/news', headers=HEADERS)
    assert state.json()['settings'] == Settings(provider='yandex', yandex_folder_id='folder-1',
                                                yandex_model='yandexgpt/latest').model_dump()
    assert 'test-secret-key' not in result.text and 'test-secret-key' not in state.text


@pytest.mark.parametrize('previous', [None, 'old-test-secret'])
def test_yandex_connect_settings_write_failure_rolls_back_key_and_settings(
        yandex_connect, tmp_path, monkeypatch, previous):
    import sqlite3
    client, cloud = yandex_connect
    store = KeyStore(tmp_path)
    if previous:
        store.save(previous)
    original = Settings(yandex_folder_id='old-folder', paused=True).model_dump()
    assert client.put('/api/news/settings', headers=HEADERS, json=original).status_code == 200

    def fail_before_commit(news, name, value):
        news.db.execute('UPDATE config SET value=? WHERE key=?', (json.dumps(value), name))
        raise sqlite3.OperationalError('simulated disk failure')

    monkeypatch.setattr(News, 'put', fail_before_commit)
    body = {'folder_id':'folder-1', 'model':'aliceai-llm', 'key':'new-test-secret'}
    result = client.post('/api/news/yandex-connect', headers=HEADERS, json=body)
    assert result.status_code == 422 and body['key'] not in result.text
    cloud.assert_awaited_once()
    assert (store.read() if store.configured() else None) == previous
    assert client.get('/api/news', headers=HEADERS).json()['settings'] == original


@pytest.mark.parametrize('failure', [
    ValueError('Не удалось подключиться к Яндекс API'),
    normalize_response(response('invalid JSON')),
    normalize_response(response('{"status":"error"}')),
    normalize_response(response('{"status":"ok"}', 'ALTERNATIVE_STATUS_TRUNCATED_FINAL')),
])
def test_yandex_connect_failed_check_preserves_existing_setup(yandex_connect, tmp_path, failure):
    client, cloud = yandex_connect
    original = Settings(yandex_folder_id='old-folder', yandex_model='old-model', automatic=True).model_dump()
    assert client.put('/api/news/settings', headers=HEADERS, json=original).status_code == 200
    secret = 'old-test-secret'
    KeyStore(tmp_path).save(secret)
    candidate = {'folder_id':'folder-1', 'model':'aliceai-llm', 'key':'new-test-secret'}
    cloud.side_effect = [failure]
    result = client.post('/api/news/yandex-connect', headers=HEADERS, json=candidate)
    assert result.status_code == 422
    cloud.assert_awaited_once()
    assert cloud.await_args.args[:3] == (candidate['key'], 'folder-1', 'aliceai-llm')
    assert KeyStore(tmp_path).read() == secret
    state = client.get('/api/news', headers=HEADERS)
    assert state.json()['settings'] == original
    assert not state.json()['deliveries'] and not state.json()['queue']
    for reply in [result, state, client.get('/api/logs', headers=HEADERS)]:
        assert secret not in reply.text and candidate['key'] not in reply.text
