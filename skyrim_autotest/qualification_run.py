"""Read-only acceptance of one exact full-cycle executor run archive."""

import argparse
import copy
import hashlib
from importlib.resources import files
import json
from pathlib import Path, PureWindowsPath
import re
import stat

from . import executor_sources, qualification_timing
from .restart_budget import digest
from .scenarios import json_equal


_FULL = {'se': 'se-full-cycle.scenario.json', 'vr': 'vr-full-cycle.scenario.json'}
_RUN_ID = re.compile(r'[0-9]{8}-[0-9]{6}-[0-9a-f]{6}\Z')
_ARTIFACT_LIMIT = 64 * 1024 * 1024
_STAGES = ['initialization', 'setup', 'launch', 'readiness', 'qualification', 'scenario', 'evidence', 'cleanup']
_PROOF_ERRORS = (AttributeError, IndexError, KeyError, OSError, RuntimeError, TypeError, ValueError)


def packaged_scenario(edition, *, direct_vive=False, timed=False, standard_se=False):
    if standard_se and (edition != 'se' or not timed):
        raise ValueError('Standard SE qualification requires the timed SE scenario')
    value = json.loads(files('skyrim_autotest').joinpath('examples', _FULL[edition]).read_bytes())
    if direct_vive:
        if edition != 'vr':
            raise ValueError('Direct Vive Activate requires the VR full-cycle scenario')
        value.update(pickupBindingMode='direct-vive-primary', recordPickupInput=True)
    if timed:
        section = 'postSteps' if edition == 'vr' else 'steps'
        value[section].extend(qualification_timing.steps())
    if standard_se:
        steps = value['steps']
        for step in steps:
            request = step['args'].get('request', {})
            if request.get('action') == 'look-at-fixture' and request.get('referenceTag') == 'cycle-target':
                request['aimPolicy'] = 'level-east-v1'
            elif request.get('action') == 'attack' and request.get('actorTag') == 'cycle-target':
                request.update(durationSeconds=.1, aimPolicy='level-east-v1')
        combat = next(i for i, step in enumerate(steps)
                      if step['args'].get('request', {}).get('action') == 'create-combat-fixture')
        steps.insert(combat, {
            'name': 'Prepare the verified level combat lane after ordinary movement',
            'tool': 'platform', 'timeout': 24,
            'args': {'operation': 'object.perform', 'request': {
                'domain': 'se-gameplay', 'action': 'prepare-combat-lane'}},
            'assert': [{'path': 'lane.prepared', 'equals': True}],
        })
        steps.append(copy.deepcopy(qualification_timing.SE_SHUTDOWN_ANCHOR))
    return value


def standard_se_scenario(scenario):
    return json_equal(scenario, packaged_scenario('se', timed=True, standard_se=True))


def canonical_scenario(edition, scenario):
    if edition not in _FULL:
        return False
    timed = qualification_timing.span(scenario) is not None
    expected = packaged_scenario(edition, timed=timed)
    if digest(scenario) == digest(expected):
        return True
    if edition == 'vr':
        return digest(scenario) == digest(packaged_scenario(edition, direct_vive=True, timed=timed))
    return timed and standard_se_scenario(scenario)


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


def _vr_marker_rows(directory):
    from .qualification_steps import _artifact, _decode, _JOURNAL_LIMIT, _JSON_LIMIT

    path = Path(directory) / 'steps.jsonl'
    _entries(path)
    phase = completion = None
    rows = []
    with _artifact(path, _JOURNAL_LIMIT) as stream:
        line_number = 0
        while line := stream.readline(_JSON_LIMIT + 1):
            line_number += 1
            _require(len(line) <= _JSON_LIMIT and line.endswith(b'\n'),
                     'VR marker journal contains a partial or oversized row')
            row = _decode(line)
            if row.get('kind') == 'phase' and row.get('name') == 'probe-fixture-destination':
                _require(phase is None, 'VR marker journal repeats its transfer phase')
                phase = line_number
            elif row.get('kind') == 'probe-fixture-world-completed':
                _require(phase is not None and completion is None,
                         'VR marker journal lacks one ordered fixture completion')
                completion = (line_number, row['transition'])
            elif phase is not None and completion is None:
                rows.append((line_number, row))
    _require(completion is not None, 'VR marker fixture completion is absent from the original journal')
    return phase, rows, completion


