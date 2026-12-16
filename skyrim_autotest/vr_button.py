"""One bounded device-level button input via the owned virtual OpenVR adapter."""

import copy
import time

from . import hardware, native, vr_inventory, vr_pickup, vr_tween, vr_weapon
from .readiness_state import OFFICIAL_BENIGN_MENUS, OFFICIAL_MENU_CONTRACT, menus_block_gameplay, world_loaded
from .scenarios import result_type


ACTION = 'press-vive-button'
ACTIONS = (ACTION, *vr_inventory.ACTIONS, vr_weapon.ACTION, *vr_tween.ACTIONS)
BUTTON_BITS = {'application-menu': 1, 'grip': 2, 'trigger': 33}
_ROLES = ('hmd', 'left', 'right')
_RELEASE_RESERVE = 4


def validate(operation, request):
    if request.get('action') != ACTION:
        return (vr_inventory.validate(operation, request) or vr_weapon.validate(operation, request)
                or vr_tween.validate(operation, request))
    if (operation != 'controller.perform' or set(request) - {'recordEngineInput'} != {
            'action', 'hand', 'button', 'holdSeconds', 'expectedMenu'}
            or type(request.get('recordEngineInput', False)) is not bool
            or request['hand'] not in ('left', 'right') or not isinstance(request['button'], str)
            or request['button'] not in BUTTON_BITS or not result_type(request['holdSeconds'], 'number')
            or not .25 <= request['holdSeconds'] <= 2):
        raise ValueError('Vive button input requires one hand, supported button and a .25–2 second lease')
    menu = request['expectedMenu']
    if menu is not None and (
            not isinstance(menu, str) or not 1 <= len(menu) <= 128 or not menu.isprintable()
            or menu != menu.strip() or menu in OFFICIAL_BENIGN_MENUS | {'Console', 'MessageBoxMenu'}):
        raise ValueError('Vive button input requires null for gameplay or one exact interactive menu name')
    return True


def require_backend(edition, driver, input_backend):
    if (edition, driver, input_backend) != ('vr', 'file', 'driver'):
        raise ValueError('Vive button input requires the owned VR virtual OpenVR file adapter')


def _ready(scene, menus, expected):
    if not world_loaded(scene):
        raise ValueError('Vive button input requires a loaded gameplay world')
    if expected is not None:
        names = menus.get('openMenus') if isinstance(menus, dict) else None
        if (not isinstance(names, list) or names.count(expected) != 1
                or any(not isinstance(name, str) for name in names)):
            raise ValueError('Requested Vive button menu is not the exact open menu')
        key = 'blockedBy' if menus.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT else 'menuStates'
        rows = menus.get(key)
        if (not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows)
                or sum(row.get('name') == expected for row in rows) != 1):
            raise ValueError('Requested Vive button menu has no exact native observation')
        if key == 'menuStates' and any(row.get('available') is not True
                                      for row in rows if row.get('name') == expected):
            raise ValueError('Requested Vive button menu is unavailable')
        menus = {**menus, 'openMenus': [name for name in names if name != expected],
                 key: [row for row in rows if row.get('name') != expected]}
    if menus_block_gameplay(menus):
        raise ValueError('Vive button input is blocked by a different or unknown menu')


def _child_menu(backend, baseline, menus, expected):
    """Permit the retained parent only for a directly observed, uninterrupted swipe."""
    prior = getattr(backend.s, '_vive_swipe', None)
    if not prior or not isinstance(menus, dict) or vr_tween.MENU not in menus.get('openMenus', []):
        return menus
    action, anchor, target = prior
    if target != expected or menus.get('messageBoxOpen') is not False:
        return menus
    if baseline != dict(anchor, cursor=baseline['cursor']) or baseline['cursor'] < anchor['cursor']:
        raise ValueError('Vive swipe belongs to a different world')
    transition = vr_tween.swipe_transition(backend, action, anchor, menus, None)
    if not transition or not transition['tweenOpen'] or transition['messageBoxOpen']:
        raise ValueError('Missing uninterrupted Vive child menu')
    key = 'blockedBy' if menus.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT else 'menuStates'
    return {**menus, 'openMenus': [n for n in menus['openMenus'] if n != vr_tween.MENU],
            key: [r for r in menus[key] if r['name'] != vr_tween.MENU]}


