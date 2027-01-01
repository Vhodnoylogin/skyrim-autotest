"""Bind an owned Skyrim launch to its handle-certified, exited SKSE loader's child.

Bridge replies are observations, never permission to launch again. A dead PID,
matching executable path or responding DevBench endpoint alone grants no custody.
"""
import copy
from pathlib import PureWindowsPath
import re
import threading
import time

from .editions import TARGETS
from .numeric import finite


class Refused(RuntimeError):
    pass


GAMES = {'skyrimvr.exe', 'skyrimse.exe', 'sksevr_loader.exe', 'skse64_loader.exe'}
SENTINEL = {'pid': 0, 'parent': 0, 'name': '[System Process]'}


def _require(value, reason):
    if not value:
        raise Refused(reason)


def _path(value):
    _require(type(value) is str and value and '\0' not in value and PureWindowsPath(value).is_absolute(),
             'Absolute Windows path unavailable')
    return str(PureWindowsPath(value)).casefold()


def _identity(value):
    _require(type(value) is dict and set(value) == {'pid', 'birth', 'path'} and
             type(value['pid']) is int and 0 < value['pid'] < 2**32 and
             type(value['birth']) is int and 0 < value['birth'] < 2**64,
             'Exact process identity unavailable')
    return {'pid': value['pid'], 'birth': value['birth'], 'path': _path(value['path'])}


def _same(left, right):
    return _identity(left) == _identity(right)


def _process(value):
    _require(type(value) is dict, 'Retained process identity unavailable')
    identity = {'pid': value.get('pid'), 'birth': value.get('creationTime'), 'path': value.get('path')}
    _identity(identity)
    return identity


def require_dispatch_capabilities(session_reply):
    capabilities = session_reply.get('capabilities') if isinstance(session_reply, dict) else None
    _require(isinstance(capabilities, dict), 'Bridge must advertise retained launch evidence and guarded targets')
    targets = capabilities.get('expectedTargets')
    version = session_reply.get('bridgeVersion')
    _require(type(session_reply.get('protocolVersion')) is int and session_reply['protocolVersion'] == 1 and
             capabilities.get('launchOperationEvidence') is True and isinstance(targets, list) and
             all(field in targets for field in ('expectedServerBootId', 'expectedInstance', 'expectedProfile')) and
             isinstance(version, str) and version, 'Bridge must advertise retained launch evidence and guarded targets')
    return version


def _context(session_reply, ping, edition):
    _require(type(session_reply) is dict and type(ping) is dict, 'Bridge context unavailable')
    boot, instance = session_reply.get('serverBootId'), session_reply.get('instanceId')
    _require(type(boot) is str and 0 < len(boot) <= 128 and '\0' not in boot and
             type(instance) is str and 0 < len(instance) <= 256 and '\0' not in instance and
             type(session_reply.get('mo2Pid')) is int and 0 < session_reply['mo2Pid'] < 2**32 and
             ping.get('ok') is True and ping.get('game') == TARGETS[edition]['bridgeGame'] and
             type(ping.get('profile')) is str and ping['profile'] and '\0' not in ping['profile'],
             'Bridge boot/instance/selected profile unavailable')
    context = {'serverBootId': boot, 'instanceId': instance, 'mo2Pid': session_reply['mo2Pid'],
            'profilesPath': _path(session_reply.get('profilesPath')), 'profile': ping['profile'],
            'game': ping['game'], 'modsPath': _path(ping.get('modsPath'))}
    if edition == 'se':
        context['bridgeVersion'] = require_dispatch_capabilities(session_reply)
    return context


def _configuration(state):
    config = state.get('configuration', {})
    edition = config.get('game_edition')
    _require(edition in TARGETS and type(state.get('id')) is str and state['id'],
             'Owned Skyrim run with explicit edition required for loader binding')
    _require(type(state.get('testProfileName')) is str and state['testProfileName'], 'Owned test profile unavailable')
    result = {key: _path(config.get(key)) for key in ('mo2_exe', 'game', 'profiles', 'mods')}
    _require(type(config.get('bridge_port')) is int and 0 < config['bridge_port'] <= 65535,
             'Exact Bridge endpoint unavailable')
    result.update(edition=edition, bridgePort=config['bridge_port'], profile=state['testProfileName'])
    borrowed = state.get('borrowedMO2')
    if borrowed is not None:
        _require(edition == 'vr' and config.get('reuse_test_profile') is True,
                 'Borrowed MO2 requires the explicit VR reuse configuration')
        result.update(managerMode='borrowed', borrowedManager=_identity(borrowed))
    else:
        _require(config.get('reuse_test_profile') is not True, 'Configured borrowed MO2 identity unavailable')
        result['managerMode'] = 'owned'
    return result


