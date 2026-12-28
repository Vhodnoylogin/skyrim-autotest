"""Witness an ordinary engine wait using independent game calendar samples."""
import copy
from contextlib import nullcontext
import re
import time

from .api_contract import qualify_action
from .actor_domain import form
from .platform_client import require_owned_world
from .readiness_state import gameplay_ready
from .semantic_companion import canonical_hash as digest
from .semantic_companion import result_type
from .scenarios import VR_PROBE_KINDS


ACTION = 'wait_game_hours'
OBSERVATION = 'game.calendar'
_ACTION_ID = re.compile(r'[a-z][a-z0-9-]{0,63}\Z')
_MAX_NATIVE_FLOAT = 3.4028234663852886e38
_BEFORE_START_REFUSALS = {'no PlayerCharacter', 'blocked (see the in-game HUD message just shown)'}
OUTCOMES = {
    'verified': frozenset({'elapsed-time-observed'}),
    'calendar-mismatch': frozenset({'cell-changed', 'elapsed-calendar-mismatch', 'hour-clock-disagreed'}),
    'refused': frozenset({'engine-refused', 'owned-world-unverified-before-dispatch', 'wait-scope-refused'}),
    'uncertain': frozenset({'wait-call-failed', 'invalid-wait-receipt', 'post-wait-world-unverified',
                            'wait-scope-unverified'}),
}


def validate(operation, request):
    if request.get('observation') == OBSERVATION:
        if operation != 'world.read' or set(request) != {'observation'}:
            raise ValueError('Game calendar requires an exact world.read observation')
        return True
    if request.get('action') != ACTION:
        return False
    if operation != 'input.perform' or set(request) != {'action', 'actionId', 'hours', 'toleranceGameHours'}:
        raise ValueError('Game wait requires input.perform, an actionId, hours and toleranceGameHours')
    hours, tolerance, action_id = request['hours'], request['toleranceGameHours'], request['actionId']
    if (type(hours) is not int or not 1 <= hours <= 100_000
            or not result_type(tolerance, 'number') or not 0 < tolerance < min(hours, 12)
            or type(action_id) is not str or not _ACTION_ID.fullmatch(action_id)):
        raise ValueError('Game wait needs positive integer hours and an explicit unambiguous calendar tolerance')
    return True


def _world(backend):
    state = backend.s.state
    game = copy.deepcopy(state.get('game'))
    require_owned_world(backend, game)
    return {'runId': state['id'], 'game': game, 'worldGeneration': state['ownedWorldGeneration'], 'port': state['port']}


def _same_world(backend, expected):
    if _world(backend) != expected:
        raise ValueError('Game wait lost its exact owned process, endpoint or world')


def _hours_schema(registry):
    tools = registry.get('tools') if type(registry) is dict else None
    rows = [row for row in tools if type(row) is dict and row.get('name') == 'wait'] if type(tools) is list else []
    row = rows[0] if len(rows) == 1 else {}
    schema = row.get('inputSchema')
    properties = schema.get('properties') if type(schema) is dict else None
    hours = properties.get('hours') if type(properties) is dict else None
    required = schema.get('required', []) if type(schema) is dict else []
    if (type(hours) is not dict or schema.get('type') != 'object' or hours.get('type') != 'integer'
            or type(hours.get('minimum')) is not int or type(hours.get('maximum')) is not int
            or not 1 <= hours['minimum'] <= hours['maximum']
            or (('const' in hours or 'enum' in hours) or
                any(key in hours for key in ('multipleOf', 'oneOf', 'anyOf', 'allOf', 'if', 'not',
                                             'exclusiveMinimum', 'exclusiveMaximum', '$ref')))
            or type(required) is not list or any(key != 'hours' for key in required)
            or row.get('readOnly') is True):
        raise ValueError('DevBench wait does not declare bounded game-time hours')
    return {'minimum': hours['minimum'], 'maximum': hours['maximum'], 'schemaSha256': digest(schema)}


