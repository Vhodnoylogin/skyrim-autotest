"""Verify and send one reserved Bridge /run, with read-only reconciliation."""
from http.client import HTTPException
from pathlib import PureWindowsPath
import re
import time
from urllib.parse import urlencode
from uuid import uuid4

from . import bridge_vfs, launch_lineage, launch_vfs, managed_profile_archive
from .editions import TARGETS
from .semantic_companion import json_equal
from .numeric import finite


Refused = launch_lineage.Refused
TRANSPORT_ERRORS = (OSError, ValueError, RuntimeError, HTTPException)
MAX_POLLS = 64
POLL_DELAY = .5
ACTIVE_READBACK_SECONDS = 8.


class DispatchNotSent(Refused):
    """An operator transport wrapper refused before invoking the POST transport."""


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


def run_body(state, reservation):
    """Use the same Bridge binding for initial launches and restarts."""
    body = dict(binary='SKSE', wait=False, expectedInstance=reservation['instanceId'],
                expectedServerBootId=reservation['serverBootId'], expectedProfile=reservation['profile'],
                iUnderstandTheRisk='yes-I-read-the-docs-and-accept-irreversible-changes', **fields(reservation))
    if state['configuration'].get('bridge_environment') or 'environmentLease' in state:
        lease = state.get('environmentLease')
        if (not isinstance(lease, dict) or lease.get('state') != 'prepared'
                or not isinstance(lease.get('leaseId'), str) or not re.fullmatch('[0-9a-f]{32}', lease['leaseId'])
                or state.get('testProfileName') != reservation['profile']
                or any(lease.get(k) != reservation[k] for k in ('instanceId', 'serverBootId', 'profile', 'manager'))):
            raise DispatchNotSent('Environment lease does not match the reserved launch')
        body['leaseId'] = lease['leaseId']
    return body


def _remaining(deadline):
    if not finite(deadline):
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


def _reserved_dispatch(state, reservation):
    warm = state.get('gameRestartTransition', {}).get('skseDispatch')
    scopes = [(False, state.get('vrSkseDispatch')), (False, state.get('seSkseDispatch')), (True, warm)]
    matches = [(restart, item) for restart, item in scopes
               if isinstance(item, dict) and item.get('correlation') == reservation]
    if len(matches) != 1:
        raise Refused('Bridge operation has no exact durable dispatch')
    return matches[0]


def _save_dispatch(session, restart, dispatch):
    from .restart_budget import update

    if restart:
        update(session.state, skseDispatch=dispatch)
    session.save()


def _remember_pending(session, reservation, identifier):
    state = session.state
    with session.lock:
        restart, dispatch = _reserved_dispatch(state, reservation)
        if dispatch.get('outcome') != 'unknown' or dispatch.get('operationRecordId', identifier) != identifier:
            raise Refused('Pending Bridge operation differs from the durable dispatch')
        dispatch['operationRecordId'] = identifier
        _save_dispatch(session, restart, dispatch)


def _refresh_target(state, original, token, reservation, deadline, *, request, native):
    manager = reservation['manager']
    cfg, expected = launch_lineage.verify_context(state, original, manager, native=native)
    version = launch_lineage.require_dispatch_capabilities(original['session'])
    if (state['id'] != reservation['callerRunId']
            or any(expected[key] != reservation[key] for key in ('serverBootId', 'instanceId', 'profile'))):
        raise Refused('Original Bridge context differs from the reserved SKSE target')
    port = cfg['bridgePort']

    def read(route):
        return request(port, route, token=token, timeout=min(3, _remaining(deadline)))

    before, ping, after = read('session'), read('ping'), read('session')
    for reply in (before, after):
        actual = launch_lineage.verify_context(state, {'session': reply, 'ping': ping}, manager, native=native)
        if actual != (cfg, expected) or launch_lineage.require_dispatch_capabilities(reply) != version:
            raise Refused('Bridge boot, instance or profile changed before SKSE dispatch')
    proof = {'runId': state['id'], 'bridgePort': port, 'manager': dict(manager), 'context': expected,
             'bridgeVersion': version, 'operationId': reservation['operationId'], 'observedAt': time.time()}
    return proof, (before.get('capabilities'), after.get('capabilities'))


