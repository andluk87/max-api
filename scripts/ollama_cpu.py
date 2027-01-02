"""Time a small synthetic workload inside max-api without changing parser settings."""
import json
import sys
import urllib.request
from http.client import HTTPException


MODEL = 'qwen2.5:7b'
LOCAL = ('http://ollama:11434', 'http://127.0.0.1:11434')
PROMPT = (
    ' — номер задания. Перескажи новость по-русски в трёх предложениях. '
    'В субботу в центре города откроется библиотека на сорок мест. '
    'В читальном зале собрали две тысячи книг о природе и истории региона. '
    'С 10 до 16 часов сотрудники проведут экскурсии. Вход свободный. '
    'Каждую среду в библиотеке будут проходить встречи с писателями.'
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def report(message):
    print(message, file=sys.stderr, flush=True)


def sample(client, origin, threads, prefix):
    label = f'{threads} пот.' if threads else 'авто'
    report(f'Проверяем CPU, режим {label}…')
    options = {'temperature': 0, 'num_predict': 16}
    if threads:
        options['num_thread'] = threads
    body = {'model': MODEL, 'prompt': prefix + PROMPT, 'options': options,
            'stream': False, 'keep_alive': '30m'}
    req = urllib.request.Request(origin + '/api/generate', data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json'})
    with client.open(req, timeout=180) as response:
        result = json.load(response)
    if not isinstance(result, dict) or result.get('error') or result.get('done') is not True:
        raise RuntimeError('Неполный ответ Ollama')

    def rate(phase, minimum):
        count, duration = result.get(phase + '_count'), result.get(phase + '_duration')
        if type(count) is not int or count < minimum or type(duration) is not int or duration <= 0:
            raise ValueError('Недостаточно данных для оценки скорости')
        return count * 1e9 / duration

    # Ollama reports nanoseconds. Compare the same workload, excluding cold starts.
    reading, writing = rate('prompt_eval', 16), rate('eval', 8)
    seconds = 850 / reading + 200 / writing
    report(f'CPU {label} — чтение {reading:.1f} ток/с, генерация {writing:.1f} ток/с, '
           f'оценка для 850 + 200 токенов {seconds:.1f} с без загрузки модели.')
    return seconds


def calibrate(origin, cpus):
    if origin not in LOCAL or cpus < 1:
        raise ValueError('Неверные параметры')
    if cpus == 1:
        return 0
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    # Change the first token of each prompt so a cached article cannot win a trial.
    prefixes = iter('ABCDEF')

    def measure(threads):
        return sample(client, origin, threads, next(prefixes))

    candidates = dict.fromkeys(max(1, cpus * n // 4) for n in (2, 1, 3))
    baseline = measure(0)
    elapsed, winner = min((measure(t), t) for t in candidates)
    if elapsed > baseline * 0.9:
        return 0
    report('Перепроверяем лучший вариант и авторежим в обратном порядке.')
    second, auto = measure(winner), measure(0)
    return winner if second <= auto * 0.9 else 0


def main(args):
    if (len(args) != 3 or args[0] not in LOCAL or args[1] != MODEL
            or not args[2].isdecimal() or int(args[2]) < 1):
        report('Нужны локальный адрес Ollama, qwen2.5:7b и число доступных процессоров.')
        return 2
    try:
        threads = calibrate(args[0], int(args[2]))
    except (OSError, HTTPException, RuntimeError, json.JSONDecodeError):
        report('Не удалось выполнить локальный тест Ollama. Проверьте доступ к модели qwen2.5:7b.')
        return 1
    except (ValueError, OverflowError):
        report('Не удалось получить достоверные замеры Ollama.')
        threads = 0
    report(f'Рекомендуемое число потоков CPU — {threads}.' if threads else
           'Рекомендуем оставить автоматический выбор потоков CPU.')
    print(json.dumps({'threads': threads}))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
