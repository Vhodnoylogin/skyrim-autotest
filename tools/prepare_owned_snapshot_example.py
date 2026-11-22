"""Render an external ABI example configuration from a built observer DLL."""
import argparse
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
DLL = 'AutotestExampleObserver.dll'
EXTENSION = 'example.owned-snapshot'
VERSION = '1.0.0'


def write_json(path, value):
    data = (json.dumps(value, indent=2) + '\n').encode('utf-8')
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def prepare(dll, output, edition):
    dll = dll.resolve(strict=True)
    output = output.resolve()
    if dll.name.casefold() != DLL.casefold() or not dll.is_file():
        raise ValueError(f'Select the compiled {DLL}')
    if output.is_relative_to(ROOT) or any((path / '.git').exists() for path in (output, *output.parents)):
        raise ValueError('Example output must be outside Git and the distribution')
    with dll.open('rb') as image:
        if image.read(2) != b'MZ':
            raise ValueError('Example provider must be a Windows DLL')
        image.seek(0)
        dll_hash = hashlib.file_digest(image, 'sha256').hexdigest()
    source = (ROOT / 'native' / 'examples' / 'OwnedSnapshotExample.cpp').read_text(encoding='utf-8')
    descriptor_text, = re.findall(r'R"json\((.*?)\)json"', source, re.DOTALL)
    schema = json.loads(descriptor_text)['inputSchema']
    result_types = {'player.formId': 'string', 'player.loaded3D': 'boolean',
                    'player.position': 'number[]', 'units': 'string'}
    manifest = {'abiVersion': 1, 'id': EXTENSION, 'version': VERSION, 'editions': [edition],
                'exports': {'player': {'kind': 'devbench-inspect', 'provider': schema['properties']['kind']['const'],
                                       'providerVersion': VERSION, 'providerModule': {'basename': DLL, 'sha256': dll_hash},
                                       'inputSchema': schema, 'inputs': [], 'responseContract': 'owned-snapshot-v2',
                                       'resultTypes': result_types}}}
    assertions = [{'path': 'result.player.formId', 'equals': '0x00000014'},
                  {'path': 'result.player.loaded3D', 'equals': True},
                  {'path': 'result.units', 'equals': 'skyrim_engine_units'},
                  *({'path': f'result.player.position.{axis}', 'type': 'number'} for axis in range(3))]
    scenario = {'schemaVersion': 1, 'name': 'Independent native player observation',
                'cell': 'QASmoke', 'startMode': 'new-game', 'steps': [
                    {'name': name, 'tool': 'test-extension', 'timeout': 20, 'assert': assertions,
                     'args': {'extension': EXTENSION, 'version': VERSION, 'operation': 'player', 'request': {}}}
                    for name in ('Observe the player', 'Observe the player again')]}
    fragment = {'game_edition': edition, 'test_extensions': [], 'staged_plugins': [
        {'source': str(dll), 'destination': 'SKSE/Plugins/' + DLL, 'sha256': dll_hash}]}
    if edition == 'se':
        fragment['se_new_game_ui'] = True
    output.mkdir(parents=True, exist_ok=False)
    manifest_path = output / 'example.manifest.json'
    manifest_hash = write_json(manifest_path, manifest)
    fragment['test_extensions'].append({'path': str(manifest_path), 'sha256': manifest_hash})
    write_json(output / 'example.scenario.json', scenario)
    write_json(output / 'example.config-fragment.json', fragment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New directory outside Git')
    parser.add_argument('--edition', choices=('se', 'vr'), default='se')
    args = parser.parse_args()
    try:
        prepare(args.dll, args.output, args.edition)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
