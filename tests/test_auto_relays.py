import asyncio,json,sqlite3,time
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from app.auto_relays import AutoRelays,AutoRelay
from app.service import Service


def event(s,mid,chat=10,stamp=None,text='new'):
    s.db.execute('INSERT OR IGNORE INTO events(chat,mid,payload) VALUES (?,?,?)',(str(chat),str(mid),json.dumps({'id':str(mid),'chat_id':str(chat),'text':text,'time':stamp if stamp is not None else int((time.time()+1)*1000),'attaches':[]})));s.db.commit()


def test_only_new_multiple_sources_dedup_and_pause(tmp_path):
    s=Service(str(tmp_path));a=AutoRelays(s)
    event(s,1)
    rule=a.save(AutoRelay(title='auto',destination=30,source_chat_ids=[10,20],enabled=True))
    event(s,2);event(s,3,20);event(s,4,40);event(s,5,10,stamp=1000)
    a.collect();a.collect()
    assert [r[0] for r in a.db.execute('SELECT mid FROM auto_jobs ORDER BY id')]==['2','3']
    a.toggle(rule['id'],False)
    assert {j['state'] for j in a.list()['jobs']}=={'cancelled'}
    event(s,6);a.toggle(rule['id'],True);a.collect()
    assert a.db.execute('SELECT COUNT(*) FROM auto_jobs').fetchone()[0]==2
    event(s,7);a.collect();assert a.list()['jobs'][0]['state']=='pending'
    asyncio.run(a.close());s.db.close()


@pytest.mark.parametrize('mode', ['forward', 'copy'])
def test_each_source_reaches_each_recipient_with_independent_dedup(tmp_path, monkeypatch, mode):
    async def run():
        now = time.time()
        monkeypatch.setattr('app.auto_relays.time', SimpleNamespace(time=lambda: now))
        service = Service(str(tmp_path))
        api = SimpleNamespace(_upload_attachments=AsyncMock(return_value=[]), _next_cid=lambda: 1)
        client = SimpleNamespace(api=SimpleNamespace(messages=api), invoke=AsyncMock())
        service.client = SimpleNamespace(is_connected=True, _app=client)
        service.state = 'connected'
        relays = AutoRelays(service)
        relays.save(AutoRelay(title='News', enabled=True, mode=mode, add_source=False,
                              source_chat_ids=[10, 20], destination_chat_ids=[30, 40, 30]))
        event(service, 1, chat=10, text='first')
        event(service, 1, chat=20, text='second')
        event(service, 2, chat=20, text='first')
        for _ in range(6):
            await relays.step()
            now += 5

        payloads = [call.args[1] for call in client.invoke.await_args_list]
        assert [p['chatId'] for p in payloads] == [30, 40, 30, 40]
        if mode == 'forward':
            assert [p['message']['link']['chatId'] for p in payloads] == [10, 10, 20, 20]
        else:
            assert [p['message']['text'] for p in payloads] == ['first', 'first', 'second', 'second']
        jobs = reversed(relays.list()['jobs'])
        assert [(j['chat_id'], j['destination'], j['state']) for j in jobs] == [
            ('10', '30', 'sent'), ('10', '40', 'sent'),
            ('20', '30', 'sent'), ('20', '40', 'sent'),
            ('20', '30', 'skipped_duplicate'), ('20', '40', 'skipped_duplicate'),
        ]
        await relays.close()
        service.db.close()
    asyncio.run(run())


def test_restart_pending_and_unknown_no_repeat(tmp_path,monkeypatch):
    import app.auto_relays as module
    sender=AsyncMock();monkeypatch.setattr(module,'send_copy',sender)
    async def run():
        s=Service(str(tmp_path));s.ready=lambda:True;a=AutoRelays(s)
        a.save(AutoRelay(title='auto',destination=30,source_chat_ids=[10],enabled=True))
        event(s,1);a.collect();await a.close()
        a=AutoRelays(s);await a.step()
        assert sender.await_count==1 and a.list()['jobs'][0]['state']=='sent'
        assert sender.call_args.args[2]['message']['text']=='new'
        assert 'web.max.ru' in sender.call_args.args[2]['url']
        event(s,2);await a.step();assert sender.await_count==1  # interval persists
        a.db.execute("UPDATE auto_jobs SET state='sending' WHERE mid='2'");a.db.commit();await a.close()
        a=AutoRelays(s);await a.step();assert a.list()['jobs'][0]['state']=='unknown';assert sender.await_count==1
        await a.close();s.db.close()
    asyncio.run(run())


def test_cycles_and_edit_cancel_pending(tmp_path):
    s=Service(str(tmp_path));a=AutoRelays(s)
    first=a.save(AutoRelay(title='a',destination_chat_ids=[30,20],source_chat_ids=[10],enabled=True))
    second=a.save(AutoRelay(title='b',destination=10,source_chat_ids=[20],enabled=False))
    with pytest.raises(HTTPException):a.toggle(second['id'],True)
    with pytest.raises(ValueError):AutoRelay(title='self',destination=10,source_chat_ids=[10])
    event(s,1);a.collect()
    a.save(AutoRelay(**{**first, 'destination_chat_ids': [20, 30]}), first['id'])
    assert [j['state'] for j in a.list()['jobs']] == ['pending', 'pending']
    a.save(AutoRelay(title='changed',destination_chat_ids=[30,40],source_chat_ids=[10],enabled=True),first['id'])
    a.collect()
    assert {j['destination']: j['state'] for j in a.list()['jobs']} == {'30':'cancelled', '20':'cancelled'}
    event(s,2);a.collect()
    assert [j['destination'] for j in a.list()['jobs'] if j['state']=='pending'] == ['40','30']
    asyncio.run(a.close());s.db.close()


