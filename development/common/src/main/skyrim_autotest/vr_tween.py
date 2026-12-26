"""Observe stock Skyrim VR Tween selections around Vive input."""

from . import vr_inventory
from .owned_saves import Events, lifecycle
from .readiness_state import OFFICIAL_BENIGN_MENUS
from .semantic_companion import result_type


MENU = 'TweenMenu'
TOUCH = 'touch-vive-tween-inventory'
ACCEPT = 'accept-vive-tween-inventory'
TOUCH_MAGIC = 'touch-vive-tween-magic'
ACCEPT_MAGIC = 'accept-vive-tween-magic'
SWIPE = 'swipe-vive-tween-inventory'
SWIPE_MAGIC = 'swipe-vive-tween-magic'
SWIPE_ACTIONS = (SWIPE, SWIPE_MAGIC)
TOUCH_ACTIONS = (TOUCH, TOUCH_MAGIC, *SWIPE_ACTIONS)
ACCEPT_ACTIONS = (ACCEPT, ACCEPT_MAGIC)
ACTIONS = (*TOUCH_ACTIONS, *ACCEPT_ACTIONS)
MOVIE = 'interface/tweenmenu.swf'
MOVIE_SHA256 = '3990ca020eb14958da1b778d7eeaed46557df92206a86f881b01bb5d96b7d4ed'
_VIVE_MAPS = {
    'a1a562ffd7537ff666cb169dd43102357fa857640d012471e2261bf6ad7b4676',
    'd7d948d692ecf462dd8b21bc667c8ab0d1ebf7c279f800a1eb1181a9817be72a',
}
_SELECTION = '_root.TweenMenu_mc.Selections_mc._currentframe'


def _selection(action):
    # The pinned movie maps LEFT to Magic (3) and RIGHT to Inventory (4).
    return ('Magic', 3) if action in (TOUCH_MAGIC, ACCEPT_MAGIC, SWIPE_MAGIC) else ('Inventory', 4)


def direction(action):
    return 'west' if action in (TOUCH_MAGIC, SWIPE_MAGIC) else 'east'


def receipt_key(action):
    name, _ = _selection(action)
    return 'tween' + name


def validate(operation, request):
    if request.get('action') not in ACTIONS:
        return False
    if (operation != 'controller.perform' or set(request) - {'recordEngineInput'} != {'action', 'hand', 'holdSeconds'}
            or type(request.get('recordEngineInput', False)) is not bool
            or request['hand'] not in ('left', 'right') or not result_type(request['holdSeconds'], 'number')
            or not .25 <= request['holdSeconds'] <= .5):
        raise ValueError('Vive Tween input requires one hand and a .25–.5 second lease')
    return True


def require_configuration(configuration):
    pins = {row['path'].casefold(): row['sha256'] for row in configuration.get('vfs_pins', ())
            if row.get('absent') is not True}
    if pins.get(MOVIE) != MOVIE_SHA256 or pins.get(vr_inventory.CONTROL_MAP) not in _VIVE_MAPS:
        raise ValueError('Vive Tween input requires exact stock Tween movie and Vive control map VFS pins')


def set_touch(controller, action):
    controller['touched'] = 1 << 32
    controller['axes'][0] = [-1 if direction(action) == 'west' else 1, 0]


def _frame(backend):
    raw = backend.call('gfx', {'op': 'get', 'menu': MENU, 'path': _SELECTION, 'depth': 0, 'limit': 0})
    value = raw.get('value') if isinstance(raw, dict) else None
    if (type(value) not in (int, float) or value not in (1, 2, 3, 4, 5)
            or raw.get('ok') is not True or raw.get('truncated') is not False):
        raise ValueError('Stock Tween selection frame is unavailable')
    return int(value)


def sample_touch(backend, expiry, tick):
    """Diagnostic only. A fresh highlight after neutral is still mandatory."""
    start = tick()
    frame = _frame(backend)
    end = tick()
    return {'frame': frame, 'startTickMs': start, 'endTickMs': end,
            'withinLease': start <= end < expiry}


