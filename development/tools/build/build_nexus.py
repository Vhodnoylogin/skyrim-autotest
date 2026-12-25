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
LAUNCHERS = {'Autotest': ('', 'connect'),
             'Polygon': ('polygon ', 'polygon')}
GUIDES = {'docs/nexus.md': 'START-HERE.md', 'docs/geometry-plugin.md': 'geometry-plugin.md',
          'docs/physics-plugins.md': 'physics-plugins.md'}
RUNTIME = {'run.py', 'LICENSE', 'dependencies.json', FILENAME, *GUIDES}
# The two automated modes need neither player assistance nor standalone developer utilities.
# The full portable, wheel and selectable developer components keep their sources.
NEXUS_EXCLUDED = {f'skyrim_autotest/{name}.py' for name in (
    'voice_audio', 'voice_listener', 'voice_operator', 'microphone_probe', 'asr_bridge',
    'owner_speech', 'owner_text', 'owner_attach', 'owner_reply_artifact', 'owner_capture_archive',
    'preset_domain', 'morph_session', 'matrix_lifecycle', 'matrix_evaluator', 'morph_analysis',
    'manual_scene', 'morph_qualification', 'platform_mapping', 'dashboard_reset')}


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
    prefix = PREFIX
    files = {path.relative_to(directory).as_posix(): path for path in directory.rglob('*') if path.is_file()}
    if RUNTIME - files.keys():
        raise ValueError('Missing runtime files: ' + ', '.join(sorted(RUNTIME - files.keys())))
    payload = {name: path.read_bytes() for name, path in files.items()
               if name in RUNTIME or name.startswith('skyrim_autotest/') and name not in NEXUS_EXCLUDED}
    if any(name.lower().endswith(('.bin', '.gguf', '.onnx', '.safetensors', '.pt', '.pth')) for name in payload):
        raise ValueError('Models belong outside the Nexus archives')
    if edition == 'se':
        payload.pop('skyrim_autotest/examples/startup.json', None)
    for source, target in GUIDES.items():
        payload[target] = payload.pop(source).replace(b'(nexus.md)', b'(START-HERE.md)')
    payload.update(entries)
    archive = output / f'Skyrim-Autotest-{edition.upper()}-{VERSION}.zip'
    write_archive(archive, {prefix + name: raw for name, raw in payload.items()})
    with ZipFile(archive) as bundle:
        if (len(bundle.namelist()) != len(payload)
                or len({name.casefold() for name in bundle.namelist()}) != len(payload)
                or any(bundle.read(prefix + name) != raw for name, raw in payload.items())):
            raise ValueError('Invalid Nexus payload: ' + edition)
    return archive


def build_dashboard(entries, output):
    from skyrim_autotest.dashboard import QUEUE_VERSION
    dev = HERE.parents[1]
    source = dev / 'common/src/main/skyrim_autotest'
    setup = dev / 'dashboard/src/main'
    files = {name: raw for name, raw in entries.items() if name.startswith('python/')}
    for name in ('dashboard.py', 'native.py'):
        files['skyrim_autotest/' + name] = (source / name).read_bytes()
    files['skyrim_autotest/__init__.py'] = b''
    files['LICENSE'] = (dev.parent / 'LICENSE').read_bytes()
    guide = dev / 'docs/launch-queue-install.md'
    files['START-HERE.md'] = guide.read_text(encoding='utf8').replace('\n', '\r\n').encode()
    files['Dashboard.cmd'] = (HERE / 'launch.cmd').read_bytes().replace(
        b'@command@', b'').replace(b'@default@', b'watch').replace(
        b'Skyrim Autotest archive', b'Skyrim Launch Queue archive')
    files['run.py'] = (setup / 'run.py').read_bytes()
    payload = {'app/' + name: raw for name, raw in files.items()}
    for name in ('Install.cmd', 'install.py'):
        payload[name] = (setup / name).read_bytes()
    payload['INSTALL.md'] = files['START-HERE.md']
    payload['manifest.json'] = json.dumps({k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
                                          sort_keys=True).encode()
    output.mkdir()
    archive = output / f'Skyrim-Launch-Queue-{QUEUE_VERSION}.zip'
    write_archive(archive, payload)
    digest = sha(archive)
    (output / 'SHA256SUMS.txt').write_text(f'{digest}  {archive.name}\n', encoding='ascii')
    return {'archives': {archive.name: digest}}


def build(distribution, manifest_sha256, embedded, output, *, dashboard=False):
    entries = support(embedded)
    output = components._fresh(output)
    if dashboard:
        return build_dashboard(entries, output)
    with tempfile.TemporaryDirectory(prefix='sa-', dir=output.parent) as temporary:
        parts, staged = Path(temporary) / 'parts', Path(temporary) / 'release'
        manifest = components.build(distribution, manifest_sha256, parts)
        pin = sha(parts / components.MANIFEST)
        staged.mkdir()
        hashes = {}
        for edition in EDITIONS:
            directory = Path(temporary) / edition
            components.install(parts, pin, directory, [edition])
            archive = package(directory, edition, entries, staged)
            hashes[archive.name] = sha(archive)
        (staged / 'SHA256SUMS.txt').write_bytes(''.join(f'{digest}  {name}\n' for name, digest in hashes.items()).encode())
        staged.rename(output)
    installed = components._catalogue({name: pin for name, pin in manifest['components']['common']['files'].items()
                                       if name not in NEXUS_EXCLUDED})
    return {'version': VERSION, 'python': PYTHON, 'pythonSha256': PYTHON_SHA256,
            'runtimeSourceSha256': components.digest(installed),
            'executorSourceSha256': manifest['executorSourceSha256'], 'componentManifestSha256': pin,
            'manifestSha256': manifest_sha256, 'archives': hashes}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', type=Path)
    parser.add_argument('--manifest-sha256')
    parser.add_argument('--python-zip', required=True, type=Path, help=PYTHON)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--dashboard', action='store_true', help='Build the standalone queue installer without executors')
    args = parser.parse_args()
    if not args.dashboard and not (args.distribution and args.manifest_sha256):
        parser.error("Nexus builds require --distribution and --manifest-sha256")
    print(json.dumps(build(args.distribution, args.manifest_sha256, args.python_zip, args.output,
                           dashboard=args.dashboard), indent=2))