def test_legacy_migration_never_enables(tmp_path):
    from app.relays import Relays,Relay,SourceRef
    s=Service(str(tmp_path));old=Relays(s)
    rule=old.save(Relay(title='old',destination=30,sources=[SourceRef(chat_id=10,url='https://max.ru/s/10/42')]))
    asyncio.run(old.close());a=AutoRelays(s)
    assert a.get(rule['id'])['source_chat_ids']==['10']
    assert a.get(rule['id'])['destination_chat_ids']==['30']
    assert a.get(rule['id'])['enabled'] is False
    asyncio.run(a.close());s.db.close()


def test_upgrade_single_recipient_queue_preserves_history_and_pending(tmp_path, monkeypatch):
    service = Service(str(tmp_path))
    service.ready = lambda: True
    event(service, 1)  # Already covered by the saved cursor.
    dest = '-9007199254740993'
    rule = dict(title='Existing', source_chat_ids=['10'], destination=dest, interval=5, enabled=True)
    db = sqlite3.connect(tmp_path / 'relays.sqlite')
    db.executescript('''
        CREATE TABLE auto_rules(id TEXT PRIMARY KEY,body TEXT,cursor INTEGER,cutoff REAL,next_send REAL DEFAULT 0);
        CREATE TABLE auto_jobs(id INTEGER PRIMARY KEY AUTOINCREMENT,rule_id TEXT,chat TEXT,mid TEXT,
            body TEXT,state TEXT,error TEXT,created REAL,UNIQUE(rule_id,chat,mid));
    ''')
    db.execute("INSERT INTO auto_rules VALUES ('r',?,1,0,0)", (json.dumps(rule),))
    for mid, target, state in [(2, '30', 'sent'), (3, dest, 'sending'), (4, dest, 'pending')]:
        source = {'chat_id': 10, 'message_id': mid, 'message': {'text': 'post'}}
        body = json.dumps({**rule, 'destination': target, 'source': source})
        db.execute("INSERT INTO auto_jobs VALUES (?,'r','10',?,?,?,NULL,1)", (mid+10, str(mid), body, state))
    db.commit()
    db.close()
    sender = AsyncMock()
    monkeypatch.setattr('app.auto_relays.send_copy', sender)

    async def run():
        relays = AutoRelays(service)
        assert relays.get('r')['destination_chat_ids'] == [dest]
        assert relays.get('r')['enabled'] is True
        await relays.step()
        sender.assert_awaited_once()
        assert sender.await_args.args[1] == int(dest)
        assert sender.await_args.args[2]['message_id'] == 4
        await relays.close()

        relays = AutoRelays(service)
        assert [(j['id'], j['destination'], j['state']) for j in relays.list()['jobs']] == [
            (14, dest, 'sent'), (13, dest, 'unknown'), (12, '30', 'sent')]
        relays.save(AutoRelay(title='Expanded', source_chat_ids=[10],
                              destination_chat_ids=[dest, 40], enabled=True), 'r')
        event(service, 5)
        relays.collect()
        assert [j['destination'] for j in relays.list()['jobs'] if j['state'] == 'pending'] == ['40', dest]
        await relays.close()
    asyncio.run(run())
    service.db.close()


@pytest.mark.parametrize('failure', ['not.found', 'upload'])
def test_rejected_or_upload_failed_job_is_failed_without_retry(tmp_path, monkeypatch, failure):
    from pymax.exceptions import ApiError
    from app.uploads import PhotoUploadError
    error = ApiError(opcode=64, error='not.found') if failure == 'not.found' else PhotoUploadError('select_token')
    sender = AsyncMock(side_effect=[error, None])
    monkeypatch.setattr('app.auto_relays.send_forward', sender)
    async def scenario():
        now = time.time()
        monkeypatch.setattr('app.auto_relays.time', SimpleNamespace(time=lambda: now))
        service = Service(str(tmp_path)); service.ready = lambda: True
        relays = AutoRelays(service)
        relays.save(AutoRelay(title='forward', destination_chat_ids=[30,40], source_chat_ids=[10],
                              enabled=True, mode='forward', interval=12))
        event(service, 1)
        await relays.step()
        pending, job = relays.list()['jobs']
        assert (job['destination'], job['state']) == ('30', 'failed')
        assert (pending['destination'], pending['state']) == ('40', 'pending')
        assert ('not.found' if failure == 'not.found' else 'Фото не загружено') in job['error']
        await relays.close()
        relays = AutoRelays(service)
        now += 11
        await relays.step()
        sender.assert_awaited_once()
        now += 1
        await relays.step()
        assert [call.args[1] for call in sender.await_args_list] == [30, 40]
        assert [j['state'] for j in relays.list()['jobs']] == ['sent', 'failed']
        await relays.close(); service.db.close()
    asyncio.run(scenario())
