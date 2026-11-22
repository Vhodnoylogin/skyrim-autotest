"""Bounded gameplay input observations independent of VRIK/HIGGS in a minimal world."""
import copy
import math
import time

from . import hardware, vr_control, vr_probe


def tracked_xyz(device):
    if not isinstance(device, dict) or device.get('valid') is not True:
        raise AssertionError('Game-observed virtual device unavailable')
    matrix = device.get('matrix')
    if not isinstance(matrix, list) or len(matrix) != 12:
        raise AssertionError('Game-observed pose schema unavailable')
    values = [matrix[index] for index in (3, 7, 11)]
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        raise AssertionError('Game-observed pose is not finite')
    return values


class PlayerMotion:
    """Use atomic world samples for a single player's VR movement diagnostic."""

    def __init__(self, session):
        self.session = session
        self.previous = None
        self.world = None

    def read(self):
        from .fixture_actors import owned_world
        from .platform import Backend
        from .runner import Blocked
        from .scenarios import result_type

        b = Backend(self.session, time.monotonic() + 3)
        world = owned_world(b)
        value = b.call('inspect', {'kind': 'world_observer', 'refs': ['0x00000014']})
        b.remaining()
        refs = value.get('refs')
        player = refs[0] if type(refs) is list and len(refs) == 1 and type(refs[0]) is dict else {}
        ref = player.get('identity')
        position = player.get('position')
        cell = player.get('cellForm')
        if (value.get('ok') is not True or value.get('phase') != 'skse_main_thread_task'
                or value.get('units') != 'skyrim_engine_units' or value.get('space') != 'world'
                or type(value.get('observerVersion')) is not str or not value['observerVersion']
                or type(value.get('sessionId')) is not str or not value['sessionId']
                or any(type(value.get(k)) is not int or value[k] <= 0
                       for k in ('loadGeneration', 'sampleId', 'producerMonotonicNs'))
                or player.get('status') != 'available' or player.get('loaded3D') is not True
                or player.get('disabled') is not False or player.get('deleted') is not False
                or player.get('baseForm') != '0x00000007'
                or type(ref) is not dict or ref.get('form') != '0x00000014'
                or type(ref.get('runtimeHandle')) is not int or ref['runtimeHandle'] <= 0
                or type(ref.get('loadGeneration')) is not int or ref['loadGeneration'] != value['loadGeneration']
                or type(cell) is not str or cell == '0x00000000' or len(cell) != 10
                or not cell.startswith('0x') or any(c not in '0123456789ABCDEF' for c in cell[2:])
                or type(position) is not list or len(position) != 3
                or any(not result_type(axis, 'number') for axis in position)):
            raise Blocked('Atomic VR movement observation is unavailable for the exact loaded player')
        sample = {'observerVersion': value['observerVersion'], 'sessionId': value['sessionId'],
                  'loadGeneration': value['loadGeneration'], 'sampleId': value['sampleId'],
                  'producerMonotonicNs': value['producerMonotonicNs'], 'reference': ref['form'],
                  'base': player['baseForm'], 'runtimeHandle': ref['runtimeHandle'],
                  'cell': cell, 'position': position, 'world': world}
        if self.previous is not None:
            stable = ('observerVersion', 'sessionId', 'loadGeneration', 'reference', 'base', 'runtimeHandle', 'cell')
            if (world != self.world or any(sample[k] != self.previous[k] for k in stable)
                    or any(sample[k] <= self.previous[k] for k in ('sampleId', 'producerMonotonicNs'))):
                raise Blocked('VR movement sample is stale or crossed the game, player or cell lifetime')
        self.world, self.previous = world, sample
        return sample


def keyboard_hold(session, key, seconds, sample=None):
    """One owned down/up pair; bounded server lease survives client loss."""
    owner = 'autotest-' + session.state['id']
    session.tool('input', {'device': 'keyboard', 'action': 'down', 'key': key,
                           'owner': owner, 'maxHoldMs': 4000})
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if sample:
                sample()
            time.sleep(min(.05, max(0, end - time.monotonic())))
    finally:
        session.tool('input', {'device': 'keyboard', 'action': 'up', 'key': key, 'owner': owner})


