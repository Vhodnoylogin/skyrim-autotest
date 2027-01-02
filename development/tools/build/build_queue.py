"""Build and test the native broker offline. No production channels or live board."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

DEV = Path(__file__).resolve().parents[2]
ROOT = DEV / 'products/queue'
CHANNEL = DEV / 'products/shared/launch'
PROGRAM = 'SkyrimLaunchQueue.exe'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(include):
    paths = [ROOT / 'CMakeLists.txt', Path(__file__), ROOT / 'targets.example.json']
    for folder in (CHANNEL, ROOT / 'src', include / 'nlohmann'):
        paths.extend(sorted(p for p in folder.rglob('*') if p.is_file()))
    return [{'path': str(p), 'sha256': sha(p)} for p in paths]


def build(out, include):
    if out.is_relative_to(DEV.parent) or out.exists() and any(out.iterdir()):
        raise ValueError('Use a new directory outside the checkout')
    tree = ''.join(f'{p.relative_to(include).as_posix()} {sha(p)}\n'
                   for p in sorted((include / 'nlohmann').rglob('*'), key=lambda x: x.as_posix()) if p.is_file())
    if hashlib.sha256(tree.encode()).hexdigest() != 'a26eabc8794b5b7c30b14843217c6efd158ce9187d2e61e9a984874adfcc2af0':
        raise ValueError('Use the unpacked nlohmann_json 3.11.3 include directory')
    out.mkdir(parents=True, exist_ok=True)
    scratch = out / 'temp'
    scratch.mkdir()
    env = {**os.environ, 'TEMP': str(scratch), 'TMP': str(scratch), 'TMPDIR': str(scratch)}
    recorded = inputs(include)
    cmake = Path(shutil.which('cmake.exe') or 'cmake.exe')

    def run(*args, output=False):
        proc = subprocess.run(args, env=env, check=True, cwd=out,
                              stdout=subprocess.PIPE if output else None)
        return json.loads(proc.stdout) if output else None

    run(cmake, '-S', ROOT, '-B', out, '-A', 'x64', f'-DAUTOTEST_JSON_INCLUDE={include.as_posix()}')
    run(cmake, '--build', out, '--config', 'Release', '--parallel', '1')
    run(cmake.with_name('ctest.exe'), '--test-dir', out, '-C', 'Release', '--output-on-failure')
    exe = out / 'Release' / PROGRAM
    version = run(exe, 'version', output=True)
    if version != {'protocol': 'launch-queue/1', 'version': '0.7.0', 'ok': True}:
        raise ValueError('Unexpected native Queue version')
    if run(exe, 'check-config', ROOT / 'targets.example.json', output=True) != {'ok': True, 'targets': 3}:
        raise ValueError('Invalid example configuration')
    run(sys.executable, '-I', '-B', '-X', 'utf8', ROOT / 'src/test/queue_process.py',
        out / 'Release/fixture_broker.exe', scratch)
    if recorded != inputs(include):
        raise RuntimeError('Inputs changed during build or tests')
    manifest = {'schema': 'native-queue-build/1', 'product': version, 'installed': False,
                'liveBoard': False, 'sourceFiles': recorded, 'include': str(include),
                'artifacts': [{'path': str(exe), 'sha256': sha(exe), 'bytes': exe.stat().st_size}]}
    with (out / 'manifest.json').open('x', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)
    print(json.dumps(manifest['artifacts']))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-dir', type=Path, required=True)
    parser.add_argument('--json-include', type=Path, required=True)
    args = parser.parse_args()
    build(args.build_dir.resolve(), args.json_include.resolve(strict=True))
