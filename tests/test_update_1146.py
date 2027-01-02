"""Disposable Git/ZIP upgrades, smoke probes and Docker rollback. No network or Docker needed."""
import http.client
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location('update_1146', ROOT / 'scripts/update-1.14.6.py')
update = module_from_spec(spec)
spec.loader.exec_module(update)

@pytest.fixture(params=['git', 'archive', 'archive-link', 'shallow-link', 'git-ui', 'archive-ui',
                        'git-turbo', 'shallow-turbo', 'archive-turbo'])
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
    Path('app/static/style.css').write_text('body{}')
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
    Path('scripts/chat_speed.py').write_text('1.14.5')
    commit('TURBO', '1.14.5')
    Path('app/static/overview.js').write_text('overview')
    helper.write_text('1.14.6')
    commit('RELEASE', '1.14.6')
    monkeypatch.setattr(update, 'REPO', str(repo))
    update.run('git', 'branch', update.BRANCH, update.RELEASE)

    source = {'link': update.WITH_CHAT_LINK, 'ui': update.UI, 'turbo': update.TURBO}.get(
        request.param.split('-')[-1], update.BASE)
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
        Path('scripts').mkdir(exist_ok=True)
        Path('scripts/chat_speed.py').write_text('preserve')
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
    assert Path('app/static/overview.js').read_text() == 'overview'
    if not Path('.git').exists():
        assert Path('scripts/chat_speed.py').read_text() == 'preserve'
    assert Path('VERSION').read_text().strip() == update.NEW
    assert Path('.env').read_text() == 'KEEP=1'
    assert Path('compose.host-network.yaml').read_text() == 'local'
    assert Path('compose.news.yaml').read_text() == 'models'

    actions = []
    info = {'Id': 'max', 'Mounts': [{'Destination':'/data','Source':'existing','Type':'volume','RW':True}]}
    monkeypatch.setattr(update, 'container', lambda cmd: info)
    monkeypatch.setattr(update, 'probe', lambda cid, v: actions.append(('probe', cid, v)))
    monkeypatch.setattr(update, 'prepare', lambda *args: pytest.fail('must not refetch'))
    monkeypatch.setattr(update, 'run', lambda *cmd, **kw: actions.append((cmd, kw)))
    update.update()
    assert actions == [('probe', 'max', update.NEW)]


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


def test_untracked_overview_will_not_be_overwritten(installation, tmp_path):
    collision = Path('app/static/overview.js')
    collision.write_text('mine')
    with pytest.raises(RuntimeError):
        update.prepare(tmp_path, installation)
    assert collision.read_text() == 'mine'
    assert Path('VERSION').read_text().strip() == installation


@pytest.mark.parametrize('fault', [None, 'public', 'guest', 'asset'])
def test_release_probes_assets_and_protects_overview(fault, monkeypatch):
    paths = []
    replies = {
        '/healthz': b'{"ok":true}',
        '/openapi.json': b'{"info":{"title":"MAX User Account API","version":"1.14.6"}}',
        '/': b'panel-admin',
        '/ui/style.css': b'body{}',
        '/ui/overview.js': b'' if fault == 'asset' else b'overview',
        '/ui/login-scene.svg': b'<svg/>',
        '/ui/onest-latin.woff2': b'wOF2',
        '/ui/onest-cyrillic.woff2': b'wOF2',
        '/api/overview': b'{}',
        '/chat': b'panel-ai-chat /ui/overview.js' if fault == 'guest' else b'panel-ai-chat',
    }

    class Client:
        def __init__(self, address, port, timeout):
            assert (address, port) == ('127.0.0.1', 8087)

        def request(self, method, path):
            assert method == 'GET'
            paths.append(path)

        def getresponse(self):
            path = paths[-1]
            status = 401 if path == '/api/overview' and fault != 'public' else 200
            return SimpleNamespace(status=status, read=lambda: replies[path])

        def close(self):
            pass

    monkeypatch.setattr(sys, 'argv', ['-', update.NEW])
    monkeypatch.setattr(http.client, 'HTTPConnection', Client)
    if fault:
        with pytest.raises(SystemExit):
            exec(update.PROBE, {})
    else:
        exec(update.PROBE, {})
        assert set(paths) == set(replies)


@pytest.mark.parametrize('version', ['1.14.3', '1.14.4', '1.14.5'])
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
    monkeypatch.setattr(update, 'container', lambda cmd: active)
    monkeypatch.setattr(update, 'probe', fake_probe)
    args = (cmd, old, tmp_path, context, persist, version)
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
