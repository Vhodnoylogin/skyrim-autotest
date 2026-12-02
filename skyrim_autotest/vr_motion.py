"""One bounded forward input through an owned virtual OpenVR file driver."""
from copy import deepcopy
import math
import re
import time

from .scenarios import result_type


DOMAIN = 'vr-gameplay'
ACTION = 'move-hold'
MIN_SECONDS = 1
MAX_SECONDS = 2
STEP_OVERHEAD = 16
MAX_TIMEOUT = 32
CLEANUP_RESERVE = 5
MAX_SETTLED_DRIFT = 3
DEVICE = 'virtual-openvr-file'
_SHA = re.compile(r'[0-9a-f]{64}\Z')
_TOKEN = re.compile(r'[0-9a-f]{32}\Z')


def policy(value):
    if (type(value) is not dict or set(value) != {'role', 'devbenchSha256', 'observerSha256'}
            or value['role'] not in ('left', 'right')
            or any(type(value[key]) is not str or not _SHA.fullmatch(value[key])
                   for key in ('devbenchSha256', 'observerSha256'))):
        raise ValueError('vrMoveHold requires an explicit controller role and exact DevBench and World Observer DLL pins')
    return value


def module_pins(value):
    value = policy(value)
    return {'devbench.dll': value['devbenchSha256'], 'skyrimworldobserver.dll': value['observerSha256']}


def validate_request(request):
    required = {'domain', 'action', 'direction', 'durationSeconds', 'minimumTravelGameUnits'}
    if type(request) is not dict or set(request) != required or request['domain'] != DOMAIN or request['action'] != ACTION:
        raise ValueError('VR routed input requires one exact forward move-hold request')
    duration, minimum = request['durationSeconds'], request['minimumTravelGameUnits']
    if (request['direction'] != 'forward' or not result_type(duration, 'number')
            or not MIN_SECONDS <= duration <= MAX_SECONDS
            or not result_type(minimum, 'number') or not 10 <= minimum <= 1_000_000):
        raise ValueError('VR move-hold requires forward, a 1–2 second sampling interval and at least 10 game units')


def require_file_backend(state):
    if ((state.get('driverBackend'), state.get('inputBackend')) != ('file', 'driver')
            or state.get('configuration', {}).get('game_edition', 'vr') != 'vr'):
        raise ValueError('vrMoveHold requires the owned VR virtual OpenVR file adapter')


def _require_focus(session, world):
    from . import native

    result = native.focus_owned(world['game'], activate=False)
    session.log('vr-routed-motion-focus', result=result)
    if result.get('focused') is not True:
        raise ValueError('Owned VR foreground unavailable during movement; no focus change or action replay')


def _native_bool(backend, script, function, values=()):
    from .interactive_bindings import _metadata, _native_call

    entry = {'script': script, 'function': function, 'scope': 'global',
             'params': ['string'] if values else [], 'returnType': 'bool'}
    _metadata(backend, entry)
    return _native_call(backend, entry, list(values), None)


def _input(backend, expected, role, *, wait=False):
    from .vr_pickup import input_matches

    while True:
        reply = backend.call('input', {'device': 'vrTrackedSet', 'action': 'observe'})
        if reply.get('source') != 'physical_openvr':
            raise ValueError('Original game-context OpenVR input observation is unavailable')
        if input_matches(reply.get('frame'), expected, role):
            return reply
        if not wait or backend.remaining() <= .04:
            raise ValueError('Game-context OpenVR axes/buttons do not match the owned publication')
        backend.pause(.03)


def _horizontal(first, second):
    return math.dist(first['position'][:2], second['position'][:2])