def place_owned_fixture(papyrus, ref, xyz):
    """ObjectReference exposes one SetPosition(x,y,z), not per-axis setters."""
    if not isinstance(ref, str) or int(ref, 16) == 0x14:
        raise ValueError('Fixture placement must not move the player')
    if len(xyz) != 3 or any(type(v) not in (int, float) or not math.isfinite(v) for v in xyz):
        raise ValueError('Fixture position needs three finite coordinates')
    return papyrus('ObjectReference', 'SetPosition', list(xyz), target=ref)


def vr_pick_envelope(snapshot):
    """Only current world samples may authorize a physical activation target."""
    picking = snapshot.get('vrPicking', {})
    if (snapshot.get('ok') is not True or not snapshot.get('sessionId')
            or type(snapshot.get('loadGeneration')) is not int or snapshot['loadGeneration'] < 1
            or type(snapshot.get('sampleId')) is not int
            or picking.get('status') != 'available'
            or picking.get('phase') != 'skse_main_thread_task'
            or picking.get('units') != 'skyrim_engine_units' or picking.get('space') != 'world'):
        raise AssertionError('Current world VR picking sample unavailable')
    return picking


def aim_fixture_position(snapshot, node_name, distance=50):
    picking = vr_pick_envelope(snapshot)
    node = picking.get('nodes', {}).get(node_name, {})
    transform = node.get('world', {})
    origin, rotation = transform.get('translation'), transform.get('rotationRowMajor')
    if (node.get('status') != 'available' or not isinstance(origin, list) or len(origin) != 3
            or not isinstance(rotation, list) or len(rotation) != 9
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in origin + rotation)):
        raise AssertionError('Actual ' + node_name + ' world transform unavailable')
    # Skyrim local +Y forward is a placement candidate, never proof of a target.
    direction = [rotation[1], rotation[4], rotation[7]]
    length = math.sqrt(sum(v*v for v in direction))
    if not .9 <= length <= 1.1:
        raise AssertionError('Primary aim forward basis is not a unit direction')
    return [origin[i] + distance * direction[i] / length for i in range(3)]


def primary_aim_fixture_position(snapshot, distance=50):
    return aim_fixture_position(snapshot, 'primaryAim', distance)


def exact_device_pick(before, after, ref, role):
    try:
        vr_pick_envelope(before)
        picking = vr_pick_envelope(after)
        identity = picking.get('devices', {}).get(role, {})
        target = identity.get('target') or {}
        return (before['sessionId'] == after['sessionId']
                and before['loadGeneration'] == after['loadGeneration']
                and after['sampleId'] > before['sampleId']
                and identity.get('targetStatus') == 'available'
                and target.get('loadGeneration') == after['loadGeneration']
                and int(target.get('form', '0'), 16) == int(ref, 16))
    except (AssertionError, TypeError, ValueError):
        return False


def exact_right_pick(before, after, ref):
    return exact_device_pick(before, after, ref, 'right')


def vive_activation(snapshot):
    """Resolve one supported unmodified input from loaded gameplay bindings."""
    picking = vr_pick_envelope(snapshot)
    nodes = picking.get('nodes', {})
    try:
        points = {role:nodes[role]['world']['translation'] for role in ('primaryAim','rightWand','leftWand')}
        if any(nodes[role].get('status') != 'available' or len(point) != 3
               or any(type(v) not in (int,float) or not math.isfinite(v) for v in point)
               for role,point in points.items()):
            raise ValueError('Invalid rig origin')
        distances = {role:math.dist(points['primaryAim'],points[role+'Wand']) for role in ('right','left')}
        primary = min(distances, key=distances.get)
        if distances[primary] > 10 or distances['left' if primary=='right' else 'right'] - distances[primary] < 10:
            raise ValueError('Ambiguous primary rig')
    except (KeyError,TypeError,ValueError):
        raise AssertionError('Primary physical-controller identity unavailable') from None
    bindings = picking.get('gameplayBindings', {})
    if bindings.get('status') != 'available' or bindings.get('context') != 'gameplay':
        raise AssertionError('Loaded Vive gameplay mappings unavailable')
    roles = {'vivePrimary':primary,'viveSecondary':'left' if primary=='right' else 'right'}
    for event in ('Activate','Teleport Or Activate'):
        candidates=[]
        for device,role in roles.items():
            for mapping in bindings.get('devices', {}).get(device, {}).get(event, []):
                if mapping.get('key') in (2,32,33) and type(mapping.get('key')) is int:
                    if mapping.get('modifier') in (0,65535) and mapping.get('linked') is False:
                        candidates.append({'role':role,'key':mapping['key'],'event':event,
                                           'device':device,'mapping':mapping,'primaryDistances':distances,'primaryRole':primary})
        if len(candidates)==1:
            return candidates[0]
        if candidates:
            raise AssertionError('Activation mapping ambiguous; no guessed input')
    raise AssertionError('No supported physical Vive activation mapping')


