"""The only automatic MO2 exit path for setup, cleanup, guardian and recovery."""
import math
from pathlib import Path
import re
import time
import uuid

from . import bridge_status, launch_lineage, mo2_downloads, native, process_exit, transport
from .session_guard import Blocked

DOWNLOAD_WAIT = 600
EXIT_WAIT = 30
DEFERRAL = 'mo2-close-deferral/1'
_LEGACY = object()


def _require(condition, reason):
    if not condition:
        raise Blocked('MO2 close refused: ' + reason)


def _receipt_id(operation, body, requested):
    """Bind readback to this exact boot, tracked request, manager and observation."""
    if not isinstance(operation, dict) or not isinstance(operation.get('result'), dict):
        return None
    result = operation['result']
    identifier = operation.get('id')
    if (isinstance(identifier, str) and re.fullmatch('[0-9a-f]{32}:[0-9a-f]{32}', identifier)
            and identifier.startswith(body['expectedServerBootId'] + ':')
            and operation.get('route') == '/window' and operation.get('terminal') is True
            and operation.get('operationId') == body['operationId'] and operation.get('httpStatus') == 200
            and operation.get('state') == ('succeeded' if requested else 'refused')
            and result.get('target') == 'mo2' and type(result.get('pid')) is int
            and result['pid'] == body['expectedPid'] and type(result.get('downloadSeq')) is int
            and result['downloadSeq'] == body['expectedDownloadSeq']
            and result.get('requested') is requested and result.get('shutdownObserved') is False):
        return identifier
    return None


def _resume_seq(operation, body, schema, phase):
    """Minimum sequence to reobserve after Bridge proves that it skipped this exact close."""
    expected = body['expectedDownloadSeq']
    if schema is _LEGACY and 'mo2Close' not in operation:
        # 2.6.5 has only the checked refusal or the exact asynchronous stage.
        return expected + 1
    evidence = operation.get('mo2Close')
    if (schema == DEFERRAL and type(evidence) is dict and evidence.get('schema') == schema
            and evidence.get('operationId') == body['operationId']
            and type(evidence.get('pid')) is int and evidence['pid'] == body['expectedPid']
            and evidence.get('state') == 'deferred' and evidence.get('reason') == 'downloadsChanged'
            and evidence.get('phase') == phase and evidence.get('closeAttempted') is False
            and type(evidence.get('expectedDownloadSeq')) is int and evidence['expectedDownloadSeq'] == expected
            and type(evidence.get('observedDownloadSeq')) is int and evidence['observedDownloadSeq'] > expected
            and evidence.get('downloadState') in ('busy', 'settling', 'idle', 'unknown')):
        return evidence['observedDownloadSeq']
    return None


def _deferred(port, token, body, identifier, schema):
    """Return a new sequence, False while pending, or None to stop reconciliation."""
    try:
        status = transport.request(port, 'operations?id=' + identifier, token=token, timeout=1)
    except (OSError, ValueError, RuntimeError):
        return None
    if (_receipt_id(status, body, True) != identifier
            or status.get('serverBootId') != body['expectedServerBootId']
            or not isinstance(status.get('stages'), list)):
        return None
    if any(isinstance(s, dict) and s.get('stage') == 'mo2CloseDeferredForDownloads'
           for s in status['stages']):
        return _resume_seq(status, body, schema, 'beforeQtClose')
    return None if 'mo2Close' in status else False


def _attempt(session, ident, port, token, body, restart, *, schema=_LEGACY):
    """Return None on exit, or a sequence only on confirmed pre-close withdrawal."""
    state = session.state
    with process_exit.capture(ident) as retained:
        _require(retained.snapshot()['status'] == 'running', 'cannot retain process identity')
        if restart:
            state['reopenMO2'] = True
            session.save()
        # A lost reply is ambiguous. Only an observed exit on the exact original
        # handle permits restoration. Never replay or answer a prompt.
        identifier = None
        try:
            reply = transport.request(port, 'window', body, token=token, timeout=4)
            if isinstance(reply, dict) and reply.get('serverBootId') == body['expectedServerBootId']:
                op = reply.get('operation')
                if (_receipt_id(op, body, False) and reply.get('requested') is False
                        and op['result'].get('applied') is False and op['result'].get('reason') == 'downloadsChanged'):
                    minimum = _resume_seq(op, body, schema, 'beforeSchedule')
                    if minimum is not None:
                        return minimum
                if reply.get('requested') is True:
                    identifier = _receipt_id(op, body, True)
            session.log('mo2-graceful-close', pid=ident['pid'],
                        requested=isinstance(reply, dict) and reply.get('requested') is True)
        except (OSError, ValueError, RuntimeError) as error:
            session.log('mo2-close-uncertain', pid=ident['pid'], error=type(error).__name__)
        end = time.monotonic() + EXIT_WAIT
        probe_at, interval = 0, .5
        while (seen := retained.snapshot()['status']) == 'running' and time.monotonic() < end:
            time.sleep(.25)
            if not identifier or time.monotonic() < probe_at:
                continue
            if mo2_downloads.snapshot(ident).get('seq', 0) <= body['expectedDownloadSeq']:
                continue
            deferred = _deferred(port, token, body, identifier, schema)
            if deferred:
                return deferred
            if deferred is None:
                identifier = None
            # The HTTP operation can finish before the final Qt check. Read
            # back at most six times during a normal 30-second exit window.
            probe_at, interval = time.monotonic() + interval, interval * 2
        if seen != 'exited':
            if restart and seen == 'running':
                state['reopenMO2'] = False
                session.save()
            raise Blocked('MO2 graceful exit not confirmed. No forced exit or retry.')
    return None


