"""Prove that an owned initial SE launch was refused before MO2 started SKSE."""
import hashlib
import math
import re
import time
from urllib.parse import urlencode

from . import launch_lineage, launch_receipts
from .qualification_steps import _artifact, _decode
from .semantic_companion import json_equal


OUTCOME = 'bridge-refused-before-start'
SUPPORTED_VERSIONS = ('2.3.8', '2.3.9')
_REPLY_FIELDS = {'op', 'reason', 'applied', 'busy', 'running', 'blocked', 'why'}


def _scope(state, dispatch):
    cfg = launch_lineage._configuration(state)
    intent = launch_lineage._intent(state, cfg)
    reservation = dispatch['correlation']
    target = dispatch['prelaunchTarget']
    manager = reservation['manager']
    context = target['context']
    launch_lineage._require(
        state.get('phase') == 'stop-and-restore' and cfg['edition'] == 'se'
        and cfg['managerMode'] == 'owned' and state.get('ownedGameRestartCount', 0) == 0
        and not any(state.get(key) for key in ('game', 'launchLineage', 'vrSkseDispatch', 'gameRestartTransition'))
        and state.get('owned') == [{'role': 'mo2', 'identity': manager}]
        and dispatch is state.get('seSkseDispatch') and dispatch['at'] == intent['at']
        and dispatch['prelaunchTargetRequired'] is True
        and target['runId'] == reservation['callerRunId'] == state['id']
        and target['manager'] == manager and launch_lineage._path(manager['path']) == cfg['mo2_exe']
        and target['operationId'] == reservation['operationId']
        and target['bridgePort'] == cfg['bridgePort']
        and target['bridgeVersion'] in SUPPORTED_VERSIONS
        and target['bridgeVersion'] == context['bridgeVersion']
        and context['profile'] == reservation['profile'] == cfg['profile']
        and context['profilesPath'] == cfg['profiles'] and context['modsPath'] == cfg['mods']
        and context['mo2Pid'] == launch_lineage._identity(manager)['pid']
        and context['serverBootId'] == reservation['serverBootId']
        and context['instanceId'] == reservation['instanceId'],
        'Terminal Bridge refusal is outside the original owned SE dispatch scope')
    return reservation, target


def _original(session, target):
    phases, targets, replies = [], [], []
    with _artifact(session.dir / 'steps.jsonl', 32 * 1024**2) as stream:
        for index, line in enumerate(stream, 1):
            launch_lineage._require(line.endswith(b'\n'), 'Original launch journal contains a partial row')
            row = _decode(line)
            kind = row.get('kind')
            if kind == 'phase' and row.get('name') == 'start-skse':
                phases.append(index)
            elif kind == 'skse-predispatch-bridge-verified':
                targets.append((index, {k: v for k, v in row.items() if k not in ('kind', 'at')}))
            elif kind == 'mo2-launch':
                replies.append((index, row, hashlib.sha256(line).hexdigest()))
    if not any(isinstance(row.get('result'), dict) and row['result'].get('reason') == 'busy'
               for _, row, _ in replies):
        return None
    launch_lineage._require(len(phases) == len(targets) == len(replies) == 1
                            and phases[0] < targets[0][0] < replies[0][0]
                            and json_equal(targets[0][1], target),
                            'Expected a unique original SKSE dispatch and direct Bridge busy reply')
    index, row, digest = replies[0]
    return {'line': index, 'rowSha256': digest, 'row': row}


def _operation(original, reservation):
    row = original['row']
    reply = row['result']
    operation = reply['operation']
    identifier = launch_receipts._operation_id(operation, reservation)
    body = {k: v for k, v in reply.items() if k not in ('operation', 'serverBootId')}
    running = body['running']
    stages = operation['stages']
    times = [item['monotonicSec'] for item in stages]
    launch_lineage._require(
        type(original['line']) is int and original['line'] > 0
        and re.fullmatch(r'[0-9a-f]{64}', original['rowSha256'])
        and row['kind'] == 'mo2-launch' and not ({'scenarioStep', 'interactiveActionId'} & row.keys())
        and reply['serverBootId'] == reservation['serverBootId']
        and set(body) == _REPLY_FIELDS and body['op'] == 'run' and body['reason'] == 'busy'
        and body['busy'] is True and body['applied'] is False
        and running['processScanComplete'] is True and running['pids'] == [] and running['mo2Run'] == []
        and set(operation) == {'id', 'route', 'state', 'callerRunId', 'operationId',
                               'terminal', 'stages', 'httpStatus', 'result'}
        and operation['state'] == 'refused' and operation['terminal'] is True
        and type(operation['httpStatus']) is int and operation['httpStatus'] == 200
        and [item['stage'] for item in stages] == ['accepted', 'running', 'refused']
        and all(type(tick) in (float, int) and math.isfinite(tick) and tick >= 0 for tick in times)
        and times == sorted(times) and json_equal(operation['result'], body),
        'Original Bridge reply does not prove a terminal pre-native busy refusal')
    return identifier, dict(operation, serverBootId=reservation['serverBootId'])


