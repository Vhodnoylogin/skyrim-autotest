"""Preserve executor stage results independently of subject checks and recovery."""
import copy
import time

from .session_guard import HTTPResponseError, ToolError


ASSERTION_FAILURES = {'assertion_failed', 'assertion_timeout'}


def _active(session):
    stages = session.state.get('executionStages', [])
    return stages[-1] if stages and stages[-1].get('status') == 'running' else None


def _close(session, status, failure=None):
    row = _active(session)
    if row is None:
        return None
    row.update(status=status, finishedAt=time.time(), lastPhase=session.state.get('phase'))
    if failure is not None:
        row['failure'] = failure
    return row


def _record(session, *rows):
    session.save()
    for row in rows:
        if row is not None:
            session.log('execution-stage', runId=session.state.get('id'), stage=copy.deepcopy(row))


def start(session, name):
    previous = _close(session, 'completed')
    row = {'name': name, 'status': 'running', 'startedAt': time.time(), 'lastPhase': session.state.get('phase')}
    session.state.setdefault('executionStages', []).append(row)
    _record(session, previous, row)


def complete(session):
    row = _close(session, 'completed')
    if row is not None:
        _record(session, row)


def fail(session, error, status):
    active = _active(session)
    if active is None:
        return
    step = session.state.get('scenarioStepFailure', {}) if active['name'] == 'scenario' else {}
    if step and step['step'] != session.state.get('activeScenarioStep'):
        step = {}
    if step:
        kind = step['kind']
    elif isinstance(error, (HTTPResponseError, ToolError)):
        kind = 'tool_execution_failed'
    elif isinstance(error, TimeoutError):
        kind = 'deadline_exceeded'
    else:
        kind = {'blocked': 'blocked', 'interrupted': 'interrupted'}.get(status, 'execution_failed')
    failure = {'kind': kind, 'exceptionType': type(error).__name__, 'reason': str(error)}
    if step:
        failure['step'] = copy.deepcopy(step['step'])
        if 'assertionPath' in step:
            failure['assertionPath'] = step['assertionPath']
    if isinstance(error, HTTPResponseError):
        failure['httpStatus'] = error.status
    if isinstance(error, ToolError):
        failure['tool'] = error.tool
    row = _close(session, status, failure)
    _record(session, row)


def interrupt(session, reason):
    row = _close(session, 'interrupted', {'kind': 'interrupted', 'reason': reason})
    if row is not None:
        _record(session, row)


def _subject(state, stages):
    scenario = next((row for row in stages if row['name'] == 'scenario'), None)
    if scenario is None:
        if state.get('setupStarted') is False or any(
                row['name'] in ('initialization', 'setup', 'launch', 'readiness', 'qualification') for row in stages):
            return {'status': 'not_started', 'verdict': None}
        return {'status': 'unknown', 'verdict': None, 'legacyScenarioResult': state.get('scenarioResult')}
    status = scenario['status']
    if status == 'completed':
        return {'status': status, 'verdict': 'passed'}
    kind = scenario.get('failure', {}).get('kind')
    verdict = 'failed' if kind in ASSERTION_FAILURES else 'inconclusive' if status != 'running' else None
    return {'status': status, 'verdict': verdict}


def _game(state, terminal, first_exit, collected_faults):
    if terminal is None:
        return {'status': 'exit_unverified' if state.get('game') else 'unobserved', 'faultEvidence': []}
    result = {'status': 'abnormal_exit' if terminal['exitCode'] else 'exit_observed',
              'code': terminal['exitCode'], 'hex': terminal['exitCodeHex'],
              'firstObservedStage': (first_exit or {}).get('stage'),
              'lastObservedStage': terminal.get('stage'), 'faultEvidence': []}
    recorded = state.get('gameTermination') or {}
    if (recorded.get('game') == terminal['identity'] and recorded.get('identityVerified') is True
            and type(recorded.get('exitCode')) is int and recorded['exitCode'] == terminal['exitCode']):
        if recorded.get('kind') == 'normal_close' and terminal['exitCode'] == 0:
            result['status'] = 'normal_close'
        elif recorded.get('kind') == 'forced_stop':
            result['status'] = 'forced_stop'
    windows = state.get('windowsFault') or {}
    if (windows.get('status') == 'matched' and windows.get('eventId') == 1000
            and type(windows.get('recordId')) is int and windows['recordId'] > 0
            and windows.get('exceptionHex') == terminal['exitCodeHex'] and terminal['exitCode']):
        result['faultEvidence'].append('windows_application_error')
    if collected_faults:
        result['faultEvidence'].append('crash_logger')
    return result


def project(state, terminal, first_exit, collected_faults):
    raw = state.get('executionStages', [])
    stages = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get('name'), str) or not isinstance(row.get('status'), str):
            continue
        projected = {key: row[key] for key in ('name', 'status', 'startedAt', 'finishedAt', 'lastPhase') if key in row}
        if isinstance(row.get('failure'), dict):
            # The full reason (which may include response details) stays in the original result and ledger.
            projected['failure'] = {key: row['failure'][key] for key in (
                'kind', 'exceptionType', 'step', 'assertionPath', 'httpStatus', 'tool') if key in row['failure']}
        stages.append(projected)
    restore_failed = any(row['name'] in ('cleanup', 'recovery') and row['status'] == 'failed' for row in stages)
    result = {'schemaVersion': 1, 'runId': state.get('id'), 'stages': stages,
            'subject': _subject(state, stages), 'game': _game(state, terminal, first_exit, collected_faults),
            'collection': 'complete' if state.get('collectionComplete') is True else
                          'incomplete' if state.get('collectionComplete') is False else 'unrecorded',
            'restoration': 'not_required' if state.get('restorationNotRequired') is True else
                           'restored' if state.get('restored') is True else
                           'failed' if restore_failed else 'unconfirmed'}
    if state.get('scenario', {}).get('requireSaveCustody') is True:
        result['originalSaves'] = state.get('saveCustody', {}).get('status', 'not-captured')
    return result
