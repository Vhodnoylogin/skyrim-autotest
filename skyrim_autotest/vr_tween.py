"""Observe the exact stock Skyrim VR Tween Inventory selection around Vive input."""

from . import vr_inventory
from .owned_saves import Events, lifecycle
from .readiness_state import OFFICIAL_BENIGN_MENUS
from .scenarios import result_type


MENU = 'TweenMenu'
TOUCH = 'touch-vive-tween-inventory'
ACCEPT = 'accept-vive-tween-inventory'
ACTIONS = (TOUCH, ACCEPT)
MOVIE = 'interface/tweenmenu.swf'
MOVIE_SHA256 = '3990ca020eb14958da1b778d7eeaed46557df92206a86f881b01bb5d96b7d4ed'
_VIVE_MAPS = {
    'a1a562ffd7537ff666cb169dd43102357fa857640d012471e2261bf6ad7b4676',
    'd7d948d692ecf462dd8b21bc667c8ab0d1ebf7c279f800a1eb1181a9817be72a',
}
_SELECTION = '_root.TweenMenu_mc.Selections_mc._currentframe'
_INVENTORY_FRAME = 4


def validate(operation, request):
    if request.get('action') not in ACTIONS:
        return False
    if (operation != 'controller.perform' or set(request) != {'action', 'hand', 'holdSeconds'}
            or request['hand'] not in ('left', 'right') or not result_type(request['holdSeconds'], 'number')
            or not .25 <= request['holdSeconds'] <= .5):
        raise ValueError('Vive Tween Inventory input requires one hand and a .25–.5 second lease')
    return True


def require_configuration(configuration):
    pins = {row['path'].casefold(): row['sha256'] for row in configuration.get('vfs_pins', ())
            if row.get('absent') is not True}
    if pins.get(MOVIE) != MOVIE_SHA256 or pins.get(vr_inventory.CONTROL_MAP) not in _VIVE_MAPS:
        raise ValueError('Vive Tween Inventory requires exact stock Tween movie and Vive control map VFS pins')


def set_touch(controller):
    controller['touched'] = 1 << 32
    controller['axes'][0] = [1, 0]


def _frame(backend):
    raw = backend.call('gfx', {'op': 'get', 'menu': MENU, 'path': _SELECTION, 'depth': 0, 'limit': 0})
    value = raw.get('value') if isinstance(raw, dict) else None
    if (type(value) not in (int, float) or value not in (1, 2, 3, 4, 5)
            or raw.get('ok') is not True or raw.get('truncated') is not False):
        raise ValueError('Stock Tween Inventory selection frame is unavailable')
    return int(value)


def _require_continuity(events):
    for event in events.read():
        if event['topic'] == 'scene.cellLoaded' or lifecycle(event) in ('preLoadGame', 'postLoadGame', 'newGame'):
            raise ValueError('World changed during Vive Tween Inventory input')
        if event['topic'] == 'menu':
            data = event.get('data')
            if (not isinstance(data, dict) or not isinstance(data.get('name'), str)
                    or data['name'] not in OFFICIAL_BENIGN_MENUS or type(data.get('opening')) is not bool):
                raise ValueError('Tween or another blocking menu changed during Vive Tween Inventory input')


def source(backend, request, anchor):
    frame = _frame(backend)
    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    _require_continuity(events)
    if request['action'] == ACCEPT and frame != _INVENTORY_FRAME:
        raise ValueError('Vive trigger requires the fresh Inventory highlight in TweenMenu')
    if request['action'] == TOUCH and frame == _INVENTORY_FRAME:
        raise ValueError('Refusing another right touch with Inventory already highlighted in TweenMenu')
    return frame


def observe_highlight(backend, before, anchor):
    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    while True:
        _require_continuity(events)
        frame = _frame(backend)
        _require_continuity(events)
        if frame == _INVENTORY_FRAME:
            return frame
        if frame != before:
            raise ValueError('Vive right touch highlighted a different Tween option')
        backend.pause(.05)
