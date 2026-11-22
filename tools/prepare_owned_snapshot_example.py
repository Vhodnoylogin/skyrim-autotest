"""Render pinned ABI test inputs from a built example or SE locomotion DLL."""
import argparse
import hashlib
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
DLL = 'AutotestExampleObserver.dll'
EXTENSION = 'example.owned-snapshot'
LOCOMOTION_DLL = 'AutotestSELocomotionObserver.dll'
LOCOMOTION_EXTENSION = 'autotest.se-locomotion'
VERSION = '1.0.0'


def write_json(path, value):
    data = (json.dumps(value, indent=2) + '\n').encode('utf-8')
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def locomotion_inputs():
    sampling = {'samples': 8, 'intervalSeconds': .5}
    types = {'protocol': 'string', 'edition': 'string', 'runtimeVersion': 'string', 'units': 'string',
             'player.formId': 'string', 'player.baseFormId': 'string', 'player.loaded3D': 'boolean',
             'player.runtimeHandle': 'integer', 'player.position': 'number[]',
             'cell.formId': 'string', 'cell.worldspaceFormId': 'string',
             'locomotion.swimming': 'boolean', 'locomotion.moving': 'boolean',
             'ui.paused': 'boolean', 'ui.blockingMenu': 'boolean', 'ui.freezeTime': 'boolean'}
    asserted = [{'path': 'result.complete', 'equals': True},
                {'path': 'result.count', 'equals': sampling['samples']}]
    for index in range(sampling['samples']):
        prefix = f'result.samples.{index}.result.'
        asserted.extend({'path': prefix + key, 'equals': value} for key, value in {
            'protocol': 'player-locomotion/1', 'edition': 'se', 'runtimeVersion': '1.7.104.0',
            'units': 'skyrim_engine_units', 'player.formId': '0x00000014',
            'player.baseFormId': '0x00000007', 'player.loaded3D': True}.items())
        asserted.append({'path': prefix + 'player.runtimeHandle', 'min': 1})
        asserted.extend({'path': prefix + f'player.position.{axis}', 'type': 'number'} for axis in range(3))
    steps = [{'name': 'Collect one bounded locomotion observation window', 'tool': 'test-extension',
              'timeout': 20, 'assert': asserted,
              'args': {'extension': LOCOMOTION_EXTENSION, 'version': VERSION, 'operation': 'player',
                       'request': {}, 'sampling': sampling}}]
    return types, steps


def prepare(dll, output, edition, *, locomotion=False, cell='QASmoke'):
    if locomotion and edition != 'se':
        raise ValueError('The locomotion provider requires Skyrim SE 1.7.104.0')
    if not re.fullmatch(r'[A-Za-z0-9_]+', cell) or cell.casefold() == 'vrplayroom01':
        raise ValueError('Select a safe gameplay cell editor ID')
    basename, identifier, stem = (LOCOMOTION_DLL, LOCOMOTION_EXTENSION, 'locomotion') if locomotion else (DLL, EXTENSION, 'example')
    source_file = (ROOT / 'native/observation/SELocomotionObserver.cpp' if locomotion
                   else ROOT / 'native/examples/OwnedSnapshotExample.cpp')
    dll = dll.resolve(strict=True)
    output = output.resolve()
    if dll.name.casefold() != basename.casefold() or not dll.is_file():
        raise ValueError(f'Select the compiled {basename}')
    if output.is_relative_to(ROOT) or any((path / '.git').exists() for path in (output, *output.parents)):
        raise ValueError('Example output must be outside Git and the distribution')
    with dll.open('rb') as image:
        if image.read(2) != b'MZ':
            raise ValueError('Example provider must be a Windows DLL')
        image.seek(0)
        dll_hash = hashlib.file_digest(image, 'sha256').hexdigest()
    source = source_file.read_text(encoding='utf-8')
    descriptor_text, = re.findall(r'R"json\((.*?)\)json"', source, re.DOTALL)
    schema = json.loads(descriptor_text)['inputSchema']
    if locomotion:
        result_types, steps = locomotion_inputs()
        name = 'SE player locomotion observer self-test'
    else:
        name = 'Independent native player observation'
        result_types = {'player.formId': 'string', 'player.loaded3D': 'boolean',
                        'player.position': 'number[]', 'units': 'string'}
        assertions = [{'path': 'result.player.formId', 'equals': '0x00000014'},
                      {'path': 'result.player.loaded3D', 'equals': True},
                      {'path': 'result.units', 'equals': 'skyrim_engine_units'},
                      *({'path': f'result.player.position.{axis}', 'type': 'number'} for axis in range(3))]
        steps = [{'name': label, 'tool': 'test-extension', 'timeout': 20, 'assert': assertions,
                  'args': {'extension': identifier, 'version': VERSION, 'operation': 'player', 'request': {}}}
                 for label in ('Observe the player', 'Observe the player again')]
    manifest = {'abiVersion': 1, 'id': identifier, 'version': VERSION, 'editions': [edition],
                'exports': {'player': {'kind': 'devbench-inspect', 'provider': schema['properties']['kind']['const'],
                                       'providerVersion': VERSION, 'providerModule': {'basename': basename, 'sha256': dll_hash},
                                       'inputSchema': schema, 'inputs': [], 'responseContract': 'owned-snapshot-v2',
                                       'resultTypes': result_types}}}
    scenario = {'schemaVersion': 1, 'name': name, 'cell': cell, 'startMode': 'new-game', 'steps': steps}
    fragment = {'game_edition': edition, 'test_extensions': [], 'staged_plugins': [
        {'source': str(dll), 'destination': 'SKSE/Plugins/' + basename, 'sha256': dll_hash}]}
    if edition == 'se':
        fragment['se_new_game_ui'] = True
    output.mkdir(parents=True, exist_ok=False)
    manifest_path = output / (stem + '.manifest.json')
    manifest_hash = write_json(manifest_path, manifest)
    fragment['test_extensions'].append({'path': str(manifest_path), 'sha256': manifest_hash})
    write_json(output / (stem + '.scenario.json'), scenario)
    write_json(output / (stem + '.config-fragment.json'), fragment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New directory outside Git')
    parser.add_argument('--edition', choices=('se', 'vr'), default='se')
    parser.add_argument('--locomotion', action='store_true', help='Prepare the exact SE locomotion read and sample window')
    parser.add_argument('--cell', default='QASmoke', help='Gameplay cell editor ID for the self-test')
    args = parser.parse_args()
    try:
        prepare(args.dll, args.output, args.edition, locomotion=args.locomotion, cell=args.cell)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
