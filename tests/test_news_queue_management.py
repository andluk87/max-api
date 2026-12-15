import asyncio
import json
from unittest.mock import AsyncMock
from app.news import News, Settings
from test_news_queue import seed,Clock


def test_clear_queue_preserves_sent_and_does_not_refill_automatically(tmp_path):
    async def run():
        clock=Clock();n=News(tmp_path,clock=clock);seed(n)
        n.send=AsyncMock(return_value={'id':'first'})
        for ident in (1,2,3):await n.publish(ident,[123])
        assert len(n.queue_items())==2
        assert n.cancel_queue()==2
        assert n.queue_items()==[]
        assert n.db.execute('SELECT status,mid FROM deliveries WHERE article_id=1').fetchone()['mid']=='first'
        assert n.db.execute("SELECT count(*) FROM deliveries WHERE status='cancelled'").fetchone()[0]==2
        n.put('settings',Settings(enabled=True,automatic=True).model_dump())
        await n.enqueue_automatic()
        assert n.queue_items()==[]
        assert json.loads(n.db.execute('SELECT data FROM articles WHERE id=2').fetchone()[0])['manual_only'] is True
        clock.now+=900
        await n.publish(2,[123])
        assert n.send.await_count==2
        await n.close()
    asyncio.run(run())


def test_cancel_one_recipient_leaves_other_jobs_and_inflight_alone(tmp_path):
    async def run():
        n=News(tmp_path);seed(n,count=1)
        n.db.execute("INSERT INTO destinations VALUES (124,'Группа',1,0)")
        n.db.execute("INSERT INTO deliveries VALUES (1,123,'queued',NULL,0,NULL)")
        n.db.execute("INSERT INTO deliveries VALUES (1,124,'sending',NULL,0,NULL)");n.db.commit()
        assert n.cancel_queue(1,123)==1
        assert n.db.execute('SELECT status FROM deliveries WHERE chat_id=124').fetchone()[0]=='sending'
        assert n.db.execute('SELECT status FROM articles').fetchone()[0]=='queued'
        await n.close()
    asyncio.run(run())


def test_queue_and_article_preview_are_tenant_isolated(tmp_path):
    import sqlite3
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.gateway import Gateway
    from test_api import KEY,HEADERS
    with TestClient(Gateway(create_app,tmp_path,KEY,run_scheduler=False)) as client:
        user=client.post('/api/admin/users',headers=HEADERS,json={'name':'Reader'}).json()
        uid=user['user']['id'];uh={'Authorization':'Bearer '+user['api_key']}
        assert client.post('/api/news/queue/clear',headers=uh,json={}).status_code==403
        client.patch('/api/admin/users/'+uid+'/modules/news',headers=HEADERS,json={'enabled':True})
        with sqlite3.connect(tmp_path/'news.sqlite') as db:
            data={'ai_title':'Полный заголовок','summary':'Полный пересказ','image':'','source':'МК на Чукотке'}
            db.execute("INSERT INTO articles VALUES (501,'https://example.org/a.html',?,'queued',0,NULL)",(json.dumps(data),))
            db.execute("INSERT INTO destinations VALUES (123,'Канал',1,0)")
            db.execute("INSERT INTO deliveries VALUES (501,123,'queued',NULL,0,NULL)")
        assert client.get('/api/news/queue',headers=uh).json()['items']==[]
        assert client.get('/api/news/article/501',headers=uh).status_code==404
        assert client.get('/api/news/queue',headers=HEADERS).json()['items'][0]['title']=='Полный заголовок'
        assert client.get('/api/news/article/501',headers=HEADERS).json()['data']['summary']=='Полный пересказ'
        assert client.post('/api/news/queue/clear',headers=HEADERS,json={}).json()['cancelled']==1
