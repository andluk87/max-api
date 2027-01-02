"""Contract tests for the per-account Ollama fast summary option."""
import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from app.news import News, Settings


TITLE = 'В библиотеке откроется читальный зал'
SUMMARY = ('В городской библиотеке откроется читальный зал на сорок мест. '
           'В день открытия сотрудники проведут две бесплатные экскурсии.')
TEXT = ('Открытие состоится 15 сентября.\n'
        + 'Сотрудники расскажут о новых книгах и научных журналах.\n' * 180
        + 'Билеты можно получить до 14 сентября.')
ARTICLE = {'title': TITLE, 'text': TEXT, 'manual_only': True, 'hashtags': ['#Книги']}


def response(**fields):
    return {'response': json.dumps(fields, ensure_ascii=False),
            'load_duration': 1000000000, 'prompt_eval_duration': 2000000000,
            'eval_count': 30, 'eval_duration': 3000000000, 'total_duration': 6000000000}


def test_fast_ollama_shortens_only_model_input_and_keeps_source_title(tmp_path):
    async def run():
        n = News(tmp_path)
        try:
            cfg = Settings(model='qwen2.5:7b', ollama_fast=True, rewrite_title=False)
            n.put('settings', cfg.model_dump())
            n.yandex_key.save('test-secret-inactive-yandex-key')
            n.request = AsyncMock(return_value=response(summary=SUMMARY))
            result = await n.generate(ARTICLE.copy())
            assert result == dict(ARTICLE, ai_title=TITLE, summary=SUMMARY)
            n.request.assert_awaited_once()
            assert n.request.call_args.args == ('POST', cfg.ollama + '/api/generate')
            payload = n.request.call_args.kwargs['json']
            assert payload['model'] == cfg.model
            assert payload['keep_alive'] == '30m'
            assert 0 < payload['options']['num_predict'] < 512
            assert payload['format']['required'] == ['summary']
            assert 'title' not in payload['format']['properties']
            assert len(payload['prompt']) < 4000
            assert '180–260' in payload['prompt']
            assert 'Открытие состоится 15 сентября.' in payload['prompt']
            assert 'Билеты можно получить до 14 сентября.' in payload['prompt']
            logs = '\n'.join(row[0] for row in n.db.execute('SELECT message FROM logs'))
            for duration in ('загрузка 1.0 с', 'чтение 2.0 с', 'генерация 3.0 с'):
                assert duration in logs
            for private in (TITLE, 'Открытие состоится', SUMMARY, 'test-secret-inactive-yandex-key'):
                assert private not in logs
        finally:
            await n.close()
    asyncio.run(run())


def test_existing_settings_use_full_ollama_prompt(tmp_path):
    async def run():
        n = News(tmp_path)
        try:
            n.put('settings', {'model': 'qwen2.5:7b'})
            assert n.settings().ollama_fast is False
            assert n.settings().ollama_warm is False
            assert n.settings().ollama_threads == 0
            n.request = AsyncMock(return_value=response(title='Новый зал', summary=SUMMARY))
            result = await n.generate(ARTICLE)
            payload = n.request.call_args.kwargs['json']
            assert result['ai_title'] == 'Новый зал'
            assert TEXT in payload['prompt']
            assert payload['options']['num_predict'] >= 1024
            assert 'keep_alive' not in payload
            assert 'num_thread' not in payload['options']
        finally:
            await n.close()
    asyncio.run(run())


