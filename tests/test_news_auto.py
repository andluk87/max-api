import asyncio
import json
from unittest.mock import AsyncMock

from app.news import News, Settings


def ready_news(n, ident, status='draft', manual=False, summary='Краткий пересказ'):
    data={'title':f'Оригинал {ident}','ai_title':f'Новость {ident}','summary':summary,'manual_only':manual}
    n.db.execute('INSERT INTO articles VALUES (?,?,?,?,0,NULL)',(ident,f'https://example.org/{ident}.html',json.dumps(data),status))


def configure(n):
    n.put('settings',Settings(enabled=True,automatic=True).model_dump())
    n.db.execute("INSERT INTO destinations VALUES (123,'Канал',1,0)")
    n.last=n.clock()
    n.process=AsyncMock()
    n.send=AsyncMock(return_value={'id':'new-mid'})


def test_automatic_draft_is_not_starved_by_100_published_records(tmp_path):
    async def run():
        n=News(tmp_path);configure(n)
        for ident in range(1,101):
            ready_news(n,ident,status='published')
            n.db.execute("INSERT INTO deliveries VALUES (?,123,'sent',?,0,NULL)",(ident,str(ident)))
        ready_news(n,101);n.db.commit()
        await n.tick()
        assert n.send.await_count==1
        assert '**Новость 101**' in n.send.call_args.args[1]
        await n.close()
    asyncio.run(run())


def test_site_failure_does_not_block_ready_drafts(tmp_path):
    async def run():
        n=News(tmp_path);configure(n);ready_news(n,1);n.db.commit()
        n.last=0;n.scan=AsyncMock(side_effect=ValueError('Источник недоступен'))
        await n.tick()
        n.send.assert_awaited_once()
        assert n.db.execute('SELECT status FROM deliveries').fetchone()[0]=='sent'
        await n.close()
    asyncio.run(run())


def test_bad_draft_does_not_block_later_ready_draft(tmp_path):
    async def run():
        n=News(tmp_path);configure(n)
        ready_news(n,1,summary='');ready_news(n,2);n.db.commit()
        await n.tick()
        n.send.assert_awaited_once()
        assert '**Новость 2**' in n.send.call_args.args[1]
        await n.close()
    asyncio.run(run())


def test_old_published_news_and_manual_copies_do_not_autofill_new_recipient(tmp_path):
    async def run():
        n=News(tmp_path);configure(n)
        ready_news(n,1,status='published');ready_news(n,2,manual=True);ready_news(n,3);n.db.commit()
        await n.tick()
        n.send.assert_awaited_once()
        assert '**Новость 3**' in n.send.call_args.args[1]
        assert n.db.execute('SELECT status FROM articles WHERE id=2').fetchone()[0]=='draft'
        await n.close()
    asyncio.run(run())


def test_publication_diagnostics_explain_manual_mode_and_manual_copy(tmp_path):
    n=News(tmp_path)
    n.put('settings',Settings(enabled=True).model_dump())
    ready_news(n,1,manual=True);n.db.commit()
    info=n.publication_diagnostics()
    assert 'Выбран режим ручного подтверждения' in info['reasons']
    assert 'Нет включённых каналов или групп для публикации' in info['reasons']
    assert info['manual_drafts']==1
    row=n.db.execute('SELECT * FROM articles WHERE id=1').fetchone()
    assert 'Ручная копия' in n.publication_note(row,n.settings())
    asyncio.run(n.close())


def test_allow_auto_is_explicit_and_preserves_manual_copy_contents(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.gateway import Gateway
    from test_api import KEY,HEADERS
    import sqlite3
    gateway=Gateway(create_app,tmp_path,KEY,run_scheduler=False)
    with TestClient(gateway) as client:
        client.put('/api/news/settings',headers=HEADERS,json={'enabled':True,'automatic':True})
        data={'manual_only':True,'ai_title':'Ручная копия','summary':'Готовый пересказ','original_url':'https://example.org/a.html'}
        with sqlite3.connect(tmp_path/'news.sqlite') as db:
            db.execute("INSERT INTO articles VALUES (1,'https://example.org/a.html#manual-copy',?,'draft',0,NULL)",(json.dumps(data),))
        response=client.post('/api/news/article/1/allow-auto',headers=HEADERS)
        assert response.status_code==200
        state=client.get('/api/news',headers=HEADERS).json()
        assert state['articles'][0]['data']==dict(data,manual_only=False)
        assert state['deliveries']==[]
        assert state['publication']['automatic'] is True
