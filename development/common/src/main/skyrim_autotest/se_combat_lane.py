"""Prepare the measured level SE combat lane and retain its native readback."""

import copy
import math
import re

from .session_guard import fence_devbench
from . import actor_domain, fixture_anchor, inspect_extension, se_camera
from .fixture_actors import PLAYER
from .platform_client import owned_world
from .readiness_state import gameplay_ready
from .semantic_companion import canonical_hash as digest
from .semantic_companion import json_equal


ACTION = 'prepare-combat-lane'
AIM_POLICY = 'level-east-v1'
AIM_EVIDENCE_VERSION = 3
MOVE_ACTION = 'cycle-forward'
TARGET_TAG = 'cycle-target'
POSITION = [-2545.295166015625, 1536.0069580078125, 6976.4326171875]
OFFSET = [88.6240234375, 14.0439453125, .4326171875]
ANGLE = [0., 0., 90.]
DAGGER = '0x0001397E'
_CELL = fixture_anchor.CELL
_EAST = math.radians(90)
_ANGLE_LIMIT = math.radians(1)


def _require(predicate, message):
    if not predicate:
        raise ValueError(message)


def _near(value, target, tolerance):
    return (type(value) is list and len(value) == 3
            and all(type(axis) in (int, float) and math.isfinite(axis) for axis in value)
            and math.dist(value, target) <= tolerance)


def _level(yaw, pitch):
    return abs(yaw - _EAST) <= _ANGLE_LIMIT and abs(pitch) <= _ANGLE_LIMIT


def motion(state, world):
    record = state.get('seMotionAttempts', {}).get(MOVE_ACTION, {})
    settled = record.get('settled', ())
    _require(record.get('status') == 'completed' and record.get('control') == 'Forward'
             and record.get('keyboardNeutral') is True and json_equal(record.get('world'), world)
             and type(record.get('movement', {}).get('distanceGameUnits')) in (float, int)
             and record['movement']['distanceGameUnits'] >= 20
             and type(settled) is list and len(settled) == 2
             and all(sample.get('cell') == _CELL and sample.get('player') == PLAYER['reference']
                     and sample.get('moving') is False for sample in settled),
             'SE combat lane requires the completed exact ordinary movement and neutral release')
    return record


def _check_anchor(state, world):
    anchor = state.get('fixtureAnchor', {})
    target = anchor.get('target', {})
    _require(anchor.get('recipe') == fixture_anchor.RECIPE and anchor.get('status') == 'prepared'
             and all(json_equal(anchor.get(name), world[name]) for name in ('runId', 'game', 'worldGeneration'))
             and all(target.get(k) == v for k, v in fixture_anchor.TARGET.items()),
             'SE combat lane requires this run’s qualified stock QA anchor')
    return anchor


def _identity(probe, expected, ref):
    identity, row, raw = probe
    _require(json_equal(identity, expected) and raw.get('phase') == 'skse_main_thread_task'
             and raw.get('space') == 'world' and raw.get('units') == 'skyrim_engine_units'
             and row.get('cellForm') == _CELL,
             'SE combat lane lost its exact owned entity or native QASmoke sample')
    if ref == PLAYER['reference']:
        _require(row.get('baseForm') == PLAYER['base'] and row.get('loaded3D') is True,
                 'SE combat lane player is not loaded with the admitted base')
    else:
        form = row.get('identity', {})
        _require(row.get('baseForm') == '0x0000003B'
                 and form.get('sourcePlugin') == fixture_anchor.TARGET['plugin']
                 and actor_domain.form(form.get('localFormId')) == '0x0002A1B9'
                 and _near(row.get('position'), fixture_anchor.TARGET_POSITION, .01),
                 'SE combat lane marker is not the pinned Dragonborn stock reference')


def _settled(first, last, handle):
    a, b = first['projectionSample'], last['projectionSample']
    return (all(row['playerHandle'] == handle and _near(row['playerPosition'], POSITION, 4)
                and _level(row['yaw'], row['pitch']) for row in (first, last))
            and _near(first['playerPosition'], last['playerPosition'], 1)
            and b['sequence'] > a['sequence'] and b['clock'] - a['clock'] >= 200_000_000
            and a['epoch'] == b['epoch'] and a['requestNonce'] != b['requestNonce'])


