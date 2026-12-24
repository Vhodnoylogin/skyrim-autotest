"""Aim the ordinary SE camera using bounded relative input and native readback."""

import math
import re
import time
import uuid

from .session_guard import Blocked
from . import inspect_extension
from .fixture_actors import owned_world
from .platform import Backend
from .scenarios import json_equal, result_type


ACTION = 'look-at-fixture'
DOMAIN = 'se-gameplay'
TOOL = 'se_look_input'
DRIVER_CONTRACT = 'devbench-se-look-input/1'
MODULE = 'AutotestSELookObserver.dll'
PROVIDER = 'autotest_se_look'
PROTOCOL = 'se-gameplay-aim/1'
MAX_COUNTS = 64
MAX_TIMEOUT_MS = 1000
_CALIBRATION_COUNTS = 12
_ANGLE_PER_PULSE = math.radians(12)
_SETTLED_ANGLE = math.radians(.1)
COMBAT_AIM_EVIDENCE_VERSION = 2
_COMBAT_CENTER_COSINE = math.cos(math.radians(8))
_FORM = re.compile(r'0x[0-9A-F]{8}\Z')
_SHA256 = re.compile(r'[a-f0-9]{64}\Z')


def policy(value):
    required = {'devbenchSha256', 'observerSha256'}
    if (type(value) is not dict or not required <= set(value) <= required | {'cameraObserverSha256'}
            or any(type(pin) is not str or not _SHA256.fullmatch(pin) for pin in value.values())):
        raise ValueError('se_look requires exact DevBench and SE look DLL SHA-256 pins and accepts a camera DLL pin')
    return value


def staged_pins(value):
    pins = policy(value)
    result = {'devbench.dll': pins['devbenchSha256'], MODULE.casefold(): pins['observerSha256']}
    if 'cameraObserverSha256' in pins:
        from .se_camera import MODULE as camera_module
        result[camera_module.casefold()] = pins['cameraObserverSha256']
    return result


def planned(scenario, configuration):
    required = False
    for section in ('steps', 'postSteps'):
        for step in scenario.get(section, ()):
            if step.get('tool') != 'platform':
                continue
            args = step['args']
            request = args.get('request', {})
            if request.get('domain') != DOMAIN or not (request.get('action') == ACTION or request.get('nativeAim') is True):
                continue
            if (configuration.get('game_edition') != 'se' or section != 'steps'
                    or args.get('operation') != 'input.perform'
                    or scenario.get('kind') in ('vr-hand-probe', 'vr-mobility-probe')):
                raise ValueError('Native gameplay aiming requires a standard Skyrim SE input step')
            required = True
    if required:
        policy(configuration.get('se_look'))
    return required


def _export(pin):
    return {'kind': inspect_extension.KIND, 'provider': PROVIDER, 'providerVersion': '1.0.0',
            'providerModule': {'basename': MODULE, 'sha256': pin}, 'responseContract': 'owned-snapshot-v2',
            'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['kind', 'action'],
                            'properties': {'kind': {'const': PROVIDER}, 'action': {'enum': ['snapshot', 'capabilities']},
                                           'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
                                           'requestNonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'},
                                           'targetFormId': {'type': 'string', 'pattern': '^0x[0-9a-fA-F]{1,8}$'}}},
            'inputs': ['targetFormId'],
            'resultTypes': {'player': 'object', 'camera': 'object', 'target': 'object', 'crosshair': 'object'}}


def _input_schema(b, world):
    from .runner import request
    registry = request(world['port'], 'api/tools', timeout=min(3, b.remaining()))
    schema = require_input_schema(registry)
    b.s.log('se-look-input-registry', registry=registry)
    return schema


