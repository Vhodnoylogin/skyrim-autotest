"""One finite DevBench trajectory for an owned virtual Skyrim VR controller."""
import copy
import math
import re
import time
import uuid

from .session_guard import fence_devbench
from . import hardware, vr_button, vr_hand_world, vr_pickup


ACTION = 'move-vive-hand'
_DEVICE = 'vrTrackedSet'
_FLAGS = ('active', 'starting', 'restoring', 'restorationAttemptActive')
_ROLES = ('hmd', 'left', 'right')
_TRANSLATION = (3, 7, 11)
_DWELL_MS = 200
_OBSERVED_DWELL_MS = 1500
_RETURN_MS = 1200
_TAIL_MS = 100
_CLEANUP_SECONDS = 8


def validate(operation, request):
    if request.get('action') != ACTION:
        return False
    offset = request.get('offsetMetres')
    duration = request.get('durationMs')
    if (operation != 'controller.perform'
            or set(request) - {'observeWorld'} != {'action', 'hand', 'offsetMetres', 'durationMs'}
            or ('observeWorld' in request and request['observeWorld'] is not True)
            or request['hand'] not in ('left', 'right')
            or type(offset) is not list or len(offset) != 3
            or any(type(value) not in (int, float) or not -.45 <= value <= .45 for value in offset)
            or not 0 < math.hypot(*offset) <= .45
            or type(duration) is not int or not 150 <= duration <= 1200):
        raise ValueError('Virtual Vive hand motion requires a hand, a nonzero offset of at most .45 m and 150–1200 ms')
    return True


def planned_observation(step):
    if step.get('tool') != 'platform':
        return False
    args = step.get('args', {})
    request = args.get('request', {})
    return (args.get('operation') == 'controller.perform' and request.get('action') == ACTION
            and request.get('observeWorld') is True)


def require_backend(edition, driver, input_backend):
    if (edition, driver, input_backend) != ('vr', 'file', 'driver'):
        raise ValueError('Virtual Vive hand motion requires the owned VR virtual OpenVR file adapter')


def _dwell(request):
    return _OBSERVED_DWELL_MS if request.get('observeWorld') is True else _DWELL_MS


def minimum_seconds(request):
    return _CLEANUP_SECONDS + (request['durationMs'] + _dwell(request) + _RETURN_MS + _TAIL_MS) / 1000


def frames_for(source, hand, offset, duration, *, dwell=_DWELL_MS):
    """Use matching smoothstep position and velocity and return to the source pose."""
    baseline = {'originCode': source['originCode']}
    for role in _ROLES:
        pose = source[role]
        matrix = pose.get('matrix')
        if (type(matrix) is not list or len(matrix) != 12
                or any(type(value) not in (int, float) or not -100 <= value <= 100 for value in matrix)):
            raise ValueError('Virtual Vive motion requires finite tracked device matrices')
        baseline[role] = {key: pose[key] for key in ('available', 'connected', 'valid', 'index', 'trackingResult')}
        baseline[role].update(matrix=list(matrix), velocity=[0, 0, 0], angularVelocity=[0, 0, 0])
        if role != 'hmd':
            baseline[role]['controller'] = {'packetNumber': pose['controller']['packetNumber'],
                                            'pressed': 0, 'touched': 0, 'axes': [[0, 0] for _ in range(5)]}
    samples = []

    def append(time_ms, fraction, rate):
        frame = copy.deepcopy(baseline)
        moving = frame[hand]
        for index, distance in zip(_TRANSLATION, offset, strict=True):
            moving['matrix'][index] += fraction * distance
        moving['velocity'] = [rate * distance for distance in offset]
        samples.append(dict(frame, tMs=time_ms, seq=len(samples) + 1))

    def leg(start, span, returning):
        for elapsed in (*range(0, span, 25), span):
            u = elapsed / span
            fraction = u**3 * (10 + u * (-15 + 6 * u))
            rate = 30000 * u**2 * (1 - u)**2 / span
            append(start + elapsed, 1 - fraction if returning else fraction, -rate if returning else rate)

    leg(0, duration, False)
    leg(duration + dwell, _RETURN_MS, True)
    return samples


def _contract(row):
    contract = row.get('contract') if isinstance(row, dict) else None
    version = contract.get('version') if isinstance(contract, dict) else None
    return (isinstance(version, dict) and contract.get('name') == 'devbench.input.vrTrackedSet'
            and type(version.get('major')) is int and version['major'] == 1
            and type(version.get('minor')) is int and version['minor'] >= 1
            and row.get('device') == _DEVICE)


