"""Compare original prelaunch MO2 VFS observations from two archived runs."""

import hashlib
import math
from pathlib import Path
import re

from . import launch_lineage, launch_receipts, launch_vfs, restart_budget
from .editions import TARGETS
from .qualification_run import _entries, _PROOF_ERRORS, _require, _RUN_ID
from .qualification_steps import _artifact, _decode, _JOURNAL_LIMIT, _JSON_LIMIT, _read_json
from .scenarios import json_equal


_TARGET = 'skse-predispatch-bridge-verified'
_VFS = 'skse-predispatch-vfs-verified'
_REFUSAL = 'skse-predispatch-bridge-refused'
_RESERVATION = 'owned-game-restart-dispatch-reserved'
_LINEAGE = 'launch-lineage-recorded'
_RECOVERY = 'launch-recovery-observation'
_COLD_LAUNCH = 'mo2-launch'
_WARM_LAUNCH = 'owned-game-restart-launch'
_OUTCOMES = {'unknown', 'not-sent', 'response-observed', 'operation-readback'}
_OPERATION = re.compile(r'autotest-[0-9a-f]{32}\Z')
_RECEIPT = re.compile(r'[0-9a-f]{32}\Z')


def _time(value):
    return type(value) in (int, float) and 0 < value < 2**53 and math.isfinite(value)


def _dispatch(state, ordinal, edition):
    history = state.get('gameRestartHistory', [])
    count = state.get('ownedGameRestartCount', 0)
    _require(type(history) is list and type(count) is int and count == len(history),
             'Archived restart history does not identify the original dispatches')
    if not ordinal:
        return state.get(edition + 'SkseDispatch'), None
    _require(ordinal <= len(history), 'No archived dispatch for the selected restart')
    restart = history[ordinal - 1]
    plan = restart_budget.verify(state)
    _require(ordinal <= plan['maximum'] and type(restart) is dict and type(restart.get('ordinal')) is int
             and restart['ordinal'] == ordinal and json_equal(restart.get('plannedStep'), plan['slots'][ordinal - 1]),
             'Archived restart does not match its declared scenario slot')
    dispatch = restart.get('skseDispatch')
    _require(type(dispatch) is dict and type(dispatch.get('ordinal')) is int and dispatch['ordinal'] == ordinal,
             'Archived dispatch does not identify the selected restart ordinal')
    return dispatch, restart


def _binding(state, dispatch):
    _require(type(dispatch) is dict and dispatch.get('prelaunchVfsRequired') is True
             and type(dispatch.get('prelaunchVfs')) is dict, 'No original prelaunch Bridge VFS proof for this dispatch')
    correlation = dispatch.get('correlation')
    target = dispatch.get('prelaunchTarget')
    _require(type(correlation) is dict and type(target) is dict and dispatch.get('prelaunchTargetRequired') is True
             and set(correlation) == {'callerRunId', 'operationId', 'serverBootId', 'instanceId', 'manager', 'profile'}
             and set(target) == {'runId', 'operationId', 'bridgePort', 'context', 'manager', 'bridgeVersion', 'observedAt'},
             'VFS proof lacks its original reserved Bridge target')
    context = target.get('context')
    config = launch_lineage._configuration(state)
    edition = config['edition']
    manager = launch_lineage._identity(correlation.get('manager'))
    owned = [row['identity'] for row in state.get('owned', []) if row.get('role') == 'mo2']
    if config['managerMode'] == 'owned':
        _require(len(owned) == 1 and launch_lineage._same(owned[0], manager),
                 'Archived VFS target lacks the original owned MO2 manager')
    else:
        borrowed = state.get('preflight', {}).get('bridgeSession', {})
        _require(not owned and launch_lineage._same(config['borrowedManager'], manager) and type(context) is dict
                 and all(json_equal(borrowed.get(key), context.get(key))
                         for key in ('serverBootId', 'instanceId', 'mo2Pid'))
                 and launch_lineage._path(borrowed.get('profilesPath')) == context.get('profilesPath'),
                 'Archived VFS target lacks the original borrowed MO2 manager')
    keys = {'serverBootId', 'instanceId', 'mo2Pid', 'profilesPath', 'profile', 'game', 'modsPath'}
    if edition == 'se':
        keys.add('bridgeVersion')
    operation = correlation['operationId']
    _require(type(context) is dict and set(context) == keys and manager['path'] == config['mo2_exe']
             and type(context['mo2Pid']) is int and context['mo2Pid'] == manager['pid']
             and type(operation) is str and _OPERATION.fullmatch(operation)
             and context['game'] == TARGETS[edition]['bridgeGame'] and context['profile'] == config['profile']
             and context['profilesPath'] == config['profiles'] and context['modsPath'] == config['mods']
             and all(isinstance(context[k], str) and context[k] == correlation[k]
                     for k in ('serverBootId', 'instanceId', 'profile'))
             and state['id'] == target['runId'] == correlation['callerRunId'] and target['operationId'] == operation
             and type(target['bridgePort']) is int and target['bridgePort'] == config['bridgePort']
             and launch_lineage._same(target['manager'], manager) and type(target['bridgeVersion']) is str
             and 0 < len(target['bridgeVersion']) <= 128 and target['bridgeVersion'].isprintable()
             and target['bridgeVersion'] == context.get('bridgeVersion', target['bridgeVersion'])
             and _time(dispatch.get('at')) and _time(target['observedAt']) and dispatch['at'] <= target['observedAt']
             and dispatch.get('outcome') in _OUTCOMES,
             'Archived Bridge target differs from its original run, profile or operation')
    return config, correlation, target


