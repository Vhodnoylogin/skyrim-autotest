"""Read-only reconciliation of one guarded, already reserved Bridge /run."""
from http.client import HTTPException
import math
from pathlib import PureWindowsPath
import re
import time
from urllib.parse import urlencode
from uuid import uuid4

from . import launch_lineage
from .editions import TARGETS


Refused = launch_lineage.Refused
TRANSPORT_ERRORS = (OSError, ValueError, RuntimeError, HTTPException)
MAX_POLLS = 64
POLL_DELAY = .5
ACTIVE_READBACK_SECONDS = 8.


def _reserved_text(value, maximum):
    return type(value) is str and 0 < len(value) <= maximum and '\0' not in value


def reserve(run_id, session_reply, manager, profile):
    """Build the non-secret identifiers to persist before sending the one POST."""
    if (not _reserved_text(run_id, 200) or not _reserved_text(profile, 256) or
            not isinstance(session_reply, dict) or
            not _reserved_text(session_reply.get('serverBootId'), 128) or
            not _reserved_text(session_reply.get('instanceId'), 256) or
            type(session_reply.get('mo2Pid')) is not int or
            session_reply['mo2Pid'] != launch_lineage._identity(manager)['pid']):
        raise Refused('Exact Bridge dispatch target is unavailable')
    return {'callerRunId': run_id, 'operationId': 'autotest-' + uuid4().hex,
            'serverBootId': session_reply['serverBootId'], 'instanceId': session_reply['instanceId'],
            'manager': dict(manager), 'profile': profile}


def fields(reservation):
    return {name: reservation[name] for name in ('callerRunId', 'operationId')}


def _remaining(deadline):
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise Refused('Bridge launch readback requires the original finite deadline')
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Refused('Original Bridge launch readback deadline expired')
    return remaining


def _opaque_id(value, boot):
    if type(value) is not str or not re.fullmatch(re.escape(boot) + r':[0-9a-f]{32}', value):
        raise Refused('Bridge did not retain an exact opaque launch operation ID')
    return value


def _same_call(payload, reservation):
    return all(payload.get(name) == value for name, value in fields(reservation).items())


def _operation_id(operation, reservation):
    if (not isinstance(operation, dict) or operation.get('route') != '/run' or
            not _same_call(operation, reservation)):
        raise Refused('Bridge operation status does not identify this exact launch request')
    return _opaque_id(operation.get('id'), reservation['serverBootId'])


def _loader(payload, reservation, operation_id, cfg):
    """Identity and launch key stay fixed while Bridge refreshes exit/child status."""
    if (not isinstance(payload, dict) or not _same_call(payload, reservation) or
            payload.get('operationRecordId') != operation_id):
        raise Refused('Bridge loader receipt does not identify this operation')
    key = payload.get('key')
    if type(key) is not str or not re.fullmatch(re.escape(reservation['serverBootId']) + r':p[1-9][0-9]*', key):
        raise Refused('Bridge loader receipt lost its exact launch key')
    process = payload.get('process')
    loader = launch_lineage._identity(launch_lineage._process(process))
    expected = PureWindowsPath(cfg['game']) / TARGETS[cfg['edition']]['loader']
    if (type(payload.get('pid')) is not int or payload['pid'] != loader['pid'] or
            process.get('role') != 'loader' or process.get('evidence') != 'startApplicationHandle' or
            loader['path'] != launch_lineage._path(str(expected))):
        raise Refused('Bridge readback lacks the exact handle-backed registered SKSE loader')
    return key, loader


def _retained_launch(payload, reservation):
    if (not isinstance(payload, dict) or payload.get('serverBootId') != reservation['serverBootId'] or
            not isinstance(payload.get('procs'), list) or
            not all(isinstance(row, dict) for row in payload['procs'])):
        raise Refused('Bridge retained launch registry is malformed or belongs to another boot')
    matches = [row for row in payload['procs'] if row.get('operationId') == reservation['operationId']]
    if len(matches) > 1 or (matches and not _same_call(matches[0], reservation)):
        raise Refused('Bridge launch correlation is ambiguous or belongs to another caller')
    if not matches:
        return None
    row = matches[0]
    if row.get('what') != 'SKSE':
        raise Refused('Correlated Bridge record is not the registered SKSE launch')
    return row