def _require_continuity(events):
    for event in events.read():
        if event['topic'] == 'scene.cellLoaded' or lifecycle(event) in ('preLoadGame', 'postLoadGame', 'newGame'):
            raise ValueError('World changed during Vive Tween input')
        if event['topic'] == 'menu':
            data = event.get('data')
            if (not isinstance(data, dict) or not isinstance(data.get('name'), str)
                    or data['name'] not in OFFICIAL_BENIGN_MENUS or type(data.get('opening')) is not bool):
                raise ValueError('Tween or another blocking menu changed during Vive Tween input')


def source(backend, request, anchor):
    action = request['action']
    name, target_frame = _selection(action)
    frame = _frame(backend)
    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    _require_continuity(events)
    if action in ACCEPT_ACTIONS and frame != target_frame:
        raise ValueError(f'Vive trigger requires the fresh {name} highlight in TweenMenu')
    if action in TOUCH_ACTIONS and frame == target_frame:
        raise ValueError(f'Refusing another {direction(action)} touch with {name} already highlighted in TweenMenu')
    return frame


def swipe_transition(backend, action, anchor, menus, sample):
    """A swipe can open its target directly. Observe it without pressing Accept."""
    from .readiness_state import OFFICIAL_MENU_CONTRACT
    target = _selection(action)[0] + 'Menu'
    names = menus.get('openMenus') if isinstance(menus, dict) else None
    if not isinstance(names, list) or target not in names:
        return None
    if (any(not isinstance(n, str) for n in names) or len(names) != len(set(names))
            or set(names) - OFFICIAL_BENIGN_MENUS - {MENU, target, 'MessageBoxMenu'}
            or menus.get('messageBoxOpen') is not ('MessageBoxMenu' in names)):
        raise ValueError('Unexpected menu during Vive swipe transition')
    official = menus.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT
    rows = menus.get('blockedBy' if official else 'menuStates')
    if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get("name"), str) for row in rows):
        raise ValueError('Vive swipe requires native menu observations')
    blockers = [row.get('name') for row in rows if row.get('name') not in OFFICIAL_BENIGN_MENUS]
    if (len(blockers) != len(set(blockers)) or set(blockers) != set(names) - OFFICIAL_BENIGN_MENUS
            or not official and any(row.get('available') is not True for row in rows if row.get('name') == target)):
        raise ValueError('Vive swipe native menu observations disagree')
    opened = modal = closed = False
    for event in Events(backend, anchor['cursor'], transition_key=anchor['transitionKey']).read():
        if event['topic'] == 'scene.cellLoaded' or lifecycle(event) in ('preLoadGame', 'postLoadGame', 'newGame'):
            raise ValueError('World changed during Vive swipe')
        if event['topic'] != 'menu':
            continue
        data = event.get('data')
        if not isinstance(data, dict):
            raise ValueError('Missing menu data during Vive swipe')
        name, opening = data.get('name'), data.get('opening')
        if not isinstance(name, str) or type(opening) is not bool:
            raise ValueError('Malformed menu event during Vive swipe')
        if name in OFFICIAL_BENIGN_MENUS or (name == 'WSActivateRollover' and not opening):
            continue
        if name == target and opening and not opened:
            opened = True
        elif name == 'MessageBoxMenu' and opened and opening and not modal:
            modal = True
        elif name == MENU and not opening and not closed:
            closed = True
        else:
            raise ValueError('Unexpected menu change during Vive swipe')
    if not opened or modal != menus['messageBoxOpen'] or closed != (MENU not in names):
        raise ValueError('Vive swipe requires matching menu transitions')
    observation = dict(targetOpened=True, targetMenu=target, tweenOpen=not closed, messageBoxOpen=modal)
    if sample and sample['withinLease']:
        observation['contactFrame'] = sample['frame']
    if modal:
        observation['messageBox'] = backend.call('menu', {'action': 'describe'})
    return observation


def observe_highlight(backend, action, before, anchor):
    _, target_frame = _selection(action)
    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    while True:
        _require_continuity(events)
        frame = _frame(backend)
        _require_continuity(events)
        if frame == target_frame:
            return frame
        if frame != before:
            raise ValueError(f'Vive {direction(action)} touch highlighted a different Tween option')
        backend.pause(.05)