def _intent(state, config):
    value = state.get('launchIntents', {}).get('game')
    _require(type(value) is dict and finite(value.get('at')) and value['at'] > 0 and
             _path(value.get('directory')) == config['game'], 'Original game launch intent unavailable')
    return copy.deepcopy(value)


def restart_origin(state, ordinal, before, bridge, *, native, cleanup=False):
    """Bind a declared warm restart to the immediately preceding certified game."""
    from .restart_budget import verify
    try:
        frozen = verify(state)
    except ValueError as error:
        raise Refused(str(error)) from error
    planned_step = state.get('gameRestartTransition', {}).get('plannedStep') if cleanup else state.get('activeScenarioStep')
    _require(type(ordinal) is int and 0 < ordinal <= frozen['maximum'] and
             planned_step == frozen['slots'][ordinal - 1],
             'Original Skyrim restart slot unavailable')
    original = state.get('launchLineage') or {}
    prior = original
    if ordinal > 1:
        history = state.get('gameRestartHistory', [])
        _require(len(history) >= ordinal - 1 and history[ordinal - 2].get('ordinal') == ordinal - 1 and
                 history[ordinal - 2].get('completed') is True, 'Previous Skyrim restart was not completed')
        prior = history[ordinal - 2].get('launchLineage') or {}
    _require(prior.get('status') == 'admitted' and prior.get('runId') == state.get('id') and
             prior.get('configuration') == _configuration(state) and
             _same(prior.get('certificate', {}).get('proof', {}).get('game'), before),
             'Preceding certified Skyrim game unavailable')
    manager = original.get('manager')
    context = _context(bridge['session'], bridge['ping'], prior['configuration']['edition'])
    _require(context == original.get('context') == prior.get('context') and
             _same(prior.get('manager'), manager) and native.identity(manager['pid']) == manager,
             'Restart Bridge boot, manager or test profile changed')
    return prior


def _scope(state, restart, cleanup=False):
    if cleanup:
        _require(state.get('phase') == 'stop-and-restore', 'Launch recovery is outside owned shutdown')
    if not restart:
        _require(state.get('ownedGameRestartCount', 0) == 0, 'Initial launch scope is no longer active')
        return state
    transition = state.get('gameRestartTransition') or {}
    ordinal = transition.get('ordinal')
    _require(type(ordinal) is int and ordinal > 0 and state.get('ownedGameRestartCount') == ordinal and
             transition.get('stage') == 'launching' and transition.get('completed') is False and
             (cleanup or (transition.get('launchPhase') == state.get('phase') and
                          transition.get('launchPhaseDeadline') == state.get('deadline'))), 'Restart launch scope changed')
    return transition