def _operation_id(row):
    if row['kind'] == _RESERVATION:
        return row.get('dispatch', {}).get('correlation', {}).get('operationId')
    if row['kind'] in (_COLD_LAUNCH, _WARM_LAUNCH):
        return row.get('result', {}).get('operationId')
    return row.get('operationId')


def _step_scope(row, step):
    if step is None:
        return 'scenarioStep' not in row
    scope = row.get('scenarioStep')
    return type(scope) is dict and all(json_equal(scope.get(key), step[key]) for key in ('section', 'index'))


def _same_proof(row, proof):
    observed = {key: value for key, value in row.items() if key not in ('kind', 'at', 'scenarioStep')}
    return json_equal(observed, proof) and _time(row.get('at')) and row['at'] >= proof['observedAt']


def _journal(path, operation, step, lineage, launch_kind):
    kinds = {_TARGET, _VFS, _REFUSAL, launch_kind}
    if step is not None:
        kinds.add(_RESERVATION)
    digest = hashlib.sha256()
    rows = {}
    size = 0
    with _artifact(path, _JOURNAL_LIMIT) as stream:
        for line, raw in enumerate(iter(lambda: stream.readline(_JSON_LIMIT + 1), b''), 1):
            size += len(raw)
            _require(len(raw) <= _JSON_LIMIT and size <= _JOURNAL_LIMIT and raw.endswith(b'\n'),
                     'VFS archive journal is oversized or incomplete')
            digest.update(raw)
            row = _decode(raw)
            _require(type(row) is dict and type(row.get('kind')) is str, 'Malformed VFS archive journal row')
            kind = row['kind']
            if kind in kinds:
                same_scope = _step_scope(row, step)
                original = _operation_id(row) == operation
                if not (same_scope or original):
                    continue
                _require(same_scope and original, 'The original Bridge operation moved to a different journal scope')
            elif not ((kind == _LINEAGE and lineage is not None and row.get('key') == lineage.get('key'))
                      or (kind == _RECOVERY and _operation_id(row) == operation)):
                continue
            _require(kind not in rows, 'Duplicate original Bridge journal evidence: ' + kind)
            rows[kind] = line, row
    return rows, digest.hexdigest()


def _validate_lineage(lineage, operation, target, config, dispatch, ordinal):
    if lineage is None:
        return
    _require(type(lineage) is dict, 'Malformed retained loader lineage')
    recorded, intent = lineage.get('operation'), lineage.get('intent')
    _require(type(lineage) is dict and type(lineage.get('schemaVersion')) is int and lineage['schemaVersion'] == 1
             and lineage.get('runId') == target['runId'] and lineage.get('status') in ('recorded', 'admitted')
             and json_equal(lineage.get('configuration'), config) and json_equal(lineage.get('context'), target['context'])
             and launch_lineage._same(lineage.get('manager'), target['manager'])
             and type(intent) is dict and set(intent) == {'at', 'directory'} and json_equal(intent['at'], dispatch['at'])
             and launch_lineage._path(intent['directory']) == config['game'] and type(recorded) is dict
             and recorded.get('callerRunId') == target['runId'] and recorded.get('operationId') == operation
             and launch_lineage._operation_record_id(recorded.get('operationRecordId'), target['context']['serverBootId'])
             and json_equal(lineage.get('restartOrdinal', 0), ordinal),
             'Retained loader lineage belongs to a different VFS dispatch')


