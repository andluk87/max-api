"""Use an offline Git mirror to exercise both supported 1.14.2 layouts."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import shutil
import subprocess as sp

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location('update_1143', ROOT / 'scripts/update-1.14.3.py')
update = module_from_spec(spec)
spec.loader.exec_module(update)


@pytest.fixture(params=['git', 'archive'])
def project(request, tmp_path, monkeypatch):
    if not shutil.which('git') or not shutil.which('tar'):
        pytest.skip('Requires Git and tar')
    for ref in (update.RELEASE, update.BASE):
        if sp.run(['git', 'cat-file', '-e', ref + ':app'], cwd=ROOT, capture_output=True).returncode:
            pytest.skip('Release history unavailable')
    monkeypatch.setenv('GIT_ALLOW_PROTOCOL', 'file')
    mirror = tmp_path / 'repo.git'
    target = tmp_path / 'project'
    saved = tmp_path / 'saved'
    saved.mkdir()
    target.mkdir()
    monkeypatch.chdir(target)
    update.run('git', 'clone', '--quiet', '--bare', str(ROOT), str(mirror))
    git = ['git', '--git-dir=' + str(mirror)]
    update.run(*git, 'update-ref', 'refs/heads/' + update.BRANCH, update.RELEASE)
    monkeypatch.setattr(update, 'REPO', str(mirror))
    if request.param == 'git':
        update.run('git', 'clone', '--quiet', str(mirror), '.')
        update.run('git', 'checkout', '-q', '--detach', update.BASE)
    else:
        update.run(*git, '--work-tree=' + str(target), 'checkout', update.BASE, '--', '.')
    (target / '.env').write_text('KEEP=1')
    (target / 'compose.host-network.yaml').write_text('local')
    return target, saved


def test_update_and_repeat(project):
    target, saved = project
    before = (target / 'compose.news.yaml').read_bytes()
    for path in (saved, saved / 'retry'):
        path.mkdir(exist_ok=True)
        context, persist = update.prepare(path)
        assert not (context / '.env').exists()
        assert (context / 'scripts/ollama_cpu.py').exists()
        persist()
        assert (target / 'VERSION').read_text().strip() == '1.14.3'
        assert (target / 'app/ai_chat.py').read_bytes() == (context / 'app/ai_chat.py').read_bytes()
        assert (target / '.env').read_text() == 'KEEP=1'
        assert (target / 'compose.host-network.yaml').read_text() == 'local'
        assert (target / 'compose.news.yaml').read_bytes() == before


def test_update_rejects_changes_before_and_during_installation(project):
    target, saved = project
    _, persist = update.prepare(saved)
    local = target / 'app/__init__.py'
    local.write_text('# local edit')
    with pytest.raises(RuntimeError, match='локальные изменения|изменились'):
        persist()
    retry = saved / 'retry'
    retry.mkdir()
    with pytest.raises(RuntimeError, match='локальные изменения'):
        update.prepare(retry)
    assert local.read_text() == '# local edit'
    assert (target / 'VERSION').read_text().strip() == '1.14.2'