def prepare(backend):
    from . import se_gameplay
    from .qualification_run import standard_se_scenario

    session, state = backend.s, backend.s.state
    _require(standard_se_scenario(state.get('scenario'))
             and type(state.get('activeSemanticCommandId')) is str
             and state['activeSemanticCommandId'].startswith('scenario-')
             and 'seCombatLane' not in state and not state.get('ownedLoadTransition')
             and TARGET_TAG not in state.get('seGameplayFixtures', {}),
             'SE combat lane requires the declared standard action before creation or load; no replay')
    with fence_devbench(session):
        world = owned_world(backend)
        anchor = _check_anchor(state, world)
        movement = motion(state, world)
        camera = se_camera.Observer(backend, world, int(_CELL, 16), state['configuration']['se_look']['cameraObserverSha256'])
        fixture_anchor._qualify(backend)
        target = backend.resolve_full_plugin_form(fixture_anchor.TARGET)['runtimeId']
        _require(target == anchor['target']['reference'] and int(target, 16) >> 24 < 0xFE,
                 'SE combat lane stock marker resolution changed')
        player = se_gameplay._player(backend)
        weapon = player['equipped']['right']
        _require(se_gameplay._drawn(player)[0] and weapon and actor_domain.returned_form(weapon) == DAGGER,
                 'SE combat lane requires the actual drawn iron dagger')
        actor, marker = anchor['playerIncarnation'], anchor['target']['incarnation']
        _require(movement['settled'][-1]['handle'] == actor['runtimeHandle'],
                 'SE combat lane movement belongs to a different Player')

        def guard():
            backend.guard_world()
            scene, _ = se_gameplay._ready(backend)
            _require(owned_world(backend) == world and scene['cell']['formId'] == _CELL
                     and not state.get('ownedLoadTransition'), 'SE combat lane lost the original owned world')
            se_gameplay._require_neutral_keyboard(backend)
            for ref, identity in ((PLAYER['reference'], actor), (target, marker)):
                _identity(actor_domain.anchor(backend, ref), identity, ref)

        record = {'prepared': False, 'policy': AIM_POLICY, 'world': world,
                  'playerIncarnation': copy.deepcopy(actor), 'markerIncarnation': copy.deepcopy(marker),
                  'marker': target, 'position': list(POSITION), 'movementAction': MOVE_ACTION,
                  'commandId': state['activeSemanticCommandId'], 'cameraAdmission': camera.admission, 'steps': {}}
        state['seCombatLane'] = record
        session.save()

        from .interactive_bindings import _native_call
        for method, args in (('MoveTo', [{'form': target}, *OFFSET, False]), ('SetAngle', ANGLE)):
            guard()
            record['steps'][method] = 'intent'
            session.save()
            session.log('se-combat-lane-intent', method=method, world=world, selfForm=PLAYER['reference'], arguments=args)
            _native_call(backend, {'script': 'ObjectReference', 'function': method, 'returnType': 'none'},
                         list(args), PLAYER['reference'])
            record['steps'][method] = 'returned'
            session.save()

        guard()
        first = camera.read()
        backend.pause(.21)
        guard()
        last = camera.read()
        _require(_settled(first, last, actor['runtimeHandle']) and owned_world(backend) == world,
                 'SE combat lane did not settle at the verified level east projection')
        record.update(prepared=True, observations=[first, last])
        session.save()
        return {'lane': copy.deepcopy(record)}


def require_current(backend):
    from .qualification_run import standard_se_scenario

    backend.guard_world()
    state = backend.s.state
    world = owned_world(backend)
    lane = state.get('seCombatLane', {})
    _require(standard_se_scenario(state.get('scenario')) and lane.get('prepared') is True
             and lane.get('policy') == AIM_POLICY and json_equal(lane.get('world'), world)
             and json_equal(lane.get('steps'), {'MoveTo': 'returned', 'SetAngle': 'returned'}),
             'Level east aim requires the same prepared SE combat lane')
    return lane


