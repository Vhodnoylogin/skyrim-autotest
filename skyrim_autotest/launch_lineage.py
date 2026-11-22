"""Bind an owned VR launch to its handle-certified, exited SKSE loader's child.

Bridge replies are observations, never permission to launch again. A dead PID,
matching executable path or responding DevBench endpoint alone grants no custody.
"""
import copy
import math
from pathlib import PureWindowsPath
import re
import threading
import time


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


def _context(session_reply, ping):
    _require(type(session_reply) is dict and type(ping) is dict, 'Bridge context unavailable')
    boot, instance = session_reply.get('serverBootId'), session_reply.get('instanceId')
    _require(type(boot) is str and 0 < len(boot) <= 128 and '\0' not in boot and
             type(instance) is str and 0 < len(instance) <= 256 and '\0' not in instance and
             type(session_reply.get('mo2Pid')) is int and 0 < session_reply['mo2Pid'] < 2**32 and
             ping.get('ok') is True and ping.get('game') == 'SkyrimVR' and
             type(ping.get('profile')) is str and ping['profile'] and '\0' not in ping['profile'],
             'Bridge boot/instance/selected profile unavailable')
    return {'serverBootId': boot, 'instanceId': instance, 'mo2Pid': session_reply['mo2Pid'],
            'profilesPath': _path(session_reply.get('profilesPath')), 'profile': ping['profile'],
            'game': ping['game'], 'modsPath': _path(ping.get('modsPath'))}


def _configuration(state):
    config = state.get('configuration', {})
    _require(config.get('game_edition') == 'vr' and
             type(state.get('id')) is str and state['id'] and state.get('ownedGameRestartCount', 0) == 0,
             'Original owned VR run required for loader binding')
    _require(type(state.get('testProfileName')) is str and state['testProfileName'], 'Owned test profile unavailable')
    result = {key: _path(config.get(key)) for key in ('mo2_exe', 'game', 'profiles', 'mods')}
    _require(type(config.get('bridge_port')) is int and 0 < config['bridge_port'] <= 65535,
             'Exact Bridge endpoint unavailable')
    result.update(bridgePort=config['bridge_port'], profile=state['testProfileName'])
    borrowed = state.get('borrowedMO2')
    if borrowed is not None:
        _require(config.get('reuse_test_profile') is True, 'Borrowed MO2 requires the explicit reuse configuration')
        result.update(managerMode='borrowed', borrowedManager=_identity(borrowed))
    else:
        _require(config.get('reuse_test_profile') is not True, 'Configured borrowed MO2 identity unavailable')
        result['managerMode'] = 'owned'
    return result


def _intent(state, config):
    value = state.get('launchIntents', {}).get('game')
    _require(type(value) is dict and type(value.get('at')) in (int, float) and
             math.isfinite(value['at']) and value['at'] > 0 and
             _path(value.get('directory')) == config['game'], 'Original game launch intent unavailable')
    return copy.deepcopy(value)


