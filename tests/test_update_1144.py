"""Offline UI update checks. No external service, Docker daemon or model required."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import shutil

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location('update_1144', ROOT / 'scripts/update-1.14.4.py')
update = module_from_spec(spec)
spec.loader.exec_module(update)


@pytest.fixture(params=['git', 'archive', 'git-link', 'archive-link', 'shallow-link'])
def installation(request, tmp_path, monkeypatch):
    if not shutil.which('git') or not shutil.which('tar'):
        pytest.skip('Requires Git and tar')
    monkeypatch.setenv('GIT_ALLOW_PROTOCOL', 'file')
    monkeypatch.setenv('HOME', str(tmp_path))
    repo = tmp_path / 'releases'
    repo.mkdir()
    monkeypatch.chdir(repo)

    def commit(description):
        update.run('git', 'add', '.')
        update.run('git', 'commit', '-qm', description)
        return update.run('git', 'rev-parse', 'HEAD')

    update.run('git', 'init', '-q')
    update.run('git', 'config', 'user.email', 'test@example.org')
    update.run('git', 'config', 'user.name', 'Test')
    (repo / 'app/static').mkdir(parents=True)
    (repo / 'app/main.py').write_text('1.14.3')
    (repo / 'app/static/style.css').write_text('body{}')
    (repo / 'app/unchanged.py').write_text('original')
    (repo / 'VERSION').write_text('1.14.3\n')
    (repo / 'compose.yaml').write_text('original')
    base = commit('1.14.3')
    (repo / 'scripts').mkdir()
    helper = repo / 'scripts/test-chat-link.py'
    helper.write_text('1.14.3')
    links = commit('1.14.3 chat helper')
    (repo / 'app/main.py').write_text('1.14.4')
    (repo / 'app/static/style.css').write_text('button{}')
    (repo / 'app/static/font.woff2').write_bytes(bytes(range(256)) * 20)
    (repo / 'VERSION').write_text('1.14.4\n')
    helper.write_text('supports 1.14.4')
    release = commit('new UI')
    update.run('git', 'branch', update.BRANCH, release)
    monkeypatch.setattr(update, 'BASE', base)
    monkeypatch.setattr(update, 'WITH_CHAT_LINK', links)
    monkeypatch.setattr(update, 'RELEASE', release)
    monkeypatch.setattr(update, 'REPO', str(repo))
    target = tmp_path / 'project'
    target.mkdir()
    monkeypatch.chdir(target)
    source = links if request.param.endswith('link') else base
    if request.param.startswith('git'):
        update.run('git', 'clone', '-q', str(repo), '.')
        update.run('git', 'checkout', '-q', '--detach', source)
    elif request.param.startswith('shallow'):
        update.run('git', '-C', str(repo), 'branch', 'older', source)
        update.run('git', 'clone', '-q', '--depth', '1', '-b', 'older', repo.as_uri(), '.')
    else:
        update.run('git', '-C', str(repo), 'checkout', '-q', '--detach', source)
        shutil.copytree(repo, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns('.git'))
    (target / '.env').write_text('KEEP=1')
    (target / 'compose.host-network.yaml').write_text('local')
    return target


def test_pinned_update_and_noop_repeat(installation, tmp_path, monkeypatch):
    target = installation
    context, persist = update.prepare(tmp_path)
    assert sorted(p.name for p in context.iterdir()) == ['app']
    assert (target / 'VERSION').read_text().strip() == '1.14.3'
    persist()
    assert (target / 'app/static/font.woff2').read_bytes() == bytes(range(256)) * 20
    assert (target / 'app/static/style.css').read_text() == 'button{}'
    assert (target / 'scripts/test-chat-link.py').read_text() == 'supports 1.14.4'
    assert (target / 'VERSION').read_text().strip() == '1.14.4'
    assert (target / '.env').read_text() == 'KEEP=1'
    assert (target / 'compose.host-network.yaml').read_text() == 'local'
    assert (target / 'compose.yaml').read_text() == 'original'
    probes = []
    monkeypatch.setattr(update, 'container', lambda cmd: {'Id': 'original'})
    monkeypatch.setattr(update, 'probe', lambda *args: probes.append(args))
    monkeypatch.setattr(update, 'prepare', lambda saved: pytest.fail('must not refetch'))
    update.update()
    assert probes == [('original', '1.14.4')]


def test_local_edits_block_both_preparation_and_installation(installation, tmp_path):
    _, persist = update.prepare(tmp_path)
    edited = installation / 'app/unchanged.py'
    edited.write_text('custom')
    with pytest.raises(RuntimeError, match='локальные изменения'):
        persist()
    again = tmp_path / 'retry'
    again.mkdir()
    with pytest.raises(RuntimeError, match='локальные изменения'):
        update.prepare(again)
    assert edited.read_text() == 'custom'
    assert (installation / 'VERSION').read_text().strip() == '1.14.3'


@pytest.mark.parametrize('fault', ['copy', 'startup', 'persist', None])
def test_deploy_limits_restart_to_max_and_recovers(fault, tmp_path, monkeypatch):
    cmd = ['docker', 'compose', '-f', 'compose.yaml']
    context = tmp_path / 'build'
    context.mkdir()
    old = {'Id':'old', 'Image':'id0', 'Config':{'Image':'fixture-max-api',
           'Labels':{'com.docker.compose.project':'fixture'}},
           'Mounts':[{'Destination':'/data', 'RW':True, 'Source':'existing-volume'}]}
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
    args = (cmd,old,tmp_path,context,persist)
    if fault:
        with pytest.raises(RuntimeError, match=fault):
            update.deploy(*args)
        assert not writes and probes[-1] == update.OLD
        assert active['Image'] == tags['fixture-max-api'] == 'id0'
        assert actions == (['stop','start'] if fault == 'copy' else ['stop','launch','launch'])
    else:
        update.deploy(*args)
        assert writes == [True] and probes == [update.NEW] and actions == ['stop','launch']
        assert active['Image'] == tags['fixture-max-api'] == 'id1'
