"""Read-only acceptance of one exact full-cycle executor run archive."""

import argparse
import hashlib
from importlib.resources import files
import json
from pathlib import Path, PureWindowsPath
import re
import stat

from . import executor_sources
from .restart_budget import digest
from .scenarios import json_equal


_FULL = {'se': 'se-full-cycle.scenario.json', 'vr': 'vr-full-cycle.scenario.json'}
_RUN_ID = re.compile(r'[0-9]{8}-[0-9]{6}-[0-9a-f]{6}\Z')
_ARTIFACT_LIMIT = 64 * 1024 * 1024
_STAGES = ['initialization', 'setup', 'launch', 'readiness', 'qualification', 'scenario', 'evidence', 'cleanup']
_PROOF_ERRORS = (AttributeError, IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError)


def packaged_scenario(edition, *, direct_vive=False):
    value = json.loads(files('skyrim_autotest').joinpath('examples', _FULL[edition]).read_bytes())
    if direct_vive:
        if edition != 'vr':
            raise ValueError('Direct Vive Activate requires the VR full-cycle scenario')
        value.update(pickupBindingMode='direct-vive-primary', recordPickupInput=True)
    return value


def canonical_scenario(edition, scenario):
    if edition not in _FULL:
        return False
    expected = packaged_scenario(edition)
    if digest(scenario) == digest(expected):
        return True
    if edition == 'vr':
        return digest(scenario) == digest(packaged_scenario(edition, direct_vive=True))
    return False


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _entries(path, *, directory=False):
    """Do not follow external paths, links or Windows junctions from an archive."""
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        expected = stat.S_ISDIR if item != path or directory else stat.S_ISREG
        _require(expected(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
                 'Archived qualification path is not a regular unlinked entry')
    return info


def _bytes(path):
    info = _entries(path)
    _require(info.st_size <= _ARTIFACT_LIMIT, 'Archived qualification artifact exceeds 64 MiB')
    with path.open('rb') as stream:
        raw = stream.read(_ARTIFACT_LIMIT + 1)
    _require(len(raw) == info.st_size, 'Archived qualification artifact changed while reading')
    return raw


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _same(left, right):
    return digest(left) == digest(right)


def _source_proof(directory, state):
    package = Path(__file__).parent
    source = state.get('executorHashes')
    executor_sources.require_current(package, source, 'Run requires the exact executor build that produced its archive')
    return _archived_source_proof(directory, source)


def _archived_source_proof(directory, source):
    _require(type(source) is dict and len(source) <= 512
             and {'runner.py', 'se_motion.py', 'scenario_evidence.py'} <= source.keys(),
             'Run lacks its archived executor source catalogue')
    for name, expected in source.items():
        _require(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*\.(py|h|json)', name)
                 and type(expected) is str and re.fullmatch(r'[0-9a-f]{64}', expected),
                 'Invalid archived executor source pin')
        _require(_sha(_bytes(directory / 'executor-source' / name)) == expected,
                 'An archived executor source file differs from the run pin')
    return {'files': len(source), 'catalogueSha256': digest(source)}


def archived_evidence_marker(directory, state, producer, state_key, constant, version):
    """Check that a durable evidence version matches its pinned producer."""
    recorded = state.get(state_key)
    current = type(recorded) is int and recorded == version
    if state_key in state and not current:
        raise ValueError('Unknown archived evidence version: ' + state_key)
    if 'executorHashes' in state:
        expected = state['executorHashes'].get(producer)
        if expected is None:
            raise ValueError('Run lacks an archived producer source pin: ' + producer)
        source = _bytes(Path(directory) / 'executor-source' / producer)
        if _sha(source) != expected:
            raise ValueError('Archived producer source differs from the run pin: ' + producer)
        marker = f'{constant} = {version}'.encode('ascii')
        if (marker in source.splitlines()) != current:
            raise ValueError('Archived evidence version differs from its producer: ' + producer)
    return current


def _lifecycle(state, result, review, edition):
    game = state['game']
    own = [row['identity'] for row in state['owned'] if row.get('role') == 'game']
    kind = 'SkyrimSE.exe' if edition == 'se' else 'SkyrimVR.exe'
    executable = PureWindowsPath(game['path'])
    profile = state['testProfileName']
    if state.get('reusableProfile'):
        owned_profile = (type(profile) is str and re.fullmatch(r'Autotest-Reuse-[0-9a-f]{20}', profile)
                         and state['reusableProfile'].get('name') == profile)
    else:
        owned_profile = profile == 'Autotest-' + state['id']
    _require(own == [game] and executable.is_absolute() and executable.name.casefold() == kind.casefold()
             and all(type(game.get(key)) is int and game[key] > 0 for key in ('pid', 'birth'))
             and bool(owned_profile) and not state.get('gameRestartHistory')
             and type(state.get('ownedGameRestartCount', 0)) is int and not state.get('ownedGameRestartCount', 0),
             'Full qualification requires one exact owned Skyrim process and disposable profile')
    stages = state['executionStages']
    _require([row['name'] for row in stages] == _STAGES and all(
        row.get('status') == 'completed' and type(row.get('startedAt')) in (int, float)
        and type(row.get('finishedAt')) in (int, float)
        and 0 < row['startedAt'] <= row['finishedAt'] < 2**53 for row in stages)
        and all(a['finishedAt'] <= b['startedAt'] for a, b in zip(stages, stages[1:])),
        'The full initialization-to-cleanup stage sequence is incomplete or inconsistent')
    outcomes = result['outcomes']
    _require(state.get('done') is True and result.get('result') == state.get('result') == 'passed'
             and result.get('scenarioResult') == state.get('scenarioResult') == 'passed'
             and review.get('result') == review.get('scenarioResult') == 'passed'
             and outcomes['runId'] == state['id'] and outcomes['subject']['verdict'] == 'passed'
             and _same(outcomes, review.get('outcomes'))
             and _same(stages, result.get('executionStages')) and _same(state['checks'], result.get('checks'))
             and not state.get('manualRecovery') and not state.get('guardianRecovery'),
             'The retained subject, executor or recovery result is incomplete')
    return {'profile': profile, 'game': {'pid': game['pid'], 'birth': game['birth']}, 'stages': _STAGES}


def _launch(state, edition):
    from .editions import TARGETS
    from .launch_lineage import _candidate, _inventory, _operation_record_id
    game = state['game']
    lineage = state['launchLineage']
    certificate = lineage['certificate']
    startup = state['devbenchStartup']
    samples = startup['healthSamples']
    dispatch = state['seSkseDispatch' if edition == 'se' else 'vrSkseDispatch']
    correlation = dispatch['correlation']
    operation = lineage['operation']
    _require(lineage.get('runId') == state['id'] and lineage.get('status') == 'admitted'
             and certificate.get('noRestartOrReplay') is True and certificate['proof']['game'] == game
             and certificate['finalNative']['game'] == game and certificate['initialNative']['game'] == game
             and certificate['context'] == lineage['context']
             and lineage['context']['profile'] == state['testProfileName']
             and dispatch.get('outcome') in ('response-observed', 'operation-readback')
             and correlation['callerRunId'] == operation['callerRunId'] == state['id']
             and correlation['operationId'] == operation['operationId']
             and _operation_record_id(operation['operationRecordId'], lineage['context']['serverBootId'])
             and type(dispatch['at']) in (float, int) and 0 < dispatch['at'] < 2**53
             and dispatch['at'] == startup['launch']['at'] == lineage['intent']['at'],
             'The owned Bridge launch, retained loader and Skyrim child are not bound')
    for retained, native in (('firstRetainedProcs', 'initialNative'), ('finalRetainedProcs', 'finalNative')):
        _require(_candidate(lineage, certificate[retained]) == certificate['proof'],
                 'The retained Bridge process registry does not support the child certificate')
        observation = certificate[native]
        _inventory(observation['rows'], certificate['proof'], observation['game'], observation['parent'],
                   TARGETS[edition]['executable'])
    _require(len(samples) == 2 and all(
        row.get('ok') is True and row.get('vr') is (edition == 'vr')
        and row.get('exe') == TARGETS[edition]['executable'] and row.get('pid') == game['pid']
        and type(row.get('port')) is int and row['port'] == state['port'] == startup['runtimeFile']['port']
        and type(row.get('frame')) is int and row['frame'] >= 0 for row in samples)
        and samples[0]['frame'] < samples[1]['frame'], 'Fresh DevBench process and frames are unverified')
    if edition == 'se':
        menu = state['seStartupAdmission']
        _require(menu.get('completed') is True and menu.get('game') == game,
                 'Owned SE Main Menu admission is missing')
    else:
        proof = dispatch['dispatchRoomProof']
        records = proof['records']
        _require(type(records) is list and len(records) == 3 and all(type(x) is str and x for x in records),
                 'Native Room Setup log records are missing')
        room = proof['identities']['steamvr_room_setup.exe']
        monitor = proof['identities']['vrmonitor.exe']
        owned = [row['identity'] for row in state['owned'] if row.get('role') == 'vr']
        initial = state['vrStartupAdmission']
        _require(proof.get('calibrationState') == 201 and proof.get('pendingDisconnect') is not True
                 and _sha('\n'.join(records).encode('utf-8')) == proof['recordSha256'] == dispatch['dispatchRoomProofSha256']
                 and room['pid'] == proof['roomPid'] and monitor['pid'] == proof['vrmonitorPid']
                 and PureWindowsPath(room['path']) == PureWindowsPath(proof['roomPath'])
                 and set(proof['identities']) == {'steamvr_room_setup.exe', 'vrmonitor.exe', 'vrserver.exe', 'vrcompositor.exe'}
                 and proof['identities'] == initial['proof']['identities']
                 and all(owned.count(identity) == 1 for identity in proof['identities'].values())
                 and initial['armedAt'] <= proof['connectedAt'] <= dispatch['dispatchRoomObservedAt']
                 and dispatch['at'] <= dispatch['dispatchRoomObservedAt'] <= initial['originalDeadline'],
                 'The exact SteamVR Room Setup proof does not precede SKSE dispatch')
    return {'dispatch': dispatch['outcome'], 'frames': [row['frame'] for row in samples]}


def _world(state, scenario, edition):
    from .bootstrap import new_game_transition
    from .owned_saves import lifecycle
    from .readiness_state import gameplay_ready
    transition = state['initialWorldTransition']
    events = transition['events']
    new = state['newGameStarted']
    fresh = new['events']
    names = [lifecycle(e) for e in events if lifecycle(e) in ('newGame', 'preLoadGame', 'postLoadGame')]
    _require(transition['completed'] is True and transition['mode'] == 'new-game'
             and transition['beforeGame'] == transition['afterGame'] == state['game']
             and transition['worldGeneration'] == 1 and (names == ['newGame'] or edition == 'vr' and not names)
             and new['saveLoaded'] is False and new['consoleBootstrap'] is False
             and fresh and all(e in events for e in fresh)
             and gameplay_ready(transition['scene'], transition['menus'], scenario['cell']),
             'The initial fresh game transition and playable test world are unverified')
    _require(new_game_transition(
        [e for e in fresh if e['topic'] == 'menu' and e.get('data') == {'name': 'Main Menu', 'opening': False}],
        [e for e in fresh if e['topic'] == 'menu' and e.get('data') == {'name': 'Loading Menu', 'opening': True}],
        [e for e in fresh if e['topic'] == 'scene.cellLoaded'], new['initialScene']),
        'Native New Game lacks the actual menu, loading and initial cell observations')
    if edition == 'vr':
        grip = state['probeFixtureTransition']
        _require(grip['completed'] is True and grip['worldGeneration'] == 2 and grip['mode'] == 'cell'
                 and grip['beforeGame'] == grip['afterGame'] == state['game']
                 and gameplay_ready(grip['scene'], grip['menus'], 'QASmoke')
                 and grip['scene']['cell']['formId'] == '0x00032AE7'
                 and any(e.get('topic') == 'scene.cellLoaded' and e.get('data', {}).get('cell') == 'QASmoke'
                         for e in grip['events'])
                 and not any(lifecycle(e) in ('newGame', 'preLoadGame', 'postLoadGame') for e in grip['events']),
                 'The separate playable VR grip fixture is unverified')
    return {'initialCell': scenario['cell'], 'epochs': state['ownedWorldGeneration']}


def _shutdown(directory, state, result, edition):
    from .exit_projection import terminal_exit_observation
    from .game_shutdown import vr_exit, window_close_receipt
    outcome = result['outcomes']['game']
    if edition == 'se':
        quit_intent = state['gracefulGameExit']
        termination = terminal_exit_observation(state['gameProcessObservations'], state['game'])
        controlled = (quit_intent['game'] == state['game'] and quit_intent['command'] == 'window-close'
                      and quit_intent['requestAttempted'] is True and quit_intent['observedGone'] is True
                      and window_close_receipt(quit_intent.get('windowClose'))
                      and not state.get('forcedGameStop') and termination and termination['exitCode'] == 0)
    else:
        termination = vr_exit(state)
        controlled = (termination is not None and termination['kind'] == 'normal_close'
                      and json_equal(termination, state.get('gameTermination'))
                      and json_equal(termination, result.get('gameTermination')))
    _require(controlled and outcome['status'] == 'normal_close' and not outcome['faultEvidence'],
             'An acknowledged controlled exit with an exact retained OS exit code is missing')
    checkpoint = state['finalCollectionCheckpoint']
    _require(state.get('restored') is True and result.get('restored') is True
             and state.get('collectionComplete') is True and result.get('collectionComplete') is True
             and checkpoint.get('collectionComplete') is True and not checkpoint.get('collectionErrors')
             and not state.get('restoreErrors') and not result.get('restoreErrors')
             and result['outcomes']['restoration'] == 'restored', 'Collection or profile restoration is incomplete')
    evidence = directory / 'evidence'
    manifest = _bytes(evidence / 'manifest.json')
    _require(_sha(manifest) == checkpoint['manifestSha256'], 'The final evidence manifest changed')
    rows = json.loads(manifest)
    _require(type(rows) is list and 0 < len(rows) <= 1024, 'No collected native artifacts')
    names = set()
    for row in rows:
        name = row['name']
        _require(type(name) is str and name and name not in ('.', '..') and name.casefold() not in names
                 and PureWindowsPath(name).name == name and Path(name).name == name and ':' not in name,
                 'Unsafe or duplicate collected artifact path')
        names.add(name.casefold())
        raw = _bytes(evidence / name)
        _require(type(row['bytes']) is int and len(raw) == row['bytes'] and _sha(raw) == row['sha256'],
                 'A collected native artifact differs from the manifest')
    kinds = {row['kind'] for row in rows}
    _require('skse-log' in kinds and (edition == 'se' or 'steamvr-log' in kinds),
             'Native game or SteamVR logs are missing')
    return {'exitCode': 0, 'restore': 'restored', 'collectionSha256': _sha(manifest), 'artifacts': len(rows)}


def _inventory_movie_admission(state, result):
    from .inventory_movie import policy, validate

    pin = policy(state['configuration']['inventory_movie'])['sha256']
    evidence = state['inventoryEquipmentCapability']
    _require(_same(evidence, result.get('inventoryEquipmentCapability')) and evidence.get('stage') == 'before-scenario'
             and evidence.get('outcome') == 'schema-compatible' and evidence['game'] == state['game']
             and evidence['runId'] == state['id'] and evidence['port'] == state['port']
             and evidence['worldGeneration'] == state['initialWorldTransition']['worldGeneration'],
             'Missing same-world Inventory movie admission before actions')
    raw = evidence['assetObservation']
    checked = validate(raw, pin)
    _require(checked['open'] is False and raw.get('worldPaused') is False and _same(checked, evidence.get('inventoryMovie')),
             'Original Inventory movie admission does not describe the closed UI')
    return checked


def verify(directory, edition):
    directory = Path(directory).absolute()
    output = {'schemaVersion': 1, 'edition': edition, 'qualification': 'not-qualified', 'checks': []}

    def check(name, fn):
        try:
            payload = fn()
        except _PROOF_ERRORS as error:
            output['checks'].append({'name': name, 'status': 'unverified', 'reason': str(error)})
        else:
            output['checks'].append({'name': name, 'status': 'verified', 'evidence': payload})
            return payload
        return None

    def intake():
        _entries(directory, directory=True)
        raw_state = _bytes(directory / 'state.json')
        state = json.loads(raw_state)
        result = json.loads(_bytes(directory / 'result.json'))
        review = json.loads(_bytes(directory / 'run-review.json'))
        raw = _bytes(directory / 'scenario.json')
        scenario = json.loads(raw.decode('utf-8-sig'))
        run_id = state['id']
        _require(edition in _FULL and type(run_id) is str and _RUN_ID.fullmatch(run_id)
                 and run_id == result.get('id') == review.get('runId')
                 and state.get('gameEdition') == state['configuration'].get('game_edition') == review.get('gameEdition') == edition
                 and _sha(raw) == state.get('scenarioHash') and _same(state.get('scenario'), scenario)
                 and canonical_scenario(edition, scenario), 'Archived identity or exact packaged full-cycle scenario does not match')
        return state, result, review, scenario, _sha(raw), _sha(raw_state)

    try:
        state, result, review, scenario, scenario_hash, state_hash = intake()
    except _PROOF_ERRORS as error:
        output['checks'].append({'name': 'archive', 'status': 'unverified', 'reason': str(error)})
        return output
    output.update(runId=state['id'], scenarioSha256=scenario_hash)
    from . import qualification_modules, qualification_saves, qualification_steps, run_inputs
    check('executor-build', lambda: _source_proof(directory, state))
    if 'dispatchInputs' in state or 'dispatchInputs' in result:
        check('dispatch-inputs', lambda: run_inputs.verify_record(state, result))
    check('run-lifecycle', lambda: _lifecycle(state, result, review, edition))
    check('owned-launch', lambda: _launch(state, edition))
    if state['configuration'].get('vfs_pins'):
        from .vfs_compare import verify_sample

        def check_vfs():
            sample, _ = verify_sample(directory, 0)
            _require(sample['stateSha256'] == state_hash and 'lineage' in sample['sourceLines'],
                     'Original VFS proof does not match the qualified launch state and lineage')
            return sample

        check('prelaunch-vfs', check_vfs)
    playable = check('playable-world', lambda: _world(state, scenario, edition))
    modules = check('loaded-modules', lambda: qualification_modules.verify(directory, state, edition))
    inventory = check('inventory-movie-admission', lambda: _inventory_movie_admission(state, result)) if edition == 'se' else None
    saves = check('owned-and-original-saves', lambda: qualification_saves.verify(directory, state, result))
    check('declared-gameplay', lambda: qualification_steps.verify(directory, scenario, state['id'],
                                                               scenario_sha256=scenario_hash, inventory_movie=inventory,
                                                               qualification_state=state, modules=modules,
                                                               saves=saves if playable is not None else None))
    if edition == 'vr':
        from .qualification_vr import verify as verify_physical
        check('vr-physical-gameplay', lambda: verify_physical(directory, state, scenario, modules=modules))
    check('shutdown-and-restoration', lambda: _shutdown(directory, state, result, edition))
    if all(row['status'] == 'verified' for row in output['checks']):
        output['qualification'] = 'verified'
    return output


def main(args):
    parser = argparse.ArgumentParser(prog='skyrim-autotest qualify-run')
    parser.add_argument('--edition', required=True, choices=('se', 'vr'))
    parser.add_argument('--run-directory', type=Path, required=True)
    options = parser.parse_args(args)
    output = verify(options.run_directory, options.edition)
    print(json.dumps(output, indent=2))
    return 0 if output['qualification'] == 'verified' else 2
