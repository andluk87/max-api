"""CPU calibration is independent of all users' histories and news configuration."""
import asyncio
import json
import sqlite3

from aiohttp import web
import pytest

from app.ai_chat import PROFILE, TURBO, _threads
from scripts import chat_speed


@pytest.mark.parametrize('repeat,expected', [(12.2, 5), (10.4, 0)])
def test_cpu_profile_requires_repeatable_gain(repeat, expected):
    calls = []
    rates = iter((10, 10, 12, repeat, 8, 8))

    async def measure(index, threads):
        calls.append(threads)
        return next(rates), 0.3

    assert asyncio.run(chat_speed.calibrate([0, 5, 10], measure)) == expected
    assert calls == [0, 0, 5, 5, 10, 10]


def test_local_speed_test_no_history_or_parser_writes(tmp_path, monkeypatch):
    cfg = {'ollama': 'https://other.invalid', 'ollama_threads': 3, 'model': 'qwen2.5:7b'}
    with sqlite3.connect(tmp_path / 'news.sqlite') as db:
        db.execute('CREATE TABLE config(key TEXT PRIMARY KEY, value TEXT)')
        db.execute('INSERT INTO config VALUES (?,?)', ('settings', json.dumps(cfg)))
    history = tmp_path / 'ai-chat.json'
    history.write_text('private')
    monkeypatch.setenv('DATA_DIR', str(tmp_path))
    monkeypatch.setattr(chat_speed.os, 'sched_getaffinity', lambda pid: set(range(4)))
    calls = []

    async def handler(request):
        data = await request.json()
        calls.append(data)
        threads = data['options'].get('num_thread', 0)
        return web.json_response({'done': True, 'message': {'content': 'Результат'},
                                  'eval_count': 14, 'eval_duration': 1_000_000_000 if threads == 3 else 2_000_000_000})

    async def run():
        app = web.Application()
        app.router.add_post('/api/chat', handler)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            await web.TCPSite(runner, '127.0.0.1', 0).start()
            monkeypatch.setenv('AI_CHAT_OLLAMA', f'http://127.0.0.1:{runner.addresses[0][1]}')
            await chat_speed.main()
        finally:
            await runner.cleanup()

    asyncio.run(run())
    assert all(r['stream'] and r['model'] == TURBO and r['think'] is False for r in calls)
    assert 'private' not in str(calls) and history.read_text() == 'private'
    assert _threads(tmp_path) == calls[-1]['options']['num_thread'] == 3
    assert (tmp_path / PROFILE).stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(tmp_path / 'news.sqlite') as db:
        assert json.loads(db.execute('SELECT value FROM config').fetchone()[0]) == cfg


@pytest.mark.parametrize('value', [None, -1, 257, True, '5'])
def test_chat_rejects_broken_cpu_settings(tmp_path, value):
    (tmp_path / PROFILE).write_text(json.dumps({'model': TURBO, 'threads': value}))
    assert _threads(tmp_path) == 0