def record_vr_proof(dispatch, scope, proof, observed_at):
    prefix = 'dispatch' + scope
    dispatch.update({prefix + 'Proof': proof, prefix + 'ProofSha256': proof['recordSha256'],
                     prefix + 'ObservedAt': observed_at})


def _authorize_send(session, original, token, reservation, deadline, *,
                    request, native, room_check, profile_check, hardware_check):
    state = session.state
    with session.lock:
        restart, dispatch = _reserved_dispatch(state, reservation)
        if dispatch.get('outcome') != 'unknown' or 'prelaunchTarget' in dispatch:
            raise Refused('Bridge launch authorization already used or closed; never replay')
    proof = vfs = vfs_refusal = room = hardware = profile = reason = version = None
    gate = 'ownership'
    try:
        if state.get('phase', '').startswith('stop-and-restore'):
            raise Refused('Owned shutdown began before SKSE dispatch')
        gate = 'bridge-target'
        proof, capabilities = _refresh_target(state, original, token, reservation, deadline, request=request, native=native)
        environment = None
        if state['configuration'].get('bridge_environment'):
            from . import bridge_environment, bridge_readiness
            gate = 'bridge-environment'
            environment = bridge_environment.verify(state, token, request,
                min(bridge_environment.ENVIRONMENT_TIMEOUT, _remaining(deadline)))
            gate = 'game-version'
            version = bridge_readiness.game_target(state)
            _remaining(deadline)
        gate = 'bridge-vfs'
        needs_vfs = launch_vfs.required(state['configuration'])
        if needs_vfs != (dispatch.get('prelaunchVfsRequired') is True):
            raise Refused('VFS requirement differs from the reserved SKSE operation')
        if environment is not None:
            vfs = launch_vfs.environment_proof(state, proof, environment)
        elif needs_vfs:
            batch_limits = {(bridge_vfs.require_capability(item), bridge_vfs.PATH_LIMIT_CAPABILITY in item)
                            for item in (original['session'].get('capabilities'), *capabilities)}
            if len(batch_limits) != 1:
                raise Refused('Bridge VFS batch path limit changed before SKSE dispatch')
            vfs = launch_vfs.capture(state, proof, capabilities[1], token=token, deadline=deadline, request=request)
        if room_check is not None:
            gate = 'steamvr-room'
            room = room_check()
        if profile_check is not None or (not restart and state['configuration'].get('root_builder')):
            gate = 'root-builder-profile'
            if profile_check is None:
                raise Refused('Managed Root Builder copied profile verification is unavailable before SKSE')
            profile_check()
            profile = managed_profile_archive.dispatch_receipt(state, proof)
        if hardware_check is not None or state.get('driverBackend') == 'hardware':
            from .vr_hardware import require_proof
            gate = 'steamvr-hardware'
            if (state.get('driverBackend') != 'hardware' or hardware_check is None
                    or room_check is not None or restart):
                raise Refused('Installed hardware launch requires a fresh cold-runtime scene and driver fence')
            hardware = require_proof(state, hardware_check())
    except TRANSPORT_ERRORS as error:
        if gate == 'bridge-vfs' and isinstance(error, launch_vfs.VfsRefused):
            vfs_refusal = error.proof
        reason = 'SKSE predispatch verification: ' + str(error)
    with session.lock:
        restart, current = _reserved_dispatch(state, reservation)
        if current is not dispatch or dispatch.get('outcome') != 'unknown' or 'prelaunchTarget' in dispatch:
            raise Refused('Durable SKSE dispatch changed during target verification')
        if reason is None:
            try:
                gate = 'ownership'
                if state.get('phase', '').startswith('stop-and-restore'):
                    raise Refused('Owned shutdown began before SKSE dispatch')
                gate = 'deadline'
                _remaining(deadline)
            except Refused as error:
                reason = str(error)
        if reason is not None:
            dispatch.update(outcome='not-sent', reason=reason, predispatchRefusal=gate)
        if proof is not None:
            dispatch['prelaunchTarget'] = proof
        if version is not None:
            dispatch['prelaunchGameVersion'] = version
        if vfs is not None:
            dispatch['prelaunchVfs'] = vfs
        if vfs_refusal is not None:
            dispatch['prelaunchVfsRefusal'] = vfs_refusal
        if profile is not None:
            dispatch['prelaunchManagedProfile'] = profile
        if room is not None:
            record_vr_proof(dispatch, 'Room', room, time.time())
        if hardware is not None:
            record_vr_proof(dispatch, 'Hardware', hardware, time.time())
        _save_dispatch(session, restart, dispatch)
    if proof is not None:
        session.log('skse-predispatch-bridge-verified', **proof)
    if vfs is not None:
        session.log('skse-predispatch-vfs-verified', **vfs)
    if vfs_refusal is not None:
        session.log('skse-predispatch-vfs-refused', **vfs_refusal)
    if profile is not None:
        session.log(managed_profile_archive.PROFILE_EVENT, **profile)
    if reason is not None:
        session.log('skse-predispatch-bridge-refused', operationId=reservation['operationId'], gate=gate, reason=reason)
        raise Refused(reason)
    return dispatch


