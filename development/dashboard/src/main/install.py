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
    '0.5.1': '63c68bf9b3d5146f849782c5e25d0979b9eada040ffbdf905b17d0bcd4c3e212',
    '0.5.2': '4a94088e07bdec2553bffe0086b8a8776755822a1cfc70c9fd889d4c8c763dad',
}
SHARED = {'skyrim_autotest/dashboard.py', 'skyrim_autotest/native.py', 'LICENSE'}


def verify(folder, expected, *, compatible=False):
    if folder.is_symlink() or folder.is_junction():
        raise ValueError(f'Unexpected link: {folder}')
    actual = {}
    for path in folder.rglob('*'):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f'Unexpected link: {path}')
        if path.is_file():
            actual[path.relative_to(folder).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if compatible and hashlib.sha256(json.dumps(actual, sort_keys=True).encode()).hexdigest() in COMPATIBLE.values():
        return
    if actual != expected:
        raise ValueError(f'Files differ from manifest. No overwrite: {folder}')


def probe(folder):
    output = subprocess.check_output([folder / 'python/python.exe', '-I', '-B', folder / 'run.py',
                                      'list', '--json'], timeout=30)
    database = Path(json.loads(output)['database'])
    if database != Path.home() / '.skyrim-autotest/launch-board.sqlite3':
        raise ValueError(f'Unexpected queue: {database}')
    print('Queue:', database)


def install(target, *, bundled=False):
    expected = json.loads((ROOT / 'manifest.json').read_bytes())
    shared = {k for k in expected if k in SHARED or k.startswith('python/')} if bundled else set()
    verify(ROOT / 'app', {k: v for k, v in expected.items() if k not in shared})
    if bundled:
        verify(ROOT.parent / 'python', {k[7:]: v for k, v in expected.items() if k.startswith('python/')})
        for path in SHARED:
            source = ROOT.parent / path
            if source.resolve() != source or hashlib.sha256(source.read_bytes()).hexdigest() != expected[path]:
                raise ValueError(f'Unexpected bundled file: {source}')
    if target.is_relative_to(ROOT.parent if bundled else ROOT):
        raise ValueError('Choose a permanent directory outside the installer')
    if target.exists():
        verify(target, expected, compatible=True)
        probe(target)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as staging:
            folder = Path(staging) / 'app'
            shutil.copytree(ROOT / 'app', folder)
            if bundled:
                shutil.copytree(ROOT.parent / 'python', folder / 'python')
                for path in SHARED:
                    shutil.copyfile(ROOT.parent / path, folder / path)
            verify(folder, expected)
            probe(folder)
            folder.rename(target)
    print('Dashboard:', target / 'Dashboard.cmd')


if __name__ == '__main__':
    bundled = sys.argv[1:2] == ['--bundled']
    if bundled:
        sys.argv.pop(1)
    if sys.argv[1:] == ['--quiet']:
        sys.argv.pop()
    if len(sys.argv) > 2:
        sys.exit('Install.cmd [directory]')
    destination = Path(sys.argv[1]) if len(sys.argv) == 2 else Path(os.environ['LOCALAPPDATA']) / 'Skyrim Launch Queue'
    try:
        if destination.is_symlink() or destination.is_junction():
            raise ValueError('Refusing redirected queue installation')
        install(destination.resolve(), bundled=bundled)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
