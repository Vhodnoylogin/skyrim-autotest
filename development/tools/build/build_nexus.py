"""Create separate SE/AE and VR cores, the Physics installer and Launch Queue."""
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
from tools.native import devbench_api
from tools.build import nexus_fomod as fomod
from tools.build_distribution import VERSION, write_archive
from skyrim_autotest.component_selection import EDITIONS, FILENAME
from skyrim_autotest import api_contract, vr_driver
from skyrim_autotest.storage import sha

PREFIX = 'SKSE/SkyrimAutotest/'
# This download has its own version. Core patches must not change observer bytes.
PHYSICS_VERSION = '0.7.1'
GUIDES = {'docs/nexus.md': 'START-HERE.md', 'docs/geometry-plugin.md': 'geometry-plugin.md',
          'docs/native-dependencies.md': 'native-dependencies.md',
          'docs/physics-plugins.md': 'physics-plugins.md', 'docs/player-dialogue.md': 'player-dialogue.md'}
RUNTIME = {'run.py', 'LICENSE', 'dependencies.json', FILENAME, *GUIDES}


def runtime(edition):
    return components.runtime_files(components.COMMON, edition)


def _payload(files, edition):
    required = RUNTIME | runtime(edition) | {'skyrim_autotest/AI_AGENTS.md'}
    if missing := required - files.keys():
        raise ValueError('Missing runtime files: ' + ', '.join(sorted(missing)))
    examples = {name for name in files if name.startswith('skyrim_autotest/examples/')
                and name.endswith('.json') and components._role(name) in (components.COMMON, edition)}
    return {name: files[name].read_bytes() for name in required | examples}


def _se_wait_files(directory):
    from skyrim_autotest import se_wait
    if directory is None:
        raise ValueError('Use --se-wait-dir with the output of tools/native/build_se_wait.py')
    files = {}
    for name, pin in (
            (se_wait.DLL, se_wait.SHA256),
            ('COPYING.txt', 'f817886ee6bb65ed3098a7987b1e9781653d15c71f85589ce0d2af663c66d373'),
            ('EXCEPTIONS.md', '649272d176502ce31cd1314810f4b27035bf08417b4f09c6a2971d13ea4a7aba')):
        path = directory / name
        if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError('Missing or oversized native wait build input: ' + name)
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != pin:
            raise ValueError('Unexpected native wait build input: ' + name)
        prefix = 'skyrim_autotest/' if name == se_wait.DLL else 'licenses/CommonLibSSE-NG/'
        files[prefix + name] = data
    return files


def _world_files(directory, edition):
    from skyrim_autotest.world_state import BUILDS, DLL
    path = directory / edition / DLL
    if not path.is_file() or not 0 < path.stat().st_size <= 4 * 1024 * 1024:
        raise ValueError('Missing or oversized world reader for ' + edition)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != BUILDS[edition][0]:
        raise ValueError('Unexpected world reader for ' + edition)
    source = HERE.parents[1] / 'plugins/world-observer'
    return {'skyrim_autotest/' + DLL: data,
            'licenses/world/LICENSE': (source / 'LICENSE').read_bytes(),
            'licenses/world/common.txt': (source / 'notices/common.txt').read_bytes(),
            'licenses/world/' + edition + '.txt': (source / 'notices' / (edition + '.txt')).read_bytes()}


def _vr_driver_files(runtime_dir):
    """Package only the approved x64 adapter and its two exact configuration files."""
    if runtime_dir is None:
        raise ValueError('Use --vr-runtime with the approved external native build')
    try:
        manifest, dll = vr_driver.external_payload(runtime_dir)
    except vr_driver.Blocked as exc:
        raise ValueError('Unexpected VR adapter build or source catalogue') from exc
    if manifest['dllSha256'] != vr_driver.BUILD['dllSha256']:
        raise ValueError('Unexpected VR adapter digest')
    with ZipFile(io.BytesIO(vr_driver.stock_archive(runtime_dir))) as archive:
        files = {vr_driver.DLL: dll, **vr_driver.settings(archive)}
        license_text = archive.read('null/VALVE-OPENVR-LICENSE.txt')
    prefix = 'skyrim_autotest/' + vr_driver.DIRECTORY + '/'
    output = {prefix + name: data for name, data in files.items()}
    output['licenses/virtual-vr/Valve-OpenVR.txt'] = license_text
    output['licenses/virtual-vr/Devkit-BSD-3-Clause.txt'] = vr_driver.read_pinned(
        Path(runtime_dir) / 'dependencies/driver-source-files', 'LICENSE.txt',
        manifest['sourceFileHashes']['LICENSE.txt'])
    return output


