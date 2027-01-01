import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


script = Path(__file__).resolve().parents[1] / 'scripts' / 'upgrade-ollama.py'
spec = importlib.util.spec_from_file_location('upgrade_ollama', script)
upgrade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upgrade)


@pytest.mark.parametrize('same_device,image_free,model_free,enough', [
    (True, 11, 11, True),   # 4 GiB image + 5 GiB model + one shared reserve
    (True, 10, 10, False),
    (False, 6, 7, True),    # Both filesystems need their own reserve
    (False, 5, 7, False),
    (False, 6, 6, False),
])
def test_check_space(monkeypatch, same_device, image_free, model_free, enough):
    devices = {'/images': 1, '/models': 1 if same_device else 2}
    free = {'/images': image_free, '/models': model_free}
    monkeypatch.setattr(upgrade, 'os', SimpleNamespace(
        stat=lambda path: SimpleNamespace(st_dev=devices[str(path)])))
    monkeypatch.setattr(upgrade, 'shutil', SimpleNamespace(
        disk_usage=lambda path: SimpleNamespace(free=free[str(path)] * 1024**3)))
    if enough:
        upgrade.check_space('/images', '/models', 4, 5)
    else:
        with pytest.raises(RuntimeError):
            upgrade.check_space('/images', '/models', 4, 5)


@pytest.mark.parametrize('api,ollama,expected', [
    ({}, {}, 'http://ollama:11434'),
    ({'network_mode':'host'}, {'network_mode':'host'}, 'http://127.0.0.1:11434'),
    ({'network_mode':'host'}, {'ports':[{'host_ip':'127.0.0.1', 'target':11434, 'published':'11434'}]},
     'http://127.0.0.1:11434'),
])
def test_choose_endpoint_uses_local_service(api, ollama, expected):
    config = {'services': {'max-api': api, 'ollama': ollama}}
    assert upgrade.choose_endpoint(config, 'https://external.example.org') == expected


def test_host_api_rejects_unpublished_ollama():
    config = {'services': {'max-api': {'network_mode':'host'}, 'ollama': {}}}
    with pytest.raises(RuntimeError):
        upgrade.choose_endpoint(config, 'http://ollama:11434')


required = ['compose.yaml', 'compose.news.yaml', '.env']
overrides = ['compose.build-network.yaml', 'compose.host-network.yaml']


@pytest.mark.parametrize('extra', [[], overrides[:1], overrides[1:], overrides])
def test_compose_files_order(tmp_path, monkeypatch, extra):
    monkeypatch.chdir(tmp_path)
    for name in reversed(required + extra):
        (tmp_path / name).touch()
    assert upgrade.compose_files() == ['compose.yaml', 'compose.news.yaml', *extra]


@pytest.mark.parametrize('missing', required)
def test_compose_files_requires_existing_installation(tmp_path, monkeypatch, missing):
    monkeypatch.chdir(tmp_path)
    for name in required:
        if name != missing:
            (tmp_path / name).touch()
    with pytest.raises(RuntimeError):
        upgrade.compose_files()


def test_upgrade_only_fast_forwards_compose_after_confirmation(tmp_path, monkeypatch):
    import subprocess
    import shutil
    import hashlib
    repo = script.parents[1]
    if not shutil.which('git') or subprocess.run(
        ['git','cat-file','-e',upgrade.RELEASE+'^:compose.news.yaml'],cwd=repo,capture_output=True).returncode:
        pytest.skip('Release history not available in this checkout')
    mirror = tmp_path/'mirror'
    monkeypatch.setenv('GIT_ALLOW_PROTOCOL','file')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL',str(tmp_path/'config'))
    subprocess.run(['git','clone','-q','--bare',str(repo),str(mirror)],check=True)
    subprocess.run(['git','branch','-f',upgrade.BRANCH,upgrade.RELEASE],cwd=mirror,check=True)
    monkeypatch.setattr(upgrade,'REPO',str(mirror))
    project = tmp_path/'site'
    subprocess.run(['git','clone','-q',str(mirror),str(project)],check=True)
    monkeypatch.chdir(project)
    upgrade.run('git','checkout','-q',upgrade.RELEASE+'^^')
    Path('.env').write_text('KEEP=YES')
    fingerprint = lambda: hashlib.sha256(upgrade.NEWS.read_bytes()).hexdigest()
    persist = upgrade.git_or_archive(fingerprint(),tmp_path/'new.yaml')
    assert fingerprint() == upgrade.OLD_HASH
    persist()
    assert fingerprint() == upgrade.NEW_HASH
    assert Path('.env').read_text() == 'KEEP=YES'
    assert not upgrade.run('git','status','--porcelain')
    # A second invocation doesn't need a remote.
    upgrade.git_or_archive(fingerprint(),tmp_path/'absent')()