def close(session, ident, *, restart=False):
    """Use one wait budget. Only a proven pre-close deferral can start a fresh request."""
    state = session.state
    config = state['configuration']
    info = state.get('preflight', {})
    profile = info.get('originalBridgeProfile') if restart else state.get('testProfileName')
    if not restart and state.get('bridgeOwnsProfile'):
        lease = state.get('environmentLease')
        profile = state.get('bridgeOriginalProfile')
        _require(profile and (lease is None or (lease.get('originalProfile') == profile
                 and (lease.get('state') == 'restored' or lease.get('refused') is True))),
                 'Bridge has not confirmed the original profile')
    bound = info.get('bridgeSession') if restart else state.get('mo2DownloadSession')

    def verify_owner():
        _require(not state.get('borrowedMO2') and not config.get('reuse_test_profile'),
                 'borrowed MO2')
        owned = [r['identity'] for r in state['owned'] if r['role'] == 'mo2']
        if restart:
            _require(not owned and info.get('idleMO2') == ident and bound and profile,
                     'missing explicit restart target')
        else:
            _require(owned == [ident], 'missing exact owned manager')
        _require(native.alive(ident) and native.identity(ident['pid']) == ident
                 and Path(ident['path']).resolve() == Path(config['mo2_exe']).resolve(),
                 'process identity changed')

    deadline = time.monotonic() + DOWNLOAD_WAIT
    waiting = False
    while True:
        verify_owner()
        first = mo2_downloads.snapshot(ident)
        remaining = deadline - time.monotonic()
        _require(remaining > 0, 'download wait expired')
        if not waiting and (first['state'] in ('busy', 'settling') or first.get('reason') == 'model-reset'):
            session.phase('snapshot-downloads' if restart else 'stop-and-restore-downloads', math.ceil(remaining) + 45)
            waiting = True
        row = mo2_downloads.observe(ident, int(remaining), expected=bound, initial=first,
                                    notify=lambda r: session.log('mo2-downloads', **r))
        if row['closeBlocked']:
            reason = row.get('reason', row['state'])
            if row.get('timedOut'):
                reason += ' (download wait expired)'
            raise Blocked('MO2 downloads: ' + reason + '. Process preserved, no close sent.')
        session.guard_shutdown()
        verify_owner()
        port = config['bridge_port']
        token = Path(config['bridge_token']).read_text().strip()
        _require(token and type(port) is int and 0 < port <= 65535, 'missing control endpoint')
        live = transport.request(port, bridge_status.SESSION, token=token, timeout=3)
        _require(type(live) is dict, 'invalid Bridge session')
        ping = bridge_status.ping(live, lambda: transport.request(port, 'ping', token=token, timeout=3))
        _require(bridge_status.idle(ping) and type(live.get('mo2Pid')) is int and live['mo2Pid'] == ident['pid'] and
                 all(live.get(k) == row[k] for k in ('instanceId', 'serverBootId')) and
                 live.get('capabilities', {}).get('guardedMO2Close') is True and
                 Path(live.get('profilesPath', '')).resolve() == Path(config['profiles']).resolve() and
                 profile and ping.get('profile') == profile, 'Bridge target, capability or idle check failed')
        if not restart:
            target = dict(state, testProfileName=profile) if state.get('bridgeOwnsProfile') else state
            launch_lineage.verify_context(target, {'session': live, 'ping': ping}, ident, native=native)
        session.guard_shutdown()
        verify_owner()
        check = mo2_downloads.snapshot(ident)
        _require(all(check.get(k) == row[k] for k in ('instanceId', 'serverBootId'))
                 and check['seq'] >= row['seq'], 'download session changed before request')
        if check['seq'] > row['seq']:
            bound = check
            continue
        _require(not check['closeBlocked'] and time.monotonic() < deadline, 'no fresh idle observation')
        body = dict(target='mo2', action='close', expectedPid=ident['pid'], expectedBirth=ident['birth'],
                    expectedProfile=profile, expectedInstance=row['instanceId'],
                    expectedServerBootId=row['serverBootId'], expectedDownloadSeq=row['seq'],
                    expectedTickMs=check['updatedTickMs'], operationId='close-' + uuid.uuid4().hex,
                    iUnderstandTheRisk='yes-I-read-the-docs-and-accept-irreversible-changes')
        schema = live['capabilities'].get('mo2CloseDeferral', _LEGACY)
        minimum = _attempt(session, ident, port, token, body, restart, schema=schema)
        if minimum is None:
            break
        if restart:
            state['reopenMO2'] = False
            session.save()
        session.log('mo2-close-deferred', pid=ident['pid'], seq=row['seq'])
        bound = dict(row, seq=minimum)
    session.log('mo2-graceful-exit', pid=ident['pid'])
    if waiting and not restart:
        # The remaining VR shutdown and file restoration keep the regular
        # cleanup budget even if the download used its full allowance.
        session.phase('stop-and-restore', 150)
