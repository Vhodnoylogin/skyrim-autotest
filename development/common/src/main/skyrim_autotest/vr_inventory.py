"""Admit and observe bounded virtual Vive Inventory actions."""
import re

from .semantic_companion import result_type


ACTION = 'touch-vive-inventory'
EQUIP_ACTION = 'equip-vive-inventory'
ACTIONS = (ACTION, EQUIP_ACTION)
KIND = 'autotest_vr_inventory_selection'
MENU = 'InventoryMenu'
_AXIS_Y = {'north': 1, 'south': -1}
_OPPOSITE = {'left': 'right', 'right': 'left'}
_FORM = re.compile(r'0x[0-9A-F]{8}')
CONTROL_MAP = 'interface/controls/pc/controlmapvr.txt'
_ASSETS = {CONTROL_MAP, 'interface/inventorymenu.swf'}


def form_id(value):
    return isinstance(value, str) and _FORM.fullmatch(value) is not None and value != '0x00000000'


def validate(operation, request):
    action = request.get('action')
    if action not in ACTIONS:
        return False
    if (operation != 'controller.perform' or request.get('hand') not in ('left', 'right')
            or not result_type(request.get('holdSeconds'), 'number') or not .25 <= request['holdSeconds'] <= .5):
        raise ValueError('VR Inventory action requires one hand and a .25–.5 second lease')
    if action == EQUIP_ACTION:
        if (set(request) != {'action', 'hand', 'slot', 'holdSeconds', 'formId'}
                or request['slot'] not in ('left', 'right') or not form_id(request['formId'])):
            raise ValueError('VR Inventory equip requires one target slot and an exact FormID')
    elif (set(request) != {'action', 'hand', 'direction', 'holdSeconds', 'fromFormId', 'toFormId'}
          or not isinstance(request['direction'], str) or request['direction'] not in _AXIS_Y
          or not all(form_id(request[key]) for key in ('fromFormId', 'toFormId'))
          or request['fromFormId'] == request['toFormId']):
        raise ValueError('VR Inventory touch requires north/south and distinct FormIDs')
    return True


def require_configuration(configuration, *, equip=False):
    if KIND not in configuration.get('inspect_dependencies', {}):
        raise ValueError('VR Inventory action requires the pinned native VR Inventory selection observer')
    if equip:
        pinned = {row['path'].casefold() for row in configuration.get('vfs_pins', ())
                  if row.get('absent') is not True}
        if not _ASSETS <= pinned:
            raise ValueError('VR Inventory equip requires pinned controlmapvr.txt and inventorymenu.swf')


def set_touch(controller, direction):
    # A directional click can drop an item. Set the touch bit and axis only.
    controller['touched'] = 1 << 32
    controller['axes'][0] = [0, _AXIS_Y[direction]]


def _sample(backend, prior=None):
    from .inspect_dependencies import observe

    raw = observe(backend.s, {'kind': KIND}, backend.end)
    inventory = raw.get('inventory') if isinstance(raw, dict) else None
    if (not isinstance(inventory, dict) or raw.get('ok') is not True
            or raw.get('contract') != 'autotest.vr.inventory-selection/1'
            or raw.get('phase') != 'skse_ui_task' or inventory.get('open') is not True
            or raw.get('worldPaused') is not True or not form_id(raw.get('worldCellFormId'))
            or type(raw.get('sampleId')) is not int or raw['sampleId'] <= 0):
        raise ValueError('VR Inventory requires a current paused open menu observation')
    if prior is not None and (
            raw['sampleId'] <= prior['sampleId'] or raw['worldCellFormId'] != prior['worldCellFormId']):
        raise ValueError('VR Inventory selection sample is stale or the cell changed')
    return raw


def _require_selected(raw, form, *, weapon=False):
    selection = raw['inventory'].get('selection')
    if (not isinstance(selection, dict) or selection.get('status') != 'selected'
            or not form_id(selection.get('formId'))):
        raise ValueError('VR Inventory requires a current paused selected-row observation')
    if selection['formId'] != form:
        raise ValueError('Observed VR Inventory selection did not match the expected FormID')
    if weapon and selection.get('formType') != 'WEAP':
        raise ValueError('VR Inventory equip requires a selected native weapon')


def _equipment(raw):
    equipment, route = raw.get('equippedHands'), raw.get('viveEquip')
    if (not isinstance(equipment, dict) or equipment.get('status') != 'observed'
            or any(hand not in equipment or (equipment[hand] is not None and not form_id(equipment[hand]))
                   for hand in _OPPOSITE)
            or not isinstance(route, dict) or route.get('status') != 'observed'
            or type(route.get('leftHanded')) is not bool):
        raise ValueError('VR Inventory equip requires known hand slots and the loaded Vive Equip mapping')
    return equipment['left'], equipment['right'], route['leftHanded']


def _require_equip_source(raw, request):
    left, right, left_handed = _equipment(raw)
    primary = 'left' if left_handed else 'right'
    expected_hand = primary if request['slot'] == 'right' else _OPPOSITE[primary]
    if request['hand'] != expected_hand:
        raise ValueError('Vive physical hand disagrees with the loaded Equip role')
    if request['formId'] in (left, right):
        raise ValueError('VR Inventory equip fixture weapon is already in a hand')
    return left, right, left_handed


def _require_same_menu(backend, anchor):
    from .owned_saves import Events, lifecycle

    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    for event in events.read():
        topic = event['topic']
        if topic == 'scene.cellLoaded' or lifecycle(event) in ('preLoadGame', 'postLoadGame', 'newGame'):
            raise ValueError('World changed inside the VR Inventory action bracket')
        if topic == 'menu':
            data = event.get('data')
            if (not isinstance(data, dict) or not isinstance(data.get('name'), str)
                    or type(data.get('opening')) is not bool or data['name'] == MENU):
                raise ValueError('VR Inventory menu changed or its event is unreadable')


def source(backend, request, anchor):
    equip = request['action'] == EQUIP_ACTION
    expected = request['formId'] if equip else request['fromFormId']
    first = _sample(backend)
    _require_selected(first, expected, weapon=equip)
    second = _sample(backend, first)
    _require_selected(second, expected, weapon=equip)
    if equip and _require_equip_source(first, request) != _require_equip_source(second, request):
        raise ValueError('VR Inventory source hand equipment or handedness changed before input')
    _require_same_menu(backend, anchor)
    return second


def confirm(backend, request, before, anchor):
    after = _sample(backend, before)
    _require_same_menu(backend, anchor)
    if request['action'] == EQUIP_ACTION:
        left, right, left_handed = _equipment(before)
        expected = ((request['formId'], right, left_handed) if request['slot'] == 'left'
                    else (left, request['formId'], left_handed))
        if _equipment(after) != expected:
            raise ValueError('Observed VR Inventory equip did not produce the exact target slot change')
    else:
        _require_selected(after, request['toFormId'])
    return {'before': before, 'after': after}