def _call(backend, action, **fields):
    return backend.call('input', {'device': _DEVICE, 'action': action, **fields})


def _status(backend):
    row = _call(backend, 'status')
    if (not _contract(row) or row.get('ready') is not True
            or type(row.get('generation')) is not int or row['generation'] < 0
            or any(type(row.get(flag)) is not bool for flag in _FLAGS)):
        raise ValueError('DevBench tracked-set 1.1 status is unavailable')
    return row


def _terminal(status, owner, generation):
    terminal = status.get('lastCompletion')
    if (not any(status[key] for key in _FLAGS) and isinstance(terminal, dict)
            and terminal.get('owner') == owner
            and type(terminal.get('generation')) is int and terminal['generation'] == status['generation']
            and (generation is None or terminal['generation'] == generation)
            and terminal.get('controllerIndicesRestored') is True
            and type(terminal.get('completed')) is bool):
        return terminal
    return None


def _require_focus(backend, baseline):
    from .vr_control import input_window

    if not input_window(backend.s, baseline['game']):
        raise ValueError('Owned Skyrim VR foreground is required for virtual hand motion')


def _at_endpoint(status, owner, generation, expected):
    current = status.get('current')
    return (status['active'] and not any(status[key] for key in _FLAGS[1:])
            and status.get('owner') == owner and status['generation'] == generation
            and type(current) is dict
            and all(type(current.get(key)) is int and current[key] == expected[key]
                    for key in ('seq', 'tMs', 'originCode')))


def _finished(backend, baseline, owner, generation, *, world_before, endpoint_frame, fixture=None):
    measured = None
    while True:
        _require_focus(backend, baseline)
        status = _status(backend)
        if (status['generation'] != generation
                or (status['active'] and status.get('owner') != owner)):
            raise ValueError('DevBench tracked-set generation or owner changed during playback')
        terminal = _terminal(status, owner, generation)
        if terminal is not None:
            if world_before is not None and measured is None:
                raise ValueError('Native VR hand observation missed the held endpoint')
            return terminal, measured
        if not any(status[key] for key in _FLAGS):
            raise ValueError('DevBench tracked-set stopped without matching restored completion')
        if world_before is not None and measured is None and _at_endpoint(status, owner, generation, endpoint_frame):
            endpoint = vr_hand_world.observe(backend, world_before, deadline=min(backend.end, time.monotonic() + 1),
                                             fixture=fixture)
            confirmed = _status(backend)
            if not _at_endpoint(confirmed, owner, generation, endpoint_frame):
                raise ValueError('Native VR hand observation outlasted the held endpoint')
            measured = (endpoint, {'before': status, 'after': confirmed})
        backend.pause(.05)


def _settle_failure(backend, owner, lease, initial_generation):
    status = _status(backend)
    if (lease and status['generation'] == lease['generation']
            and status['active'] and status.get('owner') == owner):
        try:
            _call(backend, 'stop', owner=owner, controlToken=lease['controlToken'])
        except Exception as error:
            backend.s.log('vr-motion-stop-response-unavailable', owner=owner, reason=str(error))
    while True:
        generation = lease['generation'] if lease else None
        terminal = _terminal(status, owner, generation)
        if terminal is not None and status['generation'] > initial_generation:
            return terminal
        if (status['active'] and status.get('owner') != owner
                or generation is not None and status['generation'] > generation):
            raise ValueError('A different VR tracked-set operation is present during cleanup')
        backend.pause(.05)
        status = _status(backend)


def _same_context(backend, world):
    vr_button._same_world(backend, world)
    scene = backend.call('inspect', {'kind': 'scene'})
    menus = backend.call('menu', {'action': 'list', 'includeFlags': True})
    vr_button._ready(scene, menus, None)
    _require_focus(backend, world)


