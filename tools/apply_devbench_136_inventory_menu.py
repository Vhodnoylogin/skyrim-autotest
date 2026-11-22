"""Prepare the read-only Inventory probe in an external DevBench 1.36 source copy."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess


DEV_BENCH = 'cb0c0a9898f656e6df9697570026e7ef2705c44f'
COMMON_LIB = 'abe9ca7b7318dbc04bccfcd59fc3fb670244c2d7'
ROOT = Path(__file__).resolve().parents[1]


def _insert(data, anchor, addition):
    if data.count(anchor) != 1:
        raise ValueError('DevBench Inventory probe registration seam is unavailable')
    return data.replace(anchor, anchor + addition, 1)


def prepare(source, apply=False):
    source = Path(source).resolve()
    if source.is_relative_to(ROOT):
        raise ValueError('Dependency source must stay outside Skyrim Autotest Git')

    def git(directory, *args):
        return subprocess.check_output(['git', '-C', str(directory), *args])

    if Path(git(source, 'rev-parse', '--show-toplevel').decode().strip()).resolve() != source:
        raise ValueError('Provide the external DevBench source checkout root')
    if git(source, 'rev-parse', 'HEAD').decode().strip() != DEV_BENCH:
        raise ValueError('Exact DevBench 1.36 commit required')
    if git(source / 'lib/commonlibsse-ng', 'rev-parse', 'HEAD').decode().strip() != COMMON_LIB:
        raise ValueError('Exact CommonLib commit required')

    tools = source / 'src/Tools.cpp'
    original = tools.read_bytes()
    lf = original.replace(b'\r\n', b'\n')
    pinned = git(source, 'show', DEV_BENCH + ':src/Tools.cpp').replace(b'\r\n', b'\n')
    if lf != pinned or (b'\r\n' in original and original != lf.replace(b'\n', b'\r\n')):
        raise ValueError('DevBench Tools.cpp differs from its exact input')
    patched = _insert(lf, b'#include "Tools.h"\n', b'#include "InventoryMenuReadback.h"\n')
    patched = _insert(patched, b'\t\tRegisterInputTool(a_registry, a_events);\n',
                      b'\t\tInventoryMenuReadback::Register(a_registry);\n')
    if b'\r\n' in original:
        patched = patched.replace(b'\n', b'\r\n')

    payload = {source / 'src' / name: (ROOT / 'native/devbench' / name).read_bytes()
               for name in ('InventoryMenuReadback.h', 'InventoryMenuReadback.cpp')}
    temporary = tools.with_name('Tools.cpp.inventory-menu.tmp')
    if any(path.exists() for path in (*payload, temporary)):
        raise ValueError('Probe staging files already exist in the external checkout')
    if apply:
        for path, data in payload.items():
            with path.open('xb') as stream:
                stream.write(data)
        with temporary.open('xb') as stream:
            stream.write(patched)
        if tools.read_bytes() != original:
            raise ValueError('DevBench Tools.cpp changed during staging')
        temporary.replace(tools)
    return {'devBenchCommit': DEV_BENCH, 'commonLibCommit': COMMON_LIB, 'applied': apply,
            'toolsBeforeSha256': hashlib.sha256(original).hexdigest(),
            'stagedSha256': {str(path.relative_to(source)): hashlib.sha256(data).hexdigest()
                             for path, data in {tools: patched, **payload}.items()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    arguments = parser.parse_args()
    print(json.dumps(prepare(arguments.source, arguments.apply), indent=2))
