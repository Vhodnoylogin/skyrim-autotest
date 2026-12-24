"""One fenced SE movement hold with independent in-motion observations."""

import math
import re
import time
import uuid

from .session_guard import Blocked
from . import inspect_extension
from .actor_domain import form
from .fixture_actors import owned_world as _world
from .platform import Backend
from .scenarios import json_equal, result_type
from .se_gameplay import CONTROLS, DOMAIN, INPUT_CONTRACT, _pap, _ready, require_keyboard_capabilities


ACTION = 'move-hold'
DLL = 'AutotestSELocomotionObserver.dll'
PROVIDER = 'autotest_se_locomotion'
PROTOCOL = 'player-locomotion/1'
RUNTIME = '1.7.104.0'
FENCE = {'version': 1, 'rejectExpiredPress': True, 'releaseGenerationArgument': 'expectedGeneration'}
MODES = ('not-swimming', 'swimming')
MIN_SECONDS = 2
MAX_SECONDS = 50
STEP_OVERHEAD = 18
CLEANUP_RESERVE = 10
SAMPLE_INTERVAL = .5
MAX_GAP_NS = 1_500_000_000
SETTLED_DRIFT = 3
MIN_SAMPLE_ADVANCE = .05
_FORM = re.compile(r'0x[0-9A-F]{8}\Z')
_SHA = re.compile(r'[0-9a-f]{64}\Z')


def policy(value):
    keys = {'devbenchSha256', 'locomotionSha256'}
    if (type(value) is not dict or set(value) != keys
            or any(type(pin) is not str or not _SHA.fullmatch(pin) for pin in value.values())):
        raise ValueError('se_motion requires exact DevBench and SE locomotion DLL SHA-256 pins')
    return value


def staged_pins(value):
    pins = policy(value)
    return {'devbench.dll': pins['devbenchSha256'], DLL.casefold(): pins['locomotionSha256']}


def validate_request(request):
    duration = request['durationSeconds']
    minimum = request['minimumTravelGameUnits']
    if (type(request['direction']) is not str or request['direction'] not in CONTROLS
            or request['locomotion'] not in MODES
            or not result_type(duration, 'number') or not MIN_SECONDS <= duration <= MAX_SECONDS
            or not result_type(minimum, 'number') or not 0 < minimum <= 1_000_000):
        raise ValueError('SE movement hold requires a direction, locomotion mode, bounded duration and positive travel threshold')
    if 'minimumSampledMovementSeconds' in request:
        observed = request['minimumSampledMovementSeconds']
        if not result_type(observed, 'number') or not 0 < observed <= duration:
            raise ValueError('Minimum sampled movement must be positive and no longer than the requested hold')


def planned(scenario, configuration):
    action_ids = set()
    for section in ('steps', 'postSteps'):
        for step in scenario.get(section, ()):
            args = step.get('args', {})
            req = args.get('request', {})
            if step.get('tool') != 'platform' or req.get('domain') != DOMAIN or req.get('action') != ACTION:
                continue
            if (section != 'steps' or args.get('operation') != 'input.perform'
                    or scenario.get('kind') in ('vr-hand-probe', 'vr-mobility-probe')
                    or configuration.get('game_edition') != 'se'):
                raise ValueError('Movement hold requires a standard Skyrim SE scenario step')
            from .se_gameplay import validate
            validate('input.perform', req)
            if step.get('timeout', 20) < req['durationSeconds'] + STEP_OVERHEAD:
                raise ValueError('SE movement hold step timeout must reserve 18 seconds beyond its requested duration')
            if req['actionId'] in action_ids:
                raise ValueError('Each SE movement hold requires a unique actionId')
            action_ids.add(req['actionId'])
    if action_ids:
        policy(configuration.get('se_motion'))
    return bool(action_ids)