def _vr_marker_one(rows, kind, reason):
    matches = [(line, row) for line, row in rows if row.get('kind') == kind]
    _require(len(matches) == 1, reason)
    return matches[0]


def _vr_marker_call(row, script, function):
    args = row.get('args', {})
    return (row.get('kind') in ('tool', 'tool-error') and row.get('tool') == 'papyrus'
            and args.get('action') == 'call' and str(args.get('script', '')).casefold() == script.casefold()
            and str(args.get('function', '')).casefold() == function.casefold())


def _vr_marker_reply(row, expected, port, returned_type):
    args, result = row.get('args', {}), row.get('result', {})
    timeout = args.get('timeoutMs')
    _require(row.get('kind') == 'tool' and row.get('port') == port
             and type(timeout) is int and 1 <= timeout <= 6000
             and json_equal({key: value for key, value in args.items() if key != 'timeoutMs'}, expected)
             and result.get('called') is True and 'returned' in result
             and str(result.get('returnedType', '')).casefold() == returned_type
             and not result.get('isError') and not result.get('error'),
             'VR marker original typed call or return differs: ' + expected['function'])
    return result['returned']


def _vr_marker_observations(rows, ref, port):
    request = {'kind': 'world_observer', 'refs': [ref]}
    return [(line, row['result']) for line, row in rows
            if row.get('kind') == 'tool' and row.get('tool') == 'inspect'
            and json_equal(row.get('args'), request) and row.get('port') == port]


def _vr_marker_arrival(rows, proof, *, move_line, intent_line, verified_line, port, event_line):
    from .actor_domain import anchor_result
    from .fixture_actors import PLAYER
    from .fixture_anchor import CELL, POSITION
    from .readiness_state import gameplay_ready
    from .vr_grip_fixture import _near

    observations = _vr_marker_observations(rows, PLAYER['reference'], port)
    source = [(line, raw) for line, raw in observations if line < intent_line
              and raw.get('sampleId') == proof['sourceSampleId']
              and raw.get('producerMonotonicNs') == proof['sourceProducerMonotonicNs']]
    _require(len(source) == 1, 'VR marker source Player sample lacks one original World Observer reply')
    source_line, source_raw = source[0]
    identity, actor, _ = anchor_result(source_raw, PLAYER['reference'])
    _require(json_equal(identity, proof['playerIncarnation']) and actor['loaded3D'] is True
             and actor.get('baseForm') == PLAYER['base'] and actor.get('cellForm') == proof['sourceScene']['cell']['formId']
             and type(proof.get('sourceSampleId')) is int and type(source_raw['sampleId']) is int
             and source_raw['sampleId'] > 0 and type(proof.get('sourceProducerMonotonicNs')) is int
             and type(source_raw['producerMonotonicNs']) is int and source_raw['producerMonotonicNs'] > 0,
             'VR marker source Player does not bind the loaded starting incarnation')
    samples = proof.get('samples')
    _require(type(samples) is list and len(samples) == 2,
             'VR marker requires two original arrival observations')
    sample_id, tick = source_raw['sampleId'], source_raw['producerMonotonicNs']
    previous_line, position = max(move_line, event_line), None
    locations = []
    for item in samples:
        raw = item['sample']
        matches = [line for line, reply in observations if move_line < line < verified_line and json_equal(reply, raw)]
        _require(len(matches) == 1 and previous_line < matches[0],
                 'VR marker arrival sample lacks one ordered original World Observer reply')
        line = matches[0]
        identity, actor, _ = anchor_result(raw, PLAYER['reference'])
        _require(json_equal(identity, proof['playerIncarnation']) and _same(actor, item['actor'])
                 and actor['loaded3D'] is True and actor.get('baseForm') == PLAYER['base']
                 and actor.get('cellForm') == CELL and _near(actor.get('position'), POSITION, 4)
                 and raw.get('phase') == 'skse_main_thread_task' and raw.get('space') == 'world'
                 and raw.get('units') == 'skyrim_engine_units' and type(raw.get('sampleId')) is int
                 and type(raw.get('producerMonotonicNs')) is int and type(item.get('sampleId')) is int
                 and type(item.get('producerMonotonicNs')) is int and raw['sampleId'] == item['sampleId'] > sample_id
                 and raw['producerMonotonicNs'] == item['producerMonotonicNs'] > tick
                 and (position is None or raw['producerMonotonicNs'] - tick >= 200_000_000
                      and _near(actor['position'], position, 1)),
                 'VR marker arrival lacks fresh stable Player placement in the bound incarnation')
        ready_rows = [(entry_line, row) for entry_line, row in rows if previous_line < entry_line < line
                      and row.get('kind') == 'tool' and row.get('port') == port]
        scene_line, scene = next(((entry_line, row['result']) for entry_line, row in reversed(ready_rows)
                                  if row.get('tool') == 'inspect' and row.get('args') == {'kind': 'scene'}), (0, None))
        menu_line, menus = next(((entry_line, row['result']) for entry_line, row in reversed(ready_rows)
                                if row.get('tool') == 'menu' and row.get('args', {}).get('action') == 'list'), (0, None))
        _require(scene_line < menu_line and gameplay_ready(scene, menus, 'QASmoke')
                 and scene['cell'].get('formId') == CELL,
                 'VR marker arrival lacks original playable QASmoke scene and menu readings')
        locations.append(line)
        previous_line, sample_id, tick = line, raw['sampleId'], raw['producerMonotonicNs']
        position = actor['position']
    return source_line, locations, scene, menus


