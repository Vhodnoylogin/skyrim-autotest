"""Retire the mobility probe's grip fixture before ordinary gameplay resumes."""

import copy
import math
import time

from .session_guard import fence_devbench
from . import hardware, native, vr_pickup
from .fixture_anchor import CELL, TRANSITION_RECIPE
from .platform import Backend
from .readiness_state import OFFICIAL_MENU_CONTRACT, gameplay_ready, menus_block_gameplay, world_loaded
from .reference_state import form
from .vr_grip_observation import BASE, PLAYER


ROLES = ('hmd', 'left', 'right')
OBSERVE = {'device': 'vrTrackedSet', 'action': 'observe'}
MENU = {'action': 'list', 'includeFlags': True}
SCENE = {'kind': 'scene'}
ROLLOVER = 'WSActivateRollover'
CELL_ID = form(CELL)
MAX_SECONDS = 8
BRACKET_NS = 200_000_000
PARK_RECIPE = 'right-controller-away-v1'
# Standing OpenVR coordinates in metres. Turn the controller's local forward
# (-Z) upwards and keep the wrist away from the forward drop site.
RIGHT_PARK_MATRIX = (1, 0, 0, .44, 0, 0, -1, 1.35, 0, 1, 0, .20)


def observed_frame(observed, expected):
    """Check the pose as well as the masks that driver release clears."""
    if (type(expected) is not dict or type(observed) is not dict
            or type(expected.get('originCode')) is not int
            or observed.get('originCode') != expected['originCode']):
        return False
    for role in ROLES:
        first, last = expected.get(role), observed.get(role)
        if (type(first) is not dict or type(last) is not dict
                or any(row.get(key) is not True for row in (first, last)
                       for key in ('connected', 'valid', 'available'))
                or first.get('trackingResult') != 200 or last.get('trackingResult') != 200
                or type(first.get('index')) is not int or last.get('index') != first['index']):
            return False
        wanted, actual = first.get('matrix'), last.get('matrix')
        if (any(type(matrix) is not list or len(matrix) != 12
                or any(type(value) not in (float, int) or not math.isfinite(value) for value in matrix)
                for matrix in (wanted, actual))
                or max(abs(a - b) for a, b in zip(wanted, actual, strict=True)) > .01):
            return False
    return (len({expected[role]['index'] for role in ROLES}) == 3
            and not hardware.active(expected) and vr_pickup.input_matches(observed, expected, 'right'))


def park_frame(neutral):
    """Derive the neutral-input frame to calibrate before creating the object."""
    frame = copy.deepcopy(neutral)
    frame['right']['matrix'] = list(RIGHT_PARK_MATRIX)
    return frame


def is_park_frame(frame):
    return observed_frame(frame, frame) and frame['right']['matrix'] == list(RIGHT_PARK_MATRIX)


def pick_status(raw, sample, reference):
    """Return clear or held-by-pick for the exact, still-live disposable fixture."""
    picking = raw.get('vrPicking', {})
    fields = {'status': 'available', 'phase': 'skse_main_thread_task',
              'space': 'world', 'units': 'skyrim_engine_units'}
    if type(picking) is not dict or any(picking.get(key) != value for key, value in fields.items()):
        raise ValueError('VR grip native pick observation is unavailable')
    devices = picking.get('devices')
    if type(devices) is not dict or set(devices) != {'headset', 'left', 'right'}:
        raise ValueError('VR grip native pick does not cover all three devices')
    clear = True
    for role, row in devices.items():
        if type(row) is dict and row.get('targetStatus') == 'none' and 'target' in row and row['target'] is None:
            continue
        if not vr_pickup.exact_selection(sample, reference, role):
            raise ValueError('VR grip native pick has an unavailable or foreign target')
        clear = False
    return 'clear' if clear else 'selected'


