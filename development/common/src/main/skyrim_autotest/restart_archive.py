"""Verify the old-process closure and new listener binding for an owned restart."""
import hashlib
import math
import ntpath
import re

from . import launch_lineage, launch_receipts, owned_saves, restart_budget
from .world_events import WORLD_CHANGES
from .editions import TARGETS
from .qualification_run import _entries, _require
from .save_archive import _bridge_mapping, _kind, _lifecycle, _one, _restart_for_game, _tool
from .semantic_companion import json_equal


def _vfs_checks(scoped, state, dispatch, target, target_line, launch_line, expires_at):
    checked = [(line, row) for line, row in scoped if row['kind'] == 'skse-predispatch-vfs-verified']
    required = dispatch.get('prelaunchVfsRequired') is True
    config = state['configuration']
    _require(required or (not config.get('vfs_pins') and 'plugin_order_pins' not in config),
             'Archived replacement launch lacks the explicit VFS requirement')
    if not required and 'prelaunchVfs' not in dispatch and not checked:
        return {}

    from .launch_vfs import require_proof

    check_line, check = _one(checked, lambda _: True, 'predispatch Bridge VFS winner check')
    proof = dispatch.get('prelaunchVfs')
    _require(required and target_line is not None and target_line < check_line < launch_line
             and type(proof) is dict and all(json_equal(check.get(key), value) for key, value in proof.items()),
             'Archived predispatch Bridge VFS winner check differs from the replacement launch')
    try:
        require_proof(proof, state=state, target=target)
    except ValueError as error:
        raise ValueError('Archived predispatch Bridge VFS proof differs from its frozen launch plan') from error
    _require(dispatch['at'] <= proof['observedAt'] < expires_at,
             'Archived predispatch Bridge VFS observation is outside the replacement launch window')
    return {'prelaunchVfs': {'line': check_line, 'planSha256': proof['planSha256'],
                             'fileCount': len(proof['entries'])}}


def _game_version(state, dispatch, startup, game):
    """Check the post-reservation version proof without consulting the current installation."""
    lease = state.get('environmentLease', {})
    if 'game' not in lease and 'prelaunchGameVersion' not in dispatch and 'gameVersionProof' not in startup:
        return
    from . import bridge_readiness
    _require(state['configuration'].get('bridge_environment') and lease.get('game'),
             'Replacement game version has no native Bridge receipt')
    expected = bridge_readiness.game_target(state)
    observed = startup.get('gameVersionProof')
    _require(json_equal(dispatch.get('prelaunchGameVersion'), expected) and type(observed) is dict
             and bridge_readiness._version(observed.get('fileVersion')) == bridge_readiness._version(expected['preparedGameVersion'])
             and json_equal(observed, dict(expected, pid=game['pid'], birth=game['birth'], fileVersion=observed['fileVersion'])),
             'Replacement game version differs from the queued game, Bridge receipt or certified process')


