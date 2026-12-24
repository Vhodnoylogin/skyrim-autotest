"""Settle a correlated launch while its original run is being cleaned up."""
import copy
from http.client import HTTPException
from pathlib import Path
import time

from . import launch_lineage, launch_receipts, launch_refusal


def _pending_scope(state):
    warm = state.get('ownedGameRestartCount', 0) != 0
    if warm:
        scope = state.get('gameRestartTransition')
        if not isinstance(scope, dict) or scope.get('stage') != 'launching' or scope.get('completed') is not False:
            return None
        key = 'skseDispatch'
    else:
        scope = state
        key = 'seSkseDispatch' if state.get('configuration', {}).get('game_edition') == 'se' else 'vrSkseDispatch'
    dispatch = scope.get(key)
    if (not isinstance(dispatch, dict) or not isinstance(dispatch.get('correlation'), dict) or
            dispatch.get('outcome') not in ('unknown', 'response-observed', 'operation-readback')):
        return None
    return scope, key, dispatch, warm


def recover_pending(session, *, request, native):
    """Read evidence once during cleanup, leaving process actions to the ordinary guard."""
    state = session.state
    if state.get('phase') != 'stop-and-restore':
        return False
    pending = _pending_scope(state)
    if pending is None:
        return False
    scope, key, dispatch, warm = pending
    lineage = scope.get('launchLineage')
    reservation = copy.deepcopy(dispatch['correlation'])
    deadline = time.monotonic() + 8
    token = None

    def read(port, route, *, token, timeout):
        if route not in ('session', 'ping', 'procs') and not route.startswith('operations?id='):
            raise launch_lineage.Refused('Unexpected route during launch recovery')
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Launch recovery read budget exhausted')
        result = request(port, route, token=token, timeout=min(timeout, remaining))
        if time.monotonic() >= deadline:
            raise TimeoutError('Launch recovery read budget exhausted')
        return result

    def keep_outcome(outcome, reason=None):
        summary = {'outcome': outcome, 'operationId': reservation.get('operationId')}
        if warm:
            summary['restartOrdinal'] = scope.get('ordinal')
        if reason:
            summary['reason'] = reason
        with session.lock:
            state['launchReadbackRecovery'] = summary
            if outcome != 'deferred' and launch_lineage.recovery_uncertainty(state) is None:
                state.pop('startupRecoveryUncertainty', None)
            session.save()
        session.log('launch-recovery-observation', **summary)

    if isinstance(lineage, dict) and (lineage.get('status') == 'admitted' or lineage.get('closedProcessProof')):
        if state.get('startupRecoveryUncertainty') and launch_lineage.recovery_uncertainty(state) is None:
            keep_outcome('live-process-bound' if lineage.get('status') == 'admitted' else 'closed-processes-bound')
            return True
        return False

    try:
        token = Path(state['configuration']['bridge_token']).read_text(encoding='utf-8-sig').strip()
        if not token:
            raise launch_lineage.Refused('Original Bridge credential unavailable')
        if lineage is None:
            if not warm and key == 'seSkseDispatch':
                proof = launch_refusal.observe(session, dispatch, deadline, read=read, token=token, native=native)
                if proof is not None:
                    with session.lock:
                        if (state.get('phase') != 'stop-and-restore' or scope.get(key) is not dispatch
                                or time.monotonic() >= deadline):
                            raise launch_lineage.Refused('Launch recovery authority changed before refusal commit')
                        scope[key] = dict(dispatch, outcome=launch_refusal.OUTCOME, refusalProof=proof)
                        keep_outcome(launch_refusal.OUTCOME)
                    return True
            receipt, bridge = launch_receipts.readback(session, token, reservation, deadline, request=read,
                                                       native=native, operation_record_id=dispatch.get('operationRecordId'))
            with session.lock:
                if (state.get('phase') != 'stop-and-restore' or scope.get(key) is not dispatch or
                        (warm and state.get('gameRestartTransition') is not scope) or time.monotonic() >= deadline):
                    raise launch_lineage.Refused('Launch recovery authority changed before receipt commit')
                observed = dict(dispatch, outcome='operation-readback', operationRecordId=receipt['operationRecordId'])
                if warm:
                    from .restart_budget import update
                    update(state, skseDispatch=observed)
                else:
                    scope[key] = observed
                session.save()
                dispatch = observed
            launch_lineage.record(session, receipt, bridge, reservation['manager'], native=native,
                                  restart=warm, cleanup=True)
            lineage = scope['launchLineage']
        if (not isinstance(lineage, dict) or lineage.get('status') != 'recorded' or
                dispatch['outcome'] not in ('response-observed', 'operation-readback') or
                not launch_lineage.matches_dispatch_operation(dispatch, lineage)):
            raise launch_lineage.Refused('Recorded launch recovery receipt was unavailable')
        try:
            game = launch_lineage.observe(session, token, deadline, request=read, native=native,
                                          restart=warm, cleanup=True)
        except launch_lineage.Refused:
            game = None  # An exited process needs positive closed-handle proof below.
        if game is not None:
            keep_outcome('live-process-bound')
            return True

        port = state['configuration']['bridge_port']
        def inspect_context():
            bridge = {name: read(port, name, token=token, timeout=2.) for name in ('session', 'ping')}
            _, context = launch_lineage.verify_context(state, bridge, reservation['manager'], native=native)
            if context != lineage['context']:
                raise launch_lineage.Refused('Bridge context changed during closed launch recovery')

        inspect_context()
        procs = read(port, 'procs', token=token, timeout=2.)
        inspect_context()
        if time.monotonic() >= deadline:
            raise TimeoutError('Launch recovery read budget exhausted')
        launch_lineage.record_closed_processes(session, procs, restart=warm)
        keep_outcome('closed-processes-bound')
        return True
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError, HTTPException) as error:
        reason = str(error)
        if token:
            reason = reason.replace(token, '<redacted>')
        keep_outcome('deferred', f'{type(error).__name__}: {reason.splitlines()[0][:280] if reason else ""}')
        return False