def _sample(backend, origin, identities=None):
    reply = backend.call('input', {'device': 'vrTrackedSet', 'action': 'observe'})
    frame = reply.get('frame') if isinstance(reply, dict) else None
    if (not isinstance(frame, dict) or reply.get('source') != 'physical_openvr'
            or reply.get('device') != 'vrTrackedSet' or reply.get('action') != 'observe'
            or type(frame.get('originCode')) is not int or frame['originCode'] != origin):
        raise ValueError('Game-context OpenVR input is unavailable')
    devices = []
    for role in _ROLES:
        row = frame.get(role)
        if (not isinstance(row, dict) or any(row.get(key) is not True for key in ('available', 'connected', 'valid'))
                or row.get('trackingResult') != 200 or type(row.get('index')) is not int
                or not 0 <= row['index'] < 64):
            raise ValueError('Owned OpenVR device role is unavailable')
        devices.append(row['index'])
        if role != 'hmd':
            state = row.get('controller')
            packet = state.get('packetNumber') if isinstance(state, dict) else None
            if type(packet) is not int or not 0 <= packet < 2**32:
                raise ValueError('Owned OpenVR controller packet is unavailable')
    if len(set(devices)) != 3 or (identities is not None and devices != identities):
        raise ValueError('OpenVR device identity changed during the Vive button input')
    return frame, devices


def _button_matches(frame, command, hand):
    if vr_pickup.input_matches(frame, command, hand):
        return True
    # OpenVR can mirror Application Menu or Grip as touch on the same button.
    # Keep the raw observation and require exact neutral on release.
    controls = command[hand]['controller']
    mask = controls['pressed']
    if mask not in (1 << BUTTON_BITS['application-menu'], 1 << BUTTON_BITS['grip']) or controls['touched'] != 0:
        return False
    mirrored = copy.deepcopy(command)
    mirrored[hand]['controller']['touched'] = mask
    return vr_pickup.input_matches(frame, mirrored, hand)


def _edge(backend, expected, previous, allowed, hand, origin, identities):
    previous_packet = previous[hand]['controller']['packetNumber']
    while True:
        frame, _ = _sample(backend, origin, identities)
        backend.remaining()
        if (_button_matches(frame, expected, hand)
                and frame[hand]['controller']['packetNumber'] != previous_packet):
            return frame
        if not any(_button_matches(frame, control, hand) for control in (allowed, expected)):
            raise ValueError('Unexpected OpenVR controls during the Vive button input')
        backend.pause(min(.025, backend.remaining()))


def _same_world(backend, baseline):
    from .initial_world import guard_checkpoint

    current = guard_checkpoint(backend)
    if current != dict(baseline, cursor=current['cursor']) or current['cursor'] < baseline['cursor']:
        raise ValueError('Owned world changed during the Vive button input')


def perform(backend, request):
    if request.get('recordEngineInput') is not True:
        return _perform(backend, request)
    from .input_activity import button_activity
    with button_activity(backend) as summary:
        result = _perform(backend, request)
    result['engineInputRecording'] = summary
    return result


