"""Delegate deployment to the exact MO2 process used for the managed run."""
from pathlib import Path
import re
import time
from urllib.parse import urlencode
from uuid import uuid4

from . import native, transport
from .session_guard import Blocked

SCHEMA = 'mo2-environment/1'


def installed(mo2):
    return (Path(mo2) / 'plugins/mo2aibridge-native.dll').is_file()


def _require(ok, reason):
    if not ok:
        raise Blocked('MO2 environment: ' + reason)


def _read(cfg, lease, token, request, timeout=4):
    _require(native.identity(lease['manager']['pid']) == lease['manager'], 'manager process changed')
    row = request(cfg['bridge_port'], 'environment', token=token, timeout=timeout)
    _require(isinstance(row, dict) and row.get('schema') == SCHEMA and all(
        row.get(k) == lease[k] for k in ('instanceId', 'serverBootId', 'profile')),
        'wrong instance, boot, profile or schema')
    return row


def _matches(row, lease, state):
    return (isinstance(row, dict) and row.get('schema') == SCHEMA and row.get('state') == state
            and row.get('ready') is True and all(row.get(k) == lease[k] for k in (
                'leaseId', 'instanceId', 'serverBootId', 'profile', 'runtime', 'sourceProfile')))


def _change(session, lease, token, action, target):
    cfg = session.state['configuration']
    port = cfg['bridge_port']
    route = 'environment/' + action
    key = action + 'Operation'
    _require(key not in lease, 'unconfirmed previous ' + action + ', refusing replay')
    lease[key] = uuid4().hex
    body = dict(operationId=lease[key], expectedInstance=lease['instanceId'],
                expectedServerBootId=lease['serverBootId'], expectedProfile=lease['profile'],
                leaseId=lease['leaseId'], iUnderstandTheRisk='yes-I-read-the-docs-and-accept-irreversible-changes')
    if action == 'prepare':
        body.update(runtime=lease['runtime'], sourceProfile=lease['sourceProfile'])
    session.save()  # Persist intent before transport, never store the credential.
    response = transport.request(port, route, body, token=token, timeout=10)
    op = response.get('operation') if isinstance(response, dict) else None
    deadline = time.monotonic() + 20
    identifier = op.get('id') if isinstance(op, dict) else None
    while True:
        _require(isinstance(op, dict) and isinstance(identifier, str) and re.fullmatch(
                     re.escape(lease['serverBootId']) + r':[0-9a-f]{32}', identifier)
                 and op.get('id') == identifier and op.get('operationId') == lease[key]
                 and op.get('route') == '/' + route and response.get('serverBootId') == lease['serverBootId'],
                 'unrelated operation receipt')
        if op.get('terminal') is True:
            break
        _require(op.get('terminal') is False and time.monotonic() < deadline, 'operation still uncertain')
        time.sleep(.2)
        response = op = transport.request(port, 'operations?' + urlencode({'id': identifier}),
                                          token=token, timeout=3)
    result = op.get('result')
    if action == 'prepare' and op.get('state') == 'refused' and isinstance(result, dict) and result.get('applied') is False:
        lease['refused'] = True
        session.save()
    _require(op.get('state') == 'succeeded' and op.get('httpStatus') == 200
             and _matches(result, lease, target) and result.get('applied') is True, action + ' not confirmed')
    row = _read(cfg, lease, token, transport.request)
    _require(_matches(row, lease, target), action + ' readback mismatch')
    lease['state'] = target
    session.save()


def prepare(session, bridge, manager, token):
    state = session.state
    cfg = state['configuration']
    _require(bridge.get('capabilities', {}).get('environment') == SCHEMA
             and bridge.get('mo2Pid') == manager['pid'], 'required native capability unavailable')
    _require('environmentLease' not in state, 'duplicate prepare')
    runtime = 'se' if cfg['game_edition'] == 'se' else (
        'vr-hardware' if 'vr_hardware' in cfg else 'vr-virtual')
    lease = dict(serverBootId=bridge['serverBootId'], instanceId=bridge['instanceId'],
                 manager=manager, profile=state['testProfileName'], sourceProfile=state['preflight']['profile'],
                 leaseId=uuid4().hex, runtime=runtime, state='pending')
    row = _read(cfg, lease, token, transport.request)
    _require((row.get('state') == 'idle' and row.get('leaseId') is None)
             or (row.get('state') == 'restored' and row.get('ready') is True), 'deployment unavailable')
    state['environmentLease'] = lease
    _change(session, lease, token, 'prepare', 'prepared')


def verify(state, token, request, timeout):
    lease = state.get('environmentLease')
    _require(lease and lease['state'] == 'prepared' and lease['profile'] == state['testProfileName'],
             'no prepared lease')
    row = _read(state['configuration'], lease, token, request, timeout)
    _require(_matches(row, lease, 'prepared'), 'deployment changed before launch')


def restore(session):
    state = session.state
    lease = state['environmentLease']
    if lease['state'] == 'restored' or lease.get('refused'):
        return
    _require(not any(native.alive(p['identity']) for p in state['owned'] if p['role'] in ('game', 'loader')),
             'game or loader still active')
    cfg = state['configuration']
    token = Path(cfg['bridge_token']).read_text().strip()
    _require(token, 'missing token')
    row = _read(cfg, lease, token, transport.request)
    if _matches(row, lease, 'restored'):
        lease['state'] = 'restored'
        session.save()
        return
    _require(_matches(row, lease, 'prepared'), 'cannot confirm deployment ownership for recovery')
    _change(session, lease, token, 'restore', 'restored')
