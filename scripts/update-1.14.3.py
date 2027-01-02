#!/usr/bin/env python3
"""Upgrade a running 1.14.2 + Ollama deployment, keeping its Compose overrides."""
import fcntl
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess as sp
import sys
import tempfile

REPO = 'https://github.com/andluk87/max-api.git'
BRANCH = 'release-1.14.3'
BASE = '630b032794cfbf15b4db70de530778a7f28fafd3'
RELEASE = '74f262a6e034a4e27e5493dc12339b50b948f689'
NEWS_MODEL = 'qwen2.5:7b'
MODELS = {'qwen2.5:3b': 2, 'qwen3:8b': 6}


def say(message):
    print(message, flush=True)


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*cmd, output=True, source=None):
    task = sp.run(cmd, input=source, text=True, stdout=sp.PIPE if output else None)
    check(task.returncode == 0, 'Ошибка выполнения ' + ' '.join(cmd[:2]))
    if output:
        return task.stdout.strip()


def prepare(saved):
    # Extract the pinned source into a private directory. No .env or user data in build context.
    managed = Path('.git').exists()
    if managed:
        head = run('git', 'rev-parse', 'HEAD')
        check(not run('git','status','--porcelain','--untracked-files=no'), 'В Git есть локальные изменения.')
        run('git','fetch','--no-tags', REPO, 'refs/heads/' + BRANCH)
        git = ['git']
        run(*git,'merge-base','--is-ancestor',BASE,head)
        if run(*git,'rev-parse',head+':app') == run(*git,'rev-parse',RELEASE+':app'):
            head_target = head
        else:
            run(*git,'merge-base','--is-ancestor',head,RELEASE)
            head_target = RELEASE

        def persist():
            check(head == run('git','rev-parse','HEAD') and
                  not run('git','status','--porcelain','--untracked-files=no'), 'Файлы изменились во время установки.')
            if head != head_target:
                run('git','merge','--ff-only',head_target,output=False)
    else:
        mirror = saved / 'source.git'
        run('git','clone','-q','--bare','--single-branch','--branch',BRANCH,REPO,str(mirror))
        git = ['git','--git-dir=' + str(mirror)]
        if Path('VERSION').read_text().strip() == '1.14.2':
            worktree = [*git, '--work-tree=' + str(Path.cwd()), '-c', 'core.fileMode=false']
            run(*worktree, 'read-tree', BASE)

            def verify_source():
                check(sp.run([*worktree, 'diff', '--quiet', '--', 'app', 'VERSION']).returncode == 0,
                      'В приложении есть локальные изменения. Установка из архива остановлена.')

            verify_source()
            patch = saved / 'app.patch'
            patch.write_bytes(sp.check_output([*git,'diff','--binary',BASE,RELEASE,'--','app','VERSION']))
            run('git','apply','--check',str(patch))
            def persist():
                verify_source()
                run('git','apply',str(patch))
        else:
            def persist():
                pass
    context = saved/'build'
    context.mkdir()
    archive = sp.check_output([*git,'archive',RELEASE,'app','scripts/ollama_cpu.py','scripts/upgrade-ollama.py'])
    sp.run(['tar','-x','-C',str(context)],input=archive,check=True)
    return context, persist


def install_models(helpers, ollama):
    installed = helpers['list_models'](ollama)
    check(NEWS_MODEL in installed, 'В Ollama не установлена модель qwen2.5:7b.')
    need = sum(size for name, size in MODELS.items() if name not in installed)
    if not need:
        return
    available = int(run('docker','exec',ollama,'df','-Pk','/root/.ollama').splitlines()[-1].split()[-3])
    check(available >= (need + 2)*1024**2, f'Для моделей и запаса нужно {need + 2} ГиБ.')
    for model in MODELS:
        if model not in installed:
            say('Загружаем в прежний том Ollama модель ' + model + '…')
            run(*helpers['local_cli'](ollama),'pull',model,output=False)
    check(installed.union(MODELS) <= helpers['list_models'](ollama), 'Не удалось подтвердить наличие моделей.')


def tuning(api, ollama, before, context):
    origin = before['ollama']
    check(before['provider']=='ollama' and before['model']==NEWS_MODEL and
          origin in ('http://ollama:11434','http://127.0.0.1:11434'),
          'Для этой команды в парсере администратора должна быть выбрана локальная Ollama с qwen2.5:7b.')
    cores = min(256, int(run('docker','exec',ollama,'nproc')))
    say(f'Видно {cores} потоков CPU. Замер на коротких примерах без публикации может занять несколько минут.')
    data = run('docker','exec','-i',api,'python','-',origin,NEWS_MODEL,str(cores),
               source=(context/'scripts/ollama_cpu.py').read_text())
    threads = json.loads(data)['threads']
    check(type(threads) is int and 0 <= threads <= cores, 'Некорректный результат проверки CPU.')
    return threads


