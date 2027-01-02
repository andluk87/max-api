#!/usr/bin/env python3
"""Upgrade a running MAX Compose installation. Run from the installation directory."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time

REPO = 'https://github.com/andluk87/max-api.git'
BRANCH = 'release-1.14.2-ollama'
RELEASE = '630b032794cfbf15b4db70de530778a7f28fafd3'
NEWS = Path('compose.news.yaml')
OLD_HASH = 'b574aaeca757cc543205e11f529d1441558a5cf179a8c442120215ef3d791d9c'
NEW_HASH = '76df71b182b4e32fa7d06d01019504e62c12beb4b368b68a948f3449af2993c8'
IMAGE = 'ollama/ollama:0.40.26-rocm'
DIGEST = 'ollama/ollama@sha256:cb39ad80439ccc36516307ba36781a996f55fa249136787102cf62a49fa36c1f'
OLD_IMAGE = 'ollama/ollama:0.11.4'
MODEL = 'qwen2.5:7b'
GIB = 1024**3


def say(text):
    print(text, flush=True)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, capture=True, source=None):
    command = subprocess.run(args, text=True, input=source, stdout=subprocess.PIPE if capture else None)
    require(command.returncode == 0, 'Ошибка выполнения ' + ' '.join(args[:2]))
    if capture:
        return command.stdout.strip()


def compose_files():
    files = ['compose.yaml', 'compose.news.yaml']
    require(all(Path(f).is_file() for f in files + ['.env']),
            'Запустите из прежней папки проекта с compose.yaml, compose.news.yaml и .env.')
    return files + [f for f in ('compose.build-network.yaml', 'compose.host-network.yaml') if Path(f).is_file()]


def compose(files):
    return ['docker', 'compose'] + [arg for path in files for arg in ('-f', str(path))]


def choose_endpoint(config, old_url):
    api = config['services']['max-api']
    server = config['services']['ollama']
    if api.get('network_mode') != 'host':
        require(server.get('network_mode') != 'host', 'Проверьте сеть Docker для Ollama.')
        return 'http://ollama:11434'
    if server.get('network_mode') == 'host':
        return 'http://127.0.0.1:11434'
    for port in server.get('ports', []):
        if (str(port.get('target')) == '11434' and port.get('host_ip') in ('127.0.0.1', '0.0.0.0', None)
                and str(port.get('published', '')).isdigit()):
            return 'http://127.0.0.1:' + str(port['published'])
    raise RuntimeError('MAX работает в сети host без локального порта Ollama. Проверьте compose.host-network.yaml.')


def check_space(image_dir, model_dir, image_gib, model_gib, reserve_gib=2):
    if os.stat(image_dir).st_dev == os.stat(model_dir).st_dev:
        volumes = [(image_dir, image_gib + model_gib)]
    else:
        volumes = [(image_dir, image_gib), (model_dir, model_gib)]
    for directory, needed in volumes:
        free = shutil.disk_usage(directory).free / GIB
        say(f'{directory}: свободно {free:.1f} ГиБ, нужно {needed + reserve_gib:g} ГиБ с запасом.')
        require(free >= needed + reserve_gib, 'Недостаточно места. Освободите место и повторите команду.')


def git_or_archive(current, path):
    """Prepare a fast-forward or a single verified Compose file. Do not edit the live file yet."""
    if current == NEW_HASH:
        return lambda: None
    require(current == OLD_HASH and not NEWS.is_symlink(),
            'Локальная конфигурация compose.news.yaml отличается от штатной. Файл сохранён без изменений.')
    if Path('.git').exists():
        head = run('git', 'rev-parse', 'HEAD')
        require(not run('git', 'status', '--porcelain', '--untracked-files=no'),
                'В Git есть локальные изменения. Сохраните их перед обновлением.')
        run('git', 'fetch', '--no-tags', REPO, 'refs/heads/' + BRANCH)
        run('git', 'merge-base', '--is-ancestor', head, RELEASE)
        # 1.14.2 was also distributed without its release helper and the associated tests.
        changes = set(run('git', 'diff', '--name-only', '--no-renames', head, RELEASE).splitlines())
        require(changes <= {'compose.news.yaml', 'scripts/update-1.14.1.sh',
                            'scripts/update-1.14.2.sh', 'tests/test_update_114.py'},
                'Сначала обновите MAX API до 1.14.2. Другие файлы автоматически не меняем.')
        path.write_bytes(subprocess.check_output(['git', 'show', RELEASE + ':' + NEWS.name]))

        def persist():
            require(run('git', 'rev-parse', 'HEAD') == head and not run('git', 'status', '--porcelain', '--untracked-files=no'),
                    'Во время обновления файлы проекта изменились.')
            run('git', 'merge', '--ff-only', RELEASE, capture=False)
    else:
        url = f'https://raw.githubusercontent.com/andluk87/max-api/{RELEASE}/{NEWS.name}'
        run('curl', '-fsSL', '--retry', '2', '-o', str(path), url)

        def persist():
            require(hashlib.sha256(NEWS.read_bytes()).hexdigest() == OLD_HASH, 'Во время обновления файл изменился.')
            with tempfile.NamedTemporaryFile(dir='.', delete=False) as out:
                out.write(path.read_bytes())
                os.fchmod(out.fileno(), NEWS.stat().st_mode & 0o777)
            os.replace(out.name, NEWS)
    require(hashlib.sha256(path.read_bytes()).hexdigest() == NEW_HASH, 'Проверка файла Compose не пройдена.')
    return persist


# Executed inside the running API container. Credentials never leave the container.
ADMIN = r"""
import asyncio, json, os, sys, tempfile, urllib.error, urllib.request
from pathlib import Path