def recovery_uncertainty(state):
    """Fence cleanup until each correlated launch has exact child evidence."""
    restart = state.get('gameRestartTransition') or {}
    scopes = [(state.get('vrSkseDispatch'), state.get('launchLineage'), False, False),
              (state.get('seSkseDispatch'), state.get('launchLineage'), False, True),
              (restart.get('skseDispatch'), restart.get('launchLineage'), True, True)]
    for dispatch, lineage, warm, strict in scopes:
        if not isinstance(dispatch, dict) or dispatch.get('outcome') == 'not-sent':
            continue
        if dispatch.get('outcome') == 'bridge-refused-before-start' and strict and not warm:
            from . import launch_refusal
            if launch_refusal.valid(state, dispatch):
                continue
        recorded_loader = (isinstance(lineage, dict) and lineage.get('schemaVersion') == 1 and
                           lineage.get('runId') == state.get('id') and lineage.get('status') in ('recorded', 'admitted') and
                           isinstance(lineage.get('loader'), dict) and
                           any(row.get('role') == 'loader' and row.get('identity') == lineage['loader']
                               for row in state.get('owned', [])))
        ordinal = restart.get('ordinal')
        correlated = 'correlation' in dispatch
        if strict or correlated:
            recorded_loader = (recorded_loader and dispatch.get('outcome') in ('response-observed', 'operation-readback') and
                               dispatch.get('at') is not None and dispatch['at'] == lineage.get('intent', {}).get('at'))
        if correlated:
            recorded_loader = recorded_loader and matches_dispatch_operation(dispatch, lineage)
        if warm:
            recorded_loader = (recorded_loader and
                               type(ordinal) is int and ordinal > 0 and ordinal == state.get('ownedGameRestartCount') and
                               ordinal == dispatch.get('ordinal') == lineage.get('restartOrdinal') and
                               lineage.get('previousLaunchKey') and
                               lineage['previousLaunchKey'] == restart.get('previousLaunchKey'))
        pending_child = (recorded_loader and (correlated or lineage.get('receiptSource') == 'bridge-operation-status') and
                         lineage['status'] == 'recorded' and not lineage.get('closedProcessProof'))
        if not recorded_loader or pending_child:
            uncertainty = {'outcome': dispatch.get('outcome'), 'restorationDeferred': True}
            if pending_child:
                uncertainty['processBindingPending'] = True
            if warm:
                uncertainty['restartOrdinal'] = ordinal
            return uncertainty
    return None


def verify_context(state, bridge, manager, *, native):
    """Establish the exact MO2 target before a request can mutate it."""
    cfg = _configuration(state)
    _require(type(bridge) is dict and set(bridge) == {'session', 'ping'}, 'Explicit Bridge session/ping replies required')
    context = _context(bridge['session'], bridge['ping'], cfg['edition'])
    _require(context['profile'] == cfg['profile'] and context['modsPath'] == cfg['mods'] and
             context['profilesPath'] == cfg['profiles'] and context['mo2Pid'] == _identity(manager)['pid'] and
             _path(manager['path']) == cfg['mo2_exe'], 'Observed Bridge differs from the owned MO2 configuration')
    owned = [row['identity'] for row in state.get('owned', []) if row.get('role') == 'mo2']
    if cfg['managerMode'] == 'borrowed':
        expected = state.get('preflight', {}).get('bridgeSession', {})
        _require(not owned and _same(state['borrowedMO2'], manager) and
                 all(expected.get(key) == context[key] for key in ('serverBootId', 'instanceId', 'mo2Pid')) and
                 _path(expected.get('profilesPath')) == context['profilesPath'],
                 'Borrowed MO2 differs from its original Bridge instance')
    else:
        _require(len(owned) == 1 and _same(owned[0], manager), 'Original owned MO2 identity unavailable')
    _require(native.identity(manager['pid']) == manager,
             'Exact live owned MO2 identity unavailable')
    return cfg, context


