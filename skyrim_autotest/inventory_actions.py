"""Witnessed Inventory transitions and consumption over ordinary native UI input."""

import copy

from .actor_domain import form
from .platform import read_inventory_menu
from .se_gameplay import _guard, _keyboard_capabilities, _ready, _require_neutral_keyboard, _verify_keyboard_tap


def _world(state):
    return state.get('id'), state.get('game'), state.get('ownedWorldGeneration')


def _sample(backend, item_id, world, previous_id=0):
    _guard(backend)
    if _world(backend.s.state) != world:
        raise ValueError('Owned Inventory world changed')
    observation = read_inventory_menu(backend, item_id)
    menu = observation['menu']
    if _world(backend.s.state) != world or menu.get('sampleId', 0) <= previous_id:
        raise ValueError('Fresh Inventory observation in the same owned world required')
    if menu.get('inputBlocked') is not False:
        raise ValueError('Native UI input stack is blocked or unavailable')
    if item_id is not None and (menu['open'] is not True or menu['worldPaused'] is not True):
        raise ValueError('Actual paused InventoryMenu is closed or unavailable')
    return observation


def _selected(menu, item_id):
    item = menu['item']
    if item['formType'] != 'ALCH' or item['poison'] is not False or item['count'] < 1:
        raise ValueError('Inventory activation requires a present non-poison alchemy item')
    if menu['selection'] != {'status': 'selected', 'formId': item_id}:
        raise ValueError('Actual selected Inventory item differs from the exact requested form')
    if not menu.get('activation'):
        raise ValueError('Actual Inventory MenuMode Accept input mapping unavailable')


def _begin(backend, request):
    _guard(backend)
    state = backend.s.state
    world = copy.deepcopy(_world(state))
    action_id = request['actionId']
    actions = state.setdefault('seInventoryActions', {})
    if action_id in actions or any(row.get('status') == 'intent' for row in actions.values()):
        raise ValueError('A previous Inventory activation was recorded; never replay')
    keyboard = _keyboard_capabilities(backend, 'tapUi')
    return world, actions, keyboard

def _record_intent(backend, request, world, actions, keyboard, before, binding):
    scancode = binding['scancode']
    keys = [row for row in keyboard.get('keys', []) if row.get('scancode') == scancode
            and row.get('engineDevice') == 'keyboard']
    if len(keys) != 1:
        raise ValueError('Actual Inventory key missing from the native input catalog')
    _require_neutral_keyboard(backend)

    owner = 'autotest-' + world[0]
    native_input = {'device': 'keyboard', 'action': 'tapUi', 'key': scancode,
                    'owner': owner, 'durationMs': 50}
    attempt = {'status': 'intent', 'request': request, 'game': world[1], 'worldGeneration': world[2],
               'before': before, 'input': native_input}
    actions[request['actionId']] = attempt
    backend.s.save()
    return attempt


def _dispatch(backend, request, attempt, current):
    native_input = attempt['input']
    receipt = backend.call('input', native_input)
    backend.s.log('se-inventory-input', actionId=request['actionId'], before=current, receipt=receipt)
    _verify_keyboard_tap(receipt, native_input['key'], native_input['owner'], 'tapUi')
    _require_neutral_keyboard(backend)
    return receipt


def consume_selected(backend, request):
    world, actions, keyboard = _begin(backend, request)
    item_id = request['itemFormId']
    before = _sample(backend, item_id, world)
    menu = before['menu']
    _selected(menu, item_id)
    attempt = _record_intent(backend, request, world, actions, keyboard, before, menu['activation'])
    current = _sample(backend, item_id, world, menu['sampleId'])
    current_menu = current['menu']
    _selected(current_menu, item_id)
    if current_menu['item'] != menu['item'] or current_menu['activation'] != menu['activation']:
        raise ValueError('Inventory count, item classification or Accept mapping changed before input')

    receipt = _dispatch(backend, request, attempt, current)

    before_count = current_menu['item']['count']
    expected_count = before_count - 1
    sample_id = current_menu['sampleId']
    while True:
        after = _sample(backend, item_id, world, sample_id)
        observed = after['menu']
        sample_id = observed['sampleId']
        after_count = observed['item']['count']
        if observed['item'] != dict(current_menu['item'], count=after_count):
            raise ValueError('Inventory item classification changed after activation')
        if after_count == expected_count:
            break
        if after_count != before_count:
            raise ValueError('Observed Inventory activation changed the exact item count by more than one')
        backend.pause(.1)

    result = {'gameplay': {'completed': True, 'action': request['action']},
              'inventory': {'consumed': True, 'itemFormId': item_id, 'beforeCount': before_count,
                            'afterCount': after_count, 'quantityDeltaItems': after_count - before_count,
                            'open': observed['open'], 'paused': observed['worldPaused']},
              'beforeObservation': current, 'afterObservation': after, 'inputReceipt': receipt}
    attempt.update(status='completed', result=result)
    backend.s.save()
    return result


def _scene_cell(backend):
    scene, _ = _ready(backend)
    return form(scene['cell'].get('formId'))


def _transition_start(menu, opening, direction, expected_cell):
    if menu['open'] is opening or menu['worldPaused'] is opening:
        raise ValueError('Inventory transition requires the opposite actual open and pause state')
    if not expected_cell or menu.get('worldCellFormId') != expected_cell:
        raise ValueError('Inventory UI sample does not match the owned gameplay cell')
    binding = menu.get('transitionControls', {}).get(direction)
    if not binding:
        raise ValueError('Exact native Inventory transition control unavailable')
    return binding


def transition(backend, request):
    world, actions, keyboard = _begin(backend, request)
    opening = request['action'] == 'inventory-open'
    direction = 'open' if opening else 'close'
    scene_cell = _scene_cell(backend) if opening else None
    before = _sample(backend, None, world)
    menu = before['menu']
    expected_cell = scene_cell if opening else menu.get('worldCellFormId')
    binding = _transition_start(menu, opening, direction, expected_cell)
    attempt = _record_intent(backend, request, world, actions, keyboard, before, binding)
    current = _sample(backend, None, world, menu['sampleId'])
    current_menu = current['menu']
    if _transition_start(current_menu, opening, direction, expected_cell) != binding:
        raise ValueError('Inventory control mapping changed before input')

    receipt = _dispatch(backend, request, attempt, current)
    sample_id = current_menu['sampleId']
    while True:
        after = _sample(backend, None, world, sample_id)
        observed = after['menu']
        if observed.get('worldCellFormId') != expected_cell:
            raise ValueError('Owned gameplay cell changed during Inventory transition')
        if observed['open'] is opening and observed['worldPaused'] is opening:
            break
        sample_id = observed['sampleId']
        backend.pause(.1)
    if not opening and (_scene_cell(backend) != expected_cell or _world(backend.s.state) != world):
        raise ValueError('Inventory close did not restore a readable owned gameplay world')

    result = {'gameplay': {'completed': True, 'action': request['action']},
              'inventory': {'open': observed['open'], 'paused': observed['worldPaused'],
                            'worldCellFormId': observed['worldCellFormId']},
              'beforeObservation': current, 'afterObservation': after, 'inputReceipt': receipt}
    attempt.update(status='completed', result=result)
    backend.s.save()
    return result