def _bridge(scoped, state, history, before, game, stop, intent):
    reserved_line, reserved = _one(scoped, _kind('owned-game-restart-dispatch-reserved'), 'restart reservation')
    launch_line, launch = _one(scoped, _kind('owned-game-restart-launch'), 'replacement Bridge launch reply')
    record_line, recorded = _one(scoped, _kind('launch-lineage-recorded'), 'replacement loader record')
    admit_line, admitted = _one(scoped, _kind('launch-lineage-admitted'), 'replacement process certificate')
    exit_line, exit_call = _one(scoped, lambda row: _tool(row, 'console', action='exec', command='qqq'),
                                'source process exit request')
    lineage = history['launchLineage']
    ordinal = history['ordinal']
    prior = state['launchLineage'] if ordinal == 1 else state['gameRestartHistory'][ordinal - 2]['launchLineage']
    proof = lineage['certificate']['proof']
    dispatch = history['skseDispatch']
    correlation = dispatch['correlation']
    receipt = launch['result']
    context = lineage['context']
    boot = context['serverBootId']
    config = launch_lineage._configuration(state)
    reservation = {key: value for key, value in dispatch.items()
                   if key not in ('operationRecordId', 'prelaunchTarget', 'prelaunchVfs', 'prelaunchGameVersion')}
    _game_version(state, dispatch, history['devbenchStartup'], game)
    _require(stop < exit_line < reserved_line < launch_line < record_line < admit_line < intent
             and json_equal(exit_call['args'], {'action': 'exec', 'command': 'qqq'})
             and dispatch['outcome'] in ('response-observed', 'operation-readback')
             and json_equal(reserved['dispatch'], {**reservation, 'outcome': 'unknown'})
             and json_equal(reserved['plannedStep'], history['plannedStep'])
             and json_equal(reserved['beforeGame'], before)
             and ordinal == dispatch['ordinal'] == lineage['restartOrdinal']
             and reserved['previousLaunchKey'] == history['previousLaunchKey'] == lineage['previousLaunchKey'] == prior['key']
             and lineage['key'] != prior['key'] and lineage['status'] == 'admitted'
             and lineage['runId'] == prior['runId'] == correlation['callerRunId'] == state['id']
             and json_equal(lineage['configuration'], config) and json_equal(prior['configuration'], config)
             and json_equal(context, prior['context'])
             and json_equal(lineage['manager'], prior['manager']) and json_equal(lineage['manager'], correlation['manager'])
             and all(correlation[key] == context[key] for key in ('serverBootId', 'instanceId', 'profile'))
             and context['profile'] == config['profile'] and context['mo2Pid'] == lineage['manager']['pid']
             and history['startedAt'] <= dispatch['at'] < history['expiresAt']
             and dispatch['at'] == lineage['intent']['at'] and launch_lineage._path(lineage['intent']['directory']) == config['game']
             and json_equal(prior['certificate']['proof']['game'], before)
             and json_equal(recorded.get('context'), context) and json_equal(recorded.get('loader'), lineage['loader'])
             and recorded.get('key') == lineage['key'] and admitted.get('noLaunchReplay') is True
             and json_equal(admitted.get('proof'), proof) and json_equal(proof['game'], game),
             'Restart exit, dispatch reservation and replacement process journal do not agree')
    checked = [(line, row) for line, row in scoped if row['kind'] == 'skse-predispatch-bridge-verified']
    target_line, target = None, None
    if reservation.get('prelaunchTargetRequired') is True or 'prelaunchTarget' in dispatch or checked:
        target_line, check = _one(checked, lambda _: True, 'predispatch Bridge target check')
        target = dispatch.get('prelaunchTarget')
        _require(reserved_line < target_line < launch_line and isinstance(target, dict)
                 and all(json_equal(check.get(key), value) for key, value in target.items())
                 and target.get('context') == context and target.get('manager') == lineage['manager']
                 and target.get('operationId') == correlation['operationId'] and target.get('runId') == state['id']
                 and target.get('bridgePort') == config['bridgePort']
                 and type(target.get('observedAt')) in (float, int) and math.isfinite(target['observedAt'])
                 and dispatch['at'] <= target['observedAt'] < history['expiresAt']
                 and isinstance(target.get('bridgeVersion'), str) and bool(target['bridgeVersion'])
                 and target['bridgeVersion'] == context.get('bridgeVersion', target['bridgeVersion']),
                 'Archived predispatch Bridge target check differs from the replacement launch')
    vfs = _vfs_checks(scoped, state, dispatch, target, target_line, launch_line, history['expiresAt'])
    operation = lineage['operation']
    _require(operation == {key: receipt[key] for key in ('callerRunId', 'operationId', 'operationRecordId')}
             and all(operation[key] == correlation[key] for key in ('callerRunId', 'operationId'))
             and dispatch.get('operationRecordId', operation['operationRecordId']) == operation['operationRecordId']
             and launch_lineage._operation_record_id(operation['operationRecordId'], boot)
             and receipt.get('serverBootId') == boot and receipt.get('binary') == 'SKSE' and receipt.get('op') == 'run'
             and all(receipt.get(key) is True for key in ('started', 'applied', 'processHandleOwned')),
             'Replacement loader receipt did not acknowledge the original guarded Bridge operation')
    key, loader = launch_receipts._loader(receipt, correlation, operation['operationRecordId'], config)
    _require(key == lineage['key'] and launch_lineage._same(loader, lineage['loader']),
             'Replacement loader differs from the original Bridge handle')

    certificate = lineage['certificate']
    closed = history['previousClosed']
    exited = launch_lineage.closed_restart_origin(prior, {'serverBootId': boot, 'procs': [closed]})
    game_exit = exited['gameChildren'][0]['exitTime']
    _require(game_exit <= loader['birth'] <= game['birth'] <= proof['loaderExitTime']
             and exited['process']['exitTime'] <= loader['birth']
             and json_equal(certificate['context'], context) and certificate.get('noRestartOrReplay') is True,
             'Old process exit and replacement loader lifetimes do not agree')
    for prefix, native_key in (('first', 'initialNative'), ('final', 'finalNative')):
        retained = certificate[prefix + 'RetainedProcs']
        _, previous = launch_lineage._registry(retained, boot, prior['key'])
        retained_exit = launch_lineage.closed_restart_origin(prior, {'serverBootId': boot, 'procs': [previous]})
        _require(json_equal(launch_lineage._candidate(lineage, retained), proof)
                 and retained_exit['gameChildren'][0]['exitTime'] == game_exit,
                 'Retained Bridge replacement or old-process lifetime changed')
        native = certificate[native_key]
        launch_lineage._inventory(native['rows'], proof, native['game'], native['parent'],
                                  TARGETS[config['edition']]['executable'])
    return admit_line, {'stopLine': stop, 'dispatchReservationLine': reserved_line, 'bridgeReplyLine': launch_line,
                        'certificateLine': admit_line, 'operationId': operation['operationId'],
                        'oldGameExitFileTime': game_exit, 'loader': lineage['loader'], 'game': game, **vfs}


