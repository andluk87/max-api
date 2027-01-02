#!/usr/bin/env python3
"""Update the MAX panel from 1.14.3–1.14.5. Only max-api is rebuilt and restarted."""
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess as sp
import sys
import tempfile

REPO = 'https://github.com/andluk87/max-api.git'
BRANCH = 'release-1.14.6'
BASE = '74f262a6e034a4e27e5493dc12339b50b948f689'
WITH_CHAT_LINK = '14375d518c46e1804dad78d9dbb286ef9f510483'
UI = '53325eaaa52df0015a5dfad1303f570161eb6009'
TURBO = '8792987b0cc2482348e2fc1d2fc43640bacda109'
RELEASE = '7b0d92e2d8d54e81146e15ec3ce3b75d99d00d3c'
NEW = '1.14.6'


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(*cmd, source=None, show=False):
    result = sp.run(cmd, text=True, input=source, stdout=None if show else sp.PIPE)
    check(result.returncode == 0, 'Ошибка выполнения ' + ' '.join(cmd[:2]))
    if not show:
        return result.stdout.strip()


def prepare(saved, version):
    # The Docker context contains only the pinned app. User files and secrets stay out.
    if Path('.git').exists():
        git = ['git']
        head = run('git', 'rev-parse', 'HEAD')

        def verify():
            check(head == run('git', 'rev-parse', 'HEAD') and
                  not run('git', 'status', '--porcelain', '--untracked-files=no'),
                  'Обнаружены локальные изменения Git.')

        verify()
        run('git', 'fetch', '--no-tags', REPO, 'refs/heads/' + BRANCH)
        check(run('git', 'show', head + ':VERSION') == version, 'Версия не совпадает с Git.')
        run('git', 'merge-base', '--is-ancestor', head, RELEASE)
        # Detect untracked files that would prevent fast-forward before any downtime.
        run('git', 'read-tree', '--dry-run', '-u', '-m', head, RELEASE)

        def persist():
            verify()
            run('git', 'merge', '--ff-only', RELEASE, show=True)
    else:
        mirror = saved / 'source.git'
        run('git', 'clone', '-q', '--bare', '--single-branch', '--branch', BRANCH, REPO, str(mirror))
        git = ['git', '--git-dir=' + str(mirror)]
        work = [*git, '--work-tree=' + str(Path.cwd()), '-c', 'core.fileMode=false']
        helper = 'scripts/test-chat-link.py'
        if version == '1.14.5':
            base = TURBO
        elif version == '1.14.4':
            base = UI
        else:
            base = WITH_CHAT_LINK if Path(helper).is_file() else BASE
        files = ['app', 'VERSION', helper]
        run(*work, 'read-tree', base)
        patch = saved / 'update.patch'
        patch.write_bytes(sp.check_output([*git, 'diff', '--binary', base, RELEASE, '--', *files]))

        def verify():
            check(sp.run([*work, 'diff', '--quiet', '--', *files]).returncode == 0,
                  'В файлах из архива есть локальные изменения.')
            run('git', 'apply', '--check', str(patch))

        verify()

        def persist():
            verify()
            run('git', 'apply', str(patch))

    check(run(*git, 'show', RELEASE + ':VERSION') == NEW, 'Неверная версия исходного кода.')
    context = saved / 'build'
    context.mkdir()
    archive = sp.check_output([*git, 'archive', RELEASE, 'app'])
    sp.run(['tar', '-x', '-C', str(context)], input=archive, check=True)
    return context, persist


def compose():
    cmd = ['docker', 'compose']
    for path in ('compose.yaml', 'compose.news.yaml', 'compose.build-network.yaml', 'compose.host-network.yaml'):
        if Path(path).is_file():
            cmd.extend(['-f', path])
    return cmd


def container(cmd):
    ids = run(*cmd, 'ps', '-q', 'max-api').splitlines()
    check(len(ids) == 1, 'Нужен один работающий контейнер max-api в текущем проекте.')
    info = json.loads(run('docker', 'inspect', ids[0]))[0]
    labels = info['Config']['Labels']
    check(Path(labels['com.docker.compose.project.working_dir']).resolve() == Path.cwd(),
          'Контейнер запущен из другой папки.')
    check(run(*cmd, 'config', '--hash', 'max-api').split() ==
          ['max-api', labels['com.docker.compose.config-hash']],
          'Настройки Compose отличаются от работающей установки. Проверьте .env и файлы Compose.')
    return info


