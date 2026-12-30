"""Build and verify the eight inputs of the two-edition Physics installer."""
import argparse
import json
from pathlib import Path
import sys

TOOLS = Path(__file__).resolve().parents[1]
DEV = TOOLS.parent
sys.path[:0] = [str(DEV / 'plugin-sdk'), str(DEV)]
import plugin
from tools.native import devbench_api, verify_sdk


def modules_for(name, edition, modules):
    expected = json.loads(verify_sdk.LOCK.read_bytes())['requiredModules']
    if name not in expected:
        return ()
    pin = expected[name][edition]
    path = modules[name][edition].resolve(strict=True)
    if path.name.lower() != pin['basename'] or plugin.digest(path) != pin['sha256']:
        raise ValueError(f'Unexpected {edition} dependency for {name}')
    return (path,)


def notices(folder, settings, fsmp):
    lib = Path(settings['devbench']) / 'lib/commonlibsse-ng'
    target = folder / 'licenses/CommonLib'
    target.mkdir(parents=True)
    for source in (lib / 'COPYING.txt', lib / 'EXCEPTIONS.md', *sorted((lib / 'licenses').glob('LICENSE*.txt'))):
        (target / source.name).write_bytes(source.read_bytes().replace(b'\r\n', b'\n'))
    if fsmp:
        upstream = Path(settings['includes'][-1])
        for name in ('FSMP-LICENSE', 'FSMP-EXCEPTIONS', 'Bullet-LICENSE'):
            (folder / 'licenses' / name).write_bytes((upstream / name).read_bytes())
    (folder / 'NOTICE.md').write_bytes((DEV / 'plugins/NOTICE.md').read_bytes())
    source = DEV.parent if (DEV / 'common/src/main').is_dir() else DEV
    (folder / 'licenses/LICENSE').write_bytes((source / 'LICENSE').read_bytes())


def build(settings, api_cache, modules, output):
    if output.exists() or any((p / '.git').exists() for p in output.parents):
        raise ValueError('Use a new external output outside the source tree')
    verify_sdk.verify('physics', verify_sdk.physics(settings))
    projects = {n: DEV / 'plugins' / n for n in ('geometry', 'havok', 'cbpc', 'fsmp')}
    inputs = {(n, e): modules_for(n, e, modules) for n in projects for e in ('se', 'vr')}
    api = output / 'devbench-api'
    devbench_api.stage(api, api_cache)
    toolchain = output / 'toolchain.json'
    plugin.save(toolchain, dict(settings, devbenchApi=str(api)))
    archives = output / 'optional'
    archives.mkdir()
    receipt = {}
    for name, project in projects.items():
        spec = plugin.load(project / 'plugin.json')
        # /O2 alone varied the encoding of integer formatting between identical
        # MSVC 19.51 invocations. Keep optimization and prefer compact encodings.
        dll = plugin.build(project, output / name, toolchain, tests=True, favor_size=True)
        legal = output / name / 'notices'
        notices(legal, settings, name == 'fsmp')
        for edition in ('se', 'vr'):
            package = output / (name + '-' + edition)
            plugin.prepare(project, dll, package, edition, modules=inputs[name, edition])
            manifest = plugin.load(package / 'manifest.json')
            sample = manifest['exports']['sample']
            required = [{'basename': p.name.lower(), 'sha256': plugin.digest(p)}
                        for p in modules_for(name, edition, modules)]
            if sample.get('requiredModules', []) != required:
                raise ValueError('The module pins changed during preparation')
            label = spec['name'].removeprefix('Autotest')
            archive = archives / f"Skyrim-Autotest-{label}-{edition.upper()}-{spec['version']}.zip"
            plugin.package(package, archive, legal)
            receipt[archive.name] = dict(sha256=plugin.digest(archive), dllSha256=plugin.digest(dll),
                                         requiredModules=required)
    verify_sdk.verify('physics', verify_sdk.physics(settings))
    devbench_api.notices(api)
    plugin.save(output / 'manifest.json', receipt)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('toolchain', 'devbench-api-cache', 'se-cbpc', 'vr-cbpc', 'fsmp', 'output'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    modules = dict(cbpc=dict(se=args.se_cbpc, vr=args.vr_cbpc), fsmp=dict.fromkeys(('se', 'vr'), args.fsmp))
    print(json.dumps(build(plugin.load(args.toolchain), args.devbench_api_cache,
                           modules, args.output.resolve()), indent=2))


if __name__ == '__main__':
    main()