def record(session, launch, bridge, manager, *, native, restart=False, cleanup=False):
    """Freeze one observed /run reply and {'session': ..., 'ping': ...} context."""
    state = session.state
    scope = _scope(state, restart, cleanup)
    _require('launchLineage' not in scope, 'Launch lineage cannot be recorded twice')
    cfg, context = verify_context(state, bridge, manager, native=native)
    intent = _intent(state, cfg)
    dispatch = scope.get('skseDispatch' if restart else cfg['edition'] + 'SkseDispatch') or {}
    if cfg['edition'] == 'se' and not restart:
        _require(dispatch.get('outcome') in ('response-observed', 'operation-readback') and dispatch.get('at') == intent['at'],
                 'SE loader receipt does not match its reserved dispatch')
    _require(type(launch) is dict and launch.get('started') is True and launch.get('applied') is True and
             launch.get('processHandleOwned') is True and launch.get('serverBootId') == context['serverBootId'],
             'Observed handle-backed launch reply unavailable')
    key = launch.get('key')
    _require(type(key) is str and re.fullmatch(re.escape(context['serverBootId']) + r':p[1-9][0-9]*', key),
             'Exact retained launch key unavailable')
    correlation = dispatch.get('correlation')
    if dispatch.get('prelaunchTargetRequired') is True or 'prelaunchTarget' in dispatch:
        target = dispatch.get('prelaunchTarget')
        _require(isinstance(target, dict) and correlation and
                 target.get('runId') == state['id'] and target.get('operationId') == correlation.get('operationId') and
                 target.get('bridgePort') == cfg['bridgePort'] and target.get('context') == context and
                 _same(target.get('manager'), manager), 'Loader receipt differs from prelaunch Bridge verification')
    if dispatch.get('prelaunchVfsRequired') is True or 'prelaunchVfs' in dispatch:
        from . import launch_vfs

        _require(isinstance(dispatch.get('prelaunchTarget'), dict), 'Loader receipt lacks the verified Bridge target')
        try:
            launch_vfs.require_proof(dispatch.get('prelaunchVfs'), state=state, target=dispatch['prelaunchTarget'])
        except (KeyError, ValueError) as error:
            raise Refused('Loader receipt lacks the approved VFS proof: ' + str(error)) from error
    if correlation:
        _require(dispatch.get('at') == intent['at'] and
                 all(launch.get(field) == correlation.get(field) for field in ('callerRunId', 'operationId')) and
                 correlation.get('callerRunId') == state['id'] and
                 _same(correlation.get('manager'), manager) and
                 all(correlation.get(field) == context[field] for field in ('serverBootId', 'instanceId', 'profile')) and
                 _operation_record_id(launch.get('operationRecordId'), context['serverBootId']),
                 'Loader receipt differs from reserved Bridge operation')
    if cleanup:
        _require(correlation and dispatch.get('outcome') == 'operation-readback',
                 'Shutdown may only recover the original correlated launch')
    if restart:
        prior = restart_origin(state, scope['ordinal'], scope['beforeGame'], bridge, native=native, cleanup=cleanup)
        previous_keys = [state['launchLineage']['key']]
        previous_keys.extend(row['launchLineage']['key'] for row in state['gameRestartHistory'][:-1])
        _require(prior['key'] == scope.get('previousLaunchKey') and key not in previous_keys and
                 dispatch.get('outcome') in ('response-observed', 'operation-readback') and dispatch.get('ordinal') == scope['ordinal'] and
                 dispatch.get('at') == intent['at'], 'Fresh restart receipt does not match its reserved dispatch')
    process = launch.get('process')
    loader = _process(process)
    _require(type(launch.get('pid')) is int and launch['pid'] == loader['pid'] and
             process.get('role') == 'loader' and process.get('evidence') == 'startApplicationHandle' and
             _path(loader['path']) == _path(str(PureWindowsPath(cfg['game']) / TARGETS[cfg['edition']]['loader'])),
             'Exact SKSE loader handle receipt unavailable')
    if restart:
        closed = scope['previousClosed']
        _require(loader['birth'] >= max(closed['process']['exitTime'], closed['gameChildren'][0]['exitTime']),
                 'Restart loader predates the preceding Skyrim process exits')
    current = native.identity(loader['pid'])
    _require(current is None or _same(current, loader), 'Loader PID reused or identity differs')
    born = loader['birth'] / 10_000_000 - 11_644_473_600
    _require(born >= intent['at'] - 1, 'Loader predates the original launch intent')
    _require(native.identity(manager['pid']) == manager, 'Owned MO2 changed while recording launch')
    value = {'schemaVersion': 1, 'status': 'recorded', 'runId': state['id'], 'configuration': cfg,
             'intent': intent, 'context': context, 'manager': copy.deepcopy(manager),
             'loader': copy.deepcopy(loader), 'key': key, 'polls': 0}
    if restart:
        value.update(restartOrdinal=scope['ordinal'], previousLaunchKey=prior['key'])
    if correlation:
        value['operation'] = {field: launch[field] for field in ('callerRunId', 'operationId', 'operationRecordId')}
        if dispatch.get('outcome') == 'operation-readback':
            value['receiptSource'] = 'bridge-operation-status'
    with session.lock:
        _require(_scope(state, restart, cleanup) is scope and 'launchLineage' not in scope and
                 _configuration(state) == cfg and _intent(state, cfg) == intent,
                 'Launch authority changed before recording')
        prior = [row for row in state.get('owned', []) if row.get('identity', {}).get('pid') == loader['pid']]
        if restart:
            # Historic dead identities may use the same PID, but a previously
            # registered exact loader can never acknowledge a new dispatch.
            _require(not any(_same(row['identity'], loader) or row['role'] not in ('game', 'loader') for row in prior),
                     'Restart reused an owned process identity')
            prior = []
        _require(not prior or len(prior) == 1 and prior[0].get('role') == 'loader' and
                 _same(prior[0]['identity'], loader), 'Conflicting owned loader identity')
        if not prior:
            state.setdefault('owned', []).append({'role': 'loader', 'identity': copy.deepcopy(loader)})
        if restart:
            from .restart_budget import update
            update(state, launchLineage=value)
        else:
            state['launchLineage'] = value
        if correlation and state.get('environmentLease', {}).get('ownedSaves'):
            state['environmentLease']['launchOperationId'] = correlation['operationId']
        session.save()
    session.log('launch-lineage-recorded', loader=loader, key=key, context=context)
    return copy.deepcopy(value)


