"""Build native packages from clean, versioned Autotest and Queue sources."""
from __future__ import annotations

import argparse
from hashlib import sha256
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import pefile

DEV = Path(__file__).resolve().parents[2]
ROOT = DEV.parent
PLUGIN = DEV / 'products/autotest/adapters/skyrim'
CHANNEL = Path('products/shared/launch')
sys.path.insert(0, str(DEV))
from tools.native import devbench_api
from tools.vr import vr_driver

AUTOTEST = '0.10.0'
QUEUE = '0.8.0'
DLL = 'SkyrimWorldObserver.dll'
EXE = 'SkyrimLaunchQueue.exe'
META = 'SKSE/SkyrimAutotest/'
JSON_LICENSE = '86b998c792894ccb911a1cb7994f7a9652894e7a094c0b5e45be2f553f45cf14'
COMMON = {'COPYING.txt': '72d2f09334f8b87dded94a833ba7da05e5280e77a037ca23b251f96eae4cf719',
          'EXCEPTIONS.md': 'd3a3ec90e21ae118d3653d0834a2f6d1e6d32b773cc185023824992ad4bdcfce'}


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


def require(ok, why):
    if not ok:
        raise ValueError(why)


def pinned(path, expected):
    data = Path(path).read_bytes()
    require(sha256(data).hexdigest() == expected, f'Changed input {path}')
    return data


def check_tree(pins, files):
    actual = {Path(p['path']).resolve(): p['sha256'] for p in pins}
    require(len(actual) == len(pins), 'Duplicate source pin')
    require(set(files) <= set(actual), 'Missing source proof')
    for path, digest in actual.items():
        pinned(path, digest)


def under(*folders):
    return sorted(p for root in folders for p in root.rglob('*') if p.is_file())


def git_tree(root):
    def read(*args):
        return subprocess.check_output(['git', '-C', root, *args], text=True).strip()
    require(not read('status', '--porcelain'), f'Use a clean working tree for {root}')
    return read('rev-parse', 'HEAD')


def manifest(directory):
    return json.loads((directory / 'manifest.json').read_bytes())


def pe(data, version, edition):
    with pefile.PE(data=data) as image:
        require(image.FILE_HEADER.Machine == 0x8664, 'Expected AMD64 image')
        info, = [table.entries for block in image.FileInfo for item in block
                 for table in getattr(item, 'StringTable', [])]
        require(info[b'FileVersion'] == info[b'ProductVersion'] == version.encode(), 'Mismatched file version')
        require(info[b'OriginalFilename'].decode() == (EXE if edition == 'queue' else DLL), 'Wrong component name')
        dependencies = {entry.dll.decode().lower() for entry in image.DIRECTORY_ENTRY_IMPORT}
        require(not any('python' in name for name in dependencies), 'Unexpected interpreter dependency')
        if edition == 'queue':
            require(not any(name.startswith(('vcruntime', 'msvcp')) for name in dependencies), 'Queue CRT')
            require(not image.is_dll(), 'Expected native CLI')
        else:
            exports = {x.name for x in image.DIRECTORY_ENTRY_EXPORT.symbols}
            require(image.is_dll() and {b'SKSEPlugin_Load', b'SKSEPlugin_Query'} <= exports, 'Missing plugin interface')
            require((b'SKSEPlugin_Version' in exports) == (edition == 'se'), 'Wrong game adapter')
        return sorted(dependencies)