def _startup(scoped, state, history, baseline, admitted, target):
    line, startup = _one(scoped, _kind('devbench-startup-admitted'), 'replacement DevBench listener admission')
    evidence = history['devbenchStartup']
    samples = evidence['healthSamples']
    game, port, edition = baseline['game'], baseline['port'], state['gameEdition']
    _require(admitted < line < target and startup.get('gameplayReady') is False
             and startup.get('restartOrdinal') == history['ordinal']
             and json_equal(startup.get('game'), game) and json_equal(startup.get('port'), port)
             and json_equal(startup.get('evidence'), evidence)
             and json_equal(evidence['launch'], history['launchLineage']['intent'])
             and json_equal(evidence['runtimeFile']['port'], port)
             and type(port) is int and 0 < port <= 65535
             and type(samples) is list and len(samples) == 2
             and all(sample.get('ok') is True and json_equal(sample.get('pid'), game['pid'])
                     and json_equal(sample.get('port'), port) and sample.get('vr') is (edition == 'vr')
                     and sample.get('exe') == TARGETS[edition]['executable']
                     and type(sample.get('frame')) is int and 0 <= sample['frame'] for sample in samples)
             and samples[0]['frame'] < samples[1]['frame'],
             'Replacement listener evidence does not identify the certified game and advancing frame')
    return line


def _se_mapping(directory, state, scoped, history, baseline, record, start, end, events):
    menu, native = _one(scoped, _kind('se-native-startup-admitted'), 'replacement SE Main Menu admission')
    listener, fresh = _one(scoped, _kind('startup-ui-listener-baseline'), 'replacement SE listener cursor')
    native_lease = state['configuration'].get('bridge_environment')
    if native_lease:
        mapping, mapped = _bridge_mapping(state, scoped, baseline, listener, end)
    else:
        mapping, mapped = _one(scoped, _kind('owned-se-restart-save-mapping-verified'), 'replacement SE owned mapping')
    marker = baseline['mappingMarker']
    listed, row = _one([(line, row) for line, row in scoped if listener < line < mapping],
                      lambda row: _tool(row, 'game', action='list', filter=marker), 'SE native mapping listing')
    admission = history['seStartupAdmission']
    health = fresh['health']
    _require(start < menu < listener < listed < mapping < end and admission.get('completed') is True
             and json_equal(admission['game'], baseline['game']) and native.get('gameplayReady') is False
             and json_equal(native['cursor'], admission['cursor'])
             and health.get('ok') is True and json_equal(health.get('pid'), baseline['game']['pid'])
             and json_equal(fresh['cursor'], baseline['listenerCursor'])
             and 0 < admission['cursor'] <= baseline['listenerCursor'] <= baseline['cursor']
             and json_equal(mapped['game'], baseline['game']) and mapped['marker'] == marker
             and type(marker) is str and re.fullmatch(r'Autotest_Map_[0-9a-f]{32}', marker),
             'Replacement SE native Main Menu, listener or mapping proof differs from its restart')
    starting = [event for event in events if event['seq'] <= admission['cursor']]
    menus = [event['data'].get('opening') for event in starting if event['topic'] == 'menu'
             and event.get('data', {}).get('name') == 'Main Menu']
    end_menus = [event['data'].get('opening') for event in events if event['topic'] == 'menu'
                 and event.get('data', {}).get('name') == 'Main Menu']
    _require(any(owned_saves.lifecycle(event) == 'dataLoaded' for event in starting)
             and menus and menus[-1] is True and end_menus[-1] is True,
             'Original replacement SE stream lacks dataLoaded or an open Main Menu')
    if native_lease:
        return
    reply = row['result']
    owned_saves.save_listing(state, reply, marker, detail=True)
    _require(row['kind'] == 'tool' and json_equal(row['args'], {'action': 'list', 'filter': marker, 'limit': 2, 'detail': True})
             and ntpath.normcase(ntpath.normpath(reply['dir'])) == ntpath.normcase(ntpath.normpath(mapped['directory'])),
             'SE replacement did not list the exact owned mapping challenge')
    path = directory / 'test-profile' / 'saves' / (marker + '.ess')
    _require(_entries(path).st_size == record['files']['ess']['bytes'], 'SE replacement mapping fixture size differs')
    with path.open('rb') as stream:
        _require(hashlib.file_digest(stream, 'sha256').hexdigest() == record['files']['ess']['sha256'],
                 'SE replacement mapping fixture does not match the saved ESS')


