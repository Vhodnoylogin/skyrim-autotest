"""Live hand integration probe; observations distinguish input from mod behavior."""
from contextlib import contextmanager
import copy
import json
import math
import time

from . import actor_domain
from .startup_world import guard_fixture_modal


def require_probe_world(session, scenario):
    """Use the executor's verified gameplay and current lifecycle evidence."""
    from .platform import Backend
    from .readiness_state import gameplay_ready

    initialized = session.state.get('gameplayBootstrap', {})
    current = session.state.get('probeFixtureTransition', initialized)
    if (not scenario.get('cell') or initialized.get('completed') is not True or current.get('completed') is not True
            or (scenario.get('fixture') and initialized.get('loadedFixture') is not True)
            or not gameplay_ready(current.get('scene'), current.get('menus'), scenario.get('cell'))):
        raise AssertionError('Common gameplay bootstrap must verify the probe cell before VR probe actions')
    Backend(session, time.monotonic() + 6).guard_world()
    return current['scene']


def papyrus_call(session):
    def papyrus(script, function, args=None, target=None):
        call = {'action': 'call', 'script': script, 'function': function, 'args': args or []}
        if target:
            call['self'] = {'form': target}
        return session.tool('papyrus', call)['returned']
    return papyrus


def execute(session, scenario, *, retire_before_continuation=False, unattended=False):
    scene = require_probe_world(session, scenario)
    session.state['checks'].append({'name': 'test cell loaded', 'result': 'passed', 'observation': scene})
    session.save()
    papyrus = papyrus_call(session)

    from .vr_control import Control
    controller = Control(session) if session.state.get('inputBackend') == 'driver' else None
    ensure_owned_focus(session, scenario, 'owned-game-focus', unattended=unattended)
    papyrus('Game', 'EnablePlayerControls', [True] * 8 + [0])
    time.sleep(.5)
    controls = {name: papyrus('Game', 'Is' + name + 'ControlsEnabled') for name in ('Movement', 'Fighting', 'Looking', 'Activate')}
    if not all(controls.values()):
        raise AssertionError('Player controls not ready: ' + json.dumps(controls))
    session.log('player-controls', controls=controls)

    def node_position():
        positions = {str(first): [papyrus('NetImmerse', 'GetNodeWorldPosition' + axis,
                        [{'form': '0x14'}, 'NPC R Hand [RHnd]', first]) for axis in 'XYZ'] for first in (False, True)}
        session.log('hand-node-positions', positions=positions)
        return positions

    def record(name, observation):
        session.state['checks'].append({'name': name, 'result': 'passed', 'observation': observation})
        session.save()

    geometry_enabled = 'vrGripCapability' in session.state

    def grip_geometry(reference, stage):
        if geometry_enabled:
            from .platform import Backend
            from .vr_grip_observation import collect
            collect(Backend(session, time.monotonic() + 7), reference, stage)

    if scenario.get('runtimeSlots'):
        from .legacy_adapters import require
        require('body_scene').temporary_slots(scenario, papyrus, record)
    for name, value in scenario.get('runtimeHiggs', {}).items():
        previous = papyrus('HiggsVR', 'GetSetting', [name])
        applied = papyrus('HiggsVR', 'SetSetting', [name, float(value)])
        current = papyrus('HiggsVR', 'GetSetting', [name])
        if not applied or abs(current - value) > .0001:
            raise AssertionError('HIGGS fixture setting did not apply: ' + name)
        record('HIGGS runtime fixture setting', {'name': name, 'before': previous, 'during': current, 'persisted': False})

    def start_pose(frame, duration=60000):
        if controller:
            return controller.publish(frame, 20)
        if session.state.get('vrControlToken'):
            stop_pose()
        last = copy.deepcopy(frame)
        frame['tMs'], frame['seq'] = 0, 1
        last['tMs'], last['seq'] = duration, 2
        result = session.tool('input', {'device': 'vrTrackedSet', 'action': 'sequence',
                                       'frames': [frame, last], 'tailMs': 1000})
        session.state['vrControlToken'] = result['controlToken']
        session.save()
        return result

    def stop_pose():
        token = session.state.get('vrControlToken')
        if token:
            session.tool('input', {'device': 'vrTrackedSet', 'action': 'stop', 'controlToken': token})
            session.state.pop('vrControlToken', None)
            session.save()
            end = time.monotonic() + 5
            while time.monotonic() < end:
                status = session.tool('input', {'device': 'vrTrackedSet', 'action': 'status'})
                if not status.get('active') and not status.get('restoring') and not status.get('starting'):
                    return
                time.sleep(.1)
            raise AssertionError('VR sequence did not restore controller indices')

    @contextmanager
    def posed(frame):
        if controller:
            with controller.scope():
                start_pose(frame)
                yield
            return
        try:
            start_pose(frame)
            yield
        finally:
            stop_pose()

    def pose(device, xyz):
        device['matrix'] = [1, 0, 0, xyz[0], 0, 1, 0, xyz[1], 0, 0, 1, xyz[2]]

    session.phase('calibrate-neutral-pose', 60)
    frame = copy.deepcopy(session.tool('input', {'device': 'vrTrackedSet', 'action': 'observe'})['frame'])
    for role in ('hmd', 'left', 'right'):
        if not frame[role].get('valid'):
            raise AssertionError('Invalid virtual device: ' + role)
    pose(frame['hmd'], [0, 1.65, 0])
    pose(frame['left'], [-.3, 1.2, -.35])
    pose(frame['right'], [.3, 1.2, -.35])
    for role in ('left', 'right'):
        frame[role]['controller'].update(pressed=0, touched=0, packetNumber=1000, axes=[[0, 0]] * 5)
    parking = None
    if retire_before_continuation:
        from .vr_grip_continuation import calibrate, park_frame

        parking = park_frame(frame)
        with posed(copy.deepcopy(parking)):
            time.sleep(.4)
            guard_fixture_modal(session)
            calibrate(session, controller, parking)
        session.phase('measure-neutral-hand', 60)
    with posed(copy.deepcopy(frame)):
        time.sleep(2)
        guard_fixture_modal(session)
        present = papyrus('NetImmerse', 'HasNode', [{'form': '0x14'}, 'NPC R Hand [RHnd]', session.state['driverBackend'] != 'file'])
        if not present:
            raise AssertionError('Player hand skeleton node is unavailable')
        initial_nodes = node_position()
        initial_hand = initial_nodes['True']
        record('neutral hand pose', initial_nodes)
    moved = copy.deepcopy(frame)
    moved['right']['matrix'][3] += .2
    moved['right']['controller']['packetNumber'] = 1100
    session.phase('prove-hand-movement', 60)
    with posed(copy.deepcopy(moved)):
        time.sleep(1)
        end = time.monotonic() + 5
        while True:
            guard_fixture_modal(session)
            moved_nodes = node_position()
            moved_hand = moved_nodes['True']
            distance = math.dist(initial_hand, moved_hand)
            body_distance = math.dist(initial_nodes['False'], moved_nodes['False'])
            if distance >= 5 and body_distance >= 5 or time.monotonic() >= end:
                break
            time.sleep(.2)
        if distance < 5:
            raise AssertionError(f'Synthetic 20cm movement did not move the skeleton hand: {distance}')
        record('first-person hand responds to pose', {'before': initial_hand, 'after': moved_hand, 'distance': distance})
        session.state['checks'].append({'name': 'third-person hand responds to pose', 'result': 'passed' if body_distance >= 5 else 'failed',
                                      'observation': {'before': initial_nodes['False'], 'after': moved_nodes['False'], 'distance': body_distance}})
        session.save()
        if body_distance < 5:
            raise AssertionError('Third-person hand remained frozen after bounded readiness checks')
        session.log('probe-menus', result=session.tool('menu', {'action': 'list'}))
        try:
            providers = session.tool('capture', {'kind': 'providers'})
            session.log('capture-providers', result=providers)
            args = {'kind': 'auto', 'allowNative': False, 'checkpointId': session.state['id'] + '-hand', 'timeoutMs': 8000}
            session.log('probe-capture', result=session.tool('capture', args, timeout=12))
        except Exception as error:
            session.log('probe-capture-unavailable', error=str(error))
        if scenario.get('poseOnly'):
            if body_distance < 5:
                raise AssertionError('Third-person VRIK hand did not respond to physical pose')
            return
        if not papyrus('HiggsVR', 'CanGrabObject', [False]):
            raise AssertionError('HIGGS right hand is not ready to grab')
        # Spawn one owned test object, independent of whatever personal scene was saved.
        # Build physics at the target position rather than moving an already active
        # rigid body whose render and collision transforms may temporarily diverge.
        cursor = session.prepare_probe_reference()
        obj = papyrus('ObjectReference', 'PlaceAtMe', [{'form': scenario.get('object', '0x0006F993')}, 1, True, True], '0x14')
        ref = obj['formId']
        session.bind_probe_reference(ref, cursor)
        player_pos = actor_domain.position(session.state, session.tool, papyrus, '0x14')
        # Place within the palm's near cast. The small forward offset avoids forcing
        # a contact impulse before the grip transition.
        finger_base = [papyrus('NetImmerse', 'GetNodeWorldPosition' + axis,
                       [{'form': '0x14'}, 'NPC R Finger11 [RF11]', True]) for axis in 'XYZ']
        if math.dist(finger_base, moved_hand) > 20:
            raise AssertionError('Palm landmark is inconsistent with the hand node')
        # Let the object settle on the floor, then bring the virtual hand to it.
        # HIGGS excludes keyframed clutter; floating dynamic items can be knocked
        # away during setup. A settled dynamic reference avoids both problems.
        right_axis = [(moved_hand[i] - initial_hand[i]) / distance for i in range(3)]
        forward_axis = [-right_axis[1], right_axis[0], 0]
        position = [player_pos[i] + forward_axis[i] * 42 + (20 if i == 2 else 0) for i in range(3)]
        papyrus('ObjectReference', 'MoveTo', [{'form': '0x14'}, *[position[i] - player_pos[i] for i in range(3)], False], ref)
        papyrus('ObjectReference', 'Enable', [False], ref)
        ready_end = time.monotonic() + 5
        while not papyrus('ObjectReference', 'Is3DLoaded', target=ref):
            if time.monotonic() > ready_end:
                raise AssertionError('Spawned test object has no loaded 3D')
            time.sleep(.05)
        # Loaded render nodes can precede Havok bodies. Wait for measurable mass
        # before changing motion type; an acknowledged setter is not readiness.
        mass_end = time.monotonic() + 5
        while True:
            mass = papyrus('ObjectReference', 'GetMass', target=ref)
            if isinstance(mass, (int, float)) and math.isfinite(mass) and mass > 0:
                break
            if time.monotonic() >= mass_end:
                raise AssertionError('Test object has no measurable physics mass: ' + str(mass))
            time.sleep(.1)
        record('test object has physics mass', mass)
        settled_end = time.monotonic() + 8
        last_pos, stable_since = None, None
        while time.monotonic() < settled_end:
            position = actor_domain.position(session.state, session.tool, papyrus, ref)
            if last_pos is not None and math.dist(last_pos, position) < .2:
                stable_since = stable_since or time.monotonic()
                if time.monotonic() - stable_since >= .5:
                    break
            else:
                stable_since = None
            last_pos = position
            time.sleep(.1)
        else:
            raise AssertionError('Dynamic test object did not settle')
        record('dynamic test object settled', {'form': ref, 'position': position})
        scale = distance / .2
        desired_hand = [position[i] - forward_axis[i] * 21 + (10 if i == 2 else 0) for i in range(3)]
        current_hand = moved_hand
        for _ in range(3):
            delta = [desired_hand[i] - current_hand[i] for i in range(3)]
            moved['right']['matrix'][3] += sum(delta[i] * right_axis[i] for i in range(3)) / scale
            moved['right']['matrix'][7] += delta[2] / scale
            moved['right']['matrix'][11] -= sum(delta[i] * forward_axis[i] for i in range(3)) / scale
            start_pose(copy.deepcopy(moved))
            time.sleep(.3)
            current_hand = node_position()['True']
            if math.dist(desired_hand, current_hand) < 3:
                break
        else:
            raise AssertionError('Virtual hand did not reach the settled object fixture')
        moved_hand = current_hand
        record('hand reached settled dynamic object', {'hand': moved_hand, 'objectPosition': position})
        loaded_3d = papyrus('ObjectReference', 'Is3DLoaded', target=ref)
        if not loaded_3d:
            raise AssertionError('Spawned test object has no loaded 3D')
        record('test object has loaded 3D', loaded_3d)
        session.log('object-position', form=ref, position=actor_domain.position(session.state, session.tool, papyrus, ref))
        record('test object placed near hand', {'form': ref, 'hand': moved_hand, 'objectPosition': position})
    gripping = copy.deepcopy(moved)
    button = scenario.get('button', 'grip')
    mask = {'grip': 4, 'trigger': 1 << 33}[button]
    gripping['right']['controller'].update(pressed=mask, touched=mask & (1 << 32), packetNumber=1200)
    if button == 'trigger':
        gripping['right']['controller']['axes'][1] = [1, 0]
    session.phase('prove-controller-grab', 60)
    ensure_owned_focus(session, scenario, 'owned-game-focus-before-grab', unattended=unattended)
    # Give the game a complete neutral interval before the tested rising edge.
    with posed(copy.deepcopy(moved)):
        time.sleep(.5)
        guard_fixture_modal(session)
        grip_geometry(ref, 'before-grip')
        start_pose(copy.deepcopy(gripping))
        session.log('grip-menus', result=session.tool('menu', {'action': 'list'}))
        end = time.monotonic() + 8
        held = None
        while time.monotonic() < end:
            held = papyrus('HiggsVR', 'GetGrabbedObject', [False])
            if isinstance(held, dict) and held.get('formId') == ref:
                break
            time.sleep(.2)
        else:
            session.log('failed-grip-hand-state', rightCanGrab=papyrus('HiggsVR', 'CanGrabObject', [False]),
                        rightGrabbedNode=papyrus('HiggsVR', 'GetGrabbedNodeName', [False]),
                        leftGrabbed=papyrus('HiggsVR', 'GetGrabbedObject', [True]),
                        ownedObjectPosition=actor_domain.position(session.state, session.tool, papyrus, ref))
            # ReadController can dispatch mod callbacks; avoid perturbing input
            # edges during the assertion interval. Diagnose only after failure.
            session.log('failed-grip-observed', result=session.tool('input', {'device': 'vrTrackedSet', 'action': 'observe'}))
            if scenario.get('diagnoseScriptedGrab'):
                # Diagnostic only: the physical assertion already failed. Preserve
                # that failure even if the native API can force the object into hand.
                try:
                    papyrus('HiggsVR', 'GrabObject', [{'form': ref}, False])
                    time.sleep(1)
                    session.log('diagnostic-scripted-grab', acceptedAsPhysicalProof=False,
                                result=papyrus('HiggsVR', 'GetGrabbedObject', [False]))
                except Exception as error:
                    session.log('diagnostic-scripted-grab-error', error=str(error))
            raise AssertionError(f'Controller {button} did not grab the owned object {ref}: {held}')
        record('controller ' + button + ' causes HIGGS grab', held)
        # A competing mod can auto-equip a weapon within one physics frame.
        # A fleeting held reference is insufficient evidence of stable holding.
        stable_end = time.monotonic() + 1
        while time.monotonic() < stable_end:
            held = papyrus('HiggsVR', 'GetGrabbedObject', [False])
            if not isinstance(held, dict) or held.get('formId') != ref:
                raise AssertionError('Owned reference did not remain held while button stayed down: ' + str(held))
            time.sleep(.1)
        grip_geometry(ref, 'grip-held')
        if geometry_enabled:
            held = papyrus('HiggsVR', 'GetGrabbedObject', [False])
            if not isinstance(held, dict) or held.get('formId') != ref:
                raise AssertionError('Owned reference stopped being held during geometry observation')
        if controller:
            controller.confirm_current()
        record('owned reference remains held with button down', held)
        if session.state.get('fault') == 'while-held':
            __import__('os')._exit(99)  # Guardian must recover with live input held.
    session.phase('prove-controller-release', 60)
    with posed(copy.deepcopy(moved)):
        time.sleep(1)
        released = papyrus('HiggsVR', 'GetGrabbedObject', [False])
        if released is not None:
            raise AssertionError('HIGGS hand is not empty after release: ' + str(released))
        record('controller release causes HIGGS drop', released)
        dropped_3d = papyrus('ObjectReference', 'Is3DLoaded', target=ref)
        if dropped_3d is not True:
            raise AssertionError('Released test reference is not in the loaded world; pickup/equip is not a drop')
        grip_geometry(ref, 'after-release')
        record('released reference remains in the loaded world', {'form': ref, 'loaded3D': dropped_3d})
        if not retire_before_continuation:
            finish_probe_reference(session, scenario, papyrus, ref)
    if retire_before_continuation:
        from .vr_grip_continuation import retire
        retire(session, controller, parking, ref)
    if body_distance < 5:
        raise AssertionError('Grip/release finished, but third-person hand movement remains unproved')


