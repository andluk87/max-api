"""Release installer checks with a local Git mirror and no Docker daemon."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/update-1.14.2.sh'
RELEASE = 'de5bd2e02121f2b724571d464de385e5ee29ba16'
pytestmark = pytest.mark.skipif(not shutil.which('bash') or not shutil.which('git'), reason='Requires Bash and Git')


@pytest.fixture
def install(tmp_path, monkeypatch):
    docker = tmp_path / 'docker'
    docker.write_text('''#!/bin/bash
set -eu
case "$1" in
  cp) echo data > "$3/users.sqlite"; echo data > "$3/relays.sqlite"; exit ;;
  compose) shift ;;
  *) exit 2 ;;
esac
while [[ $1 == -f ]]; do shift 2; done
case "$1" in
  config) ;;
  ps) if [[ $3 == max-api ]]; then echo test-container; fi ;;
  exec) cat ../live ;;
  build|stop) echo "$1" >> ../actions ;;
  up) echo up >> ../actions; cp VERSION ../live ;;
  *) exit 2 ;;
esac
''')
    docker.chmod(0o700)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('GIT_ALLOW_PROTOCOL', 'file')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', str(tmp_path / 'gitconfig'))
    project = tmp_path / 'project'
    project.mkdir()

    def run(version):
        (tmp_path / 'live').write_text(version + '\n')
        return subprocess.run(['bash', str(SCRIPT)], cwd=project, text=True, capture_output=True, timeout=15)

    return project, run


@pytest.mark.parametrize('version', ['1.14.2', '1.15.0', 'unknown', '1.11.0', '1.12.3'])
def test_stop_before_build_for_current_unsupported_or_mismatched_version(install, version):
    project, run = install
    (project / 'app').mkdir()
    for name in ['compose.yaml', '.env', 'app/auto_relays.py']:
        (project / name).touch()
    (project / 'VERSION').write_text('1.13.8\n')
    result = run(version)
    assert (result.returncode == 0) == (version == '1.14.2')
    assert not (project.parent / 'actions').exists()
    assert not list(project.parent.glob('max-api-backup-*'))


@pytest.mark.parametrize('base', ['9668ccd', 'b4e3454', '1d1978b', '0145a01', '01a85ed', '1716304', '3e5850f', 'fcd4e61', 'ce1e146'])
def test_archive_upgrade_matches_exact_release(install, base):
    # b4e3454 and 1d1978b both identify as 1.12.0 but differ outside the patch context.
    project, run = install
    if subprocess.run(['git', 'cat-file', '-e', base + ':VERSION'], cwd=ROOT, capture_output=True).returncode:
        pytest.skip('Old build unavailable in this archive or shallow checkout')
    mirror = project.parent / 'mirror.git'
    subprocess.run(['git', 'clone', '-q', '--bare', '--no-hardlinks', str(ROOT), str(mirror)], check=True)
    subprocess.run(['git', 'branch', '-f', 'release-1.14.2', RELEASE], cwd=mirror, check=True)
    subprocess.run(['git', 'config', '--global', f'url.{mirror.as_uri()}.insteadOf',
                    'https://github.com/andluk87/max-api.git'], check=True)
    subprocess.run(['git', f'--git-dir={mirror}', f'--work-tree={project}', 'checkout', base, '--', '.'],
                   cwd=project, check=True)
    (project / '.env').write_text('KEEP=1\n')
    version = (project / 'VERSION').read_text().strip()
    result = run(version)
    assert result.returncode == 0, result.stderr
    assert (project.parent / 'actions').read_text().splitlines() == ['build', 'stop', 'up']
    assert (project / '.env').read_text() == 'KEEP=1\n'
    assert list(project.parent.glob(f'max-api-backup-{version}-*/data/relays.sqlite'))
    subprocess.run(['git', 'read-tree', RELEASE], cwd=mirror, check=True)
    subprocess.run(['git', f'--git-dir={mirror}', f'--work-tree={project}', 'diff', '--exit-code'],
                   cwd=project, check=True)