def _vr_marker_transfer(directory, state, grip, scenario):
    from . import inventory_events
    from .actor_domain import anchor_result, form, returned_form
    from .fixture_actors import PLAYER
    from .fixture_anchor import CELL, TARGET, TARGET_POSITION, TRANSITION_RECIPE
    from .vr_grip_fixture import OFFSET, _near

    proof, game, port = grip['nativeMarker'], state['game'], state['port']
    cell_request = grip['cellRequest']
    cursor, request_cursor = grip['cursorBefore'], cell_request['cursorBefore']
    _require(state['configuration'].get('vr_grip_fixture_transition') == TRANSITION_RECIPE
             and type(port) is int and 1 <= port <= 65535 and proof.get('route') == TRANSITION_RECIPE
             and proof.get('runId') == state['id'] and _same(proof.get('game'), game)
             and type(proof.get('worldGenerationBefore')) is int and proof['worldGenerationBefore'] == 1
             and proof.get('status') == 'verified' and proof.get('dispatchAttempted') is True
             and proof.get('dispatchReturned') is True and json_equal(proof.get('offsetGameUnits'), list(OFFSET))
             and scenario.get('cell') != 'QASmoke' and not scenario.get('fixture')
             and scenario.get('startMode') == 'new-game' and cell_request.get('cell') == 'QASmoke'
             and type(cursor) is int and type(request_cursor) is int and 0 <= cursor <= request_cursor
             and _same(grip['fromWorld'], {'transitionKey': 'initialWorldTransition', 'worldGeneration': 1,
                                           'cursor': cursor})
             and proof['sourceScene']['cell'] == state['initialWorldTransition']['scene']['cell'],
             'VR marker transfer does not bind the requested route and owned world')
    phase, rows, (completion_line, completion) = _vr_marker_rows(directory)
    intent_line, intent = _vr_marker_one(rows, 'vr-grip-marker-intent', 'Expected one original VR marker intent')
    verified_line, verified = _vr_marker_one(rows, 'vr-grip-marker-verified', 'Expected one original VR marker verdict')
    _require(intent_line < verified_line and _same(verified.get('receipt'), proof)
             and _same(intent.get('receipt'), {**proof, 'status': 'intent', 'dispatchAttempted': False,
                                               'dispatchReturned': False, 'samples': []})
             and type(grip.get('cursor')) is int and type(completion.get('cursor')) is int
             and completion['cursor'] <= grip['cursor']
             and _same(completion, {**grip, 'cursor': completion['cursor']}),
             'VR marker durable intent, verdict or completion differs from the original journal')
    moves = [(line, row) for line, row in rows if _vr_marker_call(row, 'ObjectReference', 'MoveTo')]
    _require(len(moves) == 1 and intent_line < moves[0][0] < verified_line
             and not any(row.get('kind') in ('tool', 'tool-error') and (row.get('tool') == 'console'
                         or any(_vr_marker_call(row, 'ObjectReference', name) for name in ('SetAngle', 'SetPosition')))
                         for _, row in rows),
             'VR marker needs exactly one original MoveTo and no console or pose fallback')
    move_line, move = moves[0]
    target = proof['target']
    ref = form(target['reference'])
    _require(target['reference'] == ref and all(target.get(key) == value for key, value in TARGET.items())
             and int(ref, 16) >> 24 < 0xFE and int(ref, 16) & 0xFFFFFF == int(TARGET['localId'], 16),
             'VR marker target does not identify the expected stock full-plugin reference')
    _require(_vr_marker_reply(move, {'action': 'call', 'script': 'ObjectReference', 'function': 'MoveTo',
                                   'self': {'form': PLAYER['reference']}, 'args': [{'form': ref}, *OFFSET, False]},
                              port, 'none') is None, 'VR marker MoveTo did not return native None')
    resolvers = [(line, row) for line, row in rows if line < intent_line
                 and _vr_marker_call(row, 'Game', 'GetFormFromFile') and
                 json_equal(row.get('args', {}).get('args'), [int(TARGET['localId'], 16), TARGET['plugin']])]
    _require(len(resolvers) == 1, 'Expected one original typed VR stock marker resolution')
    resolve_line, resolve = resolvers[0]
    _require(returned_form(_vr_marker_reply(resolve, {'action': 'call', 'script': 'Game',
                'function': 'GetFormFromFile', 'args': [int(TARGET['localId'], 16), TARGET['plugin']]},
                port, 'form')) == ref, 'VR marker resolver returned a different reference')
    markers = [(line, raw) for line, raw in _vr_marker_observations(rows, ref, port) if resolve_line < line < intent_line]
    _require(markers, 'The resolved VR marker lacks an original World Observer reply')
    marker_line, marker_raw = markers[-1]
    incarnation, actor, _ = anchor_result(marker_raw, ref)
    identity = actor['identity']
    _require(_same(incarnation, target['incarnation']) and actor.get('baseForm') == '0x0000003B'
             and actor.get('cellForm') == CELL and str(identity.get('sourcePlugin', '')).casefold() == TARGET['plugin'].casefold()
             and form(identity['localFormId']) == '0x0002A1B9' and _near(actor.get('position'), TARGET_POSITION, .01)
             and _same(actor['position'], target['position'])
             and all(incarnation[key] == proof['playerIncarnation'][key] for key in ('sessionId', 'loadGeneration')),
             'VR marker stock identity, native position or observation epoch differs')
    envelopes = [(line, row) for line, row in rows if row.get('kind') == inventory_events.ENVELOPE
                 and row.get('transitionKey') == 'probeFixtureTransition']
    _require(envelopes and all(row.get('runId') == state['id'] and type(row.get('port')) is int and row['port'] == port
                             and row.get('loadOrdinal') is None and row.get('restartOrdinal') is None
                             for _, row in envelopes), 'VR marker native lifecycle belongs to another run or port')
    anchor = {'cursor': cursor, 'game': game, 'generation': 1}
    inventory_events._window(envelopes, (phase, anchor), (intent_line, {'cursor': request_cursor}))
    _, end_cursor, events = inventory_events._window(envelopes, (phase, anchor), (completion_line, completion))
    _require(_same(events, grip['events']) and envelopes[-1][1]['envelope']['headSeq'] == end_cursor
             and any(line < intent_line and row['envelope']['headSeq'] == request_cursor for line, row in envelopes),
             'VR marker lifecycle head or exact original cursor events are unreconciled')
    destinations = [(line, event['seq']) for line, row in envelopes if move_line < line < verified_line
                    for event in row['envelope']['events'] if event['seq'] > request_cursor
                    and event.get('topic') == 'scene.cellLoaded' and event.get('data', {}).get('cell') == 'QASmoke'
                    and type(event['data'].get('formID')) is int and event['data']['formID'] == int(CELL, 16)
                    and event['data'].get('interior') is True]
    _require(destinations, 'VR marker lacks a fresh original QASmoke interior cell event after MoveTo')
    event_line, destination_seq = destinations[0]
    source_line, samples, scene, menus = _vr_marker_arrival(rows, proof, move_line=move_line,
        intent_line=intent_line, verified_line=verified_line, port=port, event_line=event_line)
    _require(resolve_line < source_line < marker_line and _same(scene, grip['scene']) and _same(menus, grip['menus']),
             'VR marker source, stock reference and completed gameplay evidence do not align')
    return {'route': TRANSITION_RECIPE, 'destinationEventSequence': destination_seq,
            'sourceLines': {'intent': intent_line, 'resolvedMarker': resolve_line, 'sourcePlayer': source_line,
                            'markerObserver': marker_line, 'move': move_line, 'destinationEvent': event_line,
                            'arrivalSamples': samples, 'verified': verified_line, 'completion': completion_line}}