def activation_trackpad(binding, settings):
    """Stay outside the live radial deadzone and below teleport activation.

    The qualified VR combined handler requires a non-dead radial coordinate;
    x=0 selects its central activation strip. A centered [0,0] press is ignored.
    Values come from the loaded game, never a modification of player settings.
    """
    if binding['event'] != 'Teleport Or Activate' or binding['key'] != 32:
        return [0, 0]
    lower = settings.get('fDeadzonePercent:VRInput')
    upper = settings.get('fThumbstickTeleportActivateZone:VRInput')
    if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (lower, upper))
            or not 0 <= lower < upper <= 1 or upper-lower < .05):
        raise AssertionError('No qualified trackpad activation interval; no guessed input')
    return [0, (lower+upper)/2]


class ActivationHandFixture:
    """Explicit self-test runtime setting; retain restoration even on apply error."""
    name = 'bActivateWithBothWands:VRInput'

    def __init__(self, papyrus, log):
        self.papyrus, self.log, self.original = papyrus, log, None

    def apply(self, binding, settings, enabled):
        if not enabled or binding['role']==binding['primaryRole'] or settings[self.name] is not False:
            return False
        self.original = False
        self.papyrus('Utility', 'SetINIBool', [self.name, True])
        settings[self.name] = self.papyrus('Utility', 'GetINIBool', [self.name])
        if settings[self.name] is not True:
            raise AssertionError('Explicit runtime activation-hand fixture did not apply')
        self.log('vanilla-pickup-runtime-setting-fixture', name=self.name,
                 before=False, during=True, persisted=False,
                 authority='explicit self-test scenario activationHandFixture')
        return True

    def restore(self):
        if self.original is None:
            return
        self.papyrus('Utility', 'SetINIBool', [self.name, self.original])
        restored = self.papyrus('Utility', 'GetINIBool', [self.name])
        self.log('vanilla-pickup-runtime-setting-restored', name=self.name,
                 restored=restored, expected=self.original, persisted=False)
        if restored is not self.original:
            raise AssertionError('Runtime activation-hand fixture restoration not verified')
        self.original = None