def verify_restart(directory, state, rows, scoped, slot, guard, intent, transition, record):
    target, mark = _one(scoped, _kind('owned-restart-load-baseline'), 'replacement load event baseline')
    stop, stopped = _one(scoped, _kind('owned-game-restart-stop'), 'owned game restart stop')
    baseline, game, tag = transition['restartBaseline'], transition['afterGame'], transition['saveTag']
    before = transition['beforeGame']
    history = _restart_for_game(state, game)
    budget = restart_budget.verify(state)
    ordinal = baseline['restartOrdinal']
    _require(type(ordinal) is int and 1 <= ordinal <= len(state['gameRestartHistory']) <= budget['maximum']
             and json_equal(state.get('ownedGameRestartCount'), len(state['gameRestartHistory']))
             and json_equal(history, state['gameRestartHistory'][ordinal - 1]) and history['ordinal'] == ordinal
             and history.get('completed') is True and history.get('stage') == 'completed'
             and all(json_equal(value, slot['proof']['step']) for value in (history['plannedStep'], budget['slots'][ordinal - 1]))
             and json_equal(history['loadTransition'], transition) and json_equal(history['beforeGame'], before)
             and guard < stop < target < intent and json_equal(stopped.get('identity'), before)
             and mark.get('runId') == state['id'] and mark.get('saveTag') == tag
             and json_equal(baseline, mark['baseline']) and json_equal(baseline['game'], game)
             and json_equal(baseline['cursor'], transition['cursorBefore']),
             'Restart baseline or completed history does not belong to the declared slot and save')
    admitted, proof = _bridge(scoped, state, history, before, game, stop, intent)
    start = _startup(scoped, state, history, baseline, admitted, target)
    anchor = {**baseline, 'cursor': 0, 'worldGeneration': transition['beforeWorld']['worldGeneration']}
    _, events = _lifecycle(rows, scoped, anchor, tag, 'restart-baseline', start, target, baseline['cursor'],
                           state['id'], transition['ordinal'], ordinal)
    _require(not any(owned_saves.lifecycle(event) in WORLD_CHANGES for event in events),
             'Replacement process changed worlds before the designated owned load')
    if state['gameEdition'] == 'se':
        _se_mapping(directory, state, scoped, history, baseline, record, start, target, events)
    else:
        line, ready = _one(scoped, _kind('owned-game-restart-task-ready'), 'replacement VR task admission')
        if state['configuration'].get('bridge_environment'):
            _bridge_mapping(state, scoped, baseline, line, target)
        _require(start < line < target and baseline['listenerCursor'] == 0 and 'mappingMarker' not in baseline
                 and json_equal(ready.get('beforeGame'), before) and json_equal(ready.get('afterGame'), game)
                 and json_equal(ready.get('health'), history['devbenchStartup']['healthSamples'][-1]),
                 'VR replacement task endpoint differs from the original listener admission')
    return baseline, {'restart': {**proof, 'ordinal': ordinal, 'listenerLine': start,
                                  'baselineLine': target, 'replacementCursor': baseline['cursor']}}