def record(session, launch, bridge, manager, *, native):
    """Freeze one observed /run reply and {'session': ..., 'ping': ...} context."""
    state = session.state
    _require('launchLineage' not in state, 'Launch lineage cannot be recorded twice')
    cfg = _configuration(state)
    intent = _intent(state, cfg)
    _require(type(bridge) is dict and set(bridge) == {'session', 'ping'}, 'Explicit Bridge session/ping replies required')
    context = _context(bridge['session'], bridge['ping'])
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
    _require(type(launch) is dict and launch.get('started') is True and launch.get('applied') is True and
             launch.get('processHandleOwned') is True and launch.get('serverBootId') == context['serverBootId'],
             'Observed handle-backed launch reply unavailable')
    key = launch.get('key')
    _require(type(key) is str and re.fullmatch(re.escape(context['serverBootId']) + r':p[1-9][0-9]*', key),
             'Exact retained launch key unavailable')
    process = launch.get('process')
    loader = _process(process)
    _require(type(launch.get('pid')) is int and launch['pid'] == loader['pid'] and
             process.get('role') == 'loader' and process.get('evidence') == 'startApplicationHandle' and
             _path(loader['path']) == _path(str(PureWindowsPath(cfg['game']) / 'sksevr_loader.exe')),
             'Exact SKSE loader handle receipt unavailable')
    current = native.identity(loader['pid'])
    _require(current is None or _same(current, loader), 'Loader PID reused or identity differs')
    born = loader['birth'] / 10_000_000 - 11_644_473_600
    _require(born >= intent['at'] - 1, 'Loader predates the original launch intent')
    _require(native.identity(manager['pid']) == manager, 'Owned MO2 changed while recording launch')
    value = {'schemaVersion': 1, 'status': 'recorded', 'runId': state['id'], 'configuration': cfg,
             'intent': intent, 'context': context, 'manager': copy.deepcopy(manager),
             'loader': copy.deepcopy(loader), 'key': key, 'polls': 0}
    with session.lock:
        _require('launchLineage' not in state and _configuration(state) == cfg and _intent(state, cfg) == intent,
                 'Launch authority changed before recording')
        prior = [row for row in state.get('owned', []) if row.get('identity', {}).get('pid') == loader['pid']]
        _require(not prior or len(prior) == 1 and prior[0].get('role') == 'loader' and
                 _same(prior[0]['identity'], loader), 'Conflicting owned loader identity')
        if not prior:
            state.setdefault('owned', []).append({'role': 'loader', 'identity': copy.deepcopy(loader)})
        state['launchLineage'] = value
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