def readback(session, token, reservation, deadline, *, request, native, operation_record_id=None):
    """Return the authentic terminal /run result and a fresh checked Bridge context."""
    state = session.state
    boot = reservation['serverBootId']
    manager = reservation['manager']
    if operation_record_id is not None:
        _opaque_id(operation_record_id, boot)
    port = state.get('configuration', {}).get('bridge_port')
    if type(port) is not int or not 0 < port <= 65535:
        raise Refused('Exact Bridge endpoint unavailable for launch readback')

    def get(route):
        reply = request(port, route, token=token, timeout=min(3., _remaining(deadline)))
        _remaining(deadline)
        return reply

    def anchor():
        if state.get('id') != reservation['callerRunId']:
            raise Refused('Bridge launch reservation belongs to another Autotest run')
        bridge = {'session': get('session'), 'ping': get('ping')}
        cfg, context = launch_lineage.verify_context(state, bridge, manager, native=native)
        if (cfg['bridgePort'] != port or context['serverBootId'] != boot or
                context['instanceId'] != reservation['instanceId'] or context['profile'] != reservation['profile']):
            raise Refused('Original Bridge boot, instance or test profile changed during launch readback')
        return bridge, cfg, context

    for _ in range(MAX_POLLS):
        try:
            _, cfg, context = anchor()
            row = _retained_launch(get('procs'), reservation)
            if row is not None:
                identifier = _opaque_id(row.get('operationRecordId'), boot)
                if operation_record_id is not None and identifier != operation_record_id:
                    raise Refused('Pending Bridge reply and retained launch operation IDs differ')
                recorded = _loader(row, reservation, identifier, cfg)
                status = get('operations?' + urlencode({'id': identifier}))
                if (_operation_id(status, reservation) != identifier or status.get('serverBootId') != boot or
                        type(status.get('terminal')) is not bool):
                    raise Refused('Bridge launch operation status changed during readback')
                if status['terminal']:
                    result = status.get('result')
                    if (status.get('state') != 'succeeded' or type(status.get('httpStatus')) is not int or
                            status['httpStatus'] != 200 or not isinstance(result, dict) or
                            result.get('serverBootId') != boot or result.get('op') != 'run' or
                            result.get('binary') != 'SKSE' or result.get('started') is not True or
                            result.get('applied') is not True or result.get('processHandleOwned') is not True):
                        raise Refused('Bridge readback did not confirm a successful handle-backed SKSE dispatch')
                    observed = status.get('launch')
                    if (_loader(result, reservation, identifier, cfg) != recorded or
                            _loader(observed, reservation, identifier, cfg) != recorded or observed.get('what') != 'SKSE'):
                        raise Refused('Bridge changed the retained registered SKSE process identity')
                    bridge, fresh_cfg, fresh_context = anchor()
                    if (fresh_cfg, fresh_context) != (cfg, context):
                        raise Refused('Bridge launch target changed across terminal readback')
                    _remaining(deadline)
                    return result, bridge
                if status.get('state') not in ('accepted', 'running'):
                    raise Refused('Bridge launch operation has an invalid pending status')
        except Refused:
            raise
        except TRANSPORT_ERRORS:
            # A failed observation neither proves absence nor authorizes another POST.
            pass
        time.sleep(min(POLL_DELAY, _remaining(deadline)))
    raise Refused('Bridge did not retain a confirmed launch receipt within the original readback budget')


def _remember_pending(session, reservation, identifier):
    from .restart_budget import update

    state = session.state
    with session.lock:
        warm = state.get('gameRestartTransition', {}).get('skseDispatch')
        scopes = [(False, state.get('vrSkseDispatch')), (False, state.get('seSkseDispatch')), (True, warm)]
        matches = [(restart, item) for restart, item in scopes
                   if isinstance(item, dict) and item.get('correlation') == reservation]
        if len(matches) != 1:
            raise Refused('Pending Bridge operation has no exact durable dispatch')
        restart, dispatch = matches[0]
        if dispatch.get('outcome') != 'unknown' or dispatch.get('operationRecordId', identifier) != identifier:
            raise Refused('Pending Bridge operation differs from the durable dispatch')
        dispatch['operationRecordId'] = identifier
        if restart:
            update(state, skseDispatch=dispatch)
        session.save()


def send_once(session, send, timeout, token, reservation, deadline, *, request, native):
    """Call the launch transport once and reconcile uncertain replies with GET only."""
    bounded = min(timeout, _remaining(deadline))
    try:
        reply = send(bounded)
    except TRANSPORT_ERRORS as original:
        active_deadline = min(deadline, time.monotonic() + ACTIVE_READBACK_SECONDS)
        try:
            result, _ = readback(session, token, reservation, active_deadline, request=request, native=native)
        except Refused as reason:
            raise original from reason
        return result, 'operation-readback'
    if isinstance(reply, dict) and reply.get('pending') is True:
        operation = reply.get('operation')
        identifier = _operation_id(operation, reservation)
        if reply.get('serverBootId') != reservation['serverBootId'] or operation.get('terminal') is not False:
            raise Refused('Pending Bridge launch response belongs to another boot or is malformed')
        active_deadline = min(deadline, time.monotonic() + ACTIVE_READBACK_SECONDS)
        _remember_pending(session, reservation, identifier)
        result, _ = readback(session, token, reservation, active_deadline, request=request, native=native,
                             operation_record_id=identifier)
        return result, 'operation-readback'
    _remaining(deadline)
    return reply, 'response-observed'