@pytest.mark.parametrize('warm,threads,rewrite', [(True, 0, True), (True, 8, False), (False, 256, True)])
def test_cpu_options_preserve_full_quality(tmp_path, warm, threads, rewrite):
    async def run():
        n = News(tmp_path)
        try:
            cfg = Settings(model='qwen2.5:7b', ollama_warm=warm, ollama_threads=threads, rewrite_title=rewrite)
            n.put('settings', cfg.model_dump())
            assert not n.settings().ollama_fast
            n.request = AsyncMock(return_value=response(title='Новый зал', summary=SUMMARY))
            result = await n.generate(ARTICLE)
            payload = n.request.call_args.kwargs['json']
            assert payload['model'] == cfg.model
            assert TEXT in payload['prompt'] and '400–600' in payload['prompt']
            assert payload['options']['num_predict'] >= 1024
            assert result['ai_title'] == ('Новый зал' if rewrite else TITLE)
            assert ('title' in payload['format']['required']) == rewrite
            if warm:
                assert payload['keep_alive'] == '30m'
            else:
                assert 'keep_alive' not in payload
            if threads:
                assert payload['options']['num_thread'] == threads
            else:
                assert 'num_thread' not in payload['options']
        finally:
            await n.close()
    asyncio.run(run())


@pytest.mark.parametrize('threads', [-1, 257])
def test_invalid_ollama_thread_count_is_rejected(threads):
    with pytest.raises(ValueError, match='ollama_threads'):
        Settings(ollama_threads=threads)


def test_fast_timeout_reports_failure_without_replaying_generation(tmp_path):
    async def run():
        n = News(tmp_path)
        try:
            n.put('settings', Settings(ollama_fast=True).model_dump())
            n.request = AsyncMock(side_effect=asyncio.TimeoutError)
            with pytest.raises(ValueError, match='Ollama.*не успела'):
                await n.generate(ARTICLE)
            n.request.assert_awaited_once()
        finally:
            await n.close()
    asyncio.run(run())


@pytest.mark.parametrize('bad_twice', [False, True])
def test_fast_ollama_still_validates_and_retries_once(tmp_path, bad_twice):
    async def run():
        n = News(tmp_path)
        try:
            n.put('settings', Settings(ollama_fast=True).model_dump())
            invalid = response(title='Новый зал', summary='Слишком коротко.')
            good = response(title='Новый зал', summary=SUMMARY)
            n.request = AsyncMock(side_effect=[invalid, invalid if bad_twice else good])
            if bad_twice:
                with pytest.raises(ValueError, match='публикация остановлена'):
                    await n.generate(ARTICLE)
            else:
                result = await n.generate(ARTICLE)
                assert result['summary'] == SUMMARY and result['ai_title'] == 'Новый зал'
            assert n.request.await_count == 2
            for call in n.request.await_args_list:
                payload = call.kwargs['json']
                assert set(payload['format']['required']) == {'title', 'summary'}
                assert payload['keep_alive'] == '30m'
                assert TEXT not in payload['prompt']
        finally:
            await n.close()
    asyncio.run(run())


def test_ollama_fast_setting_does_not_change_yandex(tmp_path, monkeypatch):
    async def run():
        n = News(tmp_path)
        try:
            n.yandex_key.save('test-secret')
            cloud = AsyncMock(return_value=response(title='Новый зал', summary=SUMMARY))
            monkeypatch.setattr('app.news.yandex_complete', cloud)
            n.request = AsyncMock(side_effect=AssertionError('unexpected Ollama call'))
            for fast in (False, True):
                cfg = Settings(provider='yandex', yandex_folder_id='folder-1', ollama_fast=fast,
                               ollama_warm=fast, ollama_threads=8 if fast else 0)
                n.put('settings', cfg.model_dump())
                await n.generate(ARTICLE)
            assert cloud.await_count == 2
            assert cloud.await_args_list[0] == cloud.await_args_list[1]
            assert TEXT in cloud.call_args.args[3]
            n.request.assert_not_awaited()
        finally:
            await n.close()
    asyncio.run(run())


def test_fast_excerpt_preserves_short_input_and_limits_unbroken_text():
    from app.news import fast_excerpt
    assert fast_excerpt(SUMMARY) == SUMMARY
    for original in ('а' * 3100, 'Старт ' + 'а' * 60000 + ' конец', TEXT):
        excerpt = fast_excerpt(original)
        assert len(excerpt) <= 3000
        assert excerpt.startswith(original[:10])
        assert excerpt.endswith(original[-10:])