def _inventory(rows):
    from .process_names import VR_ACTIVE_NAMES

    launch_lineage._require(type(rows) is list and rows, 'Complete native refusal process inventory unavailable')
    launch_lineage._require(all(
        type(row) is dict and
        (row == launch_lineage.SENTINEL or
         type(row.get('pid')) is int and 0 < row['pid'] < 2**32
         and type(row.get('parent')) is int and 0 <= row['parent'] < 2**32
         and type(row.get('name')) is str and row['name'] and '\0' not in row['name'])
        for row in rows) and len({row['pid'] for row in rows}) == len(rows),
        'Malformed native refusal process inventory')
    tracked = launch_lineage.GAMES | VR_ACTIVE_NAMES | {'modorganizer.exe'}
    return [row for row in rows if row['name'].casefold() in tracked]


def _observation(observation, target):
    context = observation['context']
    procs = observation['bridgeProcesses']
    ping = observation['ping']
    native_rows = _inventory(observation['nativeProcesses'])
    mutation = observation['bridgeMutation']
    launch_lineage._require(
        json_equal(context, target['context']) and procs['serverBootId'] == context['serverBootId']
        and procs['procs'] == [] and procs['launchedByMO2'] == []
        and type(procs['running']) is int and procs['running'] == 0 and procs['busy'] is None
        and ping['busyKnown'] is True and ping['busy'] is None and ping['mainThread'] == 'ok'
        and mutation is None
        and re.fullmatch(r'[0-9a-f]{64}', observation['bridgeBuildSha256'])
        and len(native_rows) == 1 and native_rows[0]['name'].casefold() == 'modorganizer.exe'
        and native_rows[0]['pid'] == target['manager']['pid']
        and launch_lineage._same(observation['manager'], target['manager']),
        'Bridge or native refusal observation is not idle under the original manager')


def _check(state, dispatch, proof):
    reservation, target = _scope(state, dispatch)
    original = proof['originalJournal']
    identifier, status = _operation(original, reservation)
    readback = proof['readback']
    observations = readback['observations']
    launch_lineage._require(
        type(proof['schemaVersion']) is int and proof['schemaVersion'] == 1 and proof['runId'] == state['id']
        and proof['operationRecordId'] == identifier
        and dispatch.get('operationRecordId', identifier) == identifier
        and target['observedAt'] <= original['row']['at']
        and json_equal(readback['operation'], status)
        and type(observations) is list and len(observations) == 2,
        'Terminal Bridge refusal changed or lacked two original observations')
    for observation in observations:
        _observation(observation, target)
    launch_lineage._require(observations[0]['bridgeBuildSha256'] == observations[1]['bridgeBuildSha256'],
                            'Bridge build changed during refusal verification')


def valid(state, dispatch):
    try:
        _check(state, dispatch, dispatch['refusalProof'])
    except (ValueError, RuntimeError, KeyError, TypeError, AttributeError):
        return False
    return True


def observe(session, dispatch, deadline, *, read, token, native):
    state = session.state
    if (dispatch['outcome'] != 'response-observed'
            or dispatch.get('prelaunchTarget', {}).get('bridgeVersion') not in SUPPORTED_VERSIONS):
        return None
    reservation, target = _scope(state, dispatch)
    original = _original(session, target)
    if original is None:
        return None
    identifier, expected = _operation(original, reservation)
    manager, port = reservation['manager'], target['bridgePort']

    def get(route):
        return read(port, route, token=token, timeout=2.)

    def sample():
        reply, ping, processes = get('session'), get('ping'), get('procs')
        _, context = launch_lineage.verify_context(state, {'session': reply, 'ping': ping}, manager, native=native)
        rows = native.processes()
        return {'context': context, 'ping': ping, 'bridgeProcesses': processes, 'bridgeMutation': reply['mutation'],
                'bridgeBuildSha256': reply['bridgeBuildSha256'], 'nativeProcesses': rows,
                'manager': native.identity(manager['pid'])}

    before = sample()
    operation = get('operations?' + urlencode({'id': identifier}))
    launch_lineage._require(json_equal(operation, expected), 'Retained Bridge refusal changed since the original reply')
    after = sample()
    proof = {'schemaVersion': 1, 'runId': state['id'], 'originalJournal': original, 'operationRecordId': identifier,
             'readback': {'operation': operation, 'observations': [before, after]}}
    _check(state, dispatch, proof)
    launch_receipts._remaining(deadline)
    return proof
