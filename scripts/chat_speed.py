"""Measure the local Turbo runner from inside MAX. Never read or write any conversation."""
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace

import aiohttp

from app.ai_chat import ChatRequest, PROFILE, TURBO, _endpoint, _payload


def local_settings(root):
    # The administrator's address is subject to exactly the same allowlist as chat.
    with sqlite3.connect((root / 'news.sqlite').resolve().as_uri() + '?mode=ro', uri=True) as db:
        row = db.execute("SELECT value FROM config WHERE key='settings'").fetchone()
    cfg = json.loads(row[0]) if row else {}
    return SimpleNamespace(ollama=cfg.get('ollama'), threads=cfg.get('ollama_threads', 0))


def candidates(cores, previous):
    # Small models often saturate memory bandwidth well before all cores are busy.
    if cores < 2:
        return [0]
    tuned = min(8, max(1, cores * 3 // 4))
    if type(previous) is int and 0 < previous <= min(cores, 12):
        alternative = previous
    elif cores >= 12:
        alternative = min(6, cores // 4)
    else:
        alternative = tuned
    return list(dict.fromkeys([0, alternative, tuned]))


async def sample(client, base, n, threads):
    request = ChatRequest(message=f'{n}. Назови пять планет Солнечной системы и кратко опиши каждую.', revision=0)
    payload = _payload(request, [], threads)
    payload['options'].update(num_predict=10, temperature=0)
    first = None
    started = time.monotonic()
    async with client.post(base + '/api/chat', json=payload, allow_redirects=False) as response:
        if response.status != 200:
            raise ValueError('HTTP')
        async for line in response.content:
            if not line.strip():
                continue
            data = json.loads(line)
            if data.get('error'):
                raise ValueError('Ollama')
            if first is None and data.get('message', {}).get('content', '').strip():
                first = time.monotonic() - started
            if data.get('done') is True:
                count, duration = data.get('eval_count'), data.get('eval_duration')
                if (first is None or type(count) is not int or count < 8
                        or type(duration) is not int or duration <= 0):
                    break
                return count * 1e9 / duration, first
    raise ValueError('incomplete sample')


async def calibrate(options, measure):
    # Changing num_thread reloads Ollama's runner. Take two samples before switching.
    speeds = {}
    for n, threads in enumerate(options):
        print(f'Проверяем потоки CPU — {threads or "авто"}…')
        a, _ = await measure(n * 2, threads)
        b, _ = await measure(n * 2 + 1, threads)
        print(f'Генерация — {a:.1f} и {b:.1f} ток/с.')
        speeds[threads] = (a, b)
    baseline = speeds[0]
    eligible = [t for t, rates in speeds.items()
                if not t or all(rate >= 1.10 * auto for rate, auto in zip(rates, baseline))]
    return max(eligible, key=lambda t: min(speeds[t]))


def save(root, threads):
    fd, tmp = tempfile.mkstemp(prefix='.ai-chat-cpu-', dir=root)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            json.dump({'model': TURBO, 'threads': threads}, file)
        os.replace(tmp, root / PROFILE)
    finally:
        Path(tmp).unlink(missing_ok=True)


async def main():
    root = Path(os.environ.get('DATA_DIR', './data'))
    cfg = local_settings(root)
    base = _endpoint(None, lambda: cfg)
    options = candidates(min(256, len(os.sched_getaffinity(0))), cfg.threads)
    print('Настраиваем «Турбо» на коротких тестовых вопросах без записи в чат…')
    async with aiohttp.ClientSession(trust_env=False, timeout=aiohttp.ClientTimeout(total=45, connect=5)) as client:
        async def measure(n, threads):
            return await sample(client, base, n, threads)
        best = await calibrate(options, measure)
        # Re-use the selected runner for the first real question, even if a different
        # CPU configuration was last tested. Report a warm first token, not startup.
        if options[-1] != best:
            await measure(8, best)
        rate, first = await measure(9, best)
    save(root, best)
    print(f'Турбо — {TURBO}, потоки CPU — {best or "авто"}. '
          f'Начало тестового ответа за {first:.2f} с, генерация — {rate:.1f} ток/с.')


if __name__ == '__main__':
    try:
        asyncio.run(asyncio.wait_for(main(), timeout=100))
    except (OSError, aiohttp.ClientError, asyncio.TimeoutError, sqlite3.Error, ValueError, TypeError, AttributeError):
        raise SystemExit('Не удалось замерить скорость «Турбо». Прежний выбор потоков оставлен без изменений.')
