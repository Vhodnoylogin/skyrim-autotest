"""Fetch pinned API outside Git and build with a clean or verified external cache."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

DEV = Path(__file__).resolve().parents[2]
ROOT = DEV / 'products/autotest/adapters/skyrim'
sys.path.insert(0, str(DEV))
from tools.native import devbench_api

HOST_HEADER = ROOT.parent / 'devbench/DevBenchHost.h'

def adapter_sources():
    base = ROOT.parents[1]
    files = [base/'core/CMakeLists.txt', base/'adapters/devbench/DevBenchEndpoint.h']
    for folder in ('core/src/main', 'adapters/launch', DEV / 'products/shared/launch'):
        files.extend(sorted(p for p in (base/folder).rglob('*') if p.is_file()))
    return files

def outside_build(path):
    path = Path(path).resolve()
    if path == ROOT or ROOT in path.parents or any((p / '.git').exists() for p in (path, *path.parents)):
        raise ValueError('Use a build directory outside the source repository')
    if path.exists() and any(path.iterdir()):
        raise ValueError('Use a fresh build directory to avoid stale headers, binaries or CMake settings')
    return path


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def check_pins(files):
    for pin in files:
        if digest(pin['path']) != pin['sha256']:
            raise ValueError('Changed native input: ' + pin['path'])


def cmake_path():
    if found := shutil.which('cmake'):
        return found
    vswhere = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Microsoft Visual Studio/Installer/vswhere.exe'
    vs = subprocess.check_output([str(vswhere), '-latest', '-products', '*', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath'], text=True).strip()
    found = Path(vs) / 'Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe'
    if not found.is_file():
        raise RuntimeError('Install CMake or Visual Studio CMake component')
    return str(found)

def input_schema_hashes(executable):
    """Read precisely the descriptors used by both editions from the native contract test."""
    schemas = json.loads(subprocess.check_output([str(executable), '--schemas'], timeout=15))
    if type(schemas) is not dict or set(schemas) != {'se', 'vr'}:
        raise ValueError('Missing native world reader schemas')
    return {key: hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                          allow_nan=False).encode('utf-8')).hexdigest()
            for key, value in schemas.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-dir', type=outside_build, required=True)
    cache = parser.add_mutually_exclusive_group()
    cache.add_argument('--dependency-cache', type=Path, help='Local development with prebuilt libraries')
    cache.add_argument('--source-archive-cache', type=Path, help='Offline build from the exact pinned tarballs')
    parser.add_argument('--devbench-api-cache', type=Path, help='Directory with the pinned API sources and two licenses')
    parser.add_argument('--contracts-only', action='store_true')
    args = parser.parse_args()
    deps = json.loads((ROOT/'dependencies.json').read_text())
    build = args.build_dir
    build.mkdir(parents=True, exist_ok=True)
    api = devbench_api.stage(build/'external/devbench-api', args.devbench_api_cache)
    cmake = cmake_path()
    command = [cmake, '-S', str(ROOT), '-B', str(build), '-A', 'x64']
    cache_pins = {}
    if args.source_archive_cache:
        cache = args.source_archive_cache.resolve(strict=True)
        command.append('-DOBSERVER_ARCHIVE_CACHE=' + cache.as_posix())
        for name, pin in deps.items():
            if isinstance(pin, dict) and 'archiveSha256' in pin:
                if args.contracts_only and name != 'nlohmann_json':
                    continue
                archive = cache / f"{name}-{pin['tag']}.tar.gz"
                if digest(archive) != pin['archiveSha256']:
                    raise ValueError('Wrong pinned archive: ' + name)
    if args.dependency_cache:
        names = {'CommonLibSSE-NG':'commonlibsse', 'fmt':'fmt', 'spdlog':'spdlog', 'nlohmann_json':'nlohmann_json', 'rapidcsv':'rapidcsv'}
        for name, directory in names.items():
            source = args.dependency_cache / (directory+'-src')
            head = subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()
            dirty = subprocess.check_output(['git', '-C', str(source), 'status', '--porcelain'], text=True)
            if dirty or head != deps[name]['commit']:
                raise RuntimeError(f'Cached dependency commit mismatch: {name}')
            cache_pins[name] = head
        command.append('-DOBSERVER_DEPENDENCY_CACHE='+str(args.dependency_cache.resolve(strict=True)))
    if args.contracts_only:
        command.append('-DOBSERVER_BUILD_PLUGIN=OFF')
    inputs = [ROOT/'CMakeLists.txt', ROOT/'dependencies.json', HOST_HEADER]
    inputs.extend(sorted(p for p in (ROOT/'src').glob('*') if p.is_file()))
    pins = [{'path': str(p), 'sha256': digest(p)} for p in inputs]
    extra = [{'path': str(p), 'sha256': digest(p)} for p in adapter_sources()]
    subprocess.run(command, check=True)
    subprocess.run([cmake, '--build',str(build),'--config','Release','--parallel',os.getenv('CMAKE_BUILD_PARALLEL_LEVEL','4')], check=True)
    subprocess.run([str(Path(cmake).with_name('ctest.exe')),'--test-dir',str(build),'-C','Release','--output-on-failure'],check=True)
    check_pins(pins+api+extra)
    if inputs[3:] != sorted(p for p in (ROOT/'src').glob('*') if p.is_file()):
        raise RuntimeError('World observer inputs changed during compilation')
    manifest = {'schemaVersion':1, 'devbenchApi':api, 'cacheCommits':cache_pins,'adapterSources':extra,
                'nativeQualified':False, 'installed':False, 'gameStarted':False,
                'edition':'vr', 'dependencyLockSha256':pins[1]['sha256'],
                'cmakeSha256':pins[0]['sha256'],
                'inputSchemaSha256':input_schema_hashes(build/'Release/observer_contract_tests.exe')['vr'],
                'hostHeaderSha256':pins[2]['sha256'],
                'sourceFiles':{str(Path(p['path']).relative_to(ROOT)):p['sha256'] for p in pins[3:]}}
    dll=build/'Release/SkyrimWorldObserver.dll'
    if dll.exists():
        manifest['dllSha256']=digest(dll)
    (build/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(manifest,indent=2))

if __name__=='__main__':
    main()
