"""Consume one witnessed selected alchemy item through ordinary paused UI input."""

import copy

from .platform import read_inventory_menu
from .se_gameplay import _guard, _keyboard_capabilities, _require_neutral_keyboard, _verify_keyboard_tap


def _world(state):
    return state.get('id'), state.get('game'), state.get('ownedWorldGeneration')


def _sample(backend, item_id, world, previous_id=0):
    _guard(backend)
    if _world(backend.s.state) != world:
        raise ValueError('Owned Inventory world changed')
    observation = read_inventory_menu(backend, item_id)
    menu = observation['menu']
    if _world(backend.s.state) != world or menu['sampleId'] <= previous_id:
        raise ValueError('Fresh Inventory observation in the same owned world required')
    if menu['open'] is not True or menu['worldPaused'] is not True or menu.get('inputBlocked') is not False:
        raise ValueError('Actual paused InventoryMenu is closed or blocked')
    return observation


def _selected(menu, item_id):
    item = menu['item']
    if item['formType'] != 'ALCH' or item['poison'] is not False or item['count'] < 1:
        raise ValueError('Inventory activation requires a present non-poison alchemy item')
    if menu['selection'] != {'status': 'selected', 'formId': item_id}:
        raise ValueError('Actual selected Inventory item differs from the exact requested form')
    if not menu.get('activation'):
        raise ValueError('Actual Inventory MenuMode Accept input mapping unavailable')


def consume_selected(backend, request):
    _guard(backend)
    state = backend.s.state
    world = copy.deepcopy(_world(state))
    action_id = request['actionId']
    item_id = request['itemFormId']
    actions = state.setdefault('seInventoryActions', {})
    if action_id in actions or any(row.get('status') == 'intent' for row in actions.values()):
        raise ValueError('A previous Inventory activation was recorded; never replay')

    keyboard = _keyboard_capabilities(backend, 'tapUi')
    before = _sample(backend, item_id, world)
    menu = before['menu']
    _selected(menu, item_id)
    scancode = menu['activation']['scancode']
    keys = [row for row in keyboard.get('keys', []) if row.get('scancode') == scancode
            and row.get('engineDevice') == 'keyboard']
    if len(keys) != 1:
        raise ValueError('Actual Inventory Accept key missing from the native input catalog')
    _require_neutral_keyboard(backend)

    owner = 'autotest-' + world[0]
    native_input = {'device': 'keyboard', 'action': 'tapUi', 'key': scancode,
                    'owner': owner, 'durationMs': 50}
    attempt = {'status': 'intent', 'itemFormId': item_id, 'game': world[1], 'worldGeneration': world[2],
               'before': before, 'input': native_input}
    actions[action_id] = attempt
    backend.s.save()
    current = _sample(backend, item_id, world, menu['sampleId'])
    current_menu = current['menu']
    _selected(current_menu, item_id)
    if current_menu['item'] != menu['item'] or current_menu['activation'] != menu['activation']:
        raise ValueError('Inventory count, item classification or Accept mapping changed before input')

    receipt = backend.call('input', native_input)
    backend.s.log('se-inventory-input', actionId=action_id, before=current, receipt=receipt)
    _verify_keyboard_tap(receipt, scancode, owner, 'tapUi')
    _require_neutral_keyboard(backend)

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
