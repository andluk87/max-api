from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import sqlite3

from fastapi.testclient import TestClient

from app.campaigns import Draft
from app.gateway import Gateway
from app.main import create_app
from app.service import Service
from test_api import KEY, HEADERS


def test_private_overview_only_for_selected_account(tmp_path):
    endpoint = '/api/overview'
    with TestClient(Gateway(create_app, tmp_path, KEY, run_scheduler=False)) as c:
        assert c.get(endpoint).status_code == 401
        token = c.post('/api/admin/chat-links', headers=HEADERS, json={'name':'guest'}).json()['token']
        assert c.get(endpoint, headers={'Authorization':'Bearer ' + token}).status_code == 401
        user = c.post('/api/admin/users', headers=HEADERS, json={'name':'user'}).json()
        auth = {'Authorization': 'Bearer ' + user['api_key']}
        managed = {**HEADERS, 'X-User-ID': user['user']['id']}
        assert c.get(endpoint, headers={**auth, 'X-User-ID':'admin'}).status_code == 403
        assert c.put('/api/favorite-chats/12', headers=auth, json={'title':'secret'}).status_code == 200
        res = c.get(endpoint, headers=auth)
        assert res.status_code == 200 and res.headers['cache-control'] == 'no-store'
        assert 'secret' not in res.text and user['api_key'] not in res.text
        assert len(res.json()['series']) == 7
        assert res.json()['counts']['favorites'] == 1
        assert c.get(endpoint, headers=managed).json() == res.json()
        admin = c.get(endpoint + '?days=30', headers=HEADERS).json()
        assert len(admin['series']) == 30
        assert not any(admin['counts'].values()) and not any(admin['totals'].values())
        assert c.get(endpoint + '?days=365', headers=auth).status_code == 422
        assert c.post(endpoint, headers=auth).status_code == 405


def test_local_calendar_windows_queues_and_fanout(tmp_path):
    # 12:00 UTC is midnight the following day in Anadyr, including the year boundary.
    now = datetime(2026, 12, 31, 12, 30, tzinfo=timezone.utc)
    midnight = now.timestamp() - 1800
    app = create_app(Service(tmp_path), KEY, run_scheduler=False)
    with TestClient(app):
        store = app.state.campaigns
        saved = store.save(Draft(title='Sample', text='test', chat_ids=list(range(1, 9)),
                                 enabled=True, cron='0 12 * * *'))
        store.save(Draft(title='Other', text='test'))
        run = store.enqueue(saved['id'])
        states = [('sent', midnight), ('sent', midnight - 1), ('sent', midnight - 7*86400),
                  ('failed', midnight), ('unknown', midnight), ('cancelled', midnight), ('sending', midnight)]
        with store.db:
            store.db.executemany('UPDATE deliveries SET state=?,updated=? WHERE position=? AND run_id=?',
                                 ((state, stamp, i, run) for i, (state, stamp) in enumerate(states)))
        with closing(sqlite3.connect(tmp_path / 'relays.sqlite')) as db, db:
            db.executemany('INSERT INTO auto_rules (id,body) VALUES (?,?)',
                           [('a', '{"enabled":true}'), ('b', '{"enabled":false}')])
            db.executemany("""
                INSERT INTO auto_jobs (rule_id,chat,mid,destination,state,created)
                VALUES ('a','1','42',?,?,?)
            """, [(str(i), state, midnight) for i, state in enumerate(
                ['sent', 'sent', 'skipped_repost', 'pending', 'skipped_duplicate', 'failed'])])
        events = app.state.service.db
        payloads = [json.dumps({'time': midnight}), json.dumps({'time': str(int(midnight * 1000)-1)}),
                    json.dumps({'timestamp': (midnight - 6*86400)*1000}),
                    json.dumps({'time': midnight - 6*86400 - 1}), '{}', 'malformed', '{"time":"unknown"}']
        with events:
            events.executemany('INSERT INTO events(chat,mid,payload) VALUES ("1",?,?)',
                               ((str(i), payload) for i, payload in enumerate(payloads)))
        overview = app.state.overview
        week = overview.snapshot(7, now)
        assert week['timezone'] == 'Asia/Anadyr'
        assert week['counts'] == dict(saved=2, favorites=0, relays=2, active_relays=1, scheduled=1, pending=2)
        assert week['series'][0] == dict(date='2026-12-26', delivered=0, incoming=1, forwarded=0)
        assert week['series'][-2] == dict(date='2026-12-31', delivered=1, incoming=1, forwarded=0)
        assert week['series'][-1] == dict(date='2027-01-01', delivered=1, incoming=1, forwarded=2)
        assert week['totals'] == dict(delivered=2, incoming=3, forwarded=2)
        assert overview.snapshot(30, now)['totals'] == dict(delivered=3, incoming=4, forwarded=2)
        assert overview.snapshot(7, now) == week
        with events:
            events.executemany('INSERT INTO events(chat,mid,payload) VALUES ("2",?,?)',
                               ((str(i), payloads[0]) for i in range(1025)))
        assert overview.snapshot(7, now)['totals']['incoming'] == 1028
        assert overview.snapshot(7, now + timedelta(days=1))['totals']['incoming'] == 1027