def perform(backend, request, *, fixture=None, prepare=None):
    from .initial_world import guard_checkpoint
    from .platform import Backend
    from .vr_control import Control

    session = backend.s
    state = session.state
    configuration = state.get('configuration', {})
    require_backend(configuration.get('game_edition', 'vr'), state.get('driverBackend'), state.get('inputBackend'))
    observe_world = request.get('observeWorld') is True
    if observe_world:
        vr_hand_world.require_configuration(configuration)
    frame = state.get('hardwareFrame')
    driver_owner = state.get('hardwareOwner')
    if (not isinstance(frame, dict) or not driver_owner or frame.get('_owner') != driver_owner
            or not frame.get('_command') or hardware.active(frame)):
        raise ValueError('Virtual Vive hand motion requires the current owned neutral driver frame')
    command = frame['_command']
    hand = request['hand']
    active = Backend(session, backend.end - _CLEANUP_SECONDS)
    controller = Control(session, deadline=active.end)
    with fence_devbench(session):
        world = guard_checkpoint(active)
        controller.observe_neutral(driver_owner, command)
        before, identities = vr_button._sample(active, frame['originCode'])
        if not vr_pickup.input_matches(before, frame, hand):
            raise ValueError('Both OpenVR controllers must be neutral before virtual hand motion')
        frames = frames_for(before, hand, request['offsetMetres'], request['durationMs'], dwell=_dwell(request))
        duration = frames[-1]['tMs'] + _TAIL_MS
        _same_context(active, world)
        initial = _status(active)
        if any(initial[flag] for flag in _FLAGS):
            raise ValueError('A DevBench tracked-set operation is already in progress')
        world_before = endpoint_frame = claim = None
        if observe_world:
            endpoint_frame = next(row for row in frames if row['tMs'] == request['durationMs'])
            world_before = vr_hand_world.observe(active, fixture=fixture)
            if prepare is not None:
                world_before, claim = prepare(active, world_before)
            _same_context(active, world)
            quiet = _status(active)
            if quiet['generation'] != initial['generation'] or any(quiet[flag] for flag in _FLAGS):
                raise ValueError('DevBench tracked-set changed during the baseline world observation')
        if active.remaining() <= duration / 1000:
            raise TimeoutError('Virtual Vive trajectory does not fit before reserved cleanup')
        if state.get('hardwareFrame', {}).get('_command') != command:
            raise ValueError('Neutral OpenVR command changed before virtual hand motion')

        owner = 'autotest-hand-' + uuid.uuid4().hex
        lease = None
        if claim is not None:
            claim()
        try:
            start = _call(active, 'sequence', owner=owner, frames=frames, tailMs=_TAIL_MS)
            token = start.get('controlToken') if isinstance(start, dict) else None
            if (_contract(start) and start.get('owner') == owner and type(token) is str
                    and re.fullmatch('[0-9a-f]{32}', token) and type(start.get('generation')) is int
                    and start['generation'] > initial['generation']):
                lease = {'controlToken': token, 'generation': start['generation']}
            if (lease is None or start.get('action') != 'sequence' or start.get('queued') is not True
                    or start.get('frameCount') != len(frames) or start.get('durationMs') != duration
                    or start.get('surviveLifecycle') is not False):
                raise ValueError('DevBench did not acknowledge the exact virtual Vive trajectory')
            terminal, measured = _finished(active, world, owner, lease['generation'],
                                           world_before=world_before, endpoint_frame=endpoint_frame, fixture=fixture)
            if (terminal.get('completed') is not True or terminal.get('reason') != 'complete'
                    or terminal.get('frameCount') != len(frames)):
                raise ValueError('DevBench did not complete the virtual Vive trajectory')
        except Exception as error:
            try:
                settled = _settle_failure(backend, owner, lease, initial['generation'])
                session.log('vr-motion-settled-after-error', owner=owner, terminal=settled)
            except Exception as cleanup_error:
                session.log('vr-motion-cleanup-unverified', owner=owner, reason=str(cleanup_error))
                error.add_note('DevBench tracked-set cleanup could not be verified: ' + str(cleanup_error))
            raise

        _same_context(backend, world)
        after, _ = vr_button._sample(backend, frame['originCode'], identities)
        if (not vr_pickup.input_matches(after, frame, hand)
                or any(after[role].get('matrix') != before[role]['matrix'] for role in _ROLES)):
            raise ValueError('The virtual Vive neutral input or tracking pose changed after playback')
        controller = Control(session, deadline=backend.end)
        controller.observe_neutral(driver_owner, command)
        motion = {'hand': hand, 'completed': True, 'durationMs': duration,
                  'terminal': terminal, 'before': before, 'after': after}
        if measured is not None:
            endpoint, status = measured
            world_after = vr_hand_world.observe(backend, endpoint, fixture=fixture)
            if _terminal(_status(backend), owner, lease['generation']) != terminal:
                raise ValueError('DevBench tracked-set changed during the returned world observation')
            motion['worldObservation'] = {
                'before': world_before, 'endpoint': endpoint, 'after': world_after, 'endpointStatus': status,
                'endpointDisplacementGameUnits': vr_hand_world.displacement(world_before, endpoint),
                'returnDisplacementGameUnits': vr_hand_world.displacement(world_before, world_after),
            }
        return {'controllerMotion': motion}