def _closed(row, boot):
    """Unrelated retained rows may coexist only when demonstrably closed."""
    _require(type(row) is dict and type(row.get('key')) is str and row['key'].startswith(boot + ':') and
             row.get('alive') is False and (row.get('gameAlive') is None or row.get('gameAlive') is False),
             'Another retained launch is live or unresolved')
    process = row.get('process')
    ident = _process(process)
    _require(row.get('pid') == ident['pid'] and process.get('alive') is False and
             type(process.get('exitTime')) is int and ident['birth'] <= process['exitTime'] < 2**64,
             'Another retained launch lacks its exact closed handle')
    children = row.get('gameChildren')
    _require(type(children) is list and len(children) <= 16, 'Other retained child state unavailable')
    for child in children:
        ident = _process(child)
        _require(child.get('alive') is False and type(child.get('exitTime')) is int and
                 ident['birth'] <= child['exitTime'] < 2**64, 'Another retained game child is unresolved')


def closed_restart_origin(prior, reply):
    boot, key = prior['context']['serverBootId'], prior['key']
    rows, row = _registry(reply, boot, key)
    for entry in rows:
        _closed(entry, boot)
    children = row['gameChildren']
    preceding = prior['certificate']['proof']
    _require(_same(_process(row['process']), prior['loader']) and
             row['process']['exitTime'] == preceding['loaderExitTime'] and len(children) == 1 and
             children[0].get('role') == 'game' and children[0].get('parentPid') == preceding['parentPid'] and
             _same(_process(children[0]), preceding['game']),
             'Preceding retained Skyrim process identities changed')
    return copy.deepcopy(row)


def _registry(reply, boot, key):
    _require(type(reply) is dict and reply.get('serverBootId') == boot,
             'Retained launch Bridge boot changed')
    rows = reply.get('procs')
    _require(type(rows) is list and 1 <= len(rows) <= 128 and all(type(row) is dict for row in rows),
             'Retained launch registry unavailable or excessive')
    keys = [row.get('key') for row in rows]
    _require(all(type(value) is str for value in keys) and len(set(keys)) == len(keys) and keys.count(key) == 1,
             'Exact retained launch key is missing or ambiguous')
    return rows, rows[keys.index(key)]


def _operation_record_id(value, boot):
    return type(value) is str and re.fullmatch(re.escape(boot) + r':[0-9a-f]{32}', value) is not None


def _matches_operation(record, row):
    return all(row.get(field) == value for field, value in record.get('operation', {}).items())


def matches_dispatch_operation(dispatch, lineage):
    """Tie the loader record to the exact reserved Bridge operation."""
    correlation, operation = dispatch.get('correlation'), lineage.get('operation')
    if not isinstance(correlation, dict) or not isinstance(operation, dict):
        return False
    caller, identifier = correlation.get('callerRunId'), correlation.get('operationId')
    record_id, boot = operation.get('operationRecordId'), correlation.get('serverBootId')
    return (isinstance(caller, str) and bool(caller) and isinstance(identifier, str) and bool(identifier) and
            operation.get('callerRunId') == caller == lineage.get('runId') and operation.get('operationId') == identifier and
            isinstance(boot, str) and bool(boot) and lineage.get('context', {}).get('serverBootId') == boot and
            _operation_record_id(record_id, boot) and dispatch.get('operationRecordId', record_id) == record_id)