def unattended_full_cycle(configuration, scenario):
    from .qualification_run import canonical_scenario

    return (configuration.get('allow_background_physical_vr') is True
            and scenario.get('keyboardDiagnostics') is False and canonical_scenario('vr', scenario))


def ensure_owned_focus(session, scenario, checkpoint, deadline=None, *, unattended=False):
    """Bounded focus recovery, never replays a released physical action."""
    from . import native
    from .vr_control import background as virtual_background
    controller = checkpoint.startswith(('platform-', 'mobility-', 'owned-game-'))
    background = unattended or (controller and virtual_background(session.state)) or scenario.get('allowBackgroundVR', False)
    if background and (session.state.get('inputBackend') != 'driver' or session.state.get('driverBackend') != 'file'):
        raise ValueError('Background VR requires the physical file-adapter backend')
    end = time.monotonic() + 30
    if deadline is not None:
        end = min(end, deadline)
    if 'deadline' in session.state:
        end = min(end, time.monotonic() + max(0, session.state['deadline'] - time.time()))
    # Observe first: active input must be neutralized before any activation wait.
    game = session.state['game']
    result = native.focus_owned(game, activate=False)
    evidence = {'focusPolicy': 'background-file-driver', 'runId': session.state['id'], 'game': game} if unattended else {}
    session.log(checkpoint, result=result, **evidence)
    if background:
        if not result['focused']:
            session.log('background-vr-attempt', checkpoint=checkpoint, foreground=result,
                        physicalAssertionsRequired=True, acceptedAsInputProof=False)
        return result
    paused, interrupted_input = False, False
    while not result['focused']:
        if not paused:
            interrupted_input = session.pause_focus_input()
            paused = True
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise AssertionError('Windows did not grant foreground to the owned game within focus deadline')
        session.log('focus-waiting', checkpoint=checkpoint, remainingSeconds=remaining,
                    result=result, mutationsReplayed=False)
        time.sleep(min(.25, remaining))
        remaining = end - time.monotonic()
        if remaining <= 0:
            continue
        result = native.focus_owned(session.state['game'], activate=False)
    if time.monotonic() > end:
        raise AssertionError('Owned game focus arrived after focus deadline')
    if paused:
        session.resume_focus_input()
        session.log('focus-recovered', checkpoint=checkpoint, mutationsReplayed=False)
        if interrupted_input:
            raise AssertionError('Focus recovered after active input was released; action not replayed')
    return result


def finish_probe_reference(session, scenario, papyrus, ref):
    if scenario.get('postSteps'):
        # The continuation owns this exact live entity. The copied, non-saving
        # session is closed afterwards; never delete its old FormID after a load.
        session.save()
        session.log('probe-fixture-retained', form=ref, cleanup='owned-game-close')
        return
    session.validate_probe_reference()
    papyrus('ObjectReference', 'Disable', [False], ref)
    papyrus('ObjectReference', 'Delete', target=ref)
    session.state['probeObjectLive'] = False
    session.save()