# Probe from the API container itself so host port mappings do not matter.
# No admin credentials or external network access are needed.
PROBE = r"""
import http.client, json, sys, time
def read(path, expected=200):
    c = http.client.HTTPConnection('127.0.0.1', 8087, timeout=5)
    try:
        c.request('GET', path)
        response = c.getresponse()
        if response.status != expected:
            sys.exit('Ошибка проверки ' + path + ', HTTP ' + str(response.status))
        return response.read()
    finally:
        c.close()

end = time.monotonic() + 120
while True:
    try:
        if json.loads(read('/healthz')) == {'ok': True}:
            break
    except (OSError, http.client.HTTPException):
        pass
    if time.monotonic() >= end:
        sys.exit('MAX API не запустился за 120 секунд.')
    time.sleep(2)

info = json.loads(read('/openapi.json'))['info']
if info.get('title') != 'MAX User Account API' or info.get('version') != sys.argv[1]:
    sys.exit('Версия MAX API отличается от ожидаемой ' + sys.argv[1])
if b'panel-admin' not in read('/') or not read('/ui/style.css'):
    sys.exit('Не удалось проверить панель.')
if sys.argv[1] != '1.14.3':
    if b'<svg' not in read('/ui/login-scene.svg') or not all(
        read('/ui/onest-' + subset + '.woff2').startswith(b'wOF2') for subset in ('latin', 'cyrillic')
    ):
        sys.exit('Не удалось проверить иллюстрацию и шрифты панели.')
if sys.argv[1] == '1.14.6':
    if not read('/ui/overview.js'):
        sys.exit('Не удалось проверить страницу обзора.')
    read('/api/overview', expected=401)
chat = read('/chat')
if b'panel-ai-chat' not in chat or b'panel-admin' in chat or b'/ui/overview.js' in chat:
    sys.exit('Не удалось проверить отдельную страницу чата.')
"""


def probe(cid, version):
    run('docker', 'exec', '-i', cid, 'python', '-', version, source=PROBE)


def volume(info):
    paths = [m['Source'] for m in info['Mounts']
             if m['Destination'] == '/data' and m['RW'] and m['Type'] in ('bind', 'volume')]
    check(len(paths) == 1 and paths[0], 'Нужен постоянный том /data с доступом на запись.')
    return paths[0]


def deploy(cmd, original, saved, context, persist, version):
    cid, image = original['Id'], original['Image']
    tag = original['Config']['Image']
    project = original['Config']['Labels']['com.docker.compose.project']
    source = volume(original)
    check(tag in (project + '-max-api', project + '_max-api') and
          run('docker', 'image', 'inspect', '-f', '{{.Id}}', tag) == image,
          'Контейнер использует другой образ. Проверьте конфигурацию max-api.')
    previous = 'max-api-backup:' + saved.name
    candidate = 'max-api-candidate:' + saved.name
    run('docker', 'image', 'tag', image, previous)
    print('Сохранён образ ' + previous + '. Собираем приложение без загрузки зависимостей.')
    (context / 'Dockerfile').write_text('FROM ' + previous + '\nCOPY app /app/app\n')
    run('docker', 'build', '--network=none', '--pull=false', '-t', candidate, str(context), show=True)
    check(container(cmd)['Id'] == cid and run('docker', 'image', 'inspect', '-f', '{{.Id}}', tag) == image,
          'Контейнер или образ изменился во время подготовки.')

    def launch(ref, version):
        run('docker', 'image', 'tag', ref, tag)
        run(*cmd, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never',
            '--force-recreate', 'max-api', show=True)
        active = container(cmd)
        check(active['Image'] == run('docker', 'image', 'inspect', '-f', '{{.Id}}', ref)
              and source == volume(active), 'Изменился образ или том MAX API.')
        probe(active['Id'], version)

    data = saved / 'data'
    data.mkdir(mode=0o700)
    print('Короткая остановка max-api для резервной копии и запуска новой версии…')
    replacing = False
    try:
        run('docker', 'stop', '-t', '60', cid)
        run('docker', 'cp', cid + ':/data/.', str(data))
        check(all((data / f).is_file() and (data / f).stat().st_size for f in ('users.sqlite', 'news.sqlite')),
              'Не удалось подтвердить резервную копию данных MAX.')
        replacing = True
        launch(candidate, NEW)
        persist()
    except (Exception, KeyboardInterrupt):
        print('Не удалось завершить установку. Возвращаем MAX API ' + version + '.')
        if replacing:
            launch(previous, version)
        else:
            run('docker', 'start', cid)
            probe(cid, version)
        raise


def update():
    check(all(Path(name).is_file() for name in ('VERSION', 'compose.yaml', '.env')),
          'Запустите из папки действующей установки MAX API.')
    version = Path('VERSION').read_text().strip()
    check(version in ('1.14.3', '1.14.4', '1.14.5', NEW),
          'Для обновления нужна версия MAX API 1.14.3, 1.14.4 или 1.14.5.')
    cmd = compose()
    original = container(cmd)
    print('Проверяем MAX API и гостевой чат…')
    probe(original['Id'], version)
    volume(original)
    if version == NEW:
        print('MAX API 1.14.6 уже установлен. Обновите страницу через Ctrl+F5.')
        return
    saved = Path(tempfile.mkdtemp(prefix='max-1146-', dir=Path.home()))
    print('Закрытый каталог обновления и резервной копии: ' + str(saved))
    context, persist = prepare(saved, version)
    deploy(cmd, original, saved, context, persist, version)
    print('MAX API 1.14.6 готов. Обновите страницу через Ctrl+F5.')


if __name__ == '__main__':
    os.umask(0o022)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    try:
        lock = os.open('.', os.O_RDONLY)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        update()
    except BlockingIOError:
        sys.exit('В этой папке уже запущено обновление.')
    except KeyboardInterrupt:
        sys.exit('Обновление прервано.')
    except (RuntimeError, OSError, sp.SubprocessError, ValueError, KeyError) as exc:
        sys.exit('Остановлено. ' + str(exc))