params = json.loads(sys.argv[1])
op = params['op']

def local_origin():
    # Published host ports are unrelated to the port inside max-api.
    args = Path('/proc/1/cmdline').read_bytes().decode(errors='replace').split('\0')
    host, port = '127.0.0.1', '8087'
    if 'app.main:app' in args:
        def option(name, default):
            for i, arg in enumerate(args):
                if arg == '--' + name and i+1 < len(args):
                    return args[i+1]
                if arg.startswith('--' + name + '='):
                    return arg.split('=', 1)[1]
            return os.getenv('UVICORN_' + name.upper(), default)
        host, port = option('host', host), option('port', port)
    if host in ('::', '::1'):
        host = '[::1]'
    elif host in ('127.0.0.1', '0.0.0.0', 'localhost'):
        host = '127.0.0.1'
    else:
        sys.exit('Проверьте --host у max-api. Для установки нужен локальный доступ внутри контейнера.')
    if not port.isdecimal() or not 1 <= int(port) <= 65535:
        sys.exit('Проверьте --port у max-api.')
    return 'http://' + host + ':' + port

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

origin = local_origin()
base = origin + '/api/admin/news'
client = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

def fetch(req, timeout):
    try:
        with client.open(req, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as error:
        if error.code == 403 and req.full_url == base:
            sys.exit('MAX API вернул HTTP 403. Проверьте доступ администратора к ИИ-парсеру.')
        sys.exit('MAX API ' + origin + ' вернул HTTP ' + str(error.code) + ' на ' + req.selector)
    except (urllib.error.URLError, OSError) as exc:
        if req.full_url == origin + '/healthz' and isinstance(getattr(exc, 'reason', exc), ConnectionRefusedError):
            print('MAX API ' + origin + ' отклонил соединение.', file=sys.stderr)
            sys.exit(75)
        print('MAX API ' + origin + ' не отвечает.', file=sys.stderr)
        sys.exit(74)
    except ValueError:
        sys.exit('MAX API ' + origin + ' вернул неверный формат данных.')

# Identify the local service without credentials before sending the admin key.
if fetch(urllib.request.Request(origin + '/healthz'), 3) != {'ok': True}:
    sys.exit('Не пройдена проверка MAX API /healthz.')
spec = fetch(urllib.request.Request(origin + '/openapi.json'), 10)
info = spec.get('info', {}) if isinstance(spec, dict) else {}
if info.get('title') != 'MAX User Account API' or info.get('version') not in ('1.14.2', '1.14.3'):
    sys.exit('Ожидается работающий MAX API 1.14.2 или 1.14.3. Проверьте версию контейнера max-api.')

def request(changes=None):
    data = json.dumps(changes).encode() if changes else None
    req = urllib.request.Request(base + ('/settings' if changes else ''), data=data,
        headers={'Authorization':'Bearer ' + os.environ['API_KEY'], 'Content-Type':'application/json'},
        method='PUT' if changes else 'GET')
    return fetch(req, 600 if changes else 30)

def current(settings):
    return {k:settings[k] for k in ('provider','ollama','model')}

async def probe(cfg):
    from app.news import News, validate_summary
    with tempfile.TemporaryDirectory() as sandbox:
        test = News(Path(sandbox))
        try:
            test.put('settings', cfg)
            settings = test.settings()
            # Exercise the production transport and validator. Keep a cold CPU
            # installation check small enough for the parser's 180 s timeout.
            prompt = ('Кратко перескажи новость на русском. Верни JSON: title — заголовок, '
                      'summary — две фразы, 150–190 символов. '
                      '15 сентября в городской библиотеке откроется новый читальный зал на 40 мест. '
                      'В нём две тысячи книг, есть места для посетителей на колясках. '
                      'В день открытия пройдут экскурсии в 11 и 15 часов. Вход свободный.')
            schema = {'type':'object','properties':{'title':{'type':'string'},'summary':{'type':'string'}},
                      'required':['title','summary'],'additionalProperties':False}
            result = await test.ai_completion(settings, prompt, schema, 160)
            _, text = validate_summary(result, settings, 'Открытие читального зала')
            if sum('а' <= c <= 'я' for c in text.lower()) < 40:
                raise ValueError('Модель не ответила на русском языке.')
            print('Пробный пересказ на русском прошёл проверку, символов:',len(text))
            print(' '.join(text.split()))
        finally:
            await test.close()

cfg = request()['settings']
if op == 'read':
    print(json.dumps(current(cfg)))
elif op == 'verify_chat':
    if info.get('version') != '1.14.3' or 'ollama_warm' not in cfg:
        sys.exit('Требуется MAX API 1.14.3 с настройками Ollama.')
    # The guest page must not include the administrative workspace.
    with client.open(origin + '/chat', timeout=10) as page:
        html = page.read()
    if b'panel-ai-chat' not in html or b'panel-admin' in html:
        sys.exit('Не удалось проверить отдельную страницу чата.')
    print('Проверена страница /chat и версия MAX API 1.14.3.')
elif op == 'tune':
    if current(cfg) != params['expected'] or cfg['provider'] != 'ollama' or 'ollama_threads' not in cfg:
        sys.exit('Настройки модели изменились. Проверьте настройки в панели.')
    tuned = dict(ollama_warm=True, ollama_threads=params['threads'], ollama_fast=False)
    if any(cfg.get(k) != v for k,v in tuned.items()):
        request(dict(cfg, **tuned))
    actual = request()['settings']
    if any(actual.get(k) != v for k,v in tuned.items()):
        sys.exit('Не удалось подтвердить настройки процессора.')
    print('Пересказ Qwen 7B в обычном режиме. Модель хранится в памяти до 30 минут.')
elif op == 'test':
    target=params['target']
    if target['provider'] != 'ollama':
        sys.exit('Разрешена только локальная проверка Ollama.')
    if target['ollama']=='http://ollama:11434' and urllib.request.getproxies().get('http') and not urllib.request.proxy_bypass('ollama'):
        sys.exit('В настройках прокси контейнера max-api добавьте имя ollama в NO_PROXY.')
    try:
        asyncio.run(probe(dict(cfg, **target)))
    except asyncio.TimeoutError:
        sys.exit('Пересказ превысил лимит 180 с. Проверьте загрузку процессора и доступную память.')
    except ValueError as exc:
        sys.exit('Пробный пересказ отклонён. ' + str(exc))
elif op == 'write':
    target=params['target']
    if current(cfg) != target:
        if current(cfg) != params['expected']:
            sys.exit('Настройки ИИ изменились во время установки. Чужие изменения не перезаписаны.')
        request(dict(cfg, **target))
        if current(request()['settings']) != target:
            sys.exit('Не удалось подтвердить настройки администратора.')
"""


def api_state(api):
    template = ('state={{.State.Status}} health={{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}} '
                'restarts={{.RestartCount}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}}')
    result = subprocess.run(['docker', 'inspect', '-f', template, api], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else 'контейнер не найден'


def admin(api, op, *, recover_max=False, **params):
    cmd = ['docker', 'exec', '-i', api, 'python', '-', json.dumps(dict(op=op, **params))]
    # Only the initial read can be replayed. Never repeat a generation or a settings PUT.
    if op != 'read':
        return run(*cmd, source=ADMIN)
    say('Проверяем готовность MAX API и доступ к ИИ-парсеру…')
    deadline = time.monotonic() + 120
    report_at = 0
    refused = 0
    while True:
        try:
            result = subprocess.run(cmd, input=ADMIN, capture_output=True, text=True,
                                    timeout=max(1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            reason = 'Истекло время ожидания MAX API.'
            break
        if result.returncode == 0:
            say('MAX API готов.')
            return result.stdout.strip()
        reason = result.stderr.strip()
        if result.returncode not in (74, 75) and 'is restarting' not in reason.lower():
            raise RuntimeError(reason if reason and 'Traceback' not in reason else
                               'Не удалось прочитать настройки MAX API. ' + api_state(api))
        now = time.monotonic()
        if now >= deadline:
            break
        # A slow response or failed authorization is not a reason to interrupt MAX.
        refused = refused + 1 if result.returncode == 75 else 0
        if recover_max and refused >= 2:
            state = api_state(api).split()
            if 'state=running' in state and 'health=unhealthy' in state:
                say('MAX API дважды отклонил соединение и имеет статус unhealthy. Один перезапуск max-api…')
                run('docker', 'restart', '-t', '60', api)
                recover_max = False
                deadline = time.monotonic() + 120
                report_at = 0
                continue
        if now >= report_at:
            say(f'{reason} Ждём запуска, осталось до {int(deadline - now)} с. ' + api_state(api))
            report_at = now + 20
        time.sleep(min(2, deadline - now))
    raise RuntimeError(reason + ' Проверьте запуск max-api. ' + api_state(api) +
                       ' Настройки и контейнер Ollama не изменены.')


def single(cmd, service):
    names = run(*cmd, 'ps', '-q', service).splitlines()
    require(len(names) == 1, 'Нужен один работающий контейнер ' + service + ' в текущем проекте.')
    return names[0]


def model_mount(cid):
    mounts = json.loads(run('docker', 'inspect', '-f', '{{json .Mounts}}', cid))
    roots = [m['Source'] for m in mounts if m['Destination'] == '/root/.ollama' and m['RW']]
    require(len(roots) == 1, 'Не удалось определить прежний постоянный том Ollama.')
    return roots[0]


def local_cli(cid):
    # The server binds to 0.0.0.0. Always use loopback for CLI calls inside its own container.
    return ['docker','exec','-e','OLLAMA_HOST=127.0.0.1:11434',cid,'ollama']


def list_models(cid):
    listing = run(*local_cli(cid), 'list')
    return {line.split()[0] for line in listing.splitlines()[1:] if line.strip()}


def wait_for_ollama(cmd, mount, version):
    cid = single(cmd, 'ollama')
    require(model_mount(cid) == mount, 'Docker подключил другой том моделей.')
    for _ in range(40):
        check = subprocess.run([*local_cli(cid), '--version'], text=True, capture_output=True)
        if check.returncode == 0 and 'ollama version is ' + version in check.stdout.splitlines():
            return cid
        time.sleep(2)
    raise RuntimeError('Не удалось подтвердить запуск Ollama ' + version)


def pull_model(cid):
    for attempt in range(1, 4):
        say(f'Загрузка {MODEL}, попытка {attempt}/3. Первая загрузка около 4,7 ГБ.')
        if subprocess.run([*local_cli(cid), 'pull', MODEL]).returncode == 0:
            return
        if attempt != 3:
            time.sleep(5)
    raise RuntimeError('Проверьте доступ к registry.ollama.ai и хранилищу моделей.')


def up(cmd):
    run(*cmd, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', 'ollama', capture=False)


def upgrade(*, recover_max=False):
    files = compose_files()
    previous = compose(files)
    require(Path('VERSION').read_text().strip() == '1.14.2', 'Сначала установите MAX API 1.14.2.')
    checksum = hashlib.sha256(NEWS.read_bytes()).hexdigest()
    api, server = single(previous, 'max-api'), single(previous, 'ollama')
    workdir = run('docker', 'inspect', '-f', '{{index .Config.Labels "com.docker.compose.project.working_dir"}}', server)
    require(Path(workdir).resolve() == Path.cwd(), 'Контейнер запущен из другой папки.')
    image_dir, arch = run('docker','info','--format','{{.DockerRootDir}}|{{.Architecture}}').split('|')
    require(arch in ('x86_64', 'amd64'), 'Этот выпуск предназначен для Docker на Linux amd64.')
    mount = model_mount(server)
    old_image = run('docker', 'inspect', '-f', '{{.Config.Image}}', server)
    require(old_image in (OLD_IMAGE, IMAGE), 'Обнаружен другой образ Ollama. Установка оставлена без изменений.')
    cfg = json.loads(run(*previous, 'config', '--format', 'json'))
    require(cfg['services']['ollama']['image'] == (IMAGE if checksum == NEW_HASH else OLD_IMAGE),
            'В локальных настройках переопределён образ Ollama.')
    require(not cfg['services']['ollama'].get('gpus') and not cfg['services']['ollama'].get('deploy',{}).get('resources',{}).get('reservations',{}).get('devices'),
            'Обнаружено ускорение GPU. Этот выпуск рассчитан на стандартную CPU-конфигурацию.')
    before = json.loads(admin(api, 'read', recover_max=recover_max))
    target = {'provider':'ollama', 'ollama':choose_endpoint(cfg, before['ollama']), 'model':MODEL}
    models = list_models(server)
    say(f'Сейчас {old_image}. Установленные модели: {", ".join(sorted(models)) or "нет"}.')
    saved = Path(tempfile.mkdtemp(prefix='max-ollama-', dir=Path.home()))
    say('Копия исходной конфигурации и настроек ИИ: ' + str(saved))
    shutil.copyfile(NEWS, saved/NEWS)
    (saved/'admin-ai.json').write_text(json.dumps(before))
    new_file = saved/'new.yaml'
    persist = git_or_archive(checksum, new_file)
    cmd = compose([files[0], new_file if checksum != NEW_HASH else NEWS, *files[2:]])
    config = json.loads(run(*cmd, 'config', '--format', 'json'))
    require(config['services']['ollama']['image'] == IMAGE, 'Проверьте переопределения образа Ollama.')

    def space(image, model):
        try:
            check_space(image_dir, mount, image, model)
        except (PermissionError, FileNotFoundError):
            # With rootless Docker, the host may not be able to stat its data root.
            data = run('docker','exec',server,'df','-Pk','/','/root/.ollama')
            available = min(int(row.split()[-3]) for row in data.splitlines()[1:]) / 1024**2
            say(f'В Docker доступно {available:.1f} ГиБ.')
            require(available >= image + model + 2, 'Недостаточно места в Docker.')

    present = subprocess.run(['docker','image','inspect',IMAGE,'--format','{{json .RepoDigests}}'],
                             capture_output=True, text=True)
    ready = present.returncode == 0 and DIGEST in json.loads(present.stdout)
    need_model = 0 if MODEL in models else 5
    space(0 if ready else 6, need_model)
    if not ready:
        say('Загружаем официальный образ Ollama 0.40.26. Прежняя версия продолжает работать.')
        run('docker','pull',IMAGE, capture=False)
        require(DIGEST in json.loads(run('docker','image','inspect',IMAGE,'--format','{{json .RepoDigests}}')),
                'Контрольная сумма образа отличается от проверенного выпуска.')
    space(0, need_model)
    if need_model:
        pull_model(server)
        require(MODEL in list_models(server), 'Модель не найдена в прежнем томе после загрузки.')
    space(0, 0)
    require(single(previous, 'ollama') == server and single(previous, 'max-api') == api,
            'Состав контейнеров изменился. Повторите команду.')
    changed = False
    writing = False
    try:
        if old_image != IMAGE:
            say('Обновляем только контейнер Ollama.')
            changed = True
            up(cmd)
        server = wait_for_ollama(cmd, mount, '0.40.26')
        installed = list_models(server)
        require(models <= installed and MODEL in installed, 'Не удалось подтвердить наличие моделей.')
        say('Проверяем пересказ через парсер MAX. На CPU первый запуск может занять несколько минут.')
        say(admin(api, 'test', target=target))
        require(single(previous, 'max-api') == api, 'Контейнер MAX изменился во время проверки.')
        writing = True
        admin(api, 'write', expected=before, target=target)
        persist()
    except (Exception, KeyboardInterrupt):
        if writing:
            try:
                admin(api, 'write', expected=target, target=before)
            except Exception:
                say('Проверьте настройки ИИ вручную. Исходные параметры в ' + str(saved/'admin-ai.json'))
        if changed:
            say('Восстанавливаем прежнюю версию Ollama.')
            try:
                fallback = compose([files[0], saved/NEWS, *files[2:]])
                up(fallback)
                wait_for_ollama(fallback, mount, '0.11.4')
            except Exception:
                say('Не удалось подтвердить откат. Проверьте docker compose и копию ' + str(saved/NEWS))
        raise
    say('Готово. Ollama 0.40.26 и qwen2.5:7b подключены к парсеру администратора.')
    say('Обновите страницу через Ctrl+F5. Остальные аккаунты и режим публикации не менялись.')


def main():
    require(sys.argv[1:] in ([], ['--recover-max']), 'Допустимый параметр: --recover-max')
    os.umask(0o022)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    # Lock the directory itself; no lockfiles or changes in the working tree.
    fd = os.open('.', os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Обновление в этом каталоге уже запущено.')
        upgrade(recover_max='--recover-max' in sys.argv[1:])
    finally:
        os.close(fd)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        sys.exit('Обновление прервано.')
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, KeyError) as error:
        sys.exit('Установка остановлена. ' + str(error))
