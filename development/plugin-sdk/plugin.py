"""Build mod-owned observers for Skyrim Autotest. No game or MO2 calls."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

SDK = Path(__file__).resolve().parent
COMMON = SDK.parent / 'common/src/main' if (SDK.parent / 'common/src/main').is_dir() else SDK.parent
sys.path[:0] = [str(COMMON), str(SDK.parent)]
from skyrim_autotest import inspect_extension, scenarios, setup, test_extension
from skyrim_autotest.storage import json_checks

TARGET = {'type': 'integer', 'minimum': 1, 'maximum': 4294967295}
BASE = {'actor.form': 'integer', 'actor.runtimeHandle': 'integer', 'actor.cell': 'integer'}
DEFINES = ('_WINSOCKAPI_ HAS_SKYRIM_MULTI_TARGETING=1 REX_OPTION_INI=1 ENABLE_SKYRIM_SE=1 '
           'ENABLE_SKYRIM_AE=1 ENABLE_SKYRIM_VR=1 SKSE_SUPPORT_XBYAK=1 SKSE_SUPPORT_PATCH_SAFETY=1 '
           'SPDLOG_COMPILED_LIB SPDLOG_USE_STD_FORMAT SPDLOG_WCHAR_TO_UTF8_SUPPORT SI_CONVERT_WIN32 NDEBUG')
WINDOWS_DEVICE = re.compile(r'(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', re.IGNORECASE)
LIBS = 'advapi32 bcrypt d3d11 d3dcompiler dbghelp dxgi ole32 shell32 user32 version'


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'), **json_checks('Duplicate field {!r}', 'Nonfinite {}'))


def save(path, value):
    path.write_bytes((json.dumps(value, indent=2, allow_nan=False) + '\n').encode())


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


RESERVED = frozenset((
    'actor', 'sample', 'available', 'taskAuthority', 'frameSource', 'producerFrame', 'pluginApi',
    'schemaVersion', 'contract', 'provider', 'providerVersion', 'process', 'ok', 'readOnly',
    'lifecycleEpoch', 'nativeStartupWitness', 'initialWorld', 'error',
))


def manifest(spec, sha256, modules=None):
    required = {'id', 'version', 'name', 'provider', 'author', 'editions', 'resultTypes'}
    if (type(spec) is not dict or not required <= spec.keys() or spec.keys() - required - {'scope', 'requires', 'selection', 'requiresCore'}
            or type(spec.get('requiresCore', False)) is not bool
            or any(type(spec[k]) is not str for k in required - {'editions', 'resultTypes'})
            or not re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,59}', spec['name'])
            or WINDOWS_DEVICE.fullmatch(spec['name'])
            or not re.fullmatch('[A-Za-z0-9 ._-]{1,64}', spec['author'])
            or not spec['author'].strip() or spec.get('scope', 'actor') not in ('actor', 'world')
            or type(spec['resultTypes']) is not dict or not spec['resultTypes']
            or any(type(k) is not str or k.split('.')[0] in RESERVED for k in spec['resultTypes'])):
        raise ValueError('Invalid plugin declaration or reserved result path')
    if (not test_extension.VERSION.fullmatch(spec['version'])
            or any(int(x) > limit for x, limit in zip(spec['version'].split('.'), (255, 255, 4095)))):
        raise ValueError('Version does not fit the SKSE version fields')
    dependencies = spec.get('requires', [])
    if (type(dependencies) is not list or len(dependencies) > 16
            or any(type(d) is not str or not test_extension.REQUIRED_DLL.fullmatch(d)
                   or WINDOWS_DEVICE.fullmatch(d) or d == spec['name'].lower() + '.dll' for d in dependencies)
            or len(set(dependencies)) != len(dependencies)):
        raise ValueError('Use distinct lowercase DLL basenames in requires')
    actor = spec.get('scope', 'actor') == 'actor'
    inputs = {'targetFormId': TARGET} if actor else {}
    if 'selection' in spec:
        schema = spec['selection']
        if not actor or type(schema) is not dict or schema.get('type') != 'object':
            raise ValueError('selection requires a closed object schema and actor scope')
        inputs['selection'] = schema
    export = inspect_extension.snapshot_export(
        spec['provider'], spec['name'] + '.dll', sha256, (BASE if actor else {}) | spec['resultTypes'],
        version=spec['version'], **inputs)
    if modules is not None:
        names = {p.name.lower() for p in modules}
        if names != set(dependencies) or len(names) != len(modules):
            raise ValueError('Supply exactly one --module per declared dependency')
        if modules:
            export['requiredModules'] = [{'basename': p.name.lower(), 'sha256': digest(p)} for p in modules]
    record = {key: spec[key] for key in ('id', 'version', 'editions')}
    record.update(abiVersion=1, exports={'sample': export})
    return test_extension.parse_manifest(json.dumps(record, allow_nan=False).encode())


def descriptor(spec):
    export = manifest(spec, '0' * 64)['exports']['sample']
    # Changing a result type, dependency, version or edition also invalidates stale builds.
    fingerprint = hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return json.dumps({'description': f"Read {spec['id']} snapshot. API 1 {fingerprint}", 'readOnly': True,
                       'inputSchema': export['inputSchema']}, separators=(',', ':'))


def header(spec):
    schema = descriptor(spec)
    version = spec['version'].replace('.', ',')
    return f'''#pragma once
#define AUTOTEST_PLUGIN_VERSION {{{version},0}}
namespace autotest::plugin::config {{
inline constexpr char name[] = "{spec['name']}";
inline constexpr char id[] = "{spec['id']}";
inline constexpr bool requiresCore = {str(spec.get('requiresCore', False)).lower()};
inline constexpr char author[] = "{spec['author']}";
inline constexpr char version[] = "{spec['version']}";
inline constexpr char provider[] = "{spec['provider']}";
inline constexpr bool actor = {str(spec.get('scope', 'actor') == 'actor').lower()};
inline constexpr bool selectable = {str('selection' in spec).lower()};
inline constexpr bool se = {str('se' in spec['editions']).lower()};
inline constexpr bool vr = {str('vr' in spec['editions']).lower()};
inline constexpr char descriptor[] = R"json({schema})json";
}}
'''


def create(root, identifier, name, scope='actor'):
    spec = dict(id=identifier, name=name, provider=identifier.replace('.', '_').replace('-', '_'),
                author=name, version='1.0.0', editions=['se', 'vr'], scope=scope,
                resultTypes={'position': 'number[]'} if scope == 'actor' else {'playerCell': 'integer'})
    manifest(spec, '0' * 64)
    root.mkdir(parents=True, exist_ok=False)
    (root/'src/main').mkdir(parents=True)
    template = 'example.cpp' if scope == 'actor' else 'world.cpp'
    shutil.copyfile(SDK / 'src/main' / template, root / 'src/main/Plugin.cpp')
    save(root / 'plugin.json', spec)


def build(project, output, toolchain, tests=False, *, favor_size=False):
    """Use the same CommonLib build, runtime, headers and libraries as the chosen DevBench SDK."""
    spec = load(project/'plugin.json')
    config = header(spec)
    settings = load(toolchain)
    dev = Path(settings['devbench']).resolve(strict=True)
    clib = dev/'lib/commonlibsse-ng'
    # The game SDK and the game-neutral DevBench interface can be upgraded independently.
    api = Path(settings.get('devbenchApi', dev/'include')).resolve(strict=True)
    native = COMMON/'native'
    includes = [output, SDK/'src/main', native/'observation', api,
                clib/'include', clib/'extern/openvr/headers', *map(Path, settings['includes'])]
    libs = [str(Path(p).resolve(strict=True)) for p in settings['libraries']]
    output.mkdir(parents=True, exist_ok=False)
    (output/'PluginConfig.h').write_bytes(config.encode())
    common = ['cl.exe','/nologo','/std:c++23preview','/Brepro','/DDEVBENCHAPI_GAME_SKYRIM=1','/MD','/EHsc','/utf-8','/O2','/permissive-',
              '/Zc:preprocessor','/bigobj', *('/D'+d for d in DEFINES.split()+settings.get('defines',[])),
              *('/d1trimfile:' + p.resolve().as_posix() + '/' for p in (clib, project, output, api, SDK, native)),
              *('/I'+str(p.resolve(strict=True)) for p in includes)]
    if favor_size:
        common.append('/Os')
    if tests and spec.get('requiresCore'):
        executable = output / 'InstalledCoreTest.exe'
        subprocess.run(common + [str(SDK/'src/test/installed_core.cpp'), '/link', '/Brepro',
                                 '/OUT:' + executable.name], cwd=output, check=True)
        with tempfile.TemporaryDirectory(dir=output) as fixture:
            subprocess.run([str(executable.resolve())], cwd=fixture, check=True, timeout=30)
    for test in ([True,False] if tests else [False]):
        source = project/('src/test/test.cpp' if test else 'src/main/Plugin.cpp')
        target = spec['name']+('Test.exe' if test else '.dll')
        subprocess.run(common+([] if test else ['/LD'])+[str(source.resolve(strict=True)),
              str(api/'DevBenchAPI.cpp'), '/link','/Brepro','/OUT:'+target, *libs,
            *(lib+'.lib' for lib in LIBS.split())], cwd=output, check=True)
        if test:
            subprocess.run([str((output/target).resolve())],cwd=output,check=True,timeout=90)
    return output/target


def prepare(project, dll, output, edition, target=None, modules=()):
    spec = load(project/'plugin.json')
    expected = descriptor(spec).encode()
    actor = spec.get('scope', 'actor') == 'actor'
    if not actor and target is not None:
        raise ValueError('World plugins take no --target')
    if actor and target is None:
        target = 0x14
    dll = dll.resolve(strict=True)
    if dll.name != spec['name']+'.dll' or not 0 < dll.stat().st_size <= 64*1024*1024:
        raise ValueError('Unexpected plugin filename or size')
    setup._pe(dll)
    image = dll.read_bytes()
    if expected not in image or b'SKSEPlugin_Load\0' not in image or b'SKSEPlugin_Version\0' not in image:
        raise ValueError('Build the plugin with the current declaration')
    for module in modules:
        setup._pe(module)
    record = manifest(spec, hashlib.sha256(image).hexdigest(), modules)
    if edition not in record['editions']:
        raise ValueError('Unsupported edition')
    path = output.resolve()/'manifest.json'
    data = (json.dumps(record, indent=2)+'\n').encode()
    config = dict(game_edition=edition, test_extensions=[dict(path=str(path),sha256=hashlib.sha256(data).hexdigest())],
                  staged_plugins=[dict(source=str(dll),destination='SKSE/Plugins/'+dll.name,
                                       sha256=record['exports']['sample']['providerModule']['sha256'])])
    step = dict(tool='test-extension', name='Read '+record['id'], timeout=20,
                args=dict(extension=record['id'],version=record['version'],operation='sample',
                          request=dict(targetFormId=target) if actor else {}))
    if actor:
        step['assert'] = [dict(path='result.actor.form', equals=target), dict(path='result.actor.runtimeHandle', min=1)]
    else:
        step['assert'] = [dict(path='result.available', equals=True)]
    scenario = dict(schemaVersion=1,name=step['name'],
                    cell='QASmoke' if edition=='se' else 'RealmLorkhan',steps=[step])
    if edition=='vr':
        scenario['startMode']='new-game'
    scenarios.validate(scenario,config)
    inspect_extension.validate_request(record['exports']['sample'],step['args']['request'],edition,20)
    output.mkdir(parents=True,exist_ok=False)
    path.write_bytes(data)
    test_extension.prepare(config,scenario)
    save(output/'config-fragment.json',config)
    save(output/'scenario.json',scenario)


def package(inputs, archive, notices=None):
    """Turn one prepared SDK output into a separate MO2 mod."""
    from skyrim_autotest.installed_plugins import snapshot_provider
    from tools.build_distribution import write_archive
    cfg = load(inputs/'config-fragment.json')
    pin, = cfg['test_extensions']
    stage, = cfg['staged_plugins']
    edition = cfg['game_edition']
    data = test_extension.manifest_bytes(inputs/'manifest.json')
    record = test_extension.parse_manifest(data)
    provider = snapshot_provider(record)['providerModule']
    dll = Path(stage['source'])
    if (edition not in ('se','vr') or edition not in record['editions']
            or hashlib.sha256(data).hexdigest() != pin['sha256']
            or dll.name != provider['basename'] or not 0 < dll.stat().st_size <= 64*1024*1024
            or stage['destination'] != 'SKSE/Plugins/'+dll.name or stage['sha256'] != provider['sha256']):
        raise ValueError('Prepared files changed or incompatible edition')
    setup._pe(dll)
    image = dll.read_bytes()
    if hashlib.sha256(image).hexdigest() != provider['sha256']:
        raise ValueError('Prepared DLL changed')
    key = record['id']
    files = {'SKSE/Plugins/'+dll.name: image,
             f'SKSE/AutotestPlugins/{key}.{edition}.json': data}
    if notices:
        for path in (notices/'NOTICE.md', *(notices/'licenses').rglob('*')):
            if path.is_file():
                files[f'SKSE/AutotestLicenses/{key}/'+path.relative_to(notices).as_posix()] = path.read_bytes()
    write_archive(archive, files, exclusive=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    pack = sub.add_parser('package')
    pack.add_argument('inputs', type=Path)
    pack.add_argument('--output', type=Path, required=True)
    pack.add_argument('--notices', type=Path)
    for name in ('init','build','prepare'):
        cmd=sub.add_parser(name)
        cmd.add_argument('project',type=Path)
        if name=='init':
            cmd.add_argument('--id',required=True)
            cmd.add_argument('--name',required=True)
            cmd.add_argument('--scope', choices=['actor', 'world'], default='actor')
            continue
        cmd.add_argument('--output',type=Path,required=True)
        if name=='build':
            cmd.add_argument('--toolchain',type=Path,required=True)
            cmd.add_argument('--test',action='store_true')
        else:
            cmd.add_argument('--dll',type=Path,required=True)
            cmd.add_argument('--edition',choices=['se','vr'],required=True)
            cmd.add_argument('--target',type=lambda v:int(v,0))
            cmd.add_argument('--module',type=Path,action='append',default=[])
    a=parser.parse_args()
    if a.command=='package':
        package(a.inputs,a.output,a.notices)
    elif a.command=='init':
        create(a.project, a.id, a.name, a.scope)
    elif a.command=='build':
        print(build(a.project,a.output,a.toolchain,a.test))
    else:
        prepare(a.project,a.dll,a.output,a.edition,a.target,a.module)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(f'Plugin error: {error}') from None