def game_payload(args, edition, schema, license_text):
    directory = args.se_build if edition == 'se' else args.vr_build
    record = manifest(directory)
    require(record['edition'] == edition and record['schemaVersion'] == 1, 'Wrong build folder')
    check_tree(record['devbenchApi'], [])
    shared = under(DEV / 'products/autotest/core/src/main', DEV / 'products/autotest/adapters/launch', DEV / CHANNEL) + [DEV / 'products/autotest/core/CMakeLists.txt']
    shared.append(DEV / 'products/autotest/adapters/devbench/DevBenchEndpoint.h')
    native = under(PLUGIN / 'src')
    host = DEV / 'products/autotest/adapters/devbench/DevBenchHost.h'
    licenses = {'licenses/world/LICENSE': (PLUGIN / 'LICENSE').read_bytes(),
                'licenses/world/common.txt': (PLUGIN / 'notices/common.txt').read_bytes(),
                f'licenses/world/{edition}.txt': (PLUGIN / f'notices/{edition}.txt').read_bytes(),
                'licenses/nlohmann-json/LICENSE.MIT': license_text}
    licenses.update({'licenses/devbench/' + name: data
                     for name, data in devbench_api.notices(args.devbench_api_cache).items()})
    extra = {}
    if edition == 'se':
        check_tree(record['sourceFiles'], shared + native + [host, PLUGIN / 'CMakeLists.txt'])
        check_tree(record['providerAPIs'], [])
        entry = record['sdkManifest']
        source = json.loads(pinned(entry['path'], entry['sha256']))['source']
        for name, digest in COMMON.items():
            licenses['licenses/CommonLibSSE-NG/' + name] = pinned(Path(source['path']) / name, digest)
        plugin, = [p for p in record['artifacts'] if Path(p['path']).name == DLL]
        digest = plugin['sha256']
    else:
        check_tree(record['adapterSources'], shared)
        check_tree([{'path': str(PLUGIN / name), 'sha256': digest}
                    for name, digest in record['sourceFiles'].items()], native)
        pinned(PLUGIN / 'CMakeLists.txt', record['cmakeSha256'])
        pinned(PLUGIN / 'dependencies.json', record['dependencyLockSha256'])
        pinned(host, record['hostHeaderSha256'])
        digest = record['dllSha256']
        extra.update(_vr_driver_files(args.vr_runtime))
        extra['driver-protocol.md'] = (DEV / 'docs/driver-protocol.md').read_bytes()
        for name in ('autotest_protocol.h', 'driver_protocol_v2.h', 'driver_sources.json'):
            extra['skyrim_autotest/' + name] = (vr_driver.PACKAGE / name).read_bytes()
    data = pinned(directory / 'Release' / DLL, digest)
    files = {'START-HERE.md': (DEV / 'docs/native-actions.md').read_bytes(),
             'actions.schema.json': schema, 'LICENSE': (ROOT / 'LICENSE').read_bytes(),
             **licenses, **extra}
    return {f'SKSE/Plugins/{DLL}': data, **{META + name: body for name, body in files.items()}}, pe(data, AUTOTEST, edition)


def broker_payload(args, license_text):
    stage = args.queue_build
    source = args.queue_source / 'development'
    folder = source / 'products/queue'
    record = manifest(stage)
    require(record['schema'] == 'native-queue-build/1' and record['product']['version'] == QUEUE, 'Queue build')
    check_tree(record['sourceFiles'], under(folder / 'src', source / CHANNEL) +
               [folder / 'CMakeLists.txt', folder / 'targets.example.json'])
    # Git may check out CMakeLists.txt as CRLF in one worktree and LF in the
    # other. Verify identical tracked objects and normalized text across trees.
    # Each build manifest still checks its original local bytes independently.
    channel = (Path('development') / CHANNEL).as_posix()
    trees = [subprocess.check_output(['git', '-C', root, 'rev-parse', f'HEAD:{channel}'])
             for root in (ROOT, args.queue_source)]
    require(trees[0] == trees[1], 'IPC source tree mismatch')
    def channel_inputs(base):
        return {p.relative_to(base): p.read_bytes().replace(b'\r\n', b'\n') for p in under(base / CHANNEL)}
    require(channel_inputs(DEV) == channel_inputs(source), 'IPC working tree mismatch')
    artifact, = record['artifacts']
    data = pinned(stage / 'Release' / EXE, artifact['sha256'])
    return {EXE: data, 'START-HERE.md': (folder / 'README.md').read_bytes(),
            'targets.example.json': (folder / 'targets.example.json').read_bytes(),
            'LICENSE': (args.queue_source / 'LICENSE').read_bytes(),
            'licenses/nlohmann-json/LICENSE.MIT': license_text}, pe(data, QUEUE, 'queue')


