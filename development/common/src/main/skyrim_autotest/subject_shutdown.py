"""Check a completed run's shutdown crash for direct involvement of the tested mod."""
from argparse import ArgumentParser
import hashlib
import json
import math
import ntpath
import os
from pathlib import Path
import re
import stat
import struct

from . import mapped_images, minidump
from .exit_projection import first_exit_observation, terminal_exit_observation
from .game_shutdown import _observed_vr_menu_quit
from .semantic_companion import canonical_hash as digest
from .run_outcomes import project
from .windows_fault import _utc


def _archive_file(directory, name):
    path = directory / name
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError(f'Expected a regular archive file for {name}')
    with path.open('rb') as stream:
        raw = stream.read(16 * 1024**2 + 1)
    if len(raw) > 16 * 1024**2:
        raise ValueError(f'Archive {name} exceeds the read limit')
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f'Archive {name} is not a JSON object')
    return value, hashlib.sha256(raw).hexdigest()


def _admitted_images(state, result, game):
    admission = state.get('inspectDependencyAdmission')
    dependencies = (state.get('configuration') or {}).get('inspect_dependencies')
    if (not isinstance(admission, dict) or not isinstance(dependencies, dict)
            or admission != result.get('inspectDependencyAdmission')
            or type(state.get('inspectDependencyModuleEvidenceVersion')) is not int
            or state['inspectDependencyModuleEvidenceVersion'] != 1):
        return {}
    from .inspect_dependencies import bound
    dependencies = bound(state, dependencies)
    context = admission.get('context', {})
    images = admission.get('modules')
    if (not isinstance(context, dict) or not isinstance(images, dict)
            or context.get('game') != game or context.get('policySha256') != digest(dependencies)):
        return {}
    pins = {name.casefold(): sha for provider in dependencies.values() for name, sha in provider['modules'].items()}
    return {name: image for name, image in images.items()
            if isinstance(image, dict) and image.get('sha256') == pins.get(name)}


def _shutdown_interval(state, observations, game, first):
    if not first or first.get('phase') != 'stop-and-restore':
        raise ValueError('The first verified exit was not observed during shutdown')
    ended = _utc(first.get('firstExitObservedAtUtc'))
    confirmed_vr_quit = (first.get('stage') == 'graceful-game-exit-observed'
                         and _observed_vr_menu_quit(state, game))
    alive = [_utc(row.get('observedAtUtc')) for row in observations if isinstance(row, dict)
             and row.get('status') == 'running' and row.get('identity') == row.get('expectedIdentity') == game
             and (row.get('phase') == 'stop-and-restore'
                  or confirmed_vr_quit and row.get('stage') == 'before-cleanup')
             and row.get('identityVerified') is True and row.get('handleRetained') is True]
    if not ended or not alive or any(not when or when > ended for when in alive):
        raise ValueError('Missing or inconsistent retained-handle shutdown interval')
    return math.floor(max(alive).timestamp()), math.ceil(ended.timestamp())


def _default_dump(game):
    root = os.environ.get('LOCALAPPDATA')
    if not root:
        raise ValueError('No default Windows dump directory is available. Supply --dump.')
    return Path(root) / 'CrashDumps' / f'{ntpath.basename(game["path"])}.{game["pid"]}.dmp'


def review(directory, *, subject, modules, dump=None):
    state, state_hash = _archive_file(directory, 'state.json')
    result, result_hash = _archive_file(directory, 'result.json')
    run = state.get('id')
    if state.get('done') is not True or run != directory.name or result.get('id') != run:
        raise ValueError('Expected a completed archive with consistent run identity')
    if any(state.get(key) != result.get(key) for key in ('result', 'restored', 'collectionComplete')):
        raise ValueError('State and result disagree on the original outcome')
    game = state.get('game')
    observations = state.get('gameProcessObservations')
    terminal = terminal_exit_observation(observations, game)
    first = first_exit_observation(observations, game)
    outcomes = project(state, terminal, first, False)
    report = {'schemaVersion': 1, 'runId': run, 'subjectMod': subject, 'subjectModules': modules,
              'subjectOwnership': 'operator-declared',
              'subject': outcomes['subject'], 'nativeExit': outcomes['game'],
              'restoration': outcomes['restoration'], 'collection': outcomes['collection'],
              'originalResult': result.get('result'), 'stateSha256': state_hash, 'resultSha256': result_hash}
    if terminal and terminal['exitCode'] == 0:
        return report | {'status': 'no-shutdown-crash'}
    try:
        termination = state.get('gameTermination')
        if (not terminal or not isinstance(termination, dict) or termination != result.get('gameTermination')
                or termination.get('game') != game or termination.get('exitCode') != terminal['exitCode']
                or termination.get('identityVerified') is not True or termination.get('exitCodeAvailable') is not True
                or termination.get('kind') != 'abnormal_exit' or termination.get('forcedGameStop') is not False
                or game['birth'] < minidump.FILETIME_EPOCH or not ntpath.isabs(game['path'])
                or ntpath.basename(game['path']).casefold() not in {'skyrimse.exe', 'skyrimvr.exe'}):
            raise ValueError('No verified unforced native Skyrim exit')
        interval = _shutdown_interval(state, observations, game, first)
        dump_path = dump or _default_dump(game)
        report['dump'], fault = minidump.read_exception(dump_path, game, terminal['exitCode'], *interval)
        if fault:
            base, size, path, rva = fault
            name = ntpath.basename(path).casefold()
            image = _admitted_images(state, result, game).get(name) if name in modules else None
            if image is not None:
                mapped_images.require_image(name, modules[name], image)
                if (minidump.image_path(path) in {minidump.image_path(image['path']),
                                                    minidump.image_path(image['backing']['physicalPath'])}
                        and (base, size) == tuple(int(image['mapping'][key]) for key in ('base', 'size'))):
                    return report | {'status': 'fault-in-declared-subject-image',
                                     'fault': {'module': name, 'sha256': modules[name], 'rva': rva}}
        reason = 'The dump does not establish direct involvement of an admitted image of the tested mod'
    except (OSError, ValueError, KeyError, TypeError, AttributeError, struct.error) as error:
        reason = str(error)
    return report | {'status': 'undetermined', 'reason': reason}


def main(argv):
    parser = ArgumentParser(prog='skyrim-autotest review-shutdown', description=__doc__)
    parser.add_argument('--run-directory', type=Path, required=True)
    parser.add_argument('--subject-mod', required=True, help='Name of the mod under test')
    parser.add_argument('--subject-module', action='append', default=[], metavar='DLL=SHA256',
                        help='Subject-owned DLL and exact admitted disk hash. Repeat for multiple DLLs.')
    parser.add_argument('--dump', type=Path, help='Existing dump. Defaults to the owned Windows CrashDumps file.')
    options = parser.parse_args(argv)
    modules = {}
    for item in options.subject_module:
        name, _, sha = item.casefold().partition('=')
        if (not re.fullmatch(r'[a-z0-9][a-z0-9_. -]{0,251}\.dll', name)
                or not re.fullmatch(r'[0-9a-f]{64}', sha) or name in modules):
            parser.error('Supply each subject DLL once with its SHA-256')
        modules[name] = sha
    try:
        value = review(options.run_directory.resolve(), subject=options.subject_mod, modules=modules, dump=options.dump)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(json.dumps({'schemaVersion': 1, 'status': 'unavailable', 'reason': str(error)}, indent=2))
        return 2
    print(json.dumps(value, indent=2))
    return 0
