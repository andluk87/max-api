#!/usr/bin/env python3
"""Opt-in online growth of a plain final /dev/sda2 root on Debian/Ubuntu.

Take a VM snapshot before use. The partition dump is NOT a data backup.
This is never invoked by MAX API or its regular installer.
"""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile

DISK = '/dev/sda'
PART = '/dev/sda2'
SYS = Path('/sys/class/block/sda')
GIB = 1024**3


def check(ok, why):
    if not ok:
        raise RuntimeError(why)


def read(*cmd):
    return sp.check_output(cmd, text=True).strip()


def mounted_root():
    source, kind, opts = read('findmnt', '-nro', 'SOURCE,FSTYPE,OPTIONS', '/').split()
    check(os.path.realpath(source) == PART and Path(PART).is_block_device()
          and os.stat('/').st_dev == os.stat(PART).st_rdev,
          'Корень не на обычном разделе /dev/sda2.')
    check(kind in ('ext4', 'xfs') and 'rw' in opts.split(','),
          'Поддерживается только корень ext4 или XFS, смонтированный для записи.')
    check(read('lsblk', '-ndo', 'TYPE', DISK) == 'disk'
          and read('lsblk', '-ndo', 'TYPE,PKNAME', PART).split() == ['part', 'sda']
          and not any((SYS/'sda2/holders').iterdir()), 'Нештатная схема диска.')
    return kind


def ensure_tools(kind):
    deps = {'growpart': 'cloud-guest-utils', 'sfdisk': 'fdisk'}
    if kind == 'ext4':
        deps['resize2fs'] = 'e2fsprogs'
    else:
        deps['xfs_growfs'] = 'xfsprogs'
    missing = [pkg for exe, pkg in deps.items() if not shutil.which(exe)]
    if missing:
        check(shutil.which('apt-get'), 'Установите пакеты ' + ' '.join(missing))
        print('Устанавливаем недостающие утилиты:', *missing)
        env = dict(os.environ, DEBIAN_FRONTEND='noninteractive', NEEDRESTART_MODE='l')
        sp.run(['apt-get', 'update'], check=True, env=env)
        sp.run(['apt-get', 'install', '-y', '--no-install-recommends', '--no-remove', *missing],
               check=True, env=env)
    check(all(shutil.which(exe) for exe in deps), 'Не хватает утилит для расширения.')


def geometry():
    # Kernel sysfs geometry uses 512-byte units even on 4Kn disks.
    return tuple(int((SYS/name).read_text()) * 512 for name in ('size', 'sda2/start', 'sda2/size'))


def verify_table(total, start, size):
    table = json.loads(read('sfdisk', '--json', DISK))['partitiontable']
    check(table['label'] in ('gpt', 'dos') and table['unit'] == 'sectors',
          'Неподдерживаемая таблица разделов.')
    unit = int(read('blockdev', '--getss', DISK))
    check(unit == table.get('sectorsize', unit) and unit in (512, 4096),
          'Не совпадает размер сектора.')
    check(table['label'] != 'dos' or total // unit < 2**32, 'Превышен предел MBR.')
    rows = {r['node']: r for r in table['partitions']}
    check(PART in rows and start > 0 and size > 0 and start + size <= total
          and rows[PART]['start'] * unit == start and rows[PART]['size'] * unit == size,
          'Размеры раздела на диске и в ядре расходятся. Проверьте lsblk перед повтором.')
    check(all((r['start'] + r['size']) * unit <= start for n, r in rows.items() if n != PART),
          'После /dev/sda2 есть другой раздел либо разделы пересекаются.')
    return unit


def grow_partition(total, start, size, unit):
    trial = sp.run(['growpart', '-N', DISK, '2'], capture_output=True, text=True)
    if trial.returncode == 1 and trial.stdout.startswith('NOCHANGE:'):
        check(total - start - size < 16 * 1024**2, 'growpart не смог использовать свободное место.')
        print('За /dev/sda2 нет свободной области. Проверим саму файловую систему.')
        return size
    plan = re.search(r'CHANGE: partition=2 start=(\d+) old: size=(\d+) end=\d+ new: size=(\d+)', trial.stdout)
    check(trial.returncode == 0 and plan, 'Не удалось проверить план growpart. ' + trial.stderr[:500])
    old_start, old_size, new_size = (int(n) * unit for n in plan.groups())
    check((old_start, old_size) == (start, size) and size < new_size <= total - start,
          'План изменения раздела не прошёл проверку.')
    dump = read('sfdisk', '--dump', DISK)
    check(PART in dump, 'Не удалось сохранить таблицу разделов.')
    with tempfile.NamedTemporaryFile(mode='w', dir='/root', prefix='sda-', suffix='.sfdisk', delete=False) as out:
        out.write(dump + '\n')
        out.flush()
        os.fsync(out.fileno())
        print('Копия таблицы разделов:', out.name)
    check(geometry() == (total, start, size), 'Диск изменился во время проверки.')
    sp.run(['growpart', DISK, '2'], check=True)
    settle()
    check(geometry() == (total, start, new_size),
          'Ядро не подтвердило новый размер раздела. Проверьте lsblk, может потребоваться перезагрузка.')
    verify_table(total, start, new_size)
    return new_size


def settle():
    if shutil.which('udevadm'):
        sp.run(['udevadm', 'settle', '--timeout=30'], check=True)


def main():
    os.environ.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin', LC_ALL='C')
    check(os.geteuid() == 0, 'Запустите от root.')
    kind = mounted_root()
    with open('/run/max-grow-sda2.lock', 'a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        total, start, size = geometry()
        rescan = SYS/'device/rescan'
        if total - start - size < 16 * 1024**2 and rescan.exists():
            rescan.write_text('1\n')
            settle()
        sp.run(['lsblk', '-o', 'NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT', DISK], check=True)
        sp.run(['df', '-h', '/'], check=True)
        ensure_tools(kind)
        check(mounted_root() == kind, 'Изменилось подключение корня.')
        total, start, size = geometry()
        unit = verify_table(total, start, size)
        target = grow_partition(total, start, size, unit)
        check(mounted_root() == kind, 'Изменилось подключение корня.')
        before = shutil.disk_usage('/').total
        sp.run(['resize2fs', PART] if kind == 'ext4' else ['xfs_growfs', '-d', '/'], check=True)
        sp.run(['df', '-h', '/'], check=True)
        after = shutil.disk_usage('/')
        check(target == size or after.total > before, 'Файловая система не увеличилась.')
        print(f'На / свободно {after.free/GIB:.1f} ГиБ. Диск {total/GIB:.1f} ГиБ, раздел {target/GIB:.1f} ГиБ.')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, ValueError, OSError, KeyError, sp.CalledProcessError) as err:
        sys.exit('Остановлено. ' + str(err))
