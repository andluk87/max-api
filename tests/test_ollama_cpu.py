import importlib.util
import io
import json
from pathlib import Path
from unittest.mock import Mock

import pytest


path = Path(__file__).parents[1] / 'scripts' / 'ollama_cpu.py'
spec = importlib.util.spec_from_file_location('ollama_cpu', path)
cpu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cpu)
ARGS = ['http://ollama:11434', 'qwen2.5:7b', '20']


def answer(reading=100, writing=20):
    return io.BytesIO(json.dumps({
        'done': True, 'prompt_eval_count': 100, 'eval_count': 16,
        'prompt_eval_duration': int(100e9 / reading), 'eval_duration': int(16e9 / writing),
    }).encode())


@pytest.fixture
def client(monkeypatch):
    opener = Mock()
    monkeypatch.setattr(cpu.urllib.request, 'build_opener', lambda *args: opener)
    return opener


@pytest.mark.parametrize('repeat,expected', [(20, 5), (15, 0)])
def test_weighted_winner_must_win_twice(client, capsys, repeat, expected):
    client.open.side_effect = [
        answer(), answer(200, 15), answer(200, 20), answer(400, 9), answer(200, repeat), answer(),
    ]
    assert cpu.main(ARGS) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {'threads': expected}
    assert '18.5 с' in captured.err
    calls = [call.args[0] for call in client.open.call_args_list]
    assert all(req.full_url == 'http://ollama:11434/api/generate' for req in calls)
    bodies = [json.loads(req.data) for req in calls]
    assert [b['options'].get('num_thread') for b in bodies] == [None, 10, 5, 15, 5, None]
    assert len({b['prompt'][0] for b in bodies}) == 6
    assert all(b['model'] == ARGS[1] and b['keep_alive'] == '30m' and not b['stream'] for b in bodies)


def test_small_machine_tiny_gain_no_recheck(client, capsys):
    client.open.side_effect = [answer(), answer(105, 21)]
    assert cpu.main(ARGS[:2] + ['2']) == 0
    assert json.loads(capsys.readouterr().out) == {'threads': 0}
    assert client.open.call_count == 2


@pytest.mark.parametrize('args', [
    ['https://ollama.example', *ARGS[1:]], [ARGS[0], 'qwen2.5:7b-cloud', '20'],
    [*ARGS[:2], '0'], [*ARGS[:2], 'bad'], [],
])
def test_invalid_target_or_cpu_never_sends(client, args):
    assert cpu.main(args) == 2
    client.open.assert_not_called()
    assert cpu.NoRedirect().redirect_request(None) is None


def test_network_failure_stops_installation(client, capsys):
    client.open.side_effect = TimeoutError()
    assert cpu.main(ARGS) == 1
    assert capsys.readouterr().out == ''


def test_missing_timings_preserve_auto(client, capsys):
    client.open.return_value = io.BytesIO(b'{"done": true}')
    assert cpu.main(['http://127.0.0.1:11434', *ARGS[1:]]) == 0
    captured = capsys.readouterr()
    assert 'замеры' in captured.err
    assert json.loads(captured.out) == {'threads': 0}
