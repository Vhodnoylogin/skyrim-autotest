"""Render pinned ABI test inputs from a built snapshot, timing or locomotion provider."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'common/src/main' if (ROOT / 'common/src/main').is_dir() else ROOT
SE_MAIN = ROOT / 'autotest/src/main' if MAIN != ROOT else ROOT
if not __package__:
    sys.path.insert(0, str(MAIN))

from skyrim_autotest.qualification_timing import TIMED_DLL, TIMED_EXTENSION, TIMED_SCRIPT, inputs as timing_inputs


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


def _pinned_binary(path, basename, magic, label):
    path = path.resolve(strict=True)
    if path.name.casefold() != basename.casefold() or not path.is_file():
        raise ValueError(f'Select the compiled {basename}')
    with path.open('rb') as stream:
        if stream.read(len(magic)) != magic:
            raise ValueError(label)
        stream.seek(0)
        return path, hashlib.file_digest(stream, 'sha256').hexdigest()


def prepare(dll, output, edition, *, locomotion=False, cell='QASmoke', timing=False, pex=None, overwrite=None,
            full_cycle=False, direct_vive=False, series=False, standard_se=False):
    if series and (timing or locomotion):
        raise ValueError('The standalone series uses the independent player observer')
    if full_cycle and not timing:
        raise ValueError('Full-cycle packet requires --timing')
    if direct_vive and (not full_cycle or edition != 'vr'):
        raise ValueError('Direct Vive Activate requires --timing --full-cycle --edition vr')
    if standard_se and (not full_cycle or edition != 'se'):
        raise ValueError('Standard SE qualification requires --timing --full-cycle --edition se')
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
        source_file = MAIN / 'native/examples/OwnedTimedActionExample.cpp'
    elif pex is not None or overwrite is not None:
        raise ValueError('The PEX and overwrite directory are only used with the timed example')
    elif locomotion:
        basename, identifier, stem = LOCOMOTION_DLL, LOCOMOTION_EXTENSION, 'locomotion'
        source_file = SE_MAIN / 'native/observation/SELocomotionObserver.cpp'
    else:
        basename, identifier, stem = DLL, EXTENSION, 'example'
        source_file = MAIN / 'native/examples/OwnedSnapshotExample.cpp'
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
        if series:
            name = 'Independent native player observation series'
            result_types['sample.phase'] = 'string'
            sample_count = 4
            sampling = {'samples': sample_count, 'intervalSeconds': .5,
                        'witness': {'identityPaths': ['player.formId'], 'requireEvidence': [
                            {'path': 'player.formId', 'equals': '0x00000014'},
                            {'path': 'player.loaded3D', 'equals': True},
                            {'path': 'units', 'equals': 'skyrim_engine_units'},
                            {'path': 'sample.phase', 'equals': 'skse_main_thread_task'}]}}
            step = steps[0]
            step['name'] = 'Observe the same loaded player in four main-thread samples'
            step['args']['sampling'] = sampling
            step['assert'] = [{'path': 'result.count', 'equals': sample_count},
                              {'path': 'result.complete', 'equals': True}]
            steps = [step]
    if not timing:
        exports = {'player': {'kind': 'devbench-inspect', 'provider': schema['properties']['kind']['const'],
                              'providerVersion': VERSION, 'providerModule': {'basename': basename, 'sha256': dll_hash},
                              'inputSchema': schema, 'inputs': [], 'responseContract': 'owned-snapshot-v2',
                              'resultTypes': result_types}}
    manifest = {'abiVersion': 1, 'id': identifier, 'version': VERSION, 'editions': [edition], 'exports': exports}
    scenario = {'schemaVersion': 1, 'name': name, 'cell': cell, 'startMode': 'new-game', 'steps': steps}
    if full_cycle:
        from skyrim_autotest.qualification_run import packaged_scenario

        scenario = packaged_scenario(edition, direct_vive=direct_vive, timed=True, standard_se=standard_se)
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
    scenario_stem = stem + '-full-cycle' if full_cycle else stem
    write_json(output / (scenario_stem + '.scenario.json'), scenario)
    write_json(output / (stem + '.config-fragment.json'), fragment)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dll', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New directory outside Git')
    parser.add_argument('--edition', choices=('se', 'vr'), default='se')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--locomotion', action='store_true', help='Prepare the exact SE locomotion read and sample window')
    modes.add_argument('--timing', action='store_true', help='Prepare the bounded disposable actor alpha pulse')
    modes.add_argument('--series', action='store_true', help='Prepare the standalone main-thread player observation series')
    parser.add_argument('--full-cycle', action='store_true', help='Prepare the packaged full cycle with the timed pulse after save/load')
    parser.add_argument('--direct-vive-primary', action='store_true', help='Use the direct Vive Activate full-cycle scenario')
    parser.add_argument('--standard-se', action='store_true', help='Use the SE level combat lane and guarded stock menu exit')
    parser.add_argument('--pex', type=Path, help='Compiled timed example Papyrus script')
    parser.add_argument('--overwrite', help='Exact Windows overwrite directory for the timed PEX VFS pin')
    parser.add_argument('--cell', default='QASmoke', help='Gameplay cell editor ID for the self-test')
    args = parser.parse_args()
    try:
        prepare(args.dll, args.output, args.edition, locomotion=args.locomotion, cell=args.cell,
                timing=args.timing, pex=args.pex, overwrite=args.overwrite,
                full_cycle=args.full_cycle, direct_vive=args.direct_vive_primary, series=args.series,
                standard_se=args.standard_se)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
