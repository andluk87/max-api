"""Git/ZIP and local Ollama upgrade tests. No Docker daemon or model required."""
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import shutil

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location('update_1145', ROOT / 'scripts/update-1.14.5.py')
update = module_from_spec(spec)
spec.loader.exec_module(update)

SAMPLE = 'print("пробный запуск")\n'


@pytest.fixture(params=['git', 'archive', 'archive-link', 'shallow-link', 'git-ui', 'archive-ui'])
def installation(request, tmp_path, monkeypatch):
    if not shutil.which('git') or not shutil.which('tar'):
        pytest.skip('Requires Git and tar')
    monkeypatch.setenv('GIT_ALLOW_PROTOCOL', 'file')
    monkeypatch.setenv('HOME', str(tmp_path))
    repo = tmp_path / 'releases'
    repo.mkdir()
    monkeypatch.chdir(repo)

    def commit(description, version):
        Path('VERSION').write_text(version + '\n')
        Path('app/main.py').write_text(version)
        update.run('git', 'add', '.')
        update.run('git', 'commit', '-qm', description)
        monkeypatch.setattr(update, description, update.run('git', 'rev-parse', 'HEAD'))

    update.run('git', 'init', '-q')
    update.run('git', 'config', 'user.email', 'test@example.org')
    update.run('git', 'config', 'user.name', 'Test')
    Path('app/static').mkdir(parents=True)
    Path('compose.yaml').write_text('original')
    Path('compose.news.yaml').write_text('models')
    commit('BASE', '1.14.3')
    Path('scripts').mkdir()
    helper = Path('scripts/test-chat-link.py')
    helper.write_text('1.14.3')
    commit('WITH_CHAT_LINK', '1.14.3')
    Path('app/static/font.woff2').write_bytes(bytes(range(256)) * 20)
    helper.write_text('1.14.4')
    commit('UI', '1.14.4')
    helper.write_text('1.14.5')
    Path(update.SPEED).write_text(SAMPLE)
    commit('RELEASE', '1.14.5')
    monkeypatch.setattr(update, 'SPEED_DIGEST', hashlib.sha256(SAMPLE.encode()).hexdigest())
    monkeypatch.setattr(update, 'REPO', str(repo))
    update.run('git', 'branch', update.BRANCH, update.RELEASE)

    source = {'link': update.WITH_CHAT_LINK, 'ui': update.UI}.get(request.param.split('-')[-1], update.BASE)
    target = tmp_path / 'project'
    target.mkdir()
    monkeypatch.chdir(target)
    if request.param.startswith('git'):
        update.run('git', 'clone', '-q', str(repo), '.')
        update.run('git', 'checkout', '-q', '--detach', source)
    elif request.param.startswith('shallow'):
        update.run('git', '-C', str(repo), 'branch', 'older', source)
        update.run('git', 'clone', '-q', '--depth', '1', '-b', 'older', repo.as_uri(), '.')
    else:
        update.run('git', '-C', str(repo), 'checkout', '-q', '--detach', source)
        shutil.copytree(repo, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.git'))
    Path('.env').write_text('KEEP=1')
    Path('compose.host-network.yaml').write_text('local')
    return Path('VERSION').read_text().strip()


def test_source_and_rerun(installation, tmp_path, monkeypatch):
    context, persist = update.prepare(tmp_path, installation)
    assert sorted(p.name for p in context.iterdir()) == ['app']
    assert Path('VERSION').read_text().strip() == installation
    persist()
    assert Path('app/static/font.woff2').read_bytes() == bytes(range(256)) * 20
    assert Path('scripts/test-chat-link.py').read_text() == update.NEW
    assert Path('VERSION').read_text().strip() == update.NEW
    assert Path('.env').read_text() == 'KEEP=1'
    assert Path('compose.host-network.yaml').read_text() == 'local'
    assert Path('compose.news.yaml').read_text() == 'models'

    actions = []
    info = {'Id': 'max', 'Mounts': [{'Destination':'/data','Source':'existing','Type':'volume','RW':True}]}
    monkeypatch.setattr(update, 'container', lambda cmd: info)
    monkeypatch.setattr(update, 'probe', lambda cid, v: actions.append(('probe', cid, v)))
    monkeypatch.setattr(update, 'prepare', lambda *args: pytest.fail('must not refetch'))
    monkeypatch.setattr(update, 'ensure_model', lambda cmd: actions.append('models'))
    monkeypatch.setattr(update, 'run', lambda *cmd, **kw: actions.append((cmd, kw)))
    update.update()
    assert actions == [('probe', 'max', '1.14.5'), 'models',
                       (('docker', 'exec', '-i', 'max', 'python', '-u', '-'), {'source': SAMPLE, 'show': True})]


def test_local_edits_block_both_preparation_and_installation(installation, tmp_path):
    _, persist = update.prepare(tmp_path, installation)
    edited = Path('app/main.py')
    edited.write_text('custom')
    with pytest.raises(RuntimeError, match='локальные изменения'):
        persist()
    again = tmp_path / 'retry'
    again.mkdir()
    with pytest.raises(RuntimeError, match='локальные изменения'):
        update.prepare(again, installation)
    assert edited.read_text() == 'custom'
    assert Path('VERSION').read_text().strip() == installation


@pytest.mark.parametrize('case', ['installed', 'absent', 'no_volume', 'no_space', 'missing_after', 'custom'])
def test_local_ollama_only_downloads_missing_small_model(case, monkeypatch):
    cmd = ['docker', 'compose']
    info = {'Id':'ol', 'Mounts':[{'Destination':'/root/.ollama', 'Source':'models', 'Type':'volume',
                                  'RW':case != 'no_volume'}],
            'Config':{'Env': ['OLLAMA_MODELS=/tmp'] if case == 'custom' else []}}
    actions = []

    def container(args, name):
        assert args == cmd and name == 'ollama'
        return info

    def fake(*args, **kw):
        if args == ('docker', 'exec', 'ol', 'df', '-Pk', '/root/.ollama'):
            actions.append('df')
            return 'fs 9999999 1 %s 1%% /' % (1 if case == 'no_space' else 5000000)
        assert args[:6] == ('docker', 'exec', '-e', 'OLLAMA_HOST=127.0.0.1:11434', 'ol', 'ollama')
        actions.append(args[6])
        if args[6:] == ('list',):
            extra = case == 'installed' or (case == 'absent' and 'pull' in actions)
            return 'NAME ID SIZE\nqwen2.5:3b z 1B\nqwen3:8b y 1B\n' + ('qwen2.5:1.5b x 1B\n' if extra else '')
        assert args[6:] == ('pull', 'qwen2.5:1.5b') and kw == {'show': True}

    monkeypatch.setattr(update, 'container', container)
    monkeypatch.setattr(update, 'run', fake)
    if case in ('installed','absent'):
        assert update.ensure_model(cmd) == 'ol'
    else:
        with pytest.raises(RuntimeError):
            update.ensure_model(cmd)
    assert actions == {'no_space':['list','df'], 'no_volume':[], 'custom':[], 'installed':['list']}.get(
        case, ['list','df','pull','list'])


@pytest.mark.parametrize('case', ['missing','modified','failure'])
def test_benchmark_nonfatal_checks_digest(case, monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    Path('scripts').mkdir()
    monkeypatch.setattr(update, 'SPEED_DIGEST', hashlib.sha256(SAMPLE.encode()).hexdigest())
    if case != 'missing':
        Path(update.SPEED).write_text(SAMPLE if case == 'failure' else 'modified')

    def fake(*args, **kwargs):
        assert case == 'failure'
        raise RuntimeError('trial failed')

    monkeypatch.setattr(update, 'run', fake)
    update.benchmark('max')
    assert 'Замер скорости не завершён' in capsys.readouterr().out


@pytest.mark.parametrize('version', ['1.14.3', '1.14.4'])
@pytest.mark.parametrize('fault', ['copy', 'startup', 'persist', None])
def test_deploy_limits_restart_to_max_and_recovers(version, fault, tmp_path, monkeypatch):
    cmd = ['docker', 'compose', '-f', 'compose.yaml']
    context = tmp_path / 'build'
    context.mkdir()
    old = {'Id':'old', 'Image':'id0', 'Config':{'Image':'fixture-max-api',
           'Labels':{'com.docker.compose.project':'fixture'}},
           'Mounts':[{'Destination':'/data', 'RW':True, 'Source':'existing-volume', 'Type':'volume'}]}
    active = dict(old)
    tags = {'fixture-max-api':'id0', 'id0':'id0'}
    probes, writes, actions = [], [], []

    def fake_run(*args, **kwargs):
        assert 'ollama' not in args
        if args[:3] == ('docker', 'image', 'inspect'):
            return tags[args[-1]]
        if args[:3] == ('docker', 'image', 'tag'):
            tags[args[-1]] = tags[args[-2]]
        elif args[:2] == ('docker', 'build'):
            assert '--network=none' in args and '--pull=false' in args
            tags[args[args.index('-t') + 1]] = 'id1'
        elif args[:len(cmd)] == tuple(cmd):
            assert '--no-deps' in args and '--no-build' in args and args[-1] == 'max-api'
            assert args[args.index('--pull') + 1] == 'never'
            active['Image'] = tags['fixture-max-api']
            actions.append('launch')
        elif args[:2] == ('docker', 'cp'):
            if fault == 'copy':
                raise RuntimeError('copy')
            for name in ('users.sqlite', 'news.sqlite'):
                (Path(args[-1]) / name).write_bytes(b'data')
        elif args[:2] in [('docker','stop'), ('docker','start')]:
            assert args[-1] == 'old'
            actions.append(args[1])
        else:
            pytest.fail('Unexpected operation')

    def fake_probe(cid, version):
        probes.append(version)
        if fault == 'startup' and version == update.NEW:
            raise RuntimeError('startup')

    def persist():
        if fault == 'persist':
            raise RuntimeError('persist')
        writes.append(True)

    monkeypatch.setattr(update, 'run', fake_run)
    monkeypatch.setattr(update, 'container', lambda cmd, name='max-api': active if name == 'max-api' else {'Id':'ollama'})
    monkeypatch.setattr(update, 'probe', fake_probe)
    args = (cmd,old,tmp_path,context,persist,version,'ollama')
    if fault:
        with pytest.raises(RuntimeError, match=fault):
            update.deploy(*args)
        assert not writes and probes[-1] == version
        assert active['Image'] == tags['fixture-max-api'] == 'id0'
        assert actions == (['stop','start'] if fault == 'copy' else ['stop','launch','launch'])
    else:
        update.deploy(*args)
        assert writes == [True] and probes == [update.NEW] and actions == ['stop','launch']
        assert active['Image'] == tags['fixture-max-api'] == 'id1'