def perform(session, request, action_id, deadline, settings, verify_source):
    """Execute exactly one forward pulse and retain its independent movement receipt."""
    from . import hardware, inspect_extension, mobility_probe, vr_control
    from .api_contract import validate_observer_descriptor
    from .fixture_actors import owned_world
    from .platform import Backend
    from .readiness_state import gameplay_ready

    validate_request(request)
    config = policy(settings)
    state, role = session.state, config['role']
    require_file_backend(state)
    owner = state.get('hardwareOwner')
    frame = deepcopy(state.get('hardwareFrame'))
    driver_pin = state.get('driverManifest', {}).get('dllSha256')
    if (type(owner) is not str or not _TOKEN.fullmatch(owner) or type(frame) is not dict
            or frame.get('_owner') != owner or type(frame.get('_command')) is not str
            or not _TOKEN.fullmatch(frame['_command']) or hardware.active(frame)
            or type(driver_pin) is not str or not _SHA.fullmatch(driver_pin)):
        raise ValueError('Owned pinned VR driver and a neutral current frame are required')

    attempts = state.setdefault('vrMotionAttempts', {})
    movement_id = 'routed-' + action_id
    if movement_id in attempts or any(attempt['status'] not in ('completed', 'released') for attempt in attempts.values()):
        raise ValueError('VR movement already attempted or unresolved; no replay')

    active_end = deadline - CLEANUP_RESERVE
    backend = Backend(session, active_end)
    world = owned_world(backend)
    modules = {name: inspect_extension._module(backend, world['game'], {'basename': name, 'sha256': sha})
               for name, sha in module_pins(config).items()}
    descriptor = validate_observer_descriptor(backend.call('inspect', {'kind': 'extensions'}))
    scene = backend.call('inspect', {'kind': 'scene'})
    if not gameplay_ready(scene, backend.call('menu', {'action': 'list', 'includeFlags': True})):
        raise ValueError('VR movement requires a ready gameplay scene')
    if _native_bool(backend, 'Game', 'IsMovementControlsEnabled') is not True:
        raise ValueError('VR movement controls are disabled')
    ini = {key: _native_bool(backend, 'Utility', 'GetINIBool', [key]) for key in (
        'bDirectMovementWithWands:VRInput', 'bEnableTouchpadQuickTeleport:VRInput')}
    if ini != {'bDirectMovementWithWands:VRInput': True, 'bEnableTouchpadQuickTeleport:VRInput': False}:
        raise ValueError('VR move-hold requires the admitted direct-wand layout without quick teleport')

    controller = vr_control.Control(session, deadline=active_end, release_deadline=deadline)
    start_driver = controller.observe_neutral(owner, frame['_command'])
    start_input = _input(backend, frame, role)
    motion = mobility_probe.PlayerMotion(session)
    a = motion.read(active_end)
    backend.pause(.2)
    b = motion.read(active_end)
    if b['world'] != world or b['cell'] != scene['cell'].get('formId') or _horizontal(a, b) > MAX_SETTLED_DRIFT:
        raise ValueError('VR movement requires a stationary player in the admitted scene')
    duration = request['durationSeconds']
    if backend.remaining() < duration + 2:
        raise TimeoutError('VR movement lease no longer fits before neutral cleanup')
    _require_focus(session, world)
    if owned_world(backend) != world:
        raise ValueError('VR world changed before movement publication')

    forward = deepcopy(frame)
    forward[role]['controller'].update(pressed=1 << 32, touched=1 << 32,
                                        axes=[[0, 1], [0, 0], [0, 0], [0, 0], [0, 0]])
    record = {'actionId': movement_id, 'commandId': action_id, 'world': world, 'backend': DEVICE,
              'role': role, 'control': 'vive-trackpad-north', 'requestedSampleIntervalSeconds': duration,
              'providerImages': modules, 'driverBundleSha256': driver_pin, 'observerDescriptor': descriptor,
              'loadedControlSettings': ini, 'baseline': [a, b], 'baselineDriver': start_driver,
              'baselineGameInput': start_input}
    attempts[movement_id] = record

    def save(status, **fields):
        record.update(status=status, **fields)
        session.save()

    save('input-intent')
    try:
        with controller.scope():
            verify_source()
            active = controller.publish(forward, duration + 2)
            save('input-acknowledged', activeDriver=active)
            lease = active['initialPublication']['expiresTickMs']
            held_end = min(active_end, time.monotonic() + (lease - hardware.tick_ms()) / 1000)
            held = Backend(session, held_end)
            press = _input(held, forward, role, wait=True)
            first = motion.read(held_end)
            held.pause(duration)
            _require_focus(session, world)
            last = motion.read(held_end)
            still_pressed = _input(held, forward, role)
            current = controller.confirm_current(held_end)
            save('held-observed', heldSamples=[first, last], pressGameInput=press,
                 heldGameInput=still_pressed, currentDriver=current)
    except BaseException:
        save('uncertain', neutralDriver=controller.release_receipt)
        raise
    save('release-acknowledged', neutralDriver=controller.release_receipt)
    try:
        end = Backend(session, deadline)
        neutral = _input(Backend(session, min(deadline, time.monotonic() + .75)), frame, role, wait=True)
        p = motion.read(deadline)
        end.pause(.2)
        q = motion.read(deadline)
        _require_focus(session, world)
        if (_horizontal(p, q) > MAX_SETTLED_DRIFT or q['world'] != world or owned_world(end) != world):
            raise ValueError('VR position did not settle in the same world after neutral release')
    except BaseException:
        save('uncertain')
        raise
    distance = _horizontal(first, last)
    save('released', neutralGameInput=neutral, settled=[p, q], horizontalDistanceGameUnits=distance)
    if distance < request['minimumTravelGameUnits']:
        raise ValueError('No qualifying horizontal VR movement during the confirmed input')
    save('completed')
    session.log('vr-routed-motion-completed', actionId=movement_id, distanceGameUnits=distance)
    return record.copy()

