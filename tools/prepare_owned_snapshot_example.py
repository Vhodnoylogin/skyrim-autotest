"""Render pinned ABI test inputs from a built snapshot, timing or locomotion provider."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re


ROOT = Path(__file__).resolve().parents[1]
DLL = 'AutotestExampleObserver.dll'
EXTENSION = 'example.owned-snapshot'
LOCOMOTION_DLL = 'AutotestSELocomotionObserver.dll'
LOCOMOTION_EXTENSION = 'autotest.se-locomotion'
TIMED_DLL = 'AutotestTimedActionExample.dll'
TIMED_EXTENSION = 'example.owned-timed-action'
TIMED_SCRIPT = 'AutotestTimedExample'
TIMED_BASE = '0x00013475'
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


def timing_inputs(schema, dll_hash):
    binding = {'id': 'example.start-timed-alpha', 'script': TIMED_SCRIPT, 'function': 'StartPulse',
               'scope': 'global', 'params': ['actor', 'string'], 'returnType': 'bool', 'effect': 'mutate',
               'actorSelf': False, 'actorArgs': [0], 'raceArgs': [], 'completion': 'native-return'}
    exports = {
        'spawn': {'kind': 'fixture-npc'},
        'measure': {'kind': 'devbench-inspect', 'provider': schema['properties']['kind']['const'],
                    'providerVersion': VERSION, 'providerModule': {'basename': TIMED_DLL, 'sha256': dll_hash},
                    'inputSchema': schema, 'inputs': ['targetFormId', 'operationNonce'],
                    'responseContract': 'owned-snapshot-v2', 'resultTypes': {
                        'actor.reference': 'string', 'actor.base': 'string', 'actor.runtimeHandle': 'integer',
                        'actor.alpha': 'number', 'timing': 'object', 'timing.status': 'string'}},
        'start': {'kind': 'native-binding', 'binding': binding,
                  'requiredModules': [{'basename': TIMED_DLL.lower(), 'sha256': dll_hash}]},
    }

    def step(name, operation, request, timeout=20, **outcome):
        return {'name': name, 'tool': 'test-extension', 'timeout': timeout, 'args': {
            'extension': TIMED_EXTENSION, 'version': VERSION, 'operation': operation, 'request': request}, **outcome}

    tag = 'TimedAlphaNpc'
    steps = [
        step('Create one disposable QASmoke NPC', 'spawn', {
            'tag': tag, 'base': TIMED_BASE, 'forwardGameUnits': 80, 'rightGameUnits': 0}, observe=True),
        step('Read the original actor alpha', 'measure', {},
             **{'assert': [{'path': 'result.actor.alpha', 'equals': 1.0}]}),
        step('Start the provider-owned alpha pulse once', 'start', {'args': [{'fixtureTag': tag}, None]}, observe=True),
        step('Verify the native apply and reset edges and restored actor alpha', 'measure', {}, timeout=14),
    ]
    steps[3]['args'].update(effectWitness={
        'fixtureTag': tag, 'referenceInput': 'targetFormId',
        'paths': {'reference': 'actor.reference', 'base': 'actor.base', 'runtimeHandle': 'actor.runtimeHandle',
                  'value': 'actor.alpha'},
        'producerTiming': {'schemaVersion': 1, 'nonceArgument': 1, 'nonceInput': 'operationNonce', 'resultPath': 'timing'},
    }, sampling={'samples': 4, 'intervalSeconds': .2, 'until': {
        'identityPaths': ['actor.runtimeHandle'], 'consecutiveSamples': 1,
        'assert': [{'path': 'timing.status', 'equals': 'completed'}],
    }})
    steps[3]['assert'] = [{'path': 'result.convergence.status', 'equals': 'matched'},
                          {'path': 'evidence.effectWitness.afterValue', 'equals': 1.0},
                          {'path': 'evidence.effectWitness.producerTiming.durationNs', 'min': 120_000_000}]
    policy = {'nativeBindings': {'schemaVersion': 1, 'fixtureActorBases': [TIMED_BASE],
                                 'allowedRaceForms': [], 'bindings': [binding]}}
    return exports, steps, policy


def _pinned_binary(path, basename, magic, label):
    path = path.resolve(strict=True)
    if path.name.casefold() != basename.casefold() or not path.is_file():
        raise ValueError(f'Select the compiled {basename}')
    with path.open('rb') as stream:
        if stream.read(len(magic)) != magic:
            raise ValueError(label)
        stream.seek(0)
        return path, hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(dll, output, edition, *, locomotion=False, cell='QASmoke', timing=False, pex=None, overwrite=None):
    if locomotion and edition != 'se':
        raise ValueError('The locomotion provider requires Skyrim SE 1.7.104.0')
    if not re.fullmatch(r'[A-Za-z0-9_]+', cell) or cell.casefold() == 'vrplayroom01':
        raise ValueError('Select a safe gameplay cell editor ID')
    if timing:
        if cell != 'QASmoke' or locomotion or pex is None or overwrite is None:
            raise ValueError('Timed example requires QASmoke, the compiled PEX and the operator overwrite directory')
        backing = PureWindowsPath(overwrite)
        if not backing.is_absolute() or '..' in backing.parts:
            raise ValueError('Timed example requires an absolute Windows overwrite directory')
        pex, pex_hash = _pinned_binary(pex, TIMED_SCRIPT + '.pex', bytes.fromhex('FA57C0DE'),
                                       'Timed example script must be a Skyrim PEX')
        basename, identifier, stem = TIMED_DLL, TIMED_EXTENSION, 'timing'
        source_file = ROOT / 'native/examples/OwnedTimedActionExample.cpp'
    elif pex is not None or overwrite is not None:
        raise ValueError('The PEX and overwrite directory are only used with the timed example')
    elif locomotion:
        basename, identifier, stem = LOCOMOTION_DLL, LOCOMOTION_EXTENSION, 'locomotion'
        source_file = ROOT / 'native/observation/SELocomotionObserver.cpp'
    else:
        basename, identifier, stem = DLL, EXTENSION, 'example'
        source_file = ROOT / 'native/examples/OwnedSnapshotExample.cpp'
    dll, dll_hash = _pinned_binary(dll, basename, b'MZ', 'Example provider must be a Windows DLL')
    output = output.resolve()
    if output.is_relative_to(ROOT) or any((path / '.git').exists() for path in (output, *output.parents)):
        raise ValueError('Example output must be outside Git and the distribution')
    source = source_file.read_text(encoding='utf-8')
    descriptor_text, = re.findall(r'R"json\((.*?)\)json"', source, re.DOTALL)
    schema = json.loads(descriptor_text)['inputSchema']
    if timing:
        exports, steps, policy = timing_inputs(schema, dll_hash)
        name = 'Independent native timed actor alpha example'
    elif locomotion:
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
    if not timing:
        exports = {'player': {'kind': 'devbench-inspect', 'provider': schema['properties']['kind']['const'],
                              'providerVersion': VERSION, 'providerModule': {'basename': basename, 'sha256': dll_hash},
                              'inputSchema': schema, 'inputs': [], 'responseContract': 'owned-snapshot-v2',
                              'resultTypes': result_types}}
    manifest = {'abiVersion': 1, 'id': identifier, 'version': VERSION, 'editions': [edition], 'exports': exports}
    scenario = {'schemaVersion': 1, 'name': name, 'cell': cell, 'startMode': 'new-game', 'steps': steps}
    fragment = {'game_edition': edition, 'test_extensions': [], 'staged_plugins': [
        {'source': str(dll), 'destination': 'SKSE/Plugins/' + basename, 'sha256': dll_hash}]}
    if edition == 'se':
        fragment['se_new_game_ui'] = True
    if timing:
        destination = 'Scripts/' + TIMED_SCRIPT + '.pex'
        fragment['staged_plugins'].append({'source': str(pex), 'destination': destination, 'sha256': pex_hash})
        fragment['vfs_pins'] = [{'path': destination, 'real': str(backing / destination), 'sha256': pex_hash}]
        fragment['native_session'] = policy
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
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--locomotion', action='store_true', help='Prepare the exact SE locomotion read and sample window')
    modes.add_argument('--timing', action='store_true', help='Prepare the bounded disposable actor alpha pulse')
    parser.add_argument('--pex', type=Path, help='Compiled timed example Papyrus script')
    parser.add_argument('--overwrite', help='Exact Windows overwrite directory for the timed PEX VFS pin')
    parser.add_argument('--cell', default='QASmoke', help='Gameplay cell editor ID for the self-test')
    args = parser.parse_args()
    try:
        prepare(args.dll, args.output, args.edition, locomotion=args.locomotion, cell=args.cell,
                timing=args.timing, pex=args.pex, overwrite=args.overwrite)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