def require_input_schema(registry):
    rows = registry.get('tools') if type(registry) is dict else None
    matches = [row for row in rows if type(row) is dict and row.get('name') == TOOL] if type(rows) is list else []
    schema = matches[0].get('inputSchema') if len(matches) == 1 and matches[0].get('readOnly') is not True else None
    props = schema.get('properties') if type(schema) is dict and schema.get('type') == 'object' else None
    action = props.get('action') if type(props) is dict else None
    if (type(action) is not dict or action.get('type') != 'string'
            or not json_equal(action.get('enum'), ['capabilities', 'pulse'])
            or schema.get('additionalProperties') is not False):
        raise ValueError('SE relative look input is missing from the native registry')
    for name, low, high in (('dx', -MAX_COUNTS, MAX_COUNTS), ('dy', -MAX_COUNTS, MAX_COUNTS),
                            ('timeoutMs', 100, MAX_TIMEOUT_MS), ('expectedCellId', 1, 2**32 - 1)):
        field = props.get(name)
        if (type(field) is not dict or field.get('type') != 'integer'
                or not json_equal(field.get('minimum'), low) or not json_equal(field.get('maximum'), high)):
            raise ValueError('SE relative look input has different native bounds for ' + name)
    nonce = props.get('requestNonce', {})
    if nonce.get('type') != 'string' or nonce.get('pattern') != '^[0-9a-f]{32}$':
        raise ValueError('SE relative look input has a different request nonce schema')
    return schema


def require_input_capability(caps):
    expected = {'contract': DRIVER_CONTRACT, 'action': 'capabilities', 'available': True,
                'maximumDeltaCounts': MAX_COUNTS, 'maximumTimeoutMs': MAX_TIMEOUT_MS,
                'injection': 'Skyrim.BSInputEventQueue.MouseMoveEvent'}
    if type(caps) is not dict or any(not json_equal(caps.get(key), value) for key, value in expected.items()):
        raise ValueError('SE relative look input did not advertise the exact input-poll contract')


def _admit(b, world):
    from .restart_budget import digest
    pins = policy(b.s.state['configuration'].get('se_look'))
    export = _export(pins['observerSha256'])
    inspect_extension.validate_export(export)
    image = inspect_extension._module(b, world['game'], {'basename': 'devbench.dll', 'sha256': pins['devbenchSha256']})
    schema = _input_schema(b, world)
    caps = b.call(TOOL, {'action': 'capabilities'})
    require_input_capability(caps)
    observer = inspect_extension.admit(b, export, world['game'], b.call('inspect', {'kind': 'extensions'}), [])
    if owned_world(b) != world:
        raise ValueError('Owned world changed during SE aiming admission')
    result = {'world': world, 'devbenchModule': image, 'inputSchemaSha256': digest(schema),
              'inputCapability': caps, 'observer': observer}
    b.s.state['seLookCapability'] = result
    b.s.save()
    b.s.log('se-look-capability', **result)
    return result


def qualify_scenario(session, scenario):
    if not planned(scenario, session.state['configuration']):
        return
    session.phase('qualify-se-gameplay-aim', 22)
    b = Backend(session, time.monotonic() + 18)
    try:
        _admit(b, owned_world(b))
    except Exception as error:
        session.log('se-look-capability-refused', errorType=type(error).__name__, reason=str(error))
        raise Blocked(f'SE gameplay aim providers unavailable: {error}') from error


def _vector(value):
    return (type(value) is list and len(value) == 3
            and all(result_type(item, 'number') and abs(item) <= 1e12 for item in value))


def _dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def _angles(direction, camera):
    horizontal = _dot(direction, camera['right'])
    depth = _dot(direction, camera['forward'])
    return (math.atan2(horizontal, depth),
            math.atan2(_dot(direction, camera['up']), math.hypot(horizontal, depth)))


def _target_direction(sample):
    camera = sample['camera']
    direction = [target - eye for target, eye in zip(sample['target']['center'], camera['origin'])]
    if math.hypot(*direction) < .01:
        raise ValueError('SE aim target centre is indistinguishable from the camera origin')
    return direction


def _target_error(sample):
    return _angles(_target_direction(sample), sample['camera'])


def _combat_centered(sample):
    direction = _target_direction(sample)
    forward = sample['camera']['forward']
    scale = math.hypot(*direction) * math.hypot(*forward)
    return scale > 0 and _dot(direction, forward) >= _COMBAT_CENTER_COSINE * scale


