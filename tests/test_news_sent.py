import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from pymax.exceptions import ApiError
from app.news import News
from test_news_queue import seed


def setup_post(n):
    seed(n,count=1)
    n.send=AsyncMock(return_value={'id':'9007199254740993'})


def test_sent_preview_prefers_max_and_uses_snapshot_offline(tmp_path):
    async def run():
        n=News(tmp_path);setup_post(n);await n.publish(1,[123])
        snap=await n.read_sent(1,123)
        assert snap['origin']=='snapshot' and 'Заголовок 1' in snap['message']['text']
        msg=SimpleNamespace(model_dump=lambda **kw:{'id':9007199254740993,'text':'Фактический текст MAX','elements':[],'attaches':[]})
        client=SimpleNamespace(get_message=AsyncMock(return_value=msg))
        n.service_provider=lambda:SimpleNamespace(ready=lambda:True,client=client)
        actual=await n.read_sent(1,123)
        assert actual['origin']=='max' and actual['message']['text']=='Фактический текст MAX'
        assert actual['message']['id']=='9007199254740993'
        client.get_message.assert_awaited_once_with(chat_id=123,message_id=9007199254740993)
        await n.close()
    asyncio.run(run())


def test_delete_is_for_everyone_and_preserves_delivery_deduplication(tmp_path):
    async def run():
        n=News(tmp_path);setup_post(n);await n.publish(1,[123])
        client=SimpleNamespace(delete_message=AsyncMock(return_value=True))
        n.service_provider=lambda:SimpleNamespace(ready=lambda:True,client=client,send_lock=asyncio.Lock())
        assert (await n.delete_sent(1,123))['deleted'] is True
        client.delete_message.assert_awaited_once_with(chat_id=123,message_ids=[9007199254740993],for_me=False)
        row=n.db.execute('SELECT * FROM deliveries').fetchone()
        assert row['status']=='sent' and row['mid']=='9007199254740993'
        assert n.delivery_view(row)['delete_state']=='deleted'
        await n.delete_sent(1,123)
        assert client.delete_message.await_count==1
        await n.publish(1,[123]);assert n.send.await_count==1
        assert (await n.read_sent(1,123))['origin']=='snapshot'
        await n.close()
    asyncio.run(run())


def test_delete_refusal_and_timeout_are_not_success(tmp_path):
    async def run():
        n=News(tmp_path);setup_post(n);await n.publish(1,[123])
        client=SimpleNamespace(delete_message=AsyncMock(side_effect=ApiError(opcode=66,error='chat.denied')))
        n.service_provider=lambda:SimpleNamespace(ready=lambda:True,client=client,send_lock=asyncio.Lock())
        with pytest.raises(HTTPException) as denied:await n.delete_sent(1,123)
        assert denied.value.status_code==403
        assert n.db.execute('SELECT delete_state FROM sent_posts').fetchone()[0]=='failed'
        client.delete_message=AsyncMock(side_effect=asyncio.TimeoutError())
        with pytest.raises(HTTPException) as timeout:await n.delete_sent(1,123)
        assert timeout.value.status_code==502
        with pytest.raises(HTTPException) as blocked:await n.delete_sent(1,123)
        assert blocked.value.status_code==409 and client.delete_message.await_count==1
        client.get_message=AsyncMock(return_value=None)
        await n.read_sent(1,123)
        assert n.db.execute('SELECT delete_state FROM sent_posts').fetchone()[0]=='deleted'
        await n.close()
    asyncio.run(run())


def test_sent_endpoints_are_tenant_isolated(tmp_path):
    import sqlite3
    from fastapi.testclient import TestClient
    from app.gateway import Gateway
    from app.main import create_app
    from test_api import KEY,HEADERS
    gateway=Gateway(create_app,tmp_path,KEY,run_scheduler=False)
    with TestClient(gateway) as c:
        u=c.post('/api/admin/users',headers=HEADERS,json={'name':'Reader'}).json();uid=u['user']['id'];uh={'Authorization':'Bearer '+u['api_key']}
        c.patch('/api/admin/users/'+uid+'/modules/news',headers=HEADERS,json={'enabled':True})
        with sqlite3.connect(tmp_path/'news.sqlite') as db:
            db.execute("INSERT INTO deliveries VALUES (1,123,'sent','42',0,NULL)")
            db.execute("INSERT INTO sent_posts VALUES (1,123,?,'deleted',0,NULL)",(json.dumps({'text':'Архив отправки'}),))
        assert c.get('/api/news/sent/1/123',headers=uh).status_code==404
        assert c.delete('/api/news/sent/1/123',headers=uh).status_code==404
        assert c.get('/api/news/sent/1/123',headers=HEADERS).json()['message']['text']=='Архив отправки'
        assert c.delete('/api/news/sent/1/123',headers=HEADERS).json()['already_deleted'] is True


def test_uncertain_delete_can_retry_only_after_message_still_exists(tmp_path):
    async def run():
        n=News(tmp_path);setup_post(n);await n.publish(1,[123])
        msg=SimpleNamespace(model_dump=lambda **kw:{'text':'Сообщение существует','elements':[],'attaches':[]})
        client=SimpleNamespace(delete_message=AsyncMock(side_effect=asyncio.TimeoutError()),get_message=AsyncMock(return_value=msg))
        n.service_provider=lambda:SimpleNamespace(ready=lambda:True,client=client,send_lock=asyncio.Lock())
        with pytest.raises(HTTPException):await n.delete_sent(1,123)
        await n.read_sent(1,123)
        assert n.db.execute('SELECT delete_state FROM sent_posts').fetchone()[0]=='failed'
        client.delete_message=AsyncMock(return_value=True)
        assert (await n.delete_sent(1,123))['deleted'] is True
        stored=json.loads(n.db.execute('SELECT payload FROM sent_posts').fetchone()[0])
        assert stored['text']=='Сообщение существует'
        await n.close()
    asyncio.run(run())
