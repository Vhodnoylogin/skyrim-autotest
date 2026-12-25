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


def verify(folder, expected):
    actual = {}
    for path in folder.rglob('*'):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f'Unexpected link: {path}')
        if path.is_file():
            actual[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f'Files differ from manifest. No overwrite: {folder}')


def probe(folder):
    output = subprocess.check_output([folder / 'python/python.exe', '-I', '-B', folder / 'run.py',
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
        verify(target, expected)
        probe(target)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as staging:
            folder = Path(staging) / 'app'
            shutil.copytree(ROOT / 'app', folder)
            verify(folder, expected)
            probe(folder)
            folder.rename(target)
    print('Dashboard:', target / 'Dashboard.cmd')


if __name__ == '__main__':
    if sys.argv[1:] == ['--quiet']:
        sys.argv.pop()
    if len(sys.argv) > 2:
        sys.exit('Install.cmd [directory]')
    destination = Path(sys.argv[1]) if len(sys.argv) == 2 else Path(os.environ['LOCALAPPDATA']) / 'Skyrim Launch Queue'
    try:
        install(destination.resolve())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