def execute(session, scenario):
    if session.state.get('inputBackend') != 'driver' or session.state.get('driverBackend') != 'file':
        raise ValueError('Mobility probe requires the physical file adapter')
    scene = vr_probe.require_probe_world(session, scenario)
    from .api_contract import qualify
    qualify(session, mobility=True, hand=scenario.get('physicalGrab', False))
    failed = []

    def record(name, passed, observation, required=True):
        session.state['checks'].append({'name': name, 'result': 'passed' if passed else 'failed',
                                         'observation': observation})
        session.save()
        if not passed and required:
            failed.append(name)

    def papyrus(script, function, args=None, target=None):
        value = {'action': 'call', 'script': script, 'function': function, 'args': args or []}
        if target:
            value['self'] = {'form': target}
        return session.tool('papyrus', value)['returned']

    def position():
        return [papyrus('ObjectReference', 'GetPosition' + axis, target='0x14') for axis in 'XYZ']

    def observed():
        return session.tool('input', {'device': 'vrTrackedSet', 'action': 'observe'})['frame']

    controller = vr_control.Control(session)
    from .api_contract import validate_observer_descriptor
    extension = session.tool('inspect', {'kind': 'extensions'})
    descriptor = validate_observer_descriptor(extension)
    session.log('observer-api-qualified', descriptor=descriptor,
                query={'kind': 'world_observer', 'refs': ['0x00000014']},
                schemaSource='registered extension; host core inspect schema is separate')
    motion = PlayerMotion(session)
    initial_player = motion.read()

    record('mobility cell ready', True, scene)
    vr_probe.ensure_owned_focus(session, scenario, 'mobility-owned-focus')
    papyrus('Game', 'EnablePlayerControls', [True] * 8 + [0])
    controls = {name: papyrus('Game', 'Is' + name + 'ControlsEnabled')
                for name in ('Movement', 'Fighting', 'Looking', 'Activate')}
    record('mobility controls enabled', all(controls.values()), controls)
    caps = session.tool('input', {'action': 'capabilities'})
    session.log('mobility-input-capabilities', result=caps)

    frame = hardware.neutral()
    with controller.scope():
        controller.publish(frame, 6)
        time.sleep(1)
        before = observed()
        moved = copy.deepcopy(frame)
        moved['left']['matrix'][3] -= .2
        moved['right']['matrix'][3] += .2
        controller.publish(moved, 6)
        time.sleep(1)
        after = observed()
        for role in ('left', 'right'):
            distance = math.dist(tracked_xyz(before[role]), tracked_xyz(after[role]))
            record('tracked ' + role + ' hand moves', .15 <= distance <= .3,
                   {'before': before[role], 'after': after[role], 'distanceMetres': distance,
                    'domain': 'game-accessed OpenVR tracking; not rendered skeleton proof'})
    with controller.scope():
        controller.publish(frame, 6)
        session.phase('mobility-controller-forward', 35)
        start = motion.read()
        forward = copy.deepcopy(frame)
        forward['left']['controller'].update(pressed=1 << 32, touched=1 << 32,
                                              axes=[[0, 1], [0, 0], [0, 0], [0, 0], [0, 0]])
        publication = controller.publish(forward, 4)
        time.sleep(1.5)
        end = motion.read()
        during = controller.confirm_current()
    distance = math.dist(start['position'][:2], end['position'][:2])
    record('controller forward movement', distance >= 10,
           {'start': start['position'], 'end': end['position'], 'horizontalDistanceEngineUnits': distance,
            'worldSamples': [start, end], 'driverInput': publication, 'driverDuring': during,
            'driverNeutral': controller.release_receipt,
            'input': 'left Vive trackpad north pressed/touched; net displacement in one owned cell'})

    if scenario.get('keyboardDiagnostics', True):
        session.phase('mobility-keyboard-forward', 35)
        start = position()
        keyboard_hold(session, 'W', 1.5)
        end = position()
        record('keyboard forward movement', math.dist(start[:2], end[:2]) >= 10,
               {'start': start, 'end': end, 'horizontalDistanceEngineUnits': math.dist(start[:2], end[:2]),
                'input': 'DevBench BSInputEventQueue W; independent diagnostic, not physical-controller proof'})
        session.phase('mobility-keyboard-jump', 35)
        start = position()
        samples = []
        keyboard_hold(session, 'SPACE', .12, lambda: samples.append(position()))
        end_time = time.monotonic() + 1.2
        while time.monotonic() < end_time:
            samples.append(position())
            time.sleep(.05)
        rise = max([p[2] for p in samples] + [start[2]]) - start[2]
        record('keyboard jump changes height', rise >= 5,
               {'start': start, 'samples': samples, 'maxRiseEngineUnits': rise,
                'input': 'one DevBench SPACE down/up, no scripted jump'})

    session.phase('mobility-controller-jump', 35)
    start = motion.read()
    jump = copy.deepcopy(frame)
    jump['right']['controller'].update(pressed=1 << 32, touched=1 << 32,
                                       axes=[[0, 1], [0, 0], [0, 0], [0, 0], [0, 0]])
    samples = []
    with controller.scope():
        publication = controller.publish(jump, .6)
        time.sleep(.12)
    end_time = time.monotonic() + 1.2
    while time.monotonic() < end_time:
        samples.append(motion.read())
        time.sleep(.05)
    rise = max([p['position'][2] for p in samples] + [start['position'][2]]) - start['position'][2]
    record('controller jump changes height', rise >= 5,
           {'start': start['position'], 'samples': [p['position'] for p in samples], 'maxRiseEngineUnits': rise,
            'worldSamples': [start, *samples], 'driverInput': publication, 'driverNeutral': controller.release_receipt,
            'input': 'one right Vive trackpad north press/release; binding candidate explicitly tested',
            'required': scenario.get('controllerJumpRequired', True)},
           required=scenario.get('controllerJumpRequired', True))

    if scenario.get('observer', True):
        session.phase('mobility-observer', 35)
        record('mobility observer player available', True, initial_player)

    session.phase('mobility-vanilla-pickup', 60)
    base = {'form': '0x0006F993'}
    item_count = papyrus('ObjectReference', 'GetItemCount', [base], target='0x14')
    placed = papyrus('ObjectReference', 'PlaceAtMe', [base, 1, False, False], target='0x14')
    ref = placed.get('formId') if isinstance(placed, dict) else None
    if not isinstance(ref, str):
        raise AssertionError('Vanilla pickup fixture returned no exact reference')
    recorder_started = False
    activation_fixture = ActivationHandFixture(papyrus, session.log)
    try:
        end = time.monotonic() + 10
        while not papyrus('ObjectReference', 'Is3DLoaded', target=ref):
            if time.monotonic() >= end:
                raise AssertionError('Vanilla pickup fixture 3D did not load')
            time.sleep(.1)
        # Actual installed ObjectReference.psc: Motion_Keyframed=4. This keeps
        # the inventory fixture from falling; dynamic HIGGS uses a separate object.
        papyrus('ObjectReference', 'SetMotionType', [4, True], target=ref)
        time.sleep(.3)
        aim = session.tool('inspect', {'kind': 'world_observer', 'refs': ['0x14']})
        binding = vive_activation(aim)
        # Stock picking follows the dominant aim; the combined activation button
        # may live on the secondary controller. Input and selection are separate.
        settings = {name: papyrus('Utility', 'GetINIBool', [name]) for name in (
            'bActivateWithBothWands:VRInput', 'bDirectMovementWithWands:VRInput',
            'bLeftHandedMode:VRInput', 'bEnableTouchpadQuickTeleport:VRInput',
            'bImmediatelyGrabObjectOnActivate:VR')}
        settings.update({name: papyrus('Utility', 'GetINIFloat', [name]) for name in (
            'fThumbstickTeleportActivateZone:VRInput', 'fThumbstickTeleportDeadzone:VRInput',
            'fDeadzonePercent:VRInput')})
        fixture_name = 'bActivateWithBothWands:VRInput'
        if activation_fixture.apply(binding, settings, scenario.get('activationHandFixture', False)):
            aim = session.tool('inspect', {'kind':'world_observer', 'refs':['0x14']})
        selection_role = binding['role'] if settings[fixture_name] is True else binding['primaryRole']
        aim_name = 'primaryAim' if selection_role == binding['primaryRole'] else 'secondaryAim'
        session.log('vanilla-pickup-live-settings', settings=settings,
                    runtimeFixtureApplied=activation_fixture.original is not None,
                    copiedProfileFixture=session.state.get('activationHandStartupFixture'),
                    domain='live Utility INI read; declared runtime/copied-profile fixture recorded separately')
        target = aim_fixture_position(aim, aim_name)
        place_owned_fixture(papyrus, ref, target)
        time.sleep(.5)
        selected = session.tool('inspect', {'kind': 'world_observer', 'refs': [ref]})
        crosshair = papyrus('Game', 'GetCurrentCrosshairRef')
        session.log('vanilla-pickup-aim', reference=ref, position=target, before=aim,
                    selected=selected, cachedPapyrusCrosshair=crosshair, fixtureMotionType=4,
                    placementBasis='actual '+aim_name+' local +Y; exact active-hand target required',
                    binding=binding, settings=settings)
        exact = exact_device_pick(aim, selected, ref, selection_role)
        if scenario.get('recordPickupHandlers', False):
            from . import vr_handler_debug
            vr_handler_debug.collect(session)
        if exact:
            fresh_binding = vive_activation(selected)
            if fresh_binding != binding:
                raise AssertionError('Loaded activation mapping changed before input; no press sent')
            activate = copy.deepcopy(frame)
            trackpad = activation_trackpad(binding, settings)
            activate[binding['role']]['controller'].update(
                pressed=1 << binding['key'], touched=(1 << 32) if binding['key'] == 32 else 0,
                axes=[trackpad, [1 if binding['key']==33 else 0, 0], [0, 0], [0, 0], [0, 0]])
            session.log('vanilla-pickup-binding', binding=binding, exactReference=ref,
                        trackpad=trackpad, liveDeadzone=settings['fDeadzonePercent:VRInput'])
            if scenario.get('recordPickupInput', False):
                from . import input_activity
                input_activity.start(session)
                recorder_started = True
            with controller.scope():
                pickup_input = controller.publish(activate, 2)
                time.sleep(.12)
                input_observed = observed()
                pickup_current = controller.confirm_current()
                grabbed_during_press = papyrus('Game', 'GetPlayerGrabbedRef')
                if scenario.get('recordPickupHandlers', False):
                    vr_handler_debug.collect_runtime(session, 'held')
                selected_during_press = session.tool('inspect', {'kind':'world_observer', 'refs':[ref]})
                actual = input_observed.get(binding['role'], {}).get('controller', {})
                received = (input_observed.get(binding['role'], {}).get('valid') is True
                            and type(actual.get('pressed')) is int
                            and bool(actual['pressed'] & (1 << binding['key'])))
                session.log('vanilla-pickup-physical-input-observed', binding=binding,
                            received=received, frame=input_observed,
                            domain='game-accessed physical OpenVR state, not engine user-event consumption')
                time.sleep(.13)
            if scenario.get('recordPickupHandlers', False):
                time.sleep(.1)
                vr_handler_debug.collect_runtime(session, 'released')
            end = time.monotonic() + 3
            grabbed_samples = []
            while True:
                current = papyrus('ObjectReference', 'GetItemCount', [base], target='0x14')
                grabbed_samples.append(papyrus('Game', 'GetPlayerGrabbedRef'))
                if current > item_count or time.monotonic() >= end:
                    break
                time.sleep(.1)
            record('vanilla physical inventory pickup', received and current == item_count + 1,
                   {'reference': ref, 'crosshair': crosshair, 'selected': selected, 'beforeCount': item_count,
                    'afterCount': current, 'input': 'one mapped physical Vive press/release', 'binding': binding,
                    'physicalInputObserved': received, 'observedFrame': input_observed,
                    'driverInput': pickup_input, 'driverDuring': pickup_current,
                    'driverNeutral': controller.release_receipt,
                    'settings': settings, 'nativeGrabbedReferenceSamples': grabbed_samples,
                    'requestedTrackpad': trackpad,
                    'nativeGrabbedReferenceDuringPress': grabbed_during_press,
                    'selectionDuringPress': selected_during_press,
                    'domain': 'inventory acquisition, not HIGGS physical hold'})
        else:
            # Never activate another target or turn a scripted Activate into input proof.
            session.state['checks'].append({'name': 'vanilla physical inventory pickup',
                                            'result': 'unavailable', 'observation': {
                                                'reference': ref, 'crosshair': crosshair,
                                                'selected': selected, 'placementSample': aim, 'position': target,
                                                'binding': binding, 'settings': settings,
                                                'reason': 'Exact fixture not selected by actual '+selection_role+' activation ray; input not sent'}})
            session.save()
            failed.append('vanilla physical inventory pickup unavailable')
    finally:
        try:
            if recorder_started:
                input_activity.finish(session)
        finally:
            activation_fixture.restore()

    # HIGGS physical holding is unavailable in a pure Realm profile. It must not be
    # replaced with ObjectReference.Activate/MoveTo or counted as a passing grab.
    session.log('mobility-object-domain', physicalGrab=scenario.get('physicalGrab', False),
                minimalUnavailableReason=None if scenario.get('physicalGrab') else
                'Pure Realm profile has no HIGGS physical holding provider; no scripted substitute')
    if scenario.get('physicalGrab'):
        from .bootstrap import prepare_vr_grip_cell
        session.phase('mobility-physical-grab-fixture', 120)
        grip_cell = prepare_vr_grip_cell(session, scenario)
        grab = {'schemaVersion': 1, 'kind': 'vr-hand-probe', 'cell': grip_cell,
                'allowBackgroundVR': scenario.get('allowBackgroundVR', False),
                'runtimeHiggs': {'NearCastRadius': .5}, 'button': 'grip'}
        vr_probe.execute(session, grab)
    if failed:
        raise AssertionError('Mobility smoke mismatches: ' + ', '.join(failed))