def _basis(camera):
    axes = [camera.get(key) for key in ('right', 'up', 'forward')]
    return (_vector(camera.get('origin')) and all(_vector(axis) for axis in axes)
            and all(abs(_dot(left, right) - (index == other)) <= .005
                    for index, left in enumerate(axes) for other, right in enumerate(axes)))


def _id(value, zero=False):
    return type(value) is str and _FORM.fullmatch(value) is not None and (zero or value != '0x00000000')


def _ref_identity(row):
    return (row['formId'], row['baseFormId'], row['runtimeHandle'], row['cellFormId'])


def _valid_ref(row):
    return (all(_id(row.get(key)) for key in ('formId', 'baseFormId', 'cellFormId'))
            and type(row.get('runtimeHandle')) is int and 0 < row['runtimeHandle'] < 2**32)


def _selected(sample):
    hit, target = sample['crosshair'], sample['target']
    if hit['formId'] == target['formId'] and hit['runtimeHandle'] != target['runtimeHandle']:
        raise ValueError('SE crosshair returned the target FormID with a different runtime handle')
    return hit['status'] == 'available' and hit['formId'] == target['formId']


def observed_sample(raw, cursor, fixture, initial=None):
    """Validate scene geometry and identity for the observed player and fixture."""
    player, camera, target, crosshair = (raw[key] for key in ('player', 'camera', 'target', 'crosshair'))
    status = crosshair.get('status')
    valid_hit = (_id(crosshair.get('formId')) and type(crosshair.get('runtimeHandle')) is int
                 and 0 < crosshair['runtimeHandle'] < 2**32) if status == 'available' else (
                     status in ('none', 'unavailable') and crosshair.get('formId') == '0x00000000'
                     and type(crosshair.get('runtimeHandle')) is int and crosshair['runtimeHandle'] == 0)
    radius = target.get('radius')
    if (raw.get('protocol') != PROTOCOL or raw.get('edition') != 'se' or raw.get('runtimeVersion') != '1.7.104.0'
            or raw.get('units') != 'skyrim_engine_units' or not _valid_ref(player) or not _valid_ref(target)
            or player['formId'] != '0x00000014' or player['baseFormId'] != '0x00000007'
            or player['cellFormId'] != target['cellFormId'] or target['formId'] != fixture['reference']
            or target['baseFormId'] != fixture['base']
            or target['runtimeHandle'] != fixture['incarnation']['runtimeHandle']
            or not _basis(camera) or not _vector(target.get('center'))
            or not result_type(radius, 'number') or not 0 < radius <= 1e9 or not valid_hit):
        raise ValueError('SE aim sample lacks the exact player, target, camera basis or native crosshair')
    sample = {'player': player, 'camera': camera, 'target': target, 'crosshair': crosshair,
              'nonce': raw['sample']['requestNonce'], 'sequence': cursor['sequence'],
              'epoch': cursor['epoch'], 'producerNs': cursor['clock']}
    if initial is not None and (
            any(_ref_identity(sample[key]) != _ref_identity(initial[key]) for key in ('player', 'target'))
            or sample['epoch'] != initial['epoch']):
        raise ValueError('SE aim sample crossed the player, target or cell lifetime')
    return sample


def require_mouse_pulse(receipt, wire):
    if (type(receipt) is not dict or receipt.get('contract') != DRIVER_CONTRACT
            or receipt.get('action') != 'pulse' or receipt.get('queued') is not True
            or receipt.get('requestNonce') != wire['requestNonce'] or type(receipt.get('frame')) is not int
            or receipt['frame'] < 0 or not json_equal(receipt.get('dx'), wire['dx'])
            or not json_equal(receipt.get('dy'), wire['dy'])
            or not json_equal(receipt.get('cellId'), wire['expectedCellId'])):
        raise ValueError('SE aim input did not return its exact queued native event')