def _candidate(record, reply):
    rows, row = _registry(reply, record['context']['serverBootId'], record['key'])
    if 'previousLaunchKey' in record:
        _require(any(item['key'] == record['previousLaunchKey'] for item in rows),
                 'Preceding Skyrim launch disappeared from the retained registry')
    for other in rows:
        if other is not row:
            _closed(other, record['context']['serverBootId'])
    process = row.get('process')
    loader = _process(process)
    _require(_matches_operation(record, row) and _same(loader, record['loader']) and
             row.get('pid') == loader['pid'] and row.get('what') == 'SKSE' and
             process.get('role') == 'loader' and process.get('evidence') == 'startApplicationHandle' and
             type(row.get('alive')) is bool and
             process.get('alive') is row['alive'], 'Retained loader identity/operation changed')
    children = row.get('gameChildren')
    _require(type(children) is list and len(children) <= 1, 'Ambiguous retained game child')
    child = children[0] if children else None
    game = _process(child) if child is not None else None
    if game is not None:
        _require(child.get('role') == 'game' and child.get('evidence') == 'parentChain' and
                 child.get('parentPid') == loader['pid'] and child.get('alive') is True and
                 child.get('exitTime') is None and child.get('exit') is None and row.get('gameAlive') is True and
                 game['pid'] != loader['pid'] and game['birth'] >= loader['birth'] and
                 _path(game['path']) == _path(str(PureWindowsPath(record['configuration']['game']) /
                     TARGETS[record['configuration']['edition']]['executable'])),
                 'Sole direct live game child certificate unavailable')
    else:
        _require(row.get('gameAlive') is None or row.get('gameAlive') is False,
                 'Missing child conflicts with retained game evidence')
    if row['alive']:
        _require(process.get('exitTime') is None and row.get('exit') is None and process.get('exit') is None,
                 'Live loader has conflicting exit evidence')
        return None
    end = process.get('exitTime')
    _require(type(end) is int and loader['birth'] <= end < 2**64 and
             type(row.get('exit')) is int and row['exit'] == 0,
             'Successful exact loader exit lifetime unavailable')
    _require(type(process.get('exit')) is int and process['exit'] == 0,
             'Retained loader handle exit conflicts with its registry')
    if game is None:
        return None
    _require(game['birth'] <= end, 'Child birth is outside the retained loader lifetime')
    return {'game': copy.deepcopy(game), 'loader': copy.deepcopy(loader), 'loaderExitTime': end,
            'parentPid': loader['pid'], 'key': record['key'], 'boot': reply['serverBootId']}


def _closed_child(record, row):
    config = record['configuration']
    loader = _process(row['process'])
    children = row['gameChildren']
    _require(_matches_operation(record, row) and row.get('what') == 'SKSE' and
             _same(loader, record['loader']) and row['process'].get('role') == 'loader' and
             row['process'].get('evidence') == 'startApplicationHandle' and
             len(children) == 1, 'Closed correlated loader and its sole game child are unavailable')
    child = children[0]
    game = _process(child)
    _require(child.get('role') == 'game' and child.get('evidence') == 'parentChain' and
             child.get('parentPid') == loader['pid'] and game['pid'] != loader['pid'] and
             loader['birth'] <= game['birth'] <= row['process']['exitTime'] and
             _path(game['path']) == _path(str(PureWindowsPath(config['game']) /
                  TARGETS[config['edition']]['executable'])), 'Closed Skyrim child lineage differs')
    return game


def closed_log_lifetime(state, scope):
    """Check a crash before live admission using the retained Bridge handles only."""
    record = scope['launchLineage']
    edition = state['configuration']['game_edition']
    dispatch = scope[edition + 'SkseDispatch' if scope is state else 'skseDispatch']
    proof = record['closedProcessProof']
    row = proof['entry']
    _require(record['runId'] == state['id'] and record['status'] == 'recorded'
             and record['configuration']['edition'] == edition and record['key'] == row['key']
             and _path(record['configuration']['game']) == _path(state['configuration']['game'])
             and _path(record['loader']['path']) == _path(str(PureWindowsPath(
                 state['configuration']['game']) / TARGETS[edition]['loader']))
             and dispatch['at'] == record['intent']['at'] and matches_dispatch_operation(dispatch, record)
             and proof['boot'] == record['context']['serverBootId']
             and any(item['role'] == 'loader' and item['identity'] == record['loader']
                     for item in state['owned']), 'Unbound closed launch')
    _closed(row, proof['boot'])
    game = _closed_child(record, row)
    child = row['gameChildren'][0]
    return game, child['exitTime'], child['exit']