def _edition_spec(raw, edition):
    """Keep acquisition instructions scoped to the installed runtime."""
    spec = json.loads(raw)
    if spec['launchQueue'] != _queue_pin():
        raise ValueError('Portable Launch Queue dependency differs from this build')
    entries = {item['id']: item for item in spec['required'] if edition in item.get('editions', EDITIONS)}
    runtime_version = entries.pop('skyrim-' + edition)['observedVersion']
    entries.pop('steamvr', None)
    optional = [entries.pop('root-builder')]
    entries.pop('msvc')
    for item in entries.values():
        if item['id'] == 'devbench':
            if (item['versionMinimum'] != api_contract.MINIMUM_DEVBENCH
                    or item['observedDllSha256'] != api_contract.STOCK_DEVBENCH_SHA256):
                raise ValueError('DevBench requirements differ from the runtime contract')
            item['source'] = ('https://www.nexusmods.com/skyrimspecialedition/mods/181326'
                              f"?file_id={item['nexusFileId']}&tab=files")
        for key in list(item):
            if key.startswith('historical'):
                del item[key]
    optional.extend(item for item in spec['optional'] if item['id'] in ('speech-broker-v1', 'assisted-voice-asr'))
    data = {key: spec[key] for key in ('schemaVersion', 'storagePolicy', 'launchQueue',
                                       'driver' if edition == 'vr' else 'seGameWait')}
    if edition == 'vr':
        upstream = spec['driver']
        if (upstream['source'] != vr_driver.SOURCE or upstream['sdkHeader'] != vr_driver.SDK_HEADER
                or upstream['archive'] != vr_driver.ARCHIVE_URL or upstream['archiveSha256'] != vr_driver.ARCHIVE_SHA256
                or upstream['upstreamDllSha256'] != vr_driver.STOCK_DLL_SHA256
                or any(upstream[k] != vr_driver.BUILD[k] for k in ('commit', 'sdkHeaderSha256'))):
            raise ValueError('Driver source or OpenVR SDK pin differs from the native runtime')
        data['driver'] = dict(vr_driver.manifest(), bundleSha256=vr_driver.bundle_sha256(),
                              path='skyrim_autotest/' + vr_driver.DIRECTORY + '/' + vr_driver.DLL,
                              stockArchiveRequired=False, license='licenses/virtual-vr/Valve-OpenVR.txt',
                              credits=upstream['credits'], source=upstream['source'],
                              sdkCommit=upstream['sdkCommit'], sdkHeader=upstream['sdkHeader'],
                              use='Autotest stages the virtual headset and controllers for the session and restores the original files.')
    data.update(edition=edition, observedGameVersion=runtime_version, required=list(entries.values()), optional=optional)
    return (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def core_files(directory, edition, *, world_dir, se_wait_dir=None, vr_runtime=None):
    if edition not in EDITIONS:
        raise ValueError('Unexpected game edition')
    prefix = PREFIX
    files = {path.relative_to(directory).as_posix(): path for path in directory.rglob('*') if path.is_file()}
    payload = _payload(files, edition)
    for source, target in GUIDES.items():
        payload[target] = payload.pop(source).replace(b'(nexus.md)', b'(START-HERE.md)')
    if 'skyrim_autotest/dashboard.py' in payload or 'skyrim_autotest/launch_board.py' in payload:
        raise ValueError('The Dashboard is a separate download')
    payload['dependencies.json'] = _edition_spec(payload['dependencies.json'], edition)
    payload.update(_world_files(world_dir, edition))
    if edition == 'se':
        payload.update(_se_wait_files(se_wait_dir))
        payload['se-wait.md'] = files['docs/se-wait.md'].read_bytes()
    else:
        payload.update(_vr_driver_files(vr_runtime))
    return {prefix + name: raw for name, raw in payload.items()}


def _queue_payload():
    from skyrim_autotest import dashboard, queue_client
    dev = HERE.parents[1]
    source = dev / 'common/src/main/skyrim_autotest'
    setup = dev / 'dashboard/src/main'
    files = {f'skyrim_autotest/{n}': (source / n).read_bytes()
             for n in ('dashboard.py', 'native.py', 'process_names.py', 'mo2_downloads.py', 'mo2_profile.py',
                       'launch_target.py', 'queue_handoff.py', 'queue_manager.py', 'bridge_status.py',
                       'local_endpoint.py', 'storage.py')}
    if sha(source / 'dashboard.py') != queue_client.SOURCES[dashboard.QUEUE_VERSION]:
        raise ValueError('Dashboard API differs from its pinned client input')
    files['skyrim_autotest/__init__.py'] = b''
    files['LICENSE'] = (dev.parent / 'LICENSE').read_bytes()
    files['START-HERE.md'] = (dev / 'docs/launch-queue-install.md').read_bytes()
    files['run.py'] = (setup / 'run.py').read_bytes()
    payload = {'app/' + name: raw for name, raw in files.items()}
    payload['install.py'] = (setup / 'install.py').read_bytes()
    payload['INSTALL.md'] = files['START-HERE.md']
    payload['manifest.json'] = json.dumps({k: hashlib.sha256(v).hexdigest() for k, v in files.items()},
                                          sort_keys=True).encode()
    fomod.validate(payload)
    return payload


def _queue_pin():
    return json.loads((HERE / 'dependencies.json').read_bytes())['launchQueue']


def _queue_archive(files, pin):
    from skyrim_autotest.dashboard import QUEUE_VERSION
    name = f'Skyrim-Launch-Queue-{QUEUE_VERSION}.zip'
    stream = io.BytesIO()
    write_archive(stream, files)
    raw = stream.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    if name != pin['archive'] or digest != pin['sha256']:
        raise ValueError(f'Launch Queue pin mismatch for {name} (actual SHA-256 {digest})')
    return name, raw, digest


def _write(output, name, files):
    fomod.validate(files)
    archive = output / name
    write_archive(archive, files, exclusive=True)
    with ZipFile(archive) as bundle:
        if (len(bundle.namelist()) != len(files)
                or any(bundle.read(member) != raw for member, raw in files.items())):
            raise ValueError('Nexus readback failed: ' + name)
    return sha(archive)


def verify_core_pair(staged):
    """Publish both editions together, including when only one edition changed."""
    manifests = set()
    for edition, suffix in (('se', 'SE-AE'), ('vr', 'VR')):
        archive = staged / f'Skyrim-Autotest-{suffix}-{VERSION}.zip'
        if not archive.is_file():
            raise ValueError('Missing release core: ' + archive.name)
        with ZipFile(archive) as bundle:
            marker = json.loads(bundle.read(PREFIX + FILENAME))
            source = bundle.read(PREFIX + 'skyrim_autotest/__init__.py').decode()
            if marker.get('roles') != [edition] or f'__version__ = "{VERSION}"' not in source.splitlines():
                raise ValueError('Wrong edition or internal version: ' + archive.name)
            manifests.add(marker['componentManifestSha256'])
    if len(manifests) != 1:
        raise ValueError('Core archives came from different component builds')


def build(distribution, manifest_sha256, output, *, se_wait_dir, observers, world_dir, vr_runtime, devbench_api_cache):
    output = components._fresh(output)
    notices = {'licenses/devbench/' + name: data for name, data in devbench_api.notices(devbench_api_cache).items()}
    queue_name, queue, queue_digest = _queue_archive(_queue_payload(), _queue_pin())
    with tempfile.TemporaryDirectory(prefix='sa-', dir=output.parent) as temporary:
        parts, staged = Path(temporary) / 'parts', Path(temporary) / 'release'
        manifest = components.build(distribution, manifest_sha256, parts)
        pin = sha(parts / components.MANIFEST)
        staged.mkdir()
        hashes = {}
        for edition in EDITIONS:
            directory = Path(temporary) / edition
            components.install(parts, pin, directory, [edition])
            payload = core_files(directory, edition, se_wait_dir=se_wait_dir, world_dir=world_dir,
                                 vr_runtime=vr_runtime)
            payload.update({PREFIX + k: v for k, v in notices.items()})
            suffix = 'SE-AE' if edition == 'se' else 'VR'
            name = f'Skyrim-Autotest-{suffix}-{VERSION}.zip'
            hashes[name] = _write(staged, name, payload)
        verify_core_pair(staged)
        physics = f'Skyrim-Autotest-Physics-{PHYSICS_VERSION}.zip'
        hashes[physics] = _write(staged, physics, fomod.physics(observers, PHYSICS_VERSION) | notices)
        (staged / queue_name).write_bytes(queue)
        if sha(staged / queue_name) != queue_digest:
            raise ValueError('Standalone Launch Queue failed readback')
        hashes[queue_name] = queue_digest
        (staged / 'SHA256SUMS.txt').write_bytes(''.join(f'{digest}  {name}\n' for name, digest in hashes.items()).encode())
        staged.rename(output)
    return dict(version=VERSION, python='external CPython x64 3.11+', archives=hashes,
                executorSourceSha256=manifest['executorSourceSha256'], componentManifestSha256=pin,
                manifestSha256=manifest_sha256)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--distribution', type=Path, required=True)
    parser.add_argument('--manifest-sha256', required=True)
    parser.add_argument('--se-wait-dir', type=Path, required=True, help='Verified build_se_wait.py output')
    parser.add_argument('--observers', type=Path, required=True, help='Directory with the eight verified observer builds')
    parser.add_argument('--devbench-api-cache', type=Path, required=True, help='The exact API and licenses from the native build')
    parser.add_argument('--world-dir', type=Path, required=True, help='Pinned native inputs in se/ and vr/')
    parser.add_argument('--vr-runtime', type=Path, required=True, help='External build-driver runtime and pinned resources')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.distribution, args.manifest_sha256, args.output,
                           se_wait_dir=args.se_wait_dir, observers=args.observers, world_dir=args.world_dir,
                           vr_runtime=args.vr_runtime, devbench_api_cache=args.devbench_api_cache), indent=2))