def _journal_proof(rows, state, dispatch, restart, lineage, config, target, correlation, proof):
    _require(_TARGET in rows and _VFS in rows, 'Missing original prelaunch Bridge target or VFS journal evidence')
    target_line, target_row = rows[_TARGET]
    vfs_line, vfs_row = rows[_VFS]
    scope = target_row.get('scenarioStep')
    _require(target_line < vfs_line and _same_proof(target_row, target) and _same_proof(vfs_row, proof)
             and json_equal(scope, vfs_row.get('scenarioStep')),
             'Original prelaunch VFS journal differs from the retained proof or order')
    if restart is not None:
        _require(_RESERVATION in rows, 'Missing original VFS restart reservation')
        reserved_line, reserved = rows[_RESERVATION]
        planned = restart['plannedStep']
        expected = {key: dispatch[key] for key in ('ordinal', 'at', 'correlation', 'prelaunchTargetRequired', 'prelaunchVfsRequired')}
        _require(type(scope) is dict and set(scope) == {'section', 'index', 'receiptId', 'requestAttempt'}
                 and type(scope['receiptId']) is str and _RECEIPT.fullmatch(scope['receiptId'])
                 and type(scope['requestAttempt']) is int and scope['requestAttempt'] == 1
                 and reserved_line < target_line and json_equal(reserved.get('scenarioStep'), scope)
                 and json_equal(reserved.get('dispatch'), {**expected, 'outcome': 'unknown'})
                 and json_equal(reserved.get('plannedStep'), planned) and _time(restart.get('startedAt'))
                 and _time(restart.get('expiresAt'))
                 and restart['startedAt'] <= dispatch['at'] <= proof['observedAt'] < restart['expiresAt'],
                 'Original VFS restart proof does not belong to the reserved scenario step or window')
    launch_kind = _COLD_LAUNCH if restart is None else _WARM_LAUNCH
    outcome = dispatch['outcome']
    if launch_kind in rows:
        launch_line, launch = rows[launch_kind]
        receipt = launch.get('result', {})
        _require(outcome != 'not-sent' and vfs_line < launch_line and json_equal(launch.get('scenarioStep'), scope)
                 and receipt.get('callerRunId') == state['id'] and receipt.get('serverBootId') == correlation['serverBootId']
                 and receipt.get('op') == 'run' and receipt.get('binary') == 'SKSE',
                 'Original launch reply differs from the reserved VFS dispatch')
        if lineage is not None:
            operation = lineage['operation']['operationRecordId']
            key, loader = launch_receipts._loader(receipt, correlation, operation, config)
            _require(key == lineage['key'] and launch_lineage._same(loader, lineage['loader']),
                     'Original launch reply differs from retained loader lineage')
    else:
        _require(outcome != 'response-observed', 'Missing original launch response for the VFS dispatch')
    if outcome == 'not-sent':
        _require(_REFUSAL in rows, 'Missing original refusal for the unsent VFS dispatch')
        line, refusal = rows[_REFUSAL]
        _require(line > vfs_line and json_equal(refusal.get('scenarioStep'), scope)
                 and refusal.get('gate') == dispatch.get('predispatchRefusal'),
                 'Original launch refusal differs from the VFS dispatch')
    else:
        _require(_REFUSAL not in rows, 'Contradictory refusal for the VFS dispatch')
    if lineage is not None:
        _require(_LINEAGE in rows, 'Missing original loader lineage for the VFS dispatch')
        line, recorded = rows[_LINEAGE]
        _require(line > (rows[launch_kind][0] if launch_kind in rows else vfs_line)
                 and json_equal(recorded.get('loader'), lineage['loader']) and json_equal(recorded.get('context'), target['context']),
                 'Original loader lineage differs from the VFS dispatch')
    if outcome == 'operation-readback' and launch_kind not in rows:
        _require(lineage is not None and lineage.get('receiptSource') == 'bridge-operation-status'
                 and _RECOVERY in rows and rows[_RECOVERY][0] > rows[_LINEAGE][0]
                 and json_equal(rows[_RECOVERY][1].get('restartOrdinal', 0), dispatch.get('ordinal', 0)),
                 'Missing original reconciliation for the VFS dispatch')
    output = {'bridgeTarget': target_line, 'vfs': vfs_line}
    for kind, label in ((_RESERVATION, 'reservation'), (launch_kind, 'launchReply'), (_REFUSAL, 'refusal'),
                        (_LINEAGE, 'lineage'), (_RECOVERY, 'recovery')):
        if kind in rows:
            output[label] = rows[kind][0]
    return output