def _qualify(backend, world, hours):
    from .transport import request
    state = backend.s.state
    registry = request(world['port'], 'api/tools', timeout=min(3, backend.remaining()))
    health = request(world['port'], 'api/health', timeout=min(3, backend.remaining()))
    if (type(health) is not dict or type(health.get('pid')) is not int or health['pid'] != world['game']['pid']
            or type(health.get('port')) is not int or health['port'] != world['port']
            or type(health.get('vr')) is not bool
            or health['vr'] != (state['configuration']['game_edition'] == 'vr')):
        raise ValueError('DevBench wait registry differs from the owned game endpoint')
    _same_world(backend, world)
    bounds = _hours_schema(registry)
    if any(not bounds['minimum'] <= value <= bounds['maximum'] for value in hours):
        raise ValueError('Requested game-time hours exceed the registered DevBench bounds')
    capability = {'world': world, 'hours': bounds}
    if state['configuration']['game_edition'] == 'se':
        from . import se_wait
        if scope := se_wait.qualify(backend, world['game']):
            capability['seWait'] = scope
            _same_world(backend, world)
    state['gameWaitCapability'] = capability
    backend.s.save()
    backend.s.log('game-wait-capability', **state['gameWaitCapability'])


def planned_hours(scenario):
    hours, action_ids = [], set()
    for section in ('steps', 'postSteps'):
        for step in scenario.get(section) or ():
            if step.get('tool') != 'platform':
                continue
            args = step.get('args', {})
            request = args.get('request', {})
            if request.get('action') == ACTION:
                validate(args.get('operation'), request)
                kind = scenario.get('kind')
                if ((section == 'postSteps' and kind not in VR_PROBE_KINDS) or
                        (section == 'steps' and kind in VR_PROBE_KINDS)):
                    raise ValueError('Game wait was placed in a section the selected scenario does not execute')
                if request['actionId'] in action_ids:
                    raise ValueError('Game wait action IDs must be unique throughout the scenario')
                action_ids.add(request['actionId'])
                hours.append(request['hours'])
    return hours


def prepare(configuration, scenario):
    """Select the native SE scope only for scenarios that request a game wait."""
    if (configuration.get('game_edition') != 'se' or not isinstance(scenario, dict)
            or not isinstance(scenario.get('steps'), list)):
        return configuration
    for step in scenario['steps']:
        if isinstance(step, dict) and step.get('tool') == 'platform':
            args = step.get('args')
            request = args.get('request') if isinstance(args, dict) else None
            if isinstance(request, dict) and request.get('action') == ACTION:
                from . import se_wait
                return se_wait.prepare(configuration)
    return configuration


def qualify_scenario(session, scenario):
    hours = planned_hours(scenario)
    if hours:
        qualify_action(session, 'game-wait', 12, 10, 'game-wait', 'Game wait capability',
                       lambda b: _qualify(b, _world(b), hours))


def _sample(backend, world):
    _same_world(backend, world)
    requested_at = time.monotonic()
    scene = backend.call('inspect', {'kind': 'scene'})
    received_at = time.monotonic()
    menus = backend.call('menu', {'action': 'list', 'includeFlags': True})
    if not gameplay_ready(scene, menus):
        raise ValueError('Game calendar requires settled owned gameplay and unblocked menus')
    days, hour = scene.get('daysPassed'), scene.get('gameHour')
    if (not result_type(days, 'number') or not 0 <= days <= _MAX_NATIVE_FLOAT
            or not result_type(hour, 'number') or not 0 <= hour <= 24):
        raise ValueError('DevBench provided no usable game calendar')
    cell = form(scene['cell'].get('formId'))
    _same_world(backend, world)
    backend.remaining()
    return {'daysPassed': days, 'gameHour': hour, 'cellFormId': cell,
            'requestedAtMonotonic': requested_at, 'receivedAtMonotonic': received_at}


def observe(backend):
    world = _world(backend)
    return {'calendar': _sample(backend, world), 'evidence': world}