def _perform(backend, request):
    from .initial_world import guard_checkpoint
    from .platform import Backend
    from .runner import fence_devbench
    from .vr_control import Control

    session = backend.s
    state = session.state
    require_backend(state.get('configuration', {}).get('game_edition', 'vr'),
                    state.get('driverBackend'), state.get('inputBackend'))
    inventory_action = request['action'] in vr_inventory.ACTIONS
    inventory_touch = request['action'] == vr_inventory.ACTION
    equip = request['action'] == vr_inventory.EQUIP_ACTION
    ready_weapon = request['action'] == vr_weapon.ACTION
    tween_action = request['action'] in vr_tween.ACTIONS
    tween_touch = request['action'] in vr_tween.TOUCH_ACTIONS
    if inventory_action:
        vr_inventory.require_configuration(state.get('configuration', {}), equip=equip)
    if ready_weapon:
        vr_weapon.require_configuration(state.get('configuration', {}))
    if tween_action:
        vr_tween.require_configuration(state.get('configuration', {}))
    button = request.get('button')
    if equip or request['action'] in vr_tween.ACCEPT_ACTIONS:
        button = 'trigger'
    elif ready_weapon:
        button = 'application-menu'
    def owned_neutral():
        frame = copy.deepcopy(state.get('hardwareFrame'))
        owner = state.get('hardwareOwner')
        if (not isinstance(frame, dict) or not owner or frame.get('_owner') != owner
                or not frame.get('_command') or hardware.active(frame)):
            raise ValueError('Vive button input requires the current owned neutral driver frame')
        return owner, frame

    owner, frame = owned_neutral()
    active = Backend(session, backend.end - _RELEASE_RESERVE)
    if state['configuration'].get('allow_background_physical_vr') is False:
        from .vr_probe import ensure_owned_focus
        ensure_owned_focus(session, {}, 'platform-vive-button-focus', deadline=active.end)
        # A neutral pause republishes the command. Never reuse the previous token.
        current_owner, frame = owned_neutral()
        if current_owner != owner:
            raise ValueError('Vive controller owner changed during focus recovery')
    controller = Control(session, deadline=active.end, release_deadline=backend.end)
    hand, hold = request['hand'], request['holdSeconds']
    before_observation = None
    with fence_devbench(session):
        baseline = guard_checkpoint(active)
        neutral_driver = controller.observe_neutral(owner, frame['_command'])
        neutral, identities = _sample(active, frame['originCode'])
        if not vr_pickup.input_matches(neutral, frame, hand):
            raise ValueError('Both OpenVR controllers must be neutral before a Vive button input')
        pulse = copy.deepcopy(frame)
        controls = pulse[hand]['controller']
        if inventory_touch:
            vr_inventory.set_touch(controls, request['direction'])
        elif tween_touch:
            vr_tween.set_touch(controls, request['action'])
        else:
            bit = BUTTON_BITS[button]
            controls['pressed'] = 1 << bit
            if bit == BUTTON_BITS['trigger']:
                controls['axes'][1] = [1, 0]

        _same_world(active, baseline)
        scene = active.call('inspect', {'kind': 'scene'})
        menus = active.call('menu', {'action': 'list', 'includeFlags': True})
        expected_menu = request.get('expectedMenu')
        if inventory_action:
            expected_menu = vr_inventory.MENU
        elif tween_action:
            expected_menu = vr_tween.MENU
        if inventory_action or button == 'grip':
            menus = _child_menu(active, baseline, menus, expected_menu)
        _ready(scene, menus, expected_menu)
        if inventory_action:
            before_observation = vr_inventory.source(active, request, baseline)
        elif ready_weapon:
            before_observation = vr_weapon.source(active, request, baseline)
        if inventory_action or ready_weapon or tween_action:
            _same_world(active, baseline)
        if tween_action:
            session._vive_swipe = None
            before_observation = vr_tween.source(active, request, baseline)
        if native.focus_owned(baseline['game'], activate=False).get('focused') is not True:
            raise ValueError('Owned Skyrim VR foreground is required for a Vive button input')
        if active.remaining() <= hold:
            raise TimeoutError('Vive button lease no longer fits before neutral cleanup')
        if state.get('hardwareFrame', {}).get('_command') != frame['_command']:
            raise ValueError('Neutral OpenVR command changed before the Vive button input')

        touch_sample = None
        center_receipt = None
        previous, allowed = neutral, frame
        with controller.scope():
            if request['action'] in vr_tween.SWIPE_ACTIONS:
                # Keep contact while moving from the center to the rim. Never retry a lost edge.
                if active.remaining() <= hold + .5:
                    raise TimeoutError('Vive swipe needs a separate center contact window')
                center = copy.deepcopy(pulse)
                center[hand]['controller']['axes'][0] = [0, 0]
                center_receipt = controller.publish(center, .5)
                until = center_receipt['initialPublication']['expiresTickMs']
                contact = Backend(session, min(active.end, time.monotonic() + (until - hardware.tick_ms()) / 1000))
                previous = _edge(contact, center, neutral, frame, hand, frame['originCode'], identities)
                allowed = center
                _same_world(contact, baseline)
                if vr_tween.source(contact, request, baseline) != before_observation:
                    raise ValueError('Tween selection changed at the center of a Vive swipe')
                if native.focus_owned(baseline['game'], activate=False).get('focused') is not True:
                    raise ValueError('Foreground lost during Vive swipe')
                controller.confirm_current(contact.end)
                contact.remaining()
                if hardware.tick_ms() >= until:
                    raise TimeoutError('Vive swipe lost center contact')
            issued = controller.publish(pulse, hold)
            if center_receipt and issued['initialPublication']['publishedTickMs'] >= until:
                raise ValueError('Vive swipe publications do not overlap')
            expiry = issued['initialPublication']['expiresTickMs']
            held = Backend(session, min(active.end, time.monotonic() + (expiry - hardware.tick_ms()) / 1000))
            pressed = _edge(held, pulse, previous, allowed, hand, frame['originCode'], identities)
            if tween_touch and expiry - hardware.tick_ms() >= 200:
                touch_sample = vr_tween.sample_touch(held, expiry, hardware.tick_ms)
            time.sleep(max(0, min(active.remaining(), (expiry - hardware.tick_ms()) / 1000)))
        released = _edge(backend, frame, pressed, pulse, hand, frame['originCode'], identities)
        if tween_touch:
            session.log('vive-tween-touch-sample', action=request['action'], hand=hand,
                        sample=touch_sample, expiresTickMs=expiry)
        _same_world(backend, baseline)
        result = {
            'driver': {'baseline': neutral_driver, 'press': issued, 'release': controller.release_receipt},
            'openVR': {'baseline': neutral, 'press': pressed, 'release': released},
        }
        if center_receipt:
            result['driver']['center'] = center_receipt
            result['openVR']['center'] = previous
        details = {'hand': hand, 'requestedHoldSeconds': hold, 'worldGeneration': baseline['worldGeneration'],
                   'releaseObserved': True}
        if inventory_action:
            key = 'inventoryEquipment' if equip else 'inventorySelection'
            result[key] = vr_inventory.confirm(backend, request, before_observation, baseline)
        elif ready_weapon:
            result['weaponTransition'] = vr_weapon.confirm(backend, request, before_observation, baseline)
        elif tween_action:
            key = vr_tween.receipt_key(request['action'])
            result[key] = {'beforeFrame': before_observation}
            if tween_touch:
                scene = backend.call('inspect', {'kind': 'scene'})
                menus = backend.call('menu', {'action': 'list', 'includeFlags': True})
                if not world_loaded(scene):
                    raise ValueError('World unavailable after Vive touch')
                transition = (vr_tween.swipe_transition(backend, request['action'], baseline, menus, touch_sample)
                              if center_receipt else None)
                if transition:
                    _same_world(backend, baseline)
                    result[key].update(transition)
                    if transition['tweenOpen'] and not transition['messageBoxOpen']:
                        session._vive_swipe = (request['action'], baseline, transition['targetMenu'])
                else:
                    _ready(scene, menus, vr_tween.MENU)
                    result[key]['afterFrame'] = vr_tween.observe_highlight(
                        backend, request['action'], before_observation, baseline)
                    if center_receipt:
                        result[key]['targetOpened'] = False
        if inventory_touch or tween_touch:
            direction = vr_tween.direction(request['action']) if tween_touch else request['direction']
            result['controllerTouch'] = {**details, 'direction': direction, 'touchObserved': True}
        else:
            result['controllerButton'] = {**details, 'button': button, 'pressObserved': True}
        backend.remaining()
        return result