def verify_sample(directory, ordinal=0):
    """Return one verified archive summary and its Data-relative VFS entries."""
    _require(type(ordinal) is int and ordinal >= 0, 'Select restart ordinal 0 for the initial launch or a positive ordinal')
    root = Path(directory).absolute()
    _entries(root, directory=True)
    state, state_hash = _read_json(root / 'state.json')
    _require(type(state) is dict and type(state.get('id')) is str and _RUN_ID.fullmatch(state['id'])
             and type(state.get('configuration')) is dict and state.get('done') is True,
             'VFS comparison requires a final archived Autotest run state')
    edition = state['configuration'].get('game_edition')
    _require(edition in TARGETS and edition == state.get('gameEdition'), 'VFS archive has inconsistent game edition')
    dispatch, restart = _dispatch(state, ordinal, edition)
    config, correlation, target = _binding(state, dispatch)
    lineage = (restart if restart is not None else state).get('launchLineage')
    operation = correlation['operationId']
    _validate_lineage(lineage, operation, target, config, dispatch, ordinal)
    proof = dispatch['prelaunchVfs']
    try:
        launch_vfs.require_proof(proof, state=state, target=target)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError('Archived prelaunch VFS proof differs from the reserved plan or Bridge snapshot') from error
    step = restart['plannedStep'] if restart is not None else None
    rows, journal_hash = _journal(root / 'steps.jsonl', operation, step, lineage,
                                  _WARM_LAUNCH if restart is not None else _COLD_LAUNCH)
    lines = _journal_proof(rows, state, dispatch, restart, lineage, config, target, correlation, proof)
    summary = {'status': 'verified', 'runId': state['id'], 'edition': edition, 'restartOrdinal': ordinal,
               'operationId': operation, 'skseDispatch': dispatch['outcome'], 'planSha256': proof['planSha256'],
               'stateSha256': state_hash, 'journalSha256': journal_hash, 'sourceLines': lines}
    if 'pluginOrder' in proof:
        summary['pluginOrderVerified'] = True
    return summary, {entry['path'].casefold(): entry for entry in proof['entries']}


def _side(directory, ordinal):
    try:
        return verify_sample(directory, ordinal)
    except _PROOF_ERRORS as error:
        if isinstance(error, OSError):
            reason = 'Could not read original VFS archive inputs'
        elif isinstance(error, (ValueError, launch_lineage.Refused)):
            reason = str(error)
        else:
            reason = 'Malformed original VFS archive inputs'
        return {'status': 'unverified', 'reason': reason}, {}


def compare(left_directory, right_directory, *, left_restart_ordinal=0, right_restart_ordinal=0):
    """Verify both saved observations and compare their selected VFS paths."""
    left, before = _side(left_directory, left_restart_ordinal)
    right, after = _side(right_directory, right_restart_ordinal)
    output = {'schemaVersion': 1, 'scope': 'prelaunch-bridge-vfs', 'status': 'unverified',
              'left': left, 'right': right}
    if left['status'] != 'verified' or right['status'] != 'verified':
        return output

    changes = []
    for key in sorted(before.keys() | after.keys()):
        original, current = before.get(key), after.get(key)
        presence = 'both' if original and current else 'only-left' if original else 'only-right'
        row = {'path': (original or current)['path'], 'presence': presence, 'left': original, 'right': current}
        if original and current:
            if original.get('absent') is True or current.get('absent') is True:
                row['mappingChanged'] = original.get('absent') != current.get('absent')
            else:
                row.update(contentChanged=original['sha256'] != current['sha256'],
                           physicalWinnerChanged=original['real'] != current['real'])
        changes.append(row)
    output.update(status='verified', paths=changes)
    return output