def record_closed_processes(session, reply, *, restart=False):
    """Record a correlated loader and its already exited child for cleanup only."""
    with session.lock:
        scope = _scope(session.state, restart, cleanup=True)
        record = scope.get('launchLineage') or {}
        _require(record.get('status') == 'recorded', 'No recorded launch to settle during shutdown')
        config = record['configuration']
        dispatch = scope.get('skseDispatch' if restart else config['edition'] + 'SkseDispatch') or {}
        _require(matches_dispatch_operation(dispatch, record),
                 'No correlated launch to settle during shutdown')
        boot = record['context']['serverBootId']
        rows, row = _registry(reply, boot, record['key'])
        for item in rows:
            _closed(item, boot)
        game = _closed_child(record, row)
        record['closedProcessProof'] = {'boot': boot, 'entry': copy.deepcopy(row)}
        if restart:
            from .restart_budget import update
            update(session.state, launchLineage=record)
        session.save()
    session.log('launch-lineage-closed-for-shutdown', key=record['key'], game=game, noLaunchReplay=True)
    return True


def _inventory(rows, proof, game, parent, executable):
    _require(type(rows) is list and rows, 'Complete native process inventory unavailable')
    pids = set()
    for row in rows:
        _require(type(row) is dict and (row == SENTINEL or
                 type(row.get('pid')) is int and 0 < row['pid'] < 2**32 and
                 type(row.get('parent')) is int and 0 <= row['parent'] < 2**32 and
                 type(row.get('name')) is str and row['name'] and '\0' not in row['name']),
                 'Malformed complete native process inventory')
        _require(row['pid'] not in pids, 'Duplicate PID in native process inventory')
        pids.add(row['pid'])
    _require((parent is None or _same(parent, proof['loader'])) and proof['parentPid'] not in pids,
             'Certified loader is live, reused or unresolved')
    _require(_same(game, proof['game']), 'Current native game identity differs from the certificate')
    games = [row for row in rows if row['name'].casefold() in GAMES]
    _require(len(games) == 1 and games[0]['pid'] == game['pid'] and
             games[0]['parent'] == proof['parentPid'] and games[0]['name'].casefold() == executable.casefold(),
             'Foreign/ambiguous game or direct native parent differs')