def send_once(session, send, timeout, token, reservation, deadline, *, bridge, request, native,
              room_check=None, profile_check=None, hardware_check=None):
    """Call the launch transport once and reconcile uncertain replies with GET only."""
    dispatch = _authorize_send(session, bridge, token, reservation, deadline, request=request, native=native,
                               room_check=room_check, profile_check=profile_check, hardware_check=hardware_check)
    state = session.state
    with session.lock:
        restart, current = _reserved_dispatch(state, reservation)
        if current is not dispatch or dispatch['outcome'] != 'unknown':
            raise Refused('Durable SKSE dispatch changed before transport')
        try:
            gate = 'ownership'
            if state.get('phase', '').startswith('stop-and-restore'):
                raise Refused('Owned shutdown began before SKSE dispatch')
            proof = dispatch['prelaunchTarget']
            cfg, context = launch_lineage.verify_context(state, bridge, reservation['manager'], native=native)
            if (state['id'] != proof['runId'] or cfg['bridgePort'] != proof['bridgePort'] or context != proof['context']):
                raise Refused('Owned Bridge authority changed before SKSE transport')
            gate = 'bridge-vfs'
            if launch_vfs.required(state['configuration']) or dispatch.get('prelaunchVfsRequired') is True:
                launch_vfs.require_proof(dispatch.get('prelaunchVfs'), state=state, target=proof)
            if profile_check is not None:
                gate = 'root-builder-profile'
                if not json_equal(dispatch.get('prelaunchManagedProfile'), managed_profile_archive.dispatch_receipt(state, proof)):
                    raise Refused('Managed Root Builder copied profile proof changed before SKSE transport')
            gate = 'deadline'
            bounded = min(timeout, _remaining(deadline))
        except TRANSPORT_ERRORS as error:
            dispatch.update(outcome='not-sent', reason=str(error), predispatchRefusal=gate)
            _save_dispatch(session, restart, dispatch)
            session.log('skse-predispatch-bridge-refused', operationId=reservation['operationId'], gate=gate, reason=str(error))
            raise
    try:
        reply = send(bounded)
    except DispatchNotSent as error:
        # A trusted local authorization gate stopped before any request. Keep
        # network exceptions on the separate ambiguous-delivery path below.
        gate = 'transport-admission'
        with session.lock:
            restart, current = _reserved_dispatch(state, reservation)
            if current is not dispatch or dispatch['outcome'] != 'unknown':
                raise Refused('Durable SKSE dispatch changed before recording the operator refusal') from error
            dispatch.update(outcome='not-sent', reason=str(error), predispatchRefusal=gate)
            _save_dispatch(session, restart, dispatch)
        session.log('skse-predispatch-bridge-refused', operationId=reservation['operationId'], gate=gate, reason=str(error))
        raise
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