def test_refuse_local_customizations(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    upgrade.NEWS.write_text('custom')
    with pytest.raises(RuntimeError):
        upgrade.git_or_archive('unknown',tmp_path/'candidate')
    assert upgrade.NEWS.read_text()=='custom'


@pytest.mark.parametrize('outcome', ['ok','generation error','git error'])
def test_production_settings_only_after_good_summary(monkeypatch, tmp_path, outcome):
    import json
    from unittest.mock import Mock
    monkeypatch.chdir(tmp_path)
    for name in required:
        Path(name).touch()
    Path('VERSION').write_text('1.14.2')
    monkeypatch.setattr(upgrade,'OLD_HASH',upgrade.hashlib.sha256(b'').hexdigest())
    monkeypatch.setattr(upgrade.Path,'home',lambda:tmp_path)
    monkeypatch.setattr(upgrade,'model_mount',lambda cid: str(tmp_path))
    monkeypatch.setattr(upgrade,'single',lambda cmd,name: name)
    monkeypatch.setattr(upgrade,'check_space',lambda *a: None)
    monkeypatch.setattr(upgrade,'list_models',lambda cid:{'qwen2.5:3b',upgrade.MODEL})
    monkeypatch.setattr(upgrade.subprocess,'run',lambda *a,**k:SimpleNamespace(returncode=0,stdout=json.dumps([upgrade.DIGEST])))
    def fake(*args,**kwargs):
        if args[:2]==('docker','info'):
            return str(tmp_path)+'|x86_64'
        if args[:2]==('docker','inspect'):
            return str(tmp_path) if 'working_dir' in args[3] else upgrade.OLD_IMAGE
        assert 'config' in args
        image=upgrade.IMAGE if any(str(arg).endswith('/new.yaml') for arg in args) else upgrade.OLD_IMAGE
        return json.dumps({'services':{'ollama':{'image':image},'max-api':{}}})
    monkeypatch.setattr(upgrade,'run',fake)
    up = Mock()
    monkeypatch.setattr(upgrade,'up',up)
    monkeypatch.setattr(upgrade,'wait_for_ollama',lambda *a:'ollama')
    persist=Mock(side_effect=RuntimeError('git') if outcome=='git error' else None)
    monkeypatch.setattr(upgrade,'git_or_archive',lambda *a:persist)
    initial={'provider':'yandex','ollama':'http://ollama:11434','model':'qwen2.5:3b'}
    writes=[]
    def admin(api,op,**params):
        if op=='read':
            return json.dumps(initial)
        if op=='test':
            assert not writes
            if outcome=='generation error':
                raise RuntimeError('test')
            return 'test passed'
        writes.append(params['target'])
    monkeypatch.setattr(upgrade,'admin',admin)
    if outcome=='ok':
        upgrade.upgrade()
        assert len(writes)==1 and writes[0]['model']==upgrade.MODEL
        assert up.call_count==1 and persist.call_count==1
    else:
        with pytest.raises(RuntimeError):
            upgrade.upgrade()
        assert up.call_count==2
        if outcome=='git error':
            assert writes[-1]==initial
        else:
            assert not writes and not persist.called


def test_waits_for_api_startup_before_reading_settings(monkeypatch, capsys):
    import subprocess
    from unittest.mock import Mock
    result = Mock(side_effect=[
        subprocess.CompletedProcess([], 75, '', 'MAX API не отвечает.'),
        subprocess.CompletedProcess([], 1, '', 'Container is restarting, wait until the container is running'),
        subprocess.CompletedProcess([], 0, '{"model":"qwen2.5:3b"}', ''),
    ])
    monkeypatch.setattr(upgrade.subprocess, 'run', result)
    monkeypatch.setattr(upgrade, 'api_state', lambda api: 'health=starting')
    monkeypatch.setattr(upgrade.time, 'sleep', lambda delay: None)
    assert upgrade.admin('cid', 'read') == '{"model":"qwen2.5:3b"}'
    assert result.call_count == 3
    assert 'health=starting' in capsys.readouterr().out


def test_read_timeout_reports_status(monkeypatch):
    from unittest.mock import Mock
    clock = SimpleNamespace(monotonic=Mock(side_effect=[10, 10, 131]))
    monkeypatch.setattr(upgrade, 'time', clock)
    monkeypatch.setattr(upgrade.subprocess, 'run', lambda *args, **kwargs:
                        SimpleNamespace(returncode=75, stderr='Нет ответа'))
    monkeypatch.setattr(upgrade, 'api_state', lambda api: 'health=unhealthy')
    with pytest.raises(RuntimeError, match='health=unhealthy'):
        upgrade.admin('cid', 'read')


def test_does_not_retry_forbidden(monkeypatch):
    from unittest.mock import Mock
    result = Mock(return_value=SimpleNamespace(returncode=1, stderr='HTTP 403'))
    monkeypatch.setattr(upgrade.subprocess, 'run', result)
    with pytest.raises(RuntimeError, match='HTTP 403'):
        upgrade.admin('cid', 'read')
    result.assert_called_once()


@pytest.mark.parametrize('recover,health,code,count', [
    (True, 'unhealthy', 75, 1),
    (False, 'unhealthy', 75, 0),
    (True, 'starting', 75, 0),
    (True, 'healthy', 75, 0),
    (True, 'unhealthy', 74, 0),
])
def test_max_recovery_is_opt_in_and_limited(monkeypatch, recover, health, code, count):
    from unittest.mock import Mock
    unavailable = SimpleNamespace(returncode=code, stderr='Нет ответа')
    ready = SimpleNamespace(returncode=0, stdout='ready')
    attempt = Mock(side_effect=[unavailable] * 5 + [ready])
    run = Mock()
    monkeypatch.setattr(upgrade, 'run', run)
    monkeypatch.setattr(upgrade.subprocess, 'run', attempt)
    monkeypatch.setattr(upgrade, 'api_state', lambda api: 'state=running health=' + health)
    monkeypatch.setattr(upgrade.time, 'sleep', lambda delay: None)
    assert upgrade.admin('cid', 'read', recover_max=recover) == 'ready'
    assert run.call_count == count
    if count:
        run.assert_called_once_with('docker', 'restart', '-t', '60', 'cid')