def deploy(cmd, api, saved, context, helpers, before, persist):
    admin, single = helpers['admin'], helpers['single']
    info = json.loads(run('docker','inspect',api))[0]
    image, tag = info['Image'], info['Config']['Image']
    project = info['Config']['Labels']['com.docker.compose.project']
    check(tag in (project+'-max-api', project+'_max-api') and
          run('docker','image','inspect','-f','{{.Id}}',tag)==image,
          'Контейнер использует другой образ. Проверьте конфигурацию max-api.')
    sources = [m['Source'] for m in info['Mounts'] if m['Destination']=='/data' and m['RW']]
    check(len(sources)==1, 'Нужен постоянный том /data.')
    # This release has the same dependencies as 1.14.2. Build only the new application layer.
    previous = 'max-api-backup:' + saved.name
    candidate = 'max-api-candidate:' + saved.name
    run('docker','image','tag',image,previous)
    say('Сохранён образ ' + previous + '. Собираем MAX API 1.14.3 без скачивания зависимостей…')
    (context/'Dockerfile').write_text('FROM ' + previous + '\nCOPY app /app/app\n')
    run('docker','build','--network=none','--pull=false','-t',candidate,str(context),output=False)
    check(single(cmd,'max-api')==api and json.loads(admin(api,'read'))==before,
          'Контейнер или настройки модели изменились во время подготовки.')

    def launch(ref):
        run('docker','image','tag',ref,tag)
        run(*cmd,'up','-d','--no-deps','--no-build','--pull','never','--force-recreate','max-api',output=False)
        active = single(cmd,'max-api')
        state = json.loads(run('docker','inspect',active))[0]
        check(state['Image']==run('docker','image','inspect','-f','{{.Id}}',ref) and
              [m['Source'] for m in state['Mounts'] if m['Destination']=='/data' and m['RW']]==sources,
              'Изменился образ или том MAX API.')
        check(json.loads(admin(active,'read'))==before, 'Не удалось подтвердить настройки парсера.')
        return active

    data = saved / 'data'
    data.mkdir(mode=0o700)
    say('Короткая остановка max-api для резервной копии и запуска новой версии…')
    replaced = False
    try:
        run('docker','stop','-t','60',api)
        run('docker','cp',api+':/data/.',str(data))
        check(all((data/file).is_file() and (data/file).stat().st_size>0 for file in ('users.sqlite','news.sqlite')),
              'Не подтверждена копия данных MAX.')
        replaced = True
        live = launch(candidate)
        say(admin(live,'verify_chat'))
        persist()
        return live
    except (Exception, KeyboardInterrupt):
        say('Не удалось завершить замену MAX API. Возвращаем прежнюю версию.')
        if replaced:
            launch(previous)
        else:
            run('docker','start',api)
        raise


def update():
    check(all(Path(name).is_file() for name in ('VERSION','compose.yaml','compose.news.yaml','.env')),
          'Запустите из папки действующей установки MAX API.')
    version = Path('VERSION').read_text().strip()
    check(version in ('1.14.2','1.14.3'), 'Нужна версия 1.14.2 с локальной Ollama или 1.14.3.')
    saved=Path(tempfile.mkdtemp(prefix='max-1143-',dir=Path.home()))
    say('Закрытый каталог обновления и резервной копии: ' + str(saved))
    context,persist = prepare(saved)
    helpers=runpy.run_path(str(context/'scripts/upgrade-ollama.py'))
    cmd=helpers['compose'](helpers['compose_files']())
    api,ollama = [helpers['single'](cmd,name) for name in ('max-api','ollama')]
    for cid in (api,ollama):
        directory = run('docker','inspect','-f','{{index .Config.Labels "com.docker.compose.project.working_dir"}}',cid)
        check(Path(directory).resolve()==Path.cwd(), 'Контейнер запущен из другого проекта.')
    admin=helpers['admin']
    before=json.loads(admin(api,'read'))
    check(before['provider']=='ollama' and before['model']==NEWS_MODEL, 'Выберите локальную модель qwen2.5:7b.')
    (saved/'ai.json').write_text(json.dumps(before))
    install_models(helpers,ollama)
    threads=tuning(api,ollama,before,context)
    if version=='1.14.2':
        api=deploy(cmd,api,saved,context,helpers,before,persist)
    else:
        say(admin(api,'verify_chat'))
    check(helpers['single'](cmd,'ollama')==ollama, 'Контейнер Ollama изменился. Проверьте настройки.')
    say(admin(api,'tune',expected=before,threads=threads))
    say('Готово. MAX API 1.14.3. Обновите страницу через Ctrl+F5. Чат и индивидуальные ссылки доступны в панели.')


if __name__ == '__main__':
    os.umask(0o022)
    signal.signal(signal.SIGTERM,signal.default_int_handler)
    signal.signal(signal.SIGHUP,signal.default_int_handler)
    try:
        lock=os.open('.',os.O_RDONLY)
        fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        update()
    except BlockingIOError:
        sys.exit('В этой папке уже запущено обновление.')
    except KeyboardInterrupt:
        sys.exit('Обновление прервано.')
    except (RuntimeError, OSError, sp.SubprocessError, ValueError, KeyError) as exc:
        sys.exit('Остановлено. ' + str(exc))
