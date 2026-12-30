"""DevBench cross-plugin sources for both Skyrim readers and the optional plugins."""
import hashlib
import json
from pathlib import Path
import urllib.request

TOOLS = Path(__file__).resolve().parents[1]
LOCK = TOOLS / 'build/dependencies.json' if (TOOLS / 'build').is_dir() else TOOLS.parent / 'dependencies.json'
FILES = ('DevBenchAPI.h', 'DevBenchAPI.cpp', 'COPYING', 'COPYING.LESSER')
LIMIT = 1024 * 1024


def pin():
    entries = json.loads(LOCK.read_bytes())['required']
    entry, = (item for item in entries if item['id'] == 'devbench')
    sdk = entry['sdk']
    if set(sdk['files']) != set(FILES):
        raise ValueError('Incomplete DevBench SDK pins')
    return entry


def _contents(entry, cache):
    sdk = entry['sdk']
    base = f"https://raw.githubusercontent.com/alandtse/devbench/{entry['sourceCommit']}/{sdk['path']}"
    result = {}
    for name in FILES:
        opener = urllib.request.urlopen(f'{base}/{name}', timeout=30) if cache is None else (cache / name).open('rb')
        with opener as source:
            data = source.read(LIMIT + 1)
        if len(data) > LIMIT or hashlib.sha256(data).hexdigest() != sdk['files'][name]:
            raise ValueError('DevBench SDK SHA-256 mismatch: ' + name)
        result[name] = data
    return result


def stage(folder, cache=None):
    """Verify the complete kit first. An explicit cache always means offline."""
    entry = pin()
    files = _contents(entry, cache)
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        with (folder / name).open('xb') as stream:
            stream.write(data)
    return [{'path': str(folder / name), 'sha256': entry['sdk']['files'][name]} for name in FILES]


def notices(cache):
    """Ship the exact API and license texts alongside the DLLs as plain text."""
    if cache is None:
        raise ValueError('A verified local DevBench API cache is required for packaging')
    entry = pin()
    files = _contents(entry, cache)
    sdk = entry['sdk']
    url = f"{sdk['repository']}/tree/{entry['sourceCommit']}/{sdk['path']}"
    source = (f"DevBench {entry['observedVersion']} cross-plugin API ({sdk['license']})\n"
              "Copyright (c) 2026 Alan Tse and devbench contributors\n"
              f"{url}\n\n"
              "The API sources and both license files are unchanged. Remove only the final .txt "
              "from each filename to restore its original name. Rebuild instructions and the "
              "Autotest sources are at https://github.com/Vhodnoylogin/skyrim-autotest "
              "under development/docs/native-dependencies.md.\n")
    return {'README.txt': source.encode(), **{name + '.txt': data for name, data in files.items()}}
