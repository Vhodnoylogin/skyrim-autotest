"""Install a verified Windows Dashboard without touching the shared database."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent


# Same protocol and database. Match the entire application tree of an earlier release.
COMPATIBLE = {
    '0.5.5': 'ee8d4dd343d080de8d896b03fcf7ca0cd6033c16c07333e1f3e80635aefc1bf8',
    '0.5.1': '63c68bf9b3d5146f849782c5e25d0979b9eada040ffbdf905b17d0bcd4c3e212',
    '0.5.2': '4a94088e07bdec2553bffe0086b8a8776755822a1cfc70c9fd889d4c8c763dad',
    '0.5.3': 'db0f69aa2123043b19b11077f86f39e208bed831a5cc27c39f90a23558bb887e',
    '0.5.4': 'c118c62b70fd6874ebca31dda7eebab219fe8237ee3cfb6c31a79fcca02741e3',
}


def verify(folder, expected, *, compatible=False):
    if getattr(folder.lstat(), 'st_file_attributes', 0) & 0x400 or folder.is_symlink():
        raise ValueError(f'Unexpected link: {folder}')
    actual = {}
    for path in folder.rglob('*'):
        if getattr(path.lstat(), 'st_file_attributes', 0) & 0x400 or path.is_symlink():
            raise ValueError(f'Unexpected link: {path}')
        if path.is_file():
            actual[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if compatible and hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest() in COMPATIBLE.values():
        return
    if actual != expected:
        raise ValueError(f'Files differ from manifest. No overwrite: {folder}')


def probe(folder):
    output = subprocess.check_output([sys.executable, '-I', '-B', '-X', 'utf8', folder / 'run.py',
                                      'list', '--json'], timeout=30)
    database = Path(json.loads(output)['database'])
    if database != Path.home() / '.skyrim-autotest/launch-board.sqlite3':
        raise ValueError(f'Unexpected queue: {database}')
    print('Queue:', database)


def install(target):
    expected = json.loads((ROOT / 'manifest.json').read_bytes())
    verify(ROOT / 'app', expected)
    if target.is_relative_to(ROOT):
        raise ValueError('Choose a permanent directory outside the installer')
    if target.exists():
        verify(target, expected, compatible=True)
        probe(target)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as staging:
            folder = Path(staging) / 'app'
            shutil.copytree(ROOT / 'app', folder)
            verify(folder, expected)
            probe(folder)
            folder.rename(target)
    print('Dashboard:', target / 'run.py')


if __name__ == '__main__':
    if len(sys.argv) > 2:
        sys.exit('python -I -B install.py [directory]')
    destination = Path(sys.argv[1]) if len(sys.argv) == 2 else Path(os.environ['LOCALAPPDATA']) / 'Skyrim Launch Queue'
    try:
        if any(p.is_symlink() or p.exists() and getattr(p.lstat(), 'st_file_attributes', 0) & 0x400
               for p in (destination, *destination.parents)):
            raise ValueError('Refusing redirected queue installation')
        install(destination.resolve())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
