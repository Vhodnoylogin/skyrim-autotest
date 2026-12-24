"""Produce two self-contained Windows x64 MO2 data archives from a verified portable build."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from tools import release_components as components
from tools.build_distribution import VERSION, write_archive
from skyrim_autotest.component_selection import EDITIONS, FILENAME
from skyrim_autotest.storage import sha

PREFIX = 'SKSE/SkyrimAutotest/'
PYTHON = 'python-3.14.11-embed-amd64.zip'
PYTHON_SHA256 = '52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964'
LAUNCHERS = {'Autotest': ('', 'connect'), 'Dashboard': ('dashboard ', 'dashboard watch'),
             'Polygon': ('polygon ', 'polygon')}
RUNTIME = {'run.py', 'LICENSE', 'dependencies.json', FILENAME, 'docs/nexus.md'}
# These entry points belong exclusively to the deferred player-assistance mode.
# The full portable, wheel and selectable developer components keep their sources.
DEFERRED = {f'skyrim_autotest/{name}.py' for name in (
    'voice_audio', 'voice_listener', 'voice_operator', 'microphone_probe', 'asr_bridge',
    'owner_speech', 'owner_text', 'owner_attach', 'owner_reply_artifact', 'owner_capture_archive')}


def support(embedded):
    raw = embedded.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PYTHON_SHA256:
        raise ValueError('Expected the unmodified python.org Windows x64 embeddable package ' + PYTHON)
    with ZipFile(io.BytesIO(raw)) as python:
        entries = {'python/' + name: python.read(name) for name in python.namelist()}
    launcher = (HERE / 'launch.cmd').read_text(encoding='ascii').replace('\n', '\r\n')
    for program, (command, default) in LAUNCHERS.items():
        entries[program + '.cmd'] = launcher.replace('@command@', command).replace('@default@', default).encode('ascii')
    return entries


def package(directory, edition, entries, output):
    standalone = edition == 'dashboard'
    prefix = '' if standalone else PREFIX
    files = {path.relative_to(directory).as_posix(): path for path in directory.rglob('*') if path.is_file()}
    if RUNTIME - files.keys():
        raise ValueError('Missing runtime files: ' + ', '.join(sorted(RUNTIME - files.keys())))
    payload = {name: path.read_bytes() for name, path in files.items()
               if name in RUNTIME or name.startswith('skyrim_autotest/') and name not in DEFERRED}
    if any(name.lower().endswith(('.bin', '.gguf', '.onnx', '.safetensors', '.pt', '.pth')) for name in payload):
        raise ValueError('Models belong outside the Nexus archives')
    if edition == 'se':
        payload.pop('skyrim_autotest/examples/startup.json', None)
    payload['START-HERE.md'] = payload.pop('docs/nexus.md')
    if standalone:
        payload['Autotest.md'] = payload['START-HERE.md']
        payload['START-HERE.md'] = files['docs/launch-dashboard.md'].read_bytes()
    payload.update(entries)
    archive = output / f'Skyrim-Autotest-{edition.upper()}-{VERSION}.zip'
    write_archive(archive, {prefix + name: raw for name, raw in payload.items()})
    with ZipFile(archive) as bundle:
        if (len(bundle.namelist()) != len(payload)
                or len({name.casefold() for name in bundle.namelist()}) != len(payload)
                or any(bundle.read(prefix + name) != raw for name, raw in payload.items())):
            raise ValueError('Invalid Nexus payload: ' + edition)
    return archive


def build(distribution, manifest_sha256, embedded, output, *, dashboard=False):
    entries = support(embedded)
    output = components._fresh(output)
    with tempfile.TemporaryDirectory(prefix='sa-', dir=output.parent) as temporary:
        parts, staged = Path(temporary) / 'parts', Path(temporary) / 'release'
        manifest = components.build(distribution, manifest_sha256, parts)
        pin = sha(parts / components.MANIFEST)
        staged.mkdir()
        hashes = {}
        for edition in (('dashboard',) if dashboard else EDITIONS):
            directory = Path(temporary) / edition
            components.install(parts, pin, directory, EDITIONS if dashboard else [edition])
            archive = package(directory, edition, entries, staged)
            hashes[archive.name] = sha(archive)
        (staged / 'SHA256SUMS.txt').write_bytes(''.join(f'{digest}  {name}\n' for name, digest in hashes.items()).encode())
        staged.rename(output)
    installed = components._catalogue({name: pin for name, pin in manifest['components']['common']['files'].items()
                                       if name not in DEFERRED})
    return {'version': VERSION, 'python': PYTHON, 'pythonSha256': PYTHON_SHA256,
            'runtimeSourceSha256': components.digest(installed),
            'executorSourceSha256': manifest['executorSourceSha256'], 'componentManifestSha256': pin,
            'manifestSha256': manifest_sha256, 'archives': hashes}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', required=True, type=Path)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--python-zip', required=True, type=Path, help=PYTHON)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--dashboard', action='store_true', help='Build one external Dashboard with both executors')
    args = parser.parse_args()
    print(json.dumps(build(args.distribution, args.manifest_sha256, args.python_zip, args.output,
                           dashboard=args.dashboard), indent=2))
