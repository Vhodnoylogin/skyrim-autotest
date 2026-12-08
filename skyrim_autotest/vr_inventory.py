"""Admit and observe one VR Inventory row change from a raw touch."""
import re

from .scenarios import result_type


ACTION = 'touch-vive-inventory'
KIND = 'autotest_vr_inventory_selection'
MENU = 'InventoryMenu'
_AXIS_Y = {'north': 1, 'south': -1}
_FORM = re.compile(r'0x[0-9A-F]{8}')


def _form_id(value):
    return isinstance(value, str) and _FORM.fullmatch(value) is not None and value != '0x00000000'


def validate(operation, request):
    if request.get('action') != ACTION:
        return False
    if (operation != 'controller.perform'
            or set(request) != {'action', 'hand', 'direction', 'holdSeconds', 'fromFormId', 'toFormId'}
            or request['hand'] not in ('left', 'right')
            or not isinstance(request['direction'], str) or request['direction'] not in _AXIS_Y
            or not result_type(request['holdSeconds'], 'number') or not .25 <= request['holdSeconds'] <= .5
            or not all(_form_id(request[key]) for key in ('fromFormId', 'toFormId'))
            or request['fromFormId'] == request['toFormId']):
        raise ValueError('VR Inventory touch requires one hand, north/south, a .25–.5 second lease and distinct FormIDs')
    return True


def require_dependency(dependencies):
    if KIND not in dependencies:
        raise ValueError('VR Inventory touch requires the pinned native VR Inventory selection observer')


def set_touch(controller, direction):
    # A directional click can drop an item. Set the touch bit and axis only.
    controller['touched'] = 1 << 32
    controller['axes'][0] = [0, _AXIS_Y[direction]]


def _read(backend, expected, prior=None):
    from .inspect_dependencies import observe

    raw = observe(backend.s, {'kind': KIND}, backend.end)
    inventory = raw.get('inventory') if isinstance(raw, dict) else None
    selection = inventory.get('selection') if isinstance(inventory, dict) else None
    if (not isinstance(selection, dict) or raw.get('ok') is not True
            or raw.get('contract') != 'autotest.vr.inventory-selection/1'
            or raw.get('phase') != 'skse_ui_task' or inventory.get('open') is not True
            or raw.get('worldPaused') is not True or selection.get('status') != 'selected'
            or not _form_id(raw.get('worldCellFormId')) or not _form_id(selection.get('formId'))
            or type(raw.get('sampleId')) is not int or raw['sampleId'] <= 0):
        raise ValueError('VR Inventory requires a current paused selected-row observation')
    if prior is not None and (
            raw['sampleId'] <= prior['sampleId'] or raw['worldCellFormId'] != prior['worldCellFormId']):
        raise ValueError('VR Inventory selection sample is stale or the cell changed')
    if selection['formId'] != expected:
        raise ValueError('Observed VR Inventory selection did not match the expected FormID')
    return raw


def _require_same_menu(backend, anchor):
    from .owned_saves import Events, lifecycle

    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    for event in events.read():
        topic = event['topic']
        if topic == 'scene.cellLoaded' or lifecycle(event) in ('preLoadGame', 'postLoadGame', 'newGame'):
            raise ValueError('World changed inside the VR Inventory touch bracket')
        if topic == 'menu':
            data = event.get('data')
            if (not isinstance(data, dict) or not isinstance(data.get('name'), str)
                    or type(data.get('opening')) is not bool or data['name'] == MENU):
                raise ValueError('VR Inventory menu changed or its event is unreadable')


def source(backend, request, anchor):
    first = _read(backend, request['fromFormId'])
    second = _read(backend, request['fromFormId'], first)
    _require_same_menu(backend, anchor)
    return second


def confirm(backend, request, before, anchor):
    after = _read(backend, request['toFormId'], before)
    _require_same_menu(backend, anchor)
    return {'before': before, 'after': after}
