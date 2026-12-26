"""Bind enabled, separately installed SKSE observers to existing launch checks."""
from hashlib import sha256
from pathlib import Path, PureWindowsPath

from . import launch_vfs, profile_inputs, test_extension
from .storage import sha


def snapshot_provider(manifest):
    exports = manifest['exports']
    if set(exports) != {'sample'} or exports['sample'].get('responseContract') != 'owned-snapshot-v2':
        raise ValueError('Expected one installed snapshot provider: ' + manifest['id'])
    return exports['sample']


def discover(value, mods, *, require_devbench=False):
    edition = value['game_edition']
    manifests = list(value.get('test_extensions', []))
    files = list(value.get('vfs_pins', []))
    staged = {PureWindowsPath(row['destination']) for row in value.get('staged_plugins', [])}
    hosts, owners = [], []
    ids, names, providers = set(), set(), set()
    for mod, base, plugins in profile_inputs.plugin_directories(Path(value['mods']), mods):
        if require_devbench and (plugins / 'devbench.dll').is_file():
            hosts.append(mod)
        folder = plugins.with_name('AutotestPlugins')
        if not folder.is_dir():
            continue
        if not folder.resolve().is_relative_to(base):
            raise ValueError(f'Invalid installed manifest folder: {folder}')
        for path in sorted(folder.glob('*.json')):
            resolved = path.resolve()
            if not resolved.is_relative_to(base):
                raise ValueError(f'Invalid installed manifest: {path}')
            data = test_extension.manifest_bytes(resolved)
            pin = dict(path=str(resolved), sha256=sha256(data).hexdigest())
            manifest = test_extension.parse_manifest(data)
            key = manifest['id']
            if path.name != f'{key}.{edition}.json' or edition not in manifest['editions'] or key in ids:
                raise ValueError(f'Duplicate or incompatible installed plugin: {path}')
            export = snapshot_provider(manifest)
            if export['provider'] in providers:
                raise ValueError('Duplicate installed inspect provider: ' + export['provider'])
            image = export['providerModule']
            name = image['basename']
            dll = (plugins / name).resolve()
            target = 'SKSE/Plugins/' + name
            if (name.casefold() in names or not dll.is_relative_to(base) or PureWindowsPath(target) in staged
                    or not dll.is_file() or not 0 < dll.stat().st_size <= 64*1024*1024
                    or sha(dll) != image['sha256']):
                raise ValueError(f'Missing, changed or conflicting installed plugin: {dll}')
            ids.add(key)
            names.add(name.casefold())
            providers.add(export['provider'])
            owners.append(mod)
            if pin not in manifests:
                manifests.append(pin)
            winner = dict(path=target, real=str(dll), sha256=image['sha256'])
            winner, = launch_vfs.normalize_pins([winner])
            if winner not in files:
                files.append(winner)
    if require_devbench and len(hosts) != 1:
        raise ValueError('Enable exactly one DevBench mod in the test profile, or supply a pinned --config')
    if owners:
        pins = dict(test_extensions=test_extension.pin_paths(manifests, Path.cwd()),
                    vfs_pins=launch_vfs.normalize_pins(files))
        launch_vfs.configured_plan(value | pins)
        value.update(pins)
    return list(dict.fromkeys(hosts + owners))