def perform(backend, request):
    validate('input.perform', request)
    session, state = backend.s, backend.s.state
    action_id, hours, tolerance = request['actionId'], request['hours'], request['toleranceGameHours']
    command_id = state.get('activeSemanticCommandId')
    if type(command_id) is not str or not command_id:
        raise ValueError('Game wait requires a frozen scenario step or operator command')
    attempts = state.setdefault('gameWaitAttempts', {})
    if action_id in attempts or any(row.get('commandId') == command_id or row.get('status') in (
            'intent', 'native-returned', 'uncertain') for row in attempts.values()):
        raise ValueError('A matching or unresolved game wait was already recorded; never replay')
    world = _world(backend)
    admitted = state.get('gameWaitCapability', {})
    if admitted.get('world') != world or not admitted['hours']['minimum'] <= hours <= admitted['hours']['maximum']:
        _qualify(backend, world, [hours])
    before = _sample(backend, world)
    entry = {'commandId': command_id, 'actionId': action_id, 'world': world, 'phase': state.get('phase'),
             'request': dict(request), 'before': before, 'status': 'intent'}
    attempts[action_id] = entry
    session.save()
    session.log('game-wait-intent', **entry)

    def outcome(status, code, **measurements):
        entry.update(status=status, reasonCode=code)
        session.save()
        session.log('game-wait-outcome', actionId=action_id, status=status, reasonCode=code,
                    requestedGameHours=hours, **measurements)

    def uncertain(error, code):
        entry['reason'] = str(error)
        try:
            outcome('uncertain', code)
        except Exception as evidence_error:
            error.add_note('Wait evidence persistence failed: ' + str(evidence_error))

    scope = nullcontext()
    if guard := state['gameWaitCapability'].get('seWait'):
        from . import se_wait
        scope = se_wait.guarded(backend, entry, guard)
    sent = False
    code = 'wait-scope-refused'
    try:
        with scope as armed:
            code = 'owned-world-unverified-before-dispatch'
            _same_world(backend, world)
            if armed:
                code = 'wait-scope-refused'
                armed()
            # A gateway timeout can leave a running native wait. Never replay it.
            code = 'wait-call-failed'
            sent = True
            receipt = session.tool('wait', {'hours': hours}, timeout=backend.remaining(), deadline=backend.end)
            entry.update(status='native-returned', receipt=receipt)
            session.save()
            code = 'invalid-wait-receipt'
            refused = (type(receipt) is dict and receipt.get('completed') is False and
                       type(receipt.get('reason')) is str and receipt['reason'] in _BEFORE_START_REFUSALS)
            if not refused and (type(receipt) is not dict or receipt.get('completed') is not True
                                or type(receipt.get('hours')) is not int or receipt['hours'] != hours):
                raise ValueError('Native wait returned no matching completion receipt; never replay')
            code = 'wait-scope-unverified'
    except Exception as error:
        if sent:
            uncertain(error, code)
        else:
            entry['reason'] = str(error)
            outcome('refused', code)
        raise
    if refused:
        entry['reason'] = receipt['reason']
        outcome('refused', 'engine-refused')
        raise ValueError('Native game wait refused: ' + receipt['reason'])
    try:
        after = _sample(backend, world)
    except Exception as error:
        uncertain(error, 'post-wait-world-unverified')
        raise
    elapsed = (after['daysPassed'] - before['daysPassed']) * 24
    hour_delta = after['gameHour'] - before['gameHour']
    clock_error = abs((elapsed - hour_delta + 12) % 24 - 12)
    if before['cellFormId'] != after['cellFormId']:
        reason = 'cell-changed'
    elif elapsed <= 0 or abs(elapsed - hours) > tolerance:
        reason = 'elapsed-calendar-mismatch'
    elif clock_error > tolerance:
        reason = 'hour-clock-disagreed'
    else:
        reason = 'elapsed-time-observed'
    matched = reason == 'elapsed-time-observed'
    wait = {'completed': matched, 'nativeCompleted': True, 'requestedGameHours': hours,
            'elapsedGameHours': elapsed, 'toleranceGameHours': tolerance,
            'clockDisagreementGameHours': clock_error, 'before': before, 'after': after}
    entry['observation'] = wait
    outcome('verified' if matched else 'calendar-mismatch', reason, elapsedGameHours=elapsed)
    if not matched:
        raise ValueError(f'Game wait {reason}: expected {hours} game hours, observed {elapsed:g}')
    return {'wait': wait, 'evidence': {**world, 'actionId': action_id, 'commandId': command_id}}