def _world(state, scenario, edition, *, directory=None):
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
    world = {'initialCell': scenario['cell'], 'epochs': state['ownedWorldGeneration']}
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
        if state.get('configuration', {}).get('vr_grip_fixture_transition') is not None or 'nativeMarker' in grip:
            _require(directory is not None, 'VR marker transfer requires the original run archive')
            world['gripTransfer'] = _vr_marker_transfer(directory, state, grip, scenario)
    return world


def _shutdown(directory, state, result, edition, *, reviewed_se_main_menu=False):
    from .exit_projection import terminal_exit_observation
    from .game_shutdown import vr_exit, window_close_receipt
    outcome = result['outcomes']['game']
    menu = None
    if edition == 'se' and reviewed_se_main_menu:
        from .se_standard_shutdown import verify as verify_standard_menu

        termination = terminal_exit_observation(state['gameProcessObservations'], state['game'])
        menu = verify_standard_menu(directory, state, result, termination)
        controlled = True
    elif edition == 'se':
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
    return {'exitCode': 0, 'restore': 'restored', 'collectionSha256': _sha(manifest), 'artifacts': len(rows),
            **({'nativeMenu': menu} if menu is not None else {})}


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


def _timed_example(directory, state, scenario, timing, gameplay, saves, vfs):
    from . import effect_archive, qualification_modules

    _require(gameplay is not None and saves is not None and vfs is not None,
             'Timed example requires original gameplay, owned load and prelaunch VFS evidence')
    pins = qualification_timing.require_plan(state['configuration'], scenario, state['testExtensionPlan'])
    section, first, last = timing
    effect = effect_archive.verify(directory, section, last)
    _require(effect['status'] == 'verified', effect.get('reason', 'Timed example effect proof is incomplete'))
    witness = effect['effectWitness']
    native = witness['producerTiming']
    fixture = gameplay['timedFixture']
    checkpoint = saves['ownedCheckpoint']
    _require(effect['runId'] == vfs['runId'] == state['id']
             and effect['scenarioSha256'] == state['scenarioHash']
             and effect['journalSha256'] == gameplay['journal']['sha256'] == vfs['journalSha256']
             and json_equal(fixture['actor'], witness['actor'])
             and json_equal(fixture['game'], state['game'])
             and json_equal(fixture['worldGeneration'], checkpoint['afterGeneration'])
             and fixture['port'] == effect['devbenchEndpoint']['port'] == state['port']
             and fixture['manifestSha256'] == pins['manifestSha256']
             and fixture['section'] == section and fixture['index'] == first
             and fixture['returnedLine'] < effect['baselineNativeLine']
             and effect['lifecycle']['transitionKey'] == 'ownedLoadTransition'
             and json_equal(effect['readbackReceipt'], {key: gameplay['steps'][last][key] for key in
                                                       ('step', 'receiptId', 'receipt', 'response')})
             and type(native['durationNs']) is int and native['durationNs'] >= qualification_timing.DURATION_NS,
             'Timed example does not bind the same created actor, loaded world and original effect receipts')
    name = qualification_timing.TIMED_DLL.casefold()
    qualification_modules.require_image(name, pins['dllSha256'], effect['requiredModuleImages'][name], mapped_only=True)
    return {'section': section, 'creationIndex': first, 'readbackIndex': last,
            'artifactPins': pins, 'fixture': fixture, 'effect': effect}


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
    timing = qualification_timing.span(scenario)
    if timing is not None:
        output['variant'] = 'native-timed-example'
    from . import qualification_modules, qualification_saves, qualification_steps, run_inputs
    check('executor-build', lambda: _source_proof(directory, state))
    if any(key in state or key in result for key in ('dispatchInputs', 'qualificationProfileInputs')):
        check('dispatch-inputs', lambda: run_inputs.verify_record(state, result))
    check('run-lifecycle', lambda: _lifecycle(state, result, review, edition))
    def check_launch():
        from .qualification_devbench import verify as verify_devbench_release

        evidence = _launch(state, edition)
        evidence['devbenchRelease'] = verify_devbench_release(directory, state, edition)
        if edition == 'vr':
            from .runner import DRIVER_ZIP_HASH

            _require(state.get('qualificationDriverArchiveSha256') == DRIVER_ZIP_HASH,
                     'VR qualification lacks the verified stock driver archive pin')
            evidence['stockDriverArchiveSha256'] = DRIVER_ZIP_HASH
        if edition == 'vr' and state['configuration'].get('root_builder'):
            from .managed_profile_archive import verify_archive

            evidence['managedRootBuilderProfile'] = verify_archive(directory, state)
        return evidence

    launch = check('owned-launch', check_launch)
    vfs = None
    if state['configuration'].get('vfs_pins') or 'plugin_order_pins' in state['configuration']:
        from .vfs_compare import verify_sample

        def check_vfs():
            sample, _ = verify_sample(directory, 0)
            _require(sample['stateSha256'] == state_hash and 'lineage' in sample['sourceLines'],
                     'Original VFS proof does not match the qualified launch state and lineage')
            if launch is not None:
                for key in ('devbenchRelease', 'managedRootBuilderProfile'):
                    if key in launch:
                        _require(launch[key]['journalSha256'] == sample['journalSha256'],
                                 'Owned launch and prelaunch VFS evidence use different journal bytes')
            return sample

        vfs = check('prelaunch-vfs', check_vfs)
    playable = check('playable-world', lambda: _world(state, scenario, edition, directory=directory))
    modules = check('loaded-modules', lambda: qualification_modules.verify(directory, state, edition))
    inventory = check('inventory-movie-admission', lambda: _inventory_movie_admission(state, result)) if edition == 'se' else None
    saves = check('owned-and-original-saves', lambda: qualification_saves.verify(directory, state, result))
    gameplay = check('declared-gameplay', lambda: qualification_steps.verify(
        directory, scenario, state['id'], scenario_sha256=scenario_hash, inventory_movie=inventory,
        qualification_state=state, modules=modules, saves=saves if playable is not None else None))
    if timing is not None:
        check('native-timed-example', lambda: _timed_example(directory, state, scenario, timing, gameplay, saves, vfs))
    if edition == 'vr':
        from .qualification_vr import verify as verify_physical
        check('vr-physical-gameplay', lambda: verify_physical(directory, state, scenario, modules=modules))
    check('shutdown-and-restoration', lambda: _shutdown(
        directory, state, result, edition, reviewed_se_main_menu=edition == 'se' and standard_se_scenario(scenario)))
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