def _export(sha256):
    return {
        'kind': inspect_extension.KIND, 'provider': PROVIDER, 'providerVersion': '1.0.0',
        'providerModule': {'basename': DLL, 'sha256': sha256}, 'inputs': [],
        'responseContract': 'owned-snapshot-v2',
        'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['kind', 'action'],
                        'properties': {'kind': {'const': PROVIDER}, 'action': {'enum': ['snapshot', 'capabilities']},
                                       'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
                                       'requestNonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}},
        'resultTypes': {'player.formId': 'string', 'player.baseFormId': 'string', 'player.loaded3D': 'boolean',
                        'player.runtimeHandle': 'integer', 'player.position': 'number[]',
                        'cell.formId': 'string', 'cell.worldspaceFormId': 'string',
                        'locomotion.swimming': 'boolean', 'locomotion.moving': 'boolean',
                        'ui.paused': 'boolean', 'ui.blockingMenu': 'boolean', 'ui.freezeTime': 'boolean'},
    }


def _keyboard(b):
    return require_hold_capability(b.call('input', {'action': 'capabilities'}))


def require_hold_capability(response):
    caps = require_keyboard_capabilities(response, 'down')
    if (not json_equal(caps.get('fencedHold'), FENCE) or 'up' not in caps.get('actions', ())
            or type(caps.get('maximumMaxHoldMs')) is not int or caps['maximumMaxHoldMs'] != 60_000):
        raise ValueError('Native keyboard does not advertise the fenced hold and expiry contract')
    return caps


def require_input_registry(registry):
    tools = registry.get('tools') if type(registry) is dict else None
    if type(tools) is not list or len(tools) > 512:
        raise ValueError('Native keyboard registry is unavailable')
    schemas = [row.get('inputSchema') for row in tools if type(row) is dict and row.get('name') == 'input']
    props = schemas[0].get('properties') if len(schemas) == 1 and type(schemas[0]) is dict else None
    generation = props.get('expectedGeneration') if type(props) is dict else None
    if (not isinstance(generation, dict) or generation.get('type') != 'integer'
            or not json_equal(generation.get('minimum'), 1)):
        raise ValueError('Native input registry is missing the positive expectedGeneration argument')


def _admit(b, world):
    pins = policy(b.s.state['configuration'].get('se_motion'))
    export = _export(pins['locomotionSha256'])
    inspect_extension.validate_export(export)
    image = inspect_extension._module(b, world['game'], {'basename': 'devbench.dll', 'sha256': pins['devbenchSha256']})
    keyboard = _keyboard(b)
    from .runner import request
    registry = request(world['port'], 'api/tools', timeout=min(3, b.remaining()))
    require_input_registry(registry)
    b.s.log('se-motion-input-registry', registry=registry)
    observer = inspect_extension.admit(b, export, world['game'], b.call('inspect', {'kind': 'extensions'}), [{}])
    if _world(b) != world:
        raise ValueError('Owned SE world changed during movement capability admission')
    record = {'world': world, 'devbenchModule': image, 'observer': observer,
              'maximumMaxHoldMs': keyboard['maximumMaxHoldMs'], 'fencedHold': FENCE}
    b.s.state['seMotionCapability'] = record
    b.s.save()
    b.s.log('se-motion-capability', **record)
    return record


def qualify_scenario(session, scenario):
    if not planned(scenario, session.state['configuration']):
        return
    session.phase('qualify-se-movement-hold', 22)
    b = Backend(session, time.monotonic() + 18)
    try:
        _admit(b, _world(b))
    except Exception as error:
        session.log('se-motion-capability-refused', errorType=type(error).__name__, reason=str(error))
        raise Blocked(f'SE movement hold providers unavailable: {error}') from error


def _sample(b, world, export, admission, mode):
    raw, cursor = inspect_extension.snapshot(b, export, {}, world['game'], world['worldGeneration'], admission)
    b.s.state.setdefault('testExtensionReadCursors', {})[PROVIDER] = cursor
    b.s.save()
    return observed_sample(raw, cursor, mode)


def observed_sample(raw, cursor, mode):
    player, cell = raw['player'], raw['cell']
    if (raw.get('protocol') != PROTOCOL or raw.get('edition') != 'se' or raw.get('runtimeVersion') != RUNTIME
            or raw.get('units') != 'skyrim_engine_units' or player['formId'] != '0x00000014'
            or player['baseFormId'] != '0x00000007' or player['loaded3D'] is not True
            or not 0 < player['runtimeHandle'] <= 2**32 - 1 or len(player['position']) != 3
            or any(abs(axis) > 3.403e38 for axis in player['position'])
            or not _FORM.fullmatch(cell['formId']) or cell['formId'] == '0x00000000'
            or not _FORM.fullmatch(cell['worldspaceFormId'])
            or any(raw['ui'][key] is not False for key in ('paused', 'blockingMenu', 'freezeTime'))
            or raw['locomotion']['swimming'] is not (mode == 'swimming')):
        raise ValueError('Native motion sample lacks the expected player, usable game state or locomotion mode')
    return {'player': player['formId'], 'base': player['baseFormId'], 'handle': player['runtimeHandle'],
            'cell': cell['formId'], 'worldspace': cell['worldspaceFormId'], 'position': player['position'],
            'moving': raw['locomotion']['moving'], 'swimming': raw['locomotion']['swimming'],
            'producerNs': cursor['clock'], 'sequence': cursor['sequence'], 'epoch': cursor['epoch'],
            'nonce': raw['sample']['requestNonce']}


def _same_player(sample, baseline):
    keys = ('player', 'base', 'handle', 'cell', 'worldspace', 'epoch')
    if any(sample[key] != baseline[key] for key in keys):
        raise ValueError('Native motion sample crossed a player, cell or world incarnation boundary')


def _status(b, keep=None):
    status = b.call('input', {'action': 'status'})
    if keep is not None:
        keep(status)
    return require_status(status)


def require_status(status):
    if (type(status) is not dict or status.get('contract') != INPUT_CONTRACT or status.get('device') != 'keyboard'
            or status.get('ready') is not True or type(status.get('held')) is not list
            or any(type(row) is not dict for row in status['held'])):
        raise ValueError('Native keyboard status is unavailable')
    return status


def _generation(value):
    return type(value) is int and 0 < value < 2**64


def _lease(b, owner, code, generation=None, keep=None):
    return lease_row(_status(b, keep), owner, code, generation)


def lease_row(status, owner, code, generation=None):
    rows = status['held']
    if len(rows) == 1:
        row = rows[0]
        if (row.get('owner') == owner and type(row.get('scancode')) is int and row['scancode'] == code
                and _generation(row.get('generation')) and generation in (None, row['generation'])
                and type(row.get('remainingMs')) is int and row['remainingMs'] > 0):
            return row
    raise ValueError('Native keyboard has no unique live lease for the exact owner, key and generation')


def _edge(reply, action, owner, code, generation=None):
    if (type(reply) is not dict or reply.get('contract') != INPUT_CONTRACT or reply.get('device') != 'keyboard'
            or reply.get('action') != action or reply.get('owner') != owner
            or type(reply.get('scancode')) is not int or reply['scancode'] != code
            or not _generation(reply.get('generation')) or generation not in (None, reply['generation'])
            or reply.get('accepted') is not True or reply.get('pending') is not False
            or reply.get('released') is not (action == 'up') or reply.get('alreadyHeld', False) is not False
            or type(reply.get('frame')) is not int or reply['frame'] < 0):
        raise ValueError(f'Native keyboard {action} did not confirm the exact fenced edge')
    return reply['generation']


def _movement(samples, minimum):
    """Measure net XY displacement in a contiguous streak with motion in adjacent intervals."""
    streak = []
    best = None
    maximum_gap = 0
    for sample in samples:
        if not sample['moving']:
            streak.clear()
            maximum_gap = 0
            continue
        if streak:
            gap = sample['producerNs'] - streak[-1]['producerNs']
            distance = math.dist(streak[-1]['position'][:2], sample['position'][:2])
            if not 0 < gap <= MAX_GAP_NS or distance <= MIN_SAMPLE_ADVANCE:
                streak.clear()
                maximum_gap = 0
            else:
                maximum_gap = max(maximum_gap, gap)
        streak.append(sample)
        if len(streak) >= 3:
            distance = math.dist(streak[0]['position'][:2], sample['position'][:2])
            if distance >= minimum and (best is None or distance > best['distanceGameUnits']):
                best = {'distanceGameUnits': distance, 'qualifiedSampleCount': len(streak),
                        'sampleSpanNs': sample['producerNs'] - streak[0]['producerNs'],
                        'maximumGapNs': maximum_gap,
                        'firstProducerNs': streak[0]['producerNs'], 'lastProducerNs': sample['producerNs']}
    if best is None:
        raise ValueError('No qualifying horizontal movement was observed during the keyboard hold')
    return best


def sampled_movement(record):
    """Account for all adjacent native sample intervals, without inferring continuous motion."""
    held = record['heldSamples']
    start, end = record['downAcknowledgedHostNs'], record['upIntentHostNs']
    moving_ns = maximum_gap = 0
    counts = {'moving': 0, 'stationary': 0, 'stalled': 0, 'cadenceGap': 0}
    for left, right in zip(held, held[1:]):
        gap = right['producerNs'] - left['producerNs']
        maximum_gap = max(maximum_gap, gap)
        if not 0 < gap <= MAX_GAP_NS:
            counts['cadenceGap'] += 1
        elif not (left['moving'] and right['moving']):
            counts['stationary'] += 1
        elif math.dist(left['position'][:2], right['position'][:2]) <= MIN_SAMPLE_ADVANCE:
            counts['stalled'] += 1
        else:
            counts['moving'] += 1
            moving_ns += gap
    first, last = (held[0], held[-1]) if held else (None, None)
    return {'acknowledgementToReleaseRequestNs': end - start, 'sampleCount': len(held),
            'movingSampleCount': sum(sample['moving'] for sample in held),
            'firstProducerNs': first['producerNs'] if first else None,
            'lastProducerNs': last['producerNs'] if last else None,
            'maximumProducerGapNs': maximum_gap, 'intervalCounts': counts, 'sampledMovementNs': moving_ns,
            'hostDelayBeforeFirstReadNs': first['hostRequestedNs'] - start if first else None,
            'hostDelayAfterLastReplyNs': end - last['hostReceivedNs'] if last else None,
            'continuousMovementProven': False}


def hold_duration_ns(seconds):
    return math.ceil(seconds * 1_000_000_000)


def settled_pair(before, after):
    return (before is not None and not (before['moving'] or after['moving'])
            and 0 < after['producerNs'] - before['producerNs'] <= MAX_GAP_NS
            and math.dist(before['position'][:2], after['position'][:2]) <= SETTLED_DRIFT)


def _hold(b, world, args, duration, observe, record, save):
    """Send one down and one generation-fenced up, even on an observation failure."""
    owner, code = args['owner'], args['key']
    generation = None
    original_error = None
    motion = Backend(b.s, b.end - CLEANUP_RESERVE)
    if motion.remaining() < duration + 1:
        raise TimeoutError('Insufficient step time for SE movement and its release reserve')
    save('intent', downRequest=args, downIntentHostNs=time.monotonic_ns())
    try:
        down = motion.call('input', args)
        record['downReceipt'] = down
        generation = _edge(down, 'down', owner, code)
        down_at_ns = time.monotonic_ns()
        save('held', downAcknowledgedHostNs=down_at_ns)
        stop_ns = down_at_ns + hold_duration_ns(duration)
        stop = stop_ns / 1_000_000_000
        if stop + .1 >= motion.end:
            raise TimeoutError('First keyboard poll consumed the planned motion window')
        sample_at = down_at_ns / 1_000_000_000 + .15
        while stop - sample_at > .25:
            delay = sample_at - time.monotonic()
            if delay > 0:
                motion.pause(delay)
            now = time.monotonic()
            if stop - now <= .25:
                break
            sample_backend = Backend(b.s, min(stop, now + 1.4))
            if _world(sample_backend) != world:
                raise ValueError('Owned world changed during the movement hold')
            bracket = {'index': len(record['heldSamples'])}
            record['incompleteSample'] = bracket
            before = _lease(sample_backend, owner, code, generation,
                            keep=lambda status: bracket.update(leaseBeforeStatus=status))
            started = time.monotonic_ns()
            sample = observe(sample_backend)
            finished = time.monotonic_ns()
            bracket.update(observation=sample, hostRequestedNs=started, hostReceivedNs=finished)
            after = _lease(sample_backend, owner, code, generation,
                           keep=lambda status: bracket.update(leaseAfterStatus=status))
            sample_backend.remaining()
            earlier = record['heldSamples']
            ceiling = earlier[-1]['leaseAfterRemainingMs'] if earlier else args['maxHoldMs']
            if not 0 < after['remainingMs'] <= before['remainingMs'] <= ceiling:
                raise ValueError('Native keyboard lease grew or exceeded the original hold bound')
            proof = {**sample, 'hostRequestedNs': started, 'hostReceivedNs': finished,
                     'leaseGeneration': generation, 'leaseBeforeRemainingMs': before['remainingMs'],
                     'leaseAfterRemainingMs': after['remainingMs'],
                     'leaseBeforeStatus': bracket['leaseBeforeStatus'], 'leaseAfterStatus': bracket['leaseAfterStatus']}
            record['heldSamples'].append(proof)
            record.pop('incompleteSample')
            save('held')
            b.s.log('se-motion-held-sample', actionId=record['actionId'], sample=proof)
            sample_at = max(sample_at + SAMPLE_INTERVAL, time.monotonic() + .05)
        while (remaining_ns := stop_ns - time.monotonic_ns()) > 0:
            motion.pause(remaining_ns / 1_000_000_000)
    except BaseException as error:
        original_error = error
        record['holdError'] = {'type': type(error).__name__, 'reason': str(error)}
        raise
    finally:
        try:
            # A later world/process is outside this key's authority, even if currently reachable.
            if _world(b) != world:
                raise ValueError('Cannot release a movement key against a different world')
            if generation is None:
                generation = _lease(b, owner, code, keep=lambda status: record.update(recoveryLeaseStatus=status))['generation']
            up = {'action': 'up', 'key': code, 'owner': owner, 'expectedGeneration': generation}
            save('release-intent', upRequest=up, upIntentHostNs=time.monotonic_ns())
            receipt = b.call('input', up)
            record['upReceipt'] = receipt
            _edge(receipt, 'up', owner, code, generation)
            save('release-acknowledged')
            if _status(b, lambda status: record.update(releaseKeyboardStatus=status))['held']:
                raise ValueError('Synthetic keyboard is not neutral after the scoped movement release')
            save('released', keyboardNeutral=True)
        except BaseException as release_error:
            save('uncertain', releaseError={'type': type(release_error).__name__, 'reason': str(release_error)})
            if original_error is None:
                raise
            original_error.add_note(f'Movement release was not fully certified: {release_error}')


def perform(b, request):
    world = _world(b)
    state = b.s.state
    command_id = state.get('activeSemanticCommandId')
    if state['configuration'].get('game_edition') != 'se' or type(command_id) is not str or not command_id:
        raise ValueError('SE movement hold requires an owned SE world and a frozen semantic command')
    attempts = state.setdefault('seMotionAttempts', {})
    action_id = request['actionId']
    if action_id in attempts or any(row['status'] not in ('released', 'completed') for row in attempts.values()):
        raise ValueError('SE movement hold already attempted or unresolved; never replay')

    admission = state.get('seMotionCapability', {})
    if admission.get('world') != world:
        admission = _admit(b, world)
    pins = policy(state['configuration']['se_motion'])
    if inspect_extension._module(b, world['game'], {'basename': 'devbench.dll', 'sha256': pins['devbenchSha256']}) != admission['devbenchModule']:
        raise ValueError('DevBench module changed after movement admission')
    export = _export(pins['locomotionSha256'])
    scene, _ = _ready(b)
    if _pap(b, 'Game', 'IsMovementControlsEnabled', [], 'bool') is not True:
        raise ValueError('SE movement controls are currently disabled')
    control = CONTROLS[request['direction']]
    code = _pap(b, 'Input', 'GetMappedKey', ['string', 'int'], 'int', [control, 0])
    if type(code) is not int or not 1 <= code <= 255 or not any(
            type(key) is dict and key.get('scancode') == code and key.get('engineDevice') == 'keyboard'
            for key in _keyboard(b).get('keys', ())):
        raise ValueError('Movement control has no supported actual keyboard mapping: ' + control)
    baseline_status = _status(b)
    if baseline_status['held']:
        raise ValueError('Native keyboard must be neutral before movement')
    mode = request['locomotion']
    baseline = _sample(b, world, export, admission['observer'], mode)
    if baseline['moving'] or baseline['cell'] != form(scene['cell']['formId']) or _world(b) != world:
        raise ValueError('SE movement requires a stationary player in the same qualified gameplay cell')

    def observe(backend):
        sample = _sample(backend, world, export, admission['observer'], mode)
        _same_player(sample, baseline)
        return sample

    record = {'evidenceVersion': 1, 'actionId': action_id, 'commandId': command_id, 'world': world, 'control': control,
              'requestedDurationSeconds': request['durationSeconds'], 'locomotion': mode,
              'baseline': baseline, 'baselineKeyboardStatus': baseline_status, 'heldSamples': []}

    def save(status, **fields):
        record.update(status=status, **fields)
        attempts[action_id] = record
        b.s.save()

    duration = request['durationSeconds']
    args = {'action': 'down', 'key': code, 'owner': 'autotest-motion-' + uuid.uuid4().hex,
            'maxHoldMs': math.ceil((duration + CLEANUP_RESERVE) * 1000)}
    _hold(b, world, args, duration, observe, record, save)
    sampled = sampled_movement(record)
    save('released', sampledMovement=sampled)
    b.s.log('se-motion-sampled-coverage', actionId=action_id, sampledMovement=sampled)
    if _world(b) != world:
        raise ValueError('SE world changed before the post-release sample')
    settle = Backend(b.s, min(b.end, time.monotonic() + 3))
    previous = None
    while True:
        sample = observe(settle)
        if settled_pair(previous, sample):
            save('released', settled=[previous, sample])
            break
        previous = sample
        settle.pause(.2)
    movement = _movement(record['heldSamples'], request['minimumTravelGameUnits'])
    required = hold_duration_ns(request.get('minimumSampledMovementSeconds', 0))
    if sampled['sampledMovementNs'] < required:
        save('released', movement=movement)
        raise ValueError(f"Sampled movement was {sampled['sampledMovementNs']} ns, below the declared minimum {required} ns")
    if _world(b) != world:
        raise ValueError('SE world changed before movement evidence was committed')
    save('completed', movement=movement)
    b.s.log('se-motion-completed', actionId=action_id, movement=movement)
    return record.copy()
