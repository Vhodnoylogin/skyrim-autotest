"""Observe one weapon draw or sheathe on the stock virtual Vive lane."""
from . import vr_inventory
from .readiness_state import OFFICIAL_BENIGN_MENUS, menus_block_gameplay
from .semantic_companion import result_type


ACTION = 'ready-vive-weapon'
_EVENT = 'Tween Or Ready Weapon'
_TRANSITIONS = {
    'drawn': ('sheathed', 'wantToDraw', 'drawing', 'drawn'),
    'sheathed': ('drawn', 'wantToSheathe', 'sheathing', 'sheathed'),
}


def validate(operation, request):
    if request.get('action') != ACTION:
        return False
    if (operation != 'controller.perform'
            or set(request) != {'action', 'hand', 'slot', 'formId', 'targetState', 'holdSeconds'}
            or request['hand'] not in ('left', 'right') or request['slot'] not in ('left', 'right')
            or request['targetState'] not in ('drawn', 'sheathed')
            or not vr_inventory.form_id(request['formId'])
            or not result_type(request['holdSeconds'], 'number') or not .25 <= request['holdSeconds'] <= 4):
        raise ValueError('Vive ready weapon requires an exact weapon/slot, target state and .25–4 second lease')
    return True


def require_configuration(configuration):
    vr_inventory.require_configuration(configuration)
    if not any(row.get('absent') is not True and row['path'].casefold() == vr_inventory.CONTROL_MAP
               for row in configuration.get('vfs_pins', ())):
        raise ValueError('Vive ready weapon requires a positive controlmapvr.txt VFS pin')


def _route(backend):
    from .inspect_dependencies import observe

    raw = observe(backend.s, {'kind': vr_inventory.KIND}, backend.end)
    route = raw.get('viveReady') if isinstance(raw, dict) else None
    menu = raw.get('inventory') if isinstance(raw, dict) else None
    if (not isinstance(route, dict) or route.get('status') != 'observed'
            or route.get('event') != _EVENT or type(route.get('key')) is not int or route['key'] != 1
            or type(route.get('leftHanded')) is not bool or raw.get('ok') is not True
            or raw.get('contract') != 'autotest.vr.inventory-selection/1'
            or raw.get('phase') != 'skse_ui_task' or raw.get('worldPaused') is not False
            or not isinstance(menu, dict) or menu.get('open') is not False
            or not vr_inventory.form_id(raw.get('worldCellFormId'))
            or type(raw.get('sampleId')) is not int or raw['sampleId'] <= 0):
        raise ValueError('Vive ready weapon requires the live primary mapping in unpaused gameplay')
    return raw


def _clear(backend, events):
    from .owned_saves import lifecycle

    for event in events.read():
        if event['topic'] == 'scene.cellLoaded' or lifecycle(event) in ('preLoadGame', 'postLoadGame', 'newGame'):
            raise ValueError('World changed inside the Vive ready weapon bracket')
        if event['topic'] == 'menu':
            row = event.get('data')
            if (not isinstance(row, dict) or not isinstance(row.get('name'), str)
                    or type(row.get('opening')) is not bool or row['name'] not in OFFICIAL_BENIGN_MENUS):
                raise ValueError('Blocking menu transition inside the Vive ready weapon bracket')
    if menus_block_gameplay(backend.call('menu', {'action': 'list', 'includeFlags': True})):
        raise ValueError('A blocking menu is open during Vive ready weapon')


def _equipment(backend, events, request, before=None):
    from .player_equipment import observe

    _clear(backend, events)
    observed = observe(backend)
    equipment = observed['playerEquipment']
    if equipment[request['slot']] != {'formId': request['formId'], 'formType': 'WEAP'}:
        raise ValueError('Vive ready weapon requires the exact equipped weapon')
    if before is not None and any(equipment[key] != before['playerEquipment'][key]
                                  for key in ('worldGeneration', 'left', 'right', 'ammo')):
        raise ValueError('Owned weapon equipment changed during Vive ready weapon')
    return observed


def source(backend, request, anchor):
    from .owned_saves import Events

    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    start = _TRANSITIONS[request['targetState']][0]
    first = _equipment(backend, events, request)
    second = _equipment(backend, events, request, first)
    if any(row['playerEquipment']['weaponState'] != start for row in (first, second)):
        raise ValueError('Vive ready weapon requires the opposite settled starting state')
    route = _route(backend)
    primary = 'left' if route['viveReady']['leftHanded'] else 'right'
    if request['hand'] != primary:
        raise ValueError('Vive ready weapon requires the observed primary physical hand')
    _clear(backend, events)
    return second, route


def confirm(backend, request, baseline, anchor):
    from .owned_saves import Events

    before, route_before = baseline
    events = Events(backend, anchor['cursor'], transition_key=anchor['transitionKey'])
    states = _TRANSITIONS[request['targetState']]
    phase = 0
    while True:
        sample = _equipment(backend, events, request, before)
        state = sample['playerEquipment']['weaponState']
        if state not in states or states.index(state) < phase:
            raise ValueError('Native weapon movement did not follow the requested direction')
        if phase == len(states) - 1:
            route_after = _route(backend)
            if (route_after['sampleId'] <= route_before['sampleId']
                    or route_after['worldCellFormId'] != route_before['worldCellFormId']
                    or route_after['viveReady'] != route_before['viveReady']):
                raise ValueError('Vive ready weapon route is stale or changed')
            _clear(backend, events)
            return {'before': before, 'after': sample}
        phase = states.index(state)
        backend.pause(.05)