class Aim:
    def __init__(self, b, row):
        self.b = b
        self.row = row
        self.world = owned_world(b)
        self.session = b.s
        state = b.s.state
        pins = policy(state['configuration'].get('se_look'))
        self.export = _export(pins['observerSha256'])
        self.admission = state.get('seLookCapability', {})
        if self.admission.get('world') != self.world:
            self.admission = _admit(b, self.world)
        self.image = {'basename': 'devbench.dll', 'sha256': pins['devbenchSha256']}
        self.initial = None

    def read(self, backend=None):
        b = backend if backend is not None else self.b
        raw, cursor = inspect_extension.snapshot(b, self.export, {'targetFormId': self.row['reference']},
                                                 self.world['game'], self.world['worldGeneration'], self.admission['observer'])
        state = self.session.state
        state.setdefault('testExtensionReadCursors', {})[PROVIDER] = cursor
        self.session.save()
        sample = observed_sample(raw, cursor, self.row, self.initial)
        if self.initial is None:
            self.initial = sample
        return sample

    def verify_module(self):
        if (owned_world(self.b) != self.world
                or inspect_extension._module(self.b, self.world['game'], self.image) != self.admission['devbenchModule']):
            raise ValueError('DevBench image or owned world changed after SE aiming admission')

    def pulse(self, counts, previous, record):
        self.verify_module()
        timeout = min(MAX_TIMEOUT_MS, int((self.b.remaining() - .15) * 1000))
        if timeout < 100:
            raise TimeoutError('SE aim deadline cannot allow another input-poll request')
        wire = {'action': 'pulse', 'dx': counts[0], 'dy': counts[1], 'timeoutMs': timeout,
                'requestNonce': uuid.uuid4().hex, 'expectedCellId': int(previous['player']['cellFormId'], 16)}
        step = {'request': wire, 'before': previous, 'status': 'intent'}
        record['pulses'].append(step)
        self.session.save()
        receipt = self.b.call(TOOL, wire)
        step['receipt'] = receipt
        self.session.save()
        require_mouse_pulse(receipt, wire)
        after, delta = self.settled_after(previous)
        step.update(status='observed', after=after, cameraDeltaRadians=list(delta))
        self.session.save()
        return after, delta

    def settled_after(self, before):
        b = Backend(self.session, min(self.b.end, time.monotonic() + 2.4))
        prior = None
        while True:
            sample = self.read(b)
            delta = _angles(sample['camera']['forward'], before['camera'])
            if (math.hypot(*delta) > .0001 and prior is not None and math.hypot(*prior) > .0001
                    and math.dist(delta, prior) <= _SETTLED_ANGLE):
                return sample, delta
            prior = delta
            b.pause(.08)


def _calibrate(delta, axis):
    observed = delta[axis]
    if not .0001 < abs(observed) <= math.radians(30) or abs(delta[1 - axis]) > max(.007, .25 * abs(observed)):
        raise ValueError('SE camera response cannot qualify an independent mouse axis')
    return observed / _CALIBRATION_COUNTS


def _counts(error, gains):
    output = []
    for angle, gain in zip(error, gains):
        limit = min(MAX_COUNTS, max(1, int(_ANGLE_PER_PULSE / abs(gain))))
        pulse = round(.72 * angle / gain)
        output.append(max(-limit, min(limit, pulse)))
    if abs(error[0]) > math.radians(30):
        output[1] = 0
    if not any(output):
        raise ValueError('SE aim reached mouse resolution without selecting the exact target')
    return output


def _selection_matches(sample, *, centered):
    return _selected(sample) and (not centered or _combat_centered(sample))


def _exact_selected(aim, sample, *, centered):
    if not _selection_matches(sample, centered=centered):
        return sample, False
    aim.b.pause(.08)
    following = aim.read()
    return following, _selection_matches(following, centered=centered)