def encode(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def bundle(files, version, component):
    require(len(files) == len({name.casefold() for name in files}), 'Case alias')
    allowed = {EXE} if component == 'queue' else {f'SKSE/Plugins/{DLL}'}
    if component == 'vr':
        allowed.add(META + 'skyrim_autotest/virtual-vr/bin/win64/driver_null.dll')
    require({name for name in files if name.lower().endswith(('.exe', '.dll'))} == allowed, 'Native file selection')
    for name, data in files.items():
        path = PurePosixPath(name)
        require(path.as_posix() == name and not path.is_absolute() and '..' not in path.parts
                and '\\' not in name and ':' not in name and data, 'Invalid file')
        require(not name.lower().endswith(('.py', '.pyw', '.pyc', '.pdb', '.cmd', '.bat', '.ps1', '.sqlite3', '.log')),
                'Developer output in payload')
        require((name in allowed) == data.startswith(b'MZ'), 'Unlisted binary')
        if name.lower().endswith('.md'):
            require('\ufffd' not in data.decode('utf-8'), f'Invalid guide text in {name}')
        if name.endswith('.json'):
            json.loads(data)
    inventory = {n: sha256(b).hexdigest() for n, b in files.items()}
    header = {'schema': 'autotest-native-package/1', 'component': component, 'version': version,
              'queueProtocol': 'launch-queue/1', 'queueVersion': QUEUE, 'files': inventory}
    if component != 'queue':
        header.update(actionsProtocol='autotest-actions/1', bridgeVersion='3.0.0',
                      devBenchReference='1.46.0')
    files = {**files, ('' if component == 'queue' else META) + 'native-manifest.json': encode(header)}
    buffer = io.BytesIO()
    with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as z:
        for name, data in sorted(files.items()):
            info = ZipInfo(name, date_time=(2027, 1, 2, 0, 0, 0))
            info.create_system = 0
            info.external_attr = 0x20
            z.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(buffer, 'r') as z:
        require(z.namelist() == sorted(files) and z.testzip() is None, 'Invalid ZIP')
        require(all(z.read(n) == d for n, d in files.items()), 'Round-trip mismatch')
    return buffer.getvalue()


def build(args):
    revisions = {'autotest': git_tree(ROOT), 'queue': git_tree(args.queue_source)}
    require(not any(args.output.is_relative_to(r) for r in (ROOT, args.queue_source)), 'Output inside repository')
    targets = [('queue', f'Skyrim-Launch-Queue-{QUEUE}.zip')]
    tests = {}
    if not args.queue_only:
        targets[:0] = [('se', f'Skyrim-Autotest-SE-AE-{AUTOTEST}.zip'),
                       ('vr', f'Skyrim-Autotest-VR-{AUTOTEST}.zip')]
        program = args.core_build / 'Release/autotest_core_tests.exe'
        result = subprocess.check_output([program], text=True).strip()
        require('portable assertions passed' in result, 'Core tests did not pass')
        transport = subprocess.check_output([program.with_name('transport_tests.exe')], text=True).strip()
        require('DevBench adapter assertions passed' in transport, 'Transport tests did not pass')
        schema = json.loads(subprocess.check_output([program, '--schema']))
        require(schema['properties']['protocol']['const'] == 'autotest-actions/1', 'Wrong action protocol')
        tests.update(coreTests=result, transportTests=transport)
        license_path = args.vr_build / '_deps/nlohmann_json-src/LICENSE.MIT'
    else:
        license_path = Path(manifest(args.queue_build)['include']).parent / 'LICENSE.MIT'
    license_text = pinned(license_path, JSON_LICENSE)
    reports, binaries = {}, {}
    for tag, path in targets:
        if tag == 'queue':
            files, deps = broker_payload(args, license_text)
            version = QUEUE
        else:
            files, deps = game_payload(args, tag, encode(schema), license_text)
            version = AUTOTEST
        data = bundle(files, version, tag)
        require(data == bundle(files, version, tag), 'Non-repeatable package')
        reports[path] = {'sha256': sha256(data).hexdigest(), 'fileCount': len(files) + 1,
                         'bytes': len(data), 'version': version, 'imports': deps}
        binaries[path] = data
    require(revisions == {'autotest': git_tree(ROOT), 'queue': git_tree(args.queue_source)}, 'Source revision changed')
    args.output.mkdir(parents=True, exist_ok=False)
    report = {'revisions': revisions, 'packages': reports, **tests,
              'stage': 'build', 'qualification': 'external-by-archive-sha256'}
    binaries['build.json'] = encode(report)
    binaries['SHA256SUMS.txt'] = ''.join(f"{r['sha256']}  {n}\n" for n, r in reports.items()).encode()
    for name, data in binaries.items():
        with (args.output / name).open('xb') as stream:
            stream.write(data)
        require((args.output / name).read_bytes() == data, 'Output mismatch')
    print(binaries['SHA256SUMS.txt'].decode())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue-only', action='store_true',
                        help='Package Queue for isolated acceptance without rebuilding the game clients')
    game_paths = ('se-build', 'vr-build', 'core-build', 'devbench-api-cache', 'vr-runtime')
    for option in ('queue-source', 'queue-build', 'output', *game_paths):
        parser.add_argument('--' + option, required=option not in game_paths, type=lambda s: Path(s).resolve())
    options = parser.parse_args()
    for key in game_paths:
        if bool(getattr(options, key.replace('-', '_'))) == options.queue_only:
            parser.error(f'--{key} belongs only in a full build')
    build(options)