def _candidate(record, reply):
    _require(type(reply) is dict and reply.get('serverBootId') == record['context']['serverBootId'],
             'Retained launch Bridge boot changed')
    rows = reply.get('procs')
    _require(type(rows) is list and 1 <= len(rows) <= 128 and all(type(row) is dict for row in rows),
             'Retained launch registry unavailable or excessive')
    keys = [row.get('key') for row in rows]
    _require(all(type(key) is str for key in keys) and len(set(keys)) == len(keys) and keys.count(record['key']) == 1,
             'Exact retained launch key is missing or ambiguous')
    row = rows[keys.index(record['key'])]
    for other in rows:
        if other is not row:
            _closed(other, record['context']['serverBootId'])
    process = row.get('process')
    loader = _process(process)
    _require(_same(loader, record['loader']) and row.get('pid') == loader['pid'] and row.get('what') == 'SKSE' and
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
                 _path(game['path']) == _path(str(PureWindowsPath(record['configuration']['game']) / 'SkyrimVR.exe')),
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


def _inventory(rows, proof, game, parent):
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
    _require(parent is None and proof['parentPid'] not in pids, 'Certified loader is live, reused or unresolved')
    _require(_same(game, proof['game']), 'Current native game identity differs from the certificate')
    games = [row for row in rows if row['name'].casefold() in GAMES]
    _require(len(games) == 1 and games[0]['pid'] == game['pid'] and
             games[0]['parent'] == proof['parentPid'] and games[0]['name'].casefold() == 'skyrimvr.exe',
             'Foreign/ambiguous game or direct native parent differs')


def observe(session, token, deadline, *, request, native):
    """One bounded read attempt; return admitted identity, or None for known pending."""
    state = session.state
    record = state.get('launchLineage')
    _require(type(record) is dict and record.get('status') == 'recorded' and
             record.get('runId') == state.get('id'), 'Original recorded launch binding unavailable')
    _require(getattr(session, 'heartbeat_thread_id', None) != threading.get_ident(),
             'Loader binding cannot run on the heartbeat thread')
    cfg = record['configuration']
    def authority():
        _require(state.get('phase') == 'wait-devbench' and not state.get('game') and
                 not any(row.get('role') == 'game' for row in state.get('owned', [])) and
                 _configuration(state) == cfg and _intent(state, cfg) == record['intent'] and
                 state.get('launchLineage') is record,
                 'Original run/phase/launch authority changed')
        loaders = [row['identity'] for row in state.get('owned', []) if row.get('role') == 'loader']
        managers = [row['identity'] for row in state.get('owned', []) if row.get('role') == 'mo2']
        _require(len(loaders) == 1 and _same(loaders[0], record['loader']), 'Original owned loader authority changed')
        if cfg['managerMode'] == 'borrowed':
            _require(not managers and _same(state.get('borrowedMO2'), record['manager']),
                     'Original borrowed manager authority changed')
        else:
            _require(len(managers) == 1 and _same(managers[0], record['manager']),
                     'Original owned manager authority changed')
    authority()
    now, wall = time.monotonic(), time.time()
    _require(type(deadline) in (int, float) and math.isfinite(deadline) and deadline > now and
             type(state.get('deadline')) in (int, float) and math.isfinite(state['deadline']) and state['deadline'] > wall,
             'Original launch wait deadline unavailable')
    if 'budget' not in record:
        record['budget'] = {'phaseDeadlineWall': state['deadline'], 'endWall': min(state['deadline'], wall + 150),
                            'endMonotonic': min(deadline, now + 150, now + state['deadline'] - wall)}
    budget = record['budget']
    def remaining():
        authority()
        _require(state['deadline'] == budget['phaseDeadlineWall'], 'Original launch phase deadline changed')
        value = min(deadline, budget['endMonotonic']) - time.monotonic()
        value = min(value, budget['endWall'] - time.time())
        _require(math.isfinite(value) and value > 0, 'Original launch binding deadline expired')
        return value
    remaining()
    _require(type(record.get('polls')) is int and 0 <= record['polls'] < 32, 'Bounded launch binding polls exhausted')
    record['polls'] += 1
    session.save()
    def read(route):
        value = request(cfg['bridgePort'], route, token=token, timeout=min(2., remaining()))
        remaining()
        return value
    def context():
        _require(native.identity(record['manager']['pid']) == record['manager'], 'Owned MO2 identity changed')
        value = _context(read('session'), read('ping'))
        _require(value == record['context'] and native.identity(record['manager']['pid']) == record['manager'],
                 'Owned Bridge boot/instance/test profile changed')
        remaining()
        return value
    before = context()
    first_raw = read('procs')
    proof = _candidate(record, first_raw)
    _require(context() == before, 'Owned Bridge context changed across retained read')
    if proof is None:
        session.log('launch-lineage-pending', key=record['key'], poll=record['polls'], noLaunchReplay=True)
        return None
    def native_proof():
        rows = native.processes(); remaining()
        game = native.identity(proof['game']['pid']); remaining()
        parent = native.identity(proof['parentPid']); remaining()
        _inventory(rows, proof, game, parent)
        return {'rows': rows, 'game': game, 'parent': parent}
    initial_native = native_proof()
    final_raw = read('procs')
    _require(_candidate(record, final_raw) == proof, 'Retained child/lifetime certificate changed')
    _require(context() == before, 'Owned Bridge context changed before commit')
    final_native = native_proof()
    certificate = {'scope': 'exact original dead-loader direct child', 'proof': proof,
                   'context': before, 'firstRetainedProcs': first_raw, 'finalRetainedProcs': final_raw,
                   'initialNative': initial_native, 'finalNative': final_native, 'noRestartOrReplay': True}
    with session.lock:
        remaining()
        _require(native.identity(record['manager']['pid']) == record['manager'] and
                 native.identity(proof['game']['pid']) == final_native['game'] and
                 native.identity(proof['parentPid']) is None, 'Native launch authority changed before commit')
        record.update(status='admitted', certificate=certificate)
        state.setdefault('owned', []).append({'role': 'game', 'identity': copy.deepcopy(final_native['game'])})
        state['game'] = copy.deepcopy(final_native['game'])
        session.save()
    _require(time.monotonic() < min(deadline, budget['endMonotonic']) and time.time() < budget['endWall'],
             'Launch binding deadline expired while persisting admission')
    session.log('launch-lineage-admitted', proof=proof, poll=record['polls'], noLaunchReplay=True)
    return copy.deepcopy(final_native['game'])