def require_selection(b, row, *, aim_policy=None):
    """Independently verify the target at the actual gameplay input boundary."""
    lane = None
    if aim_policy is not None:
        from . import se_combat_lane
        if aim_policy != se_combat_lane.AIM_POLICY or row['kind'] != 'combat':
            raise ValueError('Unsupported SE input aim policy')
        lane = se_combat_lane.require_current(b)
    aim = Aim(b, row)
    aim.verify_module()
    native = aim.read()
    if not _selected(native):
        raise ValueError('Native SE gameplay crosshair does not select the exact gameplay fixture')
    evidence = {}
    if lane is not None:
        if not se_combat_lane.level_selection(native, lane):
            raise ValueError('Native SE input aim left the verified level east combat lane')
        evidence.update(evidenceVersion=se_combat_lane.AIM_EVIDENCE_VERSION, aimPolicy=aim_policy)
    elif row['kind'] == 'combat':
        if not _combat_centered(native):
            raise ValueError('Native SE combat aim is outside the centered target cone')
        evidence['evidenceVersion'] = COMBAT_AIM_EVIDENCE_VERSION
    b.s.log('se-look-activation-target', target=native['target'], crosshair=native['crosshair'],
            nonce=native['nonce'], **evidence)
    return native


def perform(b, request):
    from .se_gameplay import _entry
    tag, action_id = request['referenceTag'], request['actionId']
    state = b.s.state
    current = state.get('seGameplayFixtures', {}).get(tag, {})
    kind = current.get('kind')
    if kind not in ('pickup', 'combat'):
        raise ValueError('SE gameplay aim requires a current disposable fixture tag')
    centered = kind == 'combat'
    lane_policy = request.get('aimPolicy')
    lane = None
    if lane_policy is not None:
        from . import se_combat_lane
        if not centered or lane_policy != se_combat_lane.AIM_POLICY:
            raise ValueError('Unsupported SE fixture aim policy')
        lane = se_combat_lane.require_current(b)
    row = _entry(b, tag, kind)
    command = state.get('activeSemanticCommandId')
    attempts = state.setdefault('seLookAttempts', {})
    if (type(command) is not str or not command or action_id in attempts
            or any(entry['status'] in ('running', 'uncertain') for entry in attempts.values())):
        raise ValueError('SE gameplay aiming requires a new frozen action and no unresolved aiming input')
    aim = Aim(b, row)
    aim.verify_module()
    sample = aim.read()
    record = {'evidenceVersion': COMBAT_AIM_EVIDENCE_VERSION if centered else 1,
              'actionId': action_id, 'commandId': command, 'referenceTag': tag,
              'world': aim.world, 'initial': sample, 'pulses': [], 'status': 'running'}
    if lane is not None:
        record.update(evidenceVersion=se_combat_lane.AIM_EVIDENCE_VERSION, aimPolicy=lane_policy)
    attempts[action_id] = record
    b.s.save()
    try:
        if lane is not None:
            b.pause(.08)
            following = aim.read()
            if any(not _selected(view) or not se_combat_lane.level_selection(view, lane)
                   for view in (sample, following)):
                raise ValueError('Level east combat aim did not retain the exact native target in both samples')
            record.update(status='completed', selected=following, aim={'selected': True, 'reference': row['reference']})
            b.s.save()
            return record.copy()
        gains = []
        for index in range(request['maxPulses'] + 1):
            sample, selected = _exact_selected(aim, sample, centered=centered)
            if selected:
                record.update(status='completed', selected=sample, aim={'selected': True, 'reference': row['reference']})
                b.s.save()
                return record.copy()
            if index >= request['maxPulses']:
                break
            if index < 2:
                counts = [_CALIBRATION_COUNTS if axis == index else 0 for axis in range(2)]
            else:
                counts = _counts(_target_error(sample), gains)
            sample, delta = aim.pulse(counts, sample, record)
            if index < 2:
                gains.append(_calibrate(delta, index))
                record['gainRadiansPerCount'] = gains.copy()
            elif _dot(delta, [count * gain for count, gain in zip(counts, gains)]) <= 0:
                raise ValueError('SE camera stopped responding in the calibrated mouse direction')
        raise ValueError('SE aim pulse budget exhausted without a verified native crosshair target')
    except BaseException as error:
        last = record['pulses'][-1] if record['pulses'] else {}
        record.update(status='uncertain' if last.get('status') == 'intent' else 'failed',
                      failure={'type': type(error).__name__, 'reason': str(error)})
        b.s.save()
        raise