def observe(session, token, deadline, *, request, native, restart=False, cleanup=False):
    """One bounded read attempt; return admitted identity, or None for known pending."""
    state = session.state
    scope = _scope(state, restart, cleanup)
    record = scope.get('launchLineage')
    _require(type(record) is dict and record.get('status') == 'recorded' and
             record.get('runId') == state.get('id'), 'Original recorded launch binding unavailable')
    _require(getattr(session, 'heartbeat_thread_id', None) != threading.get_ident(),
             'Loader binding cannot run on the heartbeat thread')
    cfg = record['configuration']
    def authority():
        _require(_scope(state, restart, cleanup) is scope and (cleanup or restart or state.get('phase') == 'wait-devbench') and
                 not state.get('game') and (restart or not any(row.get('role') == 'game' for row in state.get('owned', []))) and
                 _configuration(state) == cfg and _intent(state, cfg) == record['intent'] and
                 scope.get('launchLineage') is record,
                 'Original run/phase/launch authority changed')
        loaders = [row['identity'] for row in state.get('owned', []) if row.get('role') == 'loader']
        managers = [row['identity'] for row in state.get('owned', []) if row.get('role') == 'mo2']
        _require((restart or len(loaders) == 1) and sum(_same(loader, record['loader']) for loader in loaders) == 1,
                 'Original owned loader authority changed')
        if cfg['managerMode'] == 'borrowed':
            _require(not managers and _same(state.get('borrowedMO2'), record['manager']),
                     'Original borrowed manager authority changed')
        else:
            _require(len(managers) == 1 and _same(managers[0], record['manager']),
                     'Original owned manager authority changed')
    authority()
    now, wall = time.monotonic(), time.time()
    _require(finite(deadline) and deadline > now and
             finite(state.get('deadline')) and state['deadline'] > wall,
             'Original launch wait deadline unavailable')
    budget_key = 'cleanupBudget' if cleanup else 'budget'
    if budget_key not in record or (cleanup and record[budget_key]['phaseDeadlineWall'] != state['deadline']):
        end_wall = min(state['deadline'], scope['expiresAt'] if restart and not cleanup else wall + 150, wall + 150)
        record[budget_key] = {'phaseDeadlineWall': state['deadline'], 'endWall': end_wall,
                            'endMonotonic': min(deadline, now + end_wall - wall)}
    budget = record[budget_key]
    def remaining():
        authority()
        _require(state['deadline'] == budget['phaseDeadlineWall'], 'Original launch phase deadline changed')
        value = min(deadline, budget['endMonotonic']) - time.monotonic()
        value = min(value, budget['endWall'] - time.time())
        _require(finite(value) and value > 0, 'Original launch binding deadline expired')
        return value
    remaining()
    polls = 'cleanupPolls' if cleanup else 'polls'
    count = record.get(polls, 0)
    _require(type(count) is int and 0 <= count < 32, 'Bounded launch binding polls exhausted')
    record[polls] = count + 1
    session.save()
    def read(route):
        value = request(cfg['bridgePort'], route, token=token, timeout=min(2., remaining()))
        remaining()
        return value
    def context():
        _require(native.identity(record['manager']['pid']) == record['manager'], 'Owned MO2 identity changed')
        value = _context(read('session'), read('ping'), cfg['edition'])
        _require(value == record['context'] and native.identity(record['manager']['pid']) == record['manager'],
                 'Owned Bridge boot/instance/test profile changed')
        remaining()
        return value
    before = context()
    first_raw = read('procs')
    proof = _candidate(record, first_raw)
    _require(context() == before, 'Owned Bridge context changed across retained read')
    if proof is None:
        session.log('launch-lineage-pending', key=record['key'], poll=record[polls], noLaunchReplay=True)
        return None
    def native_proof():
        rows = native.processes(); remaining()
        game = native.identity(proof['game']['pid']); remaining()
        parent = native.identity(proof['parentPid']); remaining()
        _inventory(rows, proof, game, parent, TARGETS[cfg['edition']]['executable'])
        _require(native.alive(game), 'Certified Skyrim process exited during native observation')
        return {'rows': rows, 'game': game, 'parent': parent}
    initial_native = native_proof()
    final_raw = read('procs')
    _require(_candidate(record, final_raw) == proof, 'Retained child/lifetime certificate changed')
    _require(context() == before, 'Owned Bridge context changed before commit')
    final_native = native_proof()
    _require(not any(row.get('role') == 'game' and _same(row['identity'], proof['game'])
                     for row in state.get('owned', [])), 'Previously owned game cannot acknowledge a new launch')
    certificate = {'scope': 'exact original dead-loader direct child', 'proof': proof,
                   'context': before, 'firstRetainedProcs': first_raw, 'finalRetainedProcs': final_raw,
                   'initialNative': initial_native, 'finalNative': final_native, 'noRestartOrReplay': True}
    with session.lock:
        remaining()
        parent = native.identity(proof['parentPid'])
        _require(native.identity(record['manager']['pid']) == record['manager'] and
                 native.alive(final_native['game']) and
                 (parent is None or _same(parent, proof['loader'])), 'Native launch authority changed before commit')
        record.update(status='admitted', certificate=certificate)
        if restart:
            from .restart_budget import update
            update(state, launchLineage=record)
        state.setdefault('owned', []).append({'role': 'game', 'identity': copy.deepcopy(final_native['game'])})
        state['game'] = copy.deepcopy(final_native['game'])
        session.save()
    _require(time.monotonic() < min(deadline, budget['endMonotonic']) and time.time() < budget['endWall'],
             'Launch binding deadline expired while persisting admission')
    session.log('launch-lineage-admitted', proof=proof, poll=record[polls], noLaunchReplay=True)
    return copy.deepcopy(final_native['game'])