def readiness(scene, menus):
    """Only a well-formed rollover may settle during the read-only window."""
    if not world_loaded(scene, 'QASmoke') or form(scene['cell'].get('formId')) != CELL_ID:
        raise ValueError('VR grip continuation lost the ready destination cell')
    if gameplay_ready(scene, menus, 'QASmoke'):
        return 'ready'
    if type(menus) is not dict or menus.get('messageBoxOpen') is not False:
        raise ValueError('VR grip continuation encountered an unknown modal')
    names = menus.get('openMenus')
    if type(names) is not list or names.count(ROLLOVER) != 1:
        raise ValueError('VR grip continuation encountered a different gameplay blocker')
    without = {**menus, 'openMenus': [name for name in names if name != ROLLOVER]}
    key = 'blockedBy' if menus.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT else 'menuStates'
    rows = menus.get(key)
    if (type(rows) is not list or any(type(row) is not dict for row in rows)
            or sum(row.get('name') == ROLLOVER for row in rows) != 1
            or key == 'blockedBy' and len(rows) != 1):
        raise ValueError('VR grip rollover has no exact native blocker receipt')
    without[key] = [row for row in rows if row.get('name') != ROLLOVER]
    if menus_block_gameplay(without):
        raise ValueError('VR grip continuation has another gameplay blocker')
    return 'rollover'


def reference_stage(sample, expected):
    row = sample['raw']['refs'][1]
    if expected == 'live' and sample['itemInWorld']:
        return
    if row.get('status') == 'available' and form(row.get('cellForm')) == CELL_ID:
        if expected == 'disabled' and row['disabled'] and not row['deleted']:
            return
        if expected == 'retired' and row['deleted'] and not row['loaded3D']:
            return
    if expected == 'retired' and row.get('status') == 'unavailable':
        return  # reference_sample joined the exact original reference and absence reason
    raise ValueError('VR grip does not have an exact ' + expected + ' fixture observation')


def calibrate(session, controller, frame):
    """Retain actual observations of the parked pose before creating the test object."""
    if not is_park_frame(frame):
        raise ValueError('VR grip park calibration requires the neutral away pose')
    deadline = time.monotonic() + 4
    backend = Backend(session, deadline)
    with fence_devbench(session):
        backend.guard_world()
        controller.confirm_current(deadline)
        scene = backend.call('inspect', SCENE)
        menus = backend.call('menu', MENU)
        observed = backend.call('input', OBSERVE).get('frame')
        if readiness(scene, menus) != 'ready' or not observed_frame(observed, frame):
            raise ValueError('VR grip could not observe a playable calibrated neutral pose')
        backend.guard_world()
    session.log('vr-grip-continuation-calibrated', frame=frame, poseRecipe=PARK_RECIPE,
                port=session.state['port'])


class _Retirement:
    def __init__(self, session, frame, reference, deadline):
        self.s = session
        self.state = session.state
        self.frame = frame
        self.ref = reference
        self.backend = Backend(session, deadline)
        self.previous = self.state['vrGripGeometry']['after-release']
        self.world = self.previous['world']
        self.profile = self.state['testProfile']
        self.transition = self.state['probeFixtureTransition']
        self.capability = self.state['vrGripCapability']

    def guard(self):
        state, world = self.state, self.world
        if (state.get('id') != world['runId'] or state.get('game') != world['game']
                or state.get('port') != world['port'] or state.get('ownedWorldGeneration') != world['worldGeneration']
                or state.get('testProfile') != self.profile or not native.alive(world['game'])
                or state.get('probeFixtureTransition') is not self.transition or state.get('ownedLoadTransition')
                or state.get('probeObject') != self.ref or state.get('interactiveSession')
                or not self.profile or self.transition.get('completed') is not True
                or self.transition.get('worldInvalidated') is True):
            raise ValueError('VR grip continuation lost its original profile, game or world')
        events = self.backend.guard_world()
        if any(row.get('topic') == 'scene.cellLoaded' for row in events):
            self.transition['worldInvalidated'] = True
            self.s.save()
            raise ValueError('VR grip continuation crossed a cell transition')
        self.backend.remaining()

    def observe(self, stage, expected):
        self.guard()
        raw = self.backend.call('inspect', {'kind': 'world_observer', 'refs': [PLAYER, self.ref]})
        sample = vr_pickup.reference_sample(raw, self.world, self.ref, BASE, self.previous)
        if (sample['cell'] != CELL_ID or sample['sessionId'] != self.capability['sessionId']
                or raw.get('observerVersion') != self.capability['observerVersion']):
            raise ValueError('VR grip continuation lost the admitted World Observer epoch')
        reference_stage(sample, expected)
        pick = pick_status(raw, sample, self.ref)
        scene = self.backend.call('inspect', SCENE)
        menus = self.backend.call('menu', MENU)
        ready = readiness(scene, menus)
        actual = self.backend.call('input', OBSERVE).get('frame')
        if not observed_frame(actual, self.frame):
            raise ValueError('VR grip continuation did not observe the calibrated neutral pose')
        self.guard()
        self.previous = sample
        observed = {key: sample[key] for key in ('sampleId', 'producerMonotonicNs')}
        self.s.log('vr-grip-continuation-observed', stage=stage, pick=pick, readiness=ready, **observed)
        return observed if ready == 'ready' and pick == 'clear' else None

    def bracket(self, stage, expected, controller):
        first = None
        while True:
            if controller is not None:
                controller.confirm_current(self.backend.end)
            current = self.observe(stage, expected)
            if current is None:
                first = None
            elif first is None:
                first = current
            elif current['producerMonotonicNs'] - first['producerMonotonicNs'] >= BRACKET_NS:
                return [first, current]
            self.backend.pause(.21)

    def mutate(self, function, args):
        self.guard()
        attempts = self.state['vrGripContinuation']['attempts']
        attempts.append(function)
        self.s.save()
        self.s.log('vr-grip-continuation-intent', function=function, reference=self.ref)
        reply = self.backend._pap_response('ObjectReference', function, args, self.ref)
        if (reply.get('called') is not True or 'returned' not in reply or reply['returned'] is not None
                or reply.get('returnedType', '').casefold() != 'none' or reply.get('blockedBy')):
            raise ValueError('VR grip ' + function + ' has no exact typed acknowledgement')
        self.guard()