def level_selection(sample, lane):
    camera = sample['camera']
    x, y, z = camera['forward']
    return (sample['player']['cellFormId'] == _CELL and sample['target']['cellFormId'] == _CELL
            and sample['player']['runtimeHandle'] == lane['playerIncarnation']['runtimeHandle']
            and _near(camera['origin'], lane['observations'][-1]['position'], 4)
            and _level(math.atan2(x, y), math.atan2(z, math.hypot(x, y))))


def verify(slot, state, world, movement_slot):
    """Corroborate preparation against the original journal and projected camera replies."""
    from .plugin_forms import resolve_full_plugin_form
    from .qualification_modules import require_image
    from .qualification_se_look import _call, _one
    from .se_gameplay import INPUT_CONTRACT, _drawn

    result = slot['raw']['lane']
    anchor = _check_anchor(state, world)
    movement = motion(state, world)
    _require(slot['proof']['requestAttempts'] == 1 and result['prepared'] is True
             and result['policy'] == AIM_POLICY and json_equal(result, state.get('seCombatLane'))
             and json_equal(result['world'], world) and json_equal(result['position'], POSITION)
             and result['movementAction'] == MOVE_ACTION
             and result['commandId'] == 'scenario-' + digest(slot['proof']['step'])
             and result['marker'] == anchor['target']['reference']
             and json_equal(result['playerIncarnation'], anchor['playerIncarnation'])
             and json_equal(result['markerIncarnation'], anchor['target']['incarnation'])
             and json_equal(result['steps'], {'MoveTo': 'returned', 'SetAngle': 'returned'})
             and json_equal(movement_slot['raw'], movement),
             'SE lane preparation is not bound to the same journal run, stock anchor and movement')
    rows = slot['lookRows']
    prior = movement_slot['proof']['journal']['returnedLine']
    _require(rows and prior < rows[0][0] and rows[-1][0] < slot['proof']['journal']['returnedLine']
             and all(r.get('kind') != 'tool-error' for _, r in rows), 'SE lane evidence is outside its single action')
    port = world['port']
    _require(all(r.get('port') == port for _, r in rows if r.get('kind') == 'tool'),
             'SE lane observations came from a different listener')
    requested = {'MoveTo': [{'form': result['marker']}, *OFFSET, False], 'SetAngle': ANGLE}
    _require(not any(_call(row, 'console') or _call(row, 'input', action='tap') for _, row in rows),
             'SE lane must be prepared by the typed stock route without a console or extra control pulse')

    stock_reads = []

    def read_stock(function, args):
        line, reply = _one(rows, lambda r: _call(r, 'papyrus', script='Game', function=function,
                                                action='call', args=args), 'SE lane typed stock ' + function)
        stock_reads.append(line)
        return reply['result']

    stock = resolve_full_plugin_form(read_stock, fixture_anchor.TARGET['plugin'], fixture_anchor.TARGET['localId'])
    _require(stock['runtimeId'] == result['marker'] and stock_reads[0] < stock_reads[1] < stock_reads[2],
             'SE lane lacks ordered installed Dragonborn full-plugin confirmation')
    indices = {}
    for method, arguments in requested.items():
        intent, marker = _one(rows, lambda r: r.get('kind') == 'se-combat-lane-intent' and r.get('method') == method,
                              method + ' durable intention')
        call, reply = _one(rows, lambda r: _call(r, 'papyrus', script='ObjectReference', function=method, action='call'),
                           method + ' acknowledgement')
        _require(max(prior, stock_reads[-1]) < intent < call and json_equal(marker['world'], world)
                 and marker['selfForm'] == PLAYER['reference'] and json_equal(marker['arguments'], arguments)
                 and json_equal(reply['args'].get('args'), arguments)
                 and json_equal(reply['args'].get('self'), {'form': PLAYER['reference']})
                 and reply['result'].get('called') is True and reply['result'].get('returnedType') == 'none'
                 and 'returned' in reply['result'] and reply['result']['returned'] is None,
                 'SE lane operation lacks the exact one owned typed mutation and acknowledgement')
        for ref, key in ((PLAYER['reference'], 'playerIncarnation'), (result['marker'], 'markerIncarnation')):
            projections = [r['result'] for n, r in rows if prior < n < intent and
                           _call(r, 'inspect', kind='world_observer', refs=[ref])]
            _require(bool(projections), 'SE lane operation has no original pre-intent stock identity sample')
            _identity(actor_domain.anchor_result(projections[-1], ref), result[key], ref)
        _require(any(prior < n < intent and _call(r, 'input', action='status')
                     and json_equal(r['result'].get('contract'), INPUT_CONTRACT)
                     and r['result'].get('ready') is True and r['result'].get('held') == [] for n, r in rows),
                 'SE lane mutation has no original neutral input read')
        scenes = [r['result'] for n, r in rows if prior < n < intent and _call(r, 'inspect', kind='scene')]
        menus = [r['result'] for n, r in rows if prior < n < intent and _call(r, 'menu', action='list')]
        _require(scenes and menus and gameplay_ready(scenes[-1], menus[-1], 'QASmoke')
                 and scenes[-1]['cell']['formId'] == _CELL,
                 'SE lane mutation lacks original unblocked QASmoke readiness')
        indices[method] = call
        prior = call

    players = [r['result'] for n, r in rows if stock_reads[-1] < n < indices['MoveTo']
               and _call(r, 'inspect', kind='player')]
    _require(players and players[-1].get('playerLoaded') is True and _drawn(players[-1])[0]
             and players[-1]['equipped']['right']['formId'] == DAGGER and
             players[-1]['equipped']['right']['formType'] == 'WEAP',
             'SE lane lacks the original drawn iron dagger before repositioning')

    pin = state['configuration']['se_look']['cameraObserverSha256']
    export = se_camera.export(pin)
    observed = result['cameraAdmission']
    require_image(se_camera.MODULE.casefold(), pin, observed['module'], mapped_only=True)
    cap_line, caps = _one(rows, lambda r: _call(r, 'inspect', kind=se_camera.PROVIDER, action='capabilities'),
                          'SE lane native projection capabilities')
    regs = [r['result'] for n, r in rows if n < cap_line and _call(r, 'inspect', kind='extensions')]
    _require(bool(regs), 'SE lane projection requires the original extension registry')
    inspect_extension.require_registration(regs[-1], se_camera.PROVIDER, export['inputSchema'])
    token, epoch = inspect_extension.require_capabilities(export, caps['result'], world['game'], [])
    _require(json_equal(observed, {'module': observed['module'], 'session': token, 'epoch': epoch,
                                  'inputSchemaSha256': digest(export['inputSchema']),
                                  'capabilities': se_camera.CAPABILITIES})
             and all(json_equal(caps['result'].get(k), v) for k, v in se_camera.CAPABILITIES.items()),
             'SE lane projection capability differs from its exact native image')
    seen = []
    previous = None
    for n, r in rows:
        if not _call(r, 'inspect', kind=se_camera.PROVIDER, action='snapshot'):
            continue
        nonce = r['args'].get('requestNonce')
        _require(prior < n and type(nonce) is str and re.fullmatch('[0-9a-f]{32}', nonce)
                 and inspect_extension._matches(export['inputSchema'], r['args']),
                 'SE lane projection is not a fresh post-mutation native snapshot')
        cursor = inspect_extension.snapshot_cursor(export, {}, r['result'], world['game'],
                                                  world['worldGeneration'], observed, nonce)
        inspect_extension.require_fresh_snapshot(previous, cursor)
        view = se_camera.projected_view(r['result'], int(_CELL, 16))
        seen.append((n, {**view, 'projectionSample': {'requestNonce': nonce, **cursor}}))
        previous = cursor
    _require(len(seen) == 2 and json_equal(result['observations'], [item[1] for item in seen])
             and _settled(seen[0][1], seen[1][1], result['playerIncarnation']['runtimeHandle']),
             'SE lane needs exactly two original settled level projection samples')
    return {'movementLine': movement_slot['proof']['journal']['returnedLine'],
            'moveLine': indices['MoveTo'], 'angleLine': indices['SetAngle'],
            'projectionLines': [item[0] for item in seen]}