def retire(session, controller, frame, reference):
    """Park the controllers and continue only after verified one-shot retirement."""
    state = session.state
    if (state.get('vrGripContinuation') is not None or state.get('driverBackend') != 'file'
            or state.get('probeObjectLive') is not True or state.get('probeObject') != reference
            or state.get('configuration', {}).get('vr_grip_fixture_transition') != TRANSITION_RECIPE
            or state['probeFixtureTransition'].get('nativeMarker', {}).get('status') != 'verified'
            or not is_park_frame(frame) or not controller.release_receipt):
        raise ValueError('VR grip continuation requires one calibrated and released owned marker probe')
    end = time.monotonic() + MAX_SECONDS
    if 'deadline' in state:
        end = min(end, time.monotonic() + state['deadline'] - time.time())
    controller.deadline = controller.release_deadline = end
    action = _Retirement(session, frame, reference, end)
    record = {'status': 'pending', 'world': action.world, 'profile': action.profile,
              'reference': reference, 'attempts': [], 'poseRecipe': PARK_RECIPE}
    state['vrGripContinuation'] = record
    session.save()
    session.log('vr-grip-continuation-start', schemaVersion=2, **action.world, world=action.world,
                profile=action.profile, reference=reference, base=BASE, cell=CELL, poseRecipe=PARK_RECIPE,
                cursor=action.transition['cursor'])
    try:
        with fence_devbench(session), controller.scope():
            action.guard()
            publication = controller.publish(copy.deepcopy(frame), MAX_SECONDS)
            record['beforeDisable'] = action.bracket('before-disable', 'live', controller)
            controller.confirm_current(end)
            action.mutate('Disable', [False])
            if action.observe('before-delete', 'disabled') is None:
                raise ValueError('VR grip fixture could not be retired safely after Disable')
            controller.confirm_current(end)
            action.mutate('Delete', [])
            state['probeObjectLive'] = False
            session.save()
        if not controller.release_receipt:
            raise ValueError('VR grip continuation could not prove owned neutral release')
        with fence_devbench(session):
            record['afterRelease'] = action.bracket('after-release', 'retired', None)
        record.update(status='verified', publication=publication, release=controller.release_receipt)
    except Exception as error:
        record.update(status='refused', reason=str(error))
        session.save()
        session.log('vr-grip-continuation-refused', reason=str(error))
        raise
    session.save()
    session.log('vr-grip-continuation-completed', reference=reference, cursor=action.transition['cursor'], **{
        key: record[key] for key in ('world', 'profile', 'beforeDisable', 'afterRelease', 'poseRecipe')
    })
