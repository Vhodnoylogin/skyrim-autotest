"""Witnessed Inventory actions over ordinary native UI input."""

import copy

from .actor_domain import form
from .platform import read_inventory_menu
from .se_gameplay import _guard, _keyboard_capabilities, _ready, _require_neutral_keyboard, _verify_keyboard_tap


def _world(state):
    return state.get('id'), state.get('game'), state.get('ownedWorldGeneration'), state.get('port')


def perform(backend, request):
    action = request['action']
    if action == 'inventory-consume-selected':
        result = consume_selected(backend, request)
    elif action in ('inventory-equip-selected', 'inventory-unequip-selected'):
        result = change_selected_equipment(backend, request)
    elif action == 'inventory-navigate-skyui':
        from .skyui_navigation import navigate
        result = navigate(backend, request)
    else:
        result = transition(backend, request)
    # For the pinned host, close the observed event window after the last
    # native UI sample. The guard advances through original events only.
    configuration = backend.s.state.get('configuration')
    if isinstance(configuration, dict) and configuration.get('inventory_movie') is not None:
        _guard(backend)
    return result


def _sample(backend, item_id, world, previous_id=0, *, navigation=False, equipment=False):
    _guard(backend)
    if _world(backend.s.state) != world:
        raise ValueError('Owned Inventory world changed')
    observation = read_inventory_menu(backend, item_id, navigation=navigation, equipment=equipment)
    menu = observation['menu']
    if _world(backend.s.state) != world or menu.get('sampleId', 0) <= previous_id:
        raise ValueError('Fresh Inventory observation in the same owned world required')
    if menu.get('inputBlocked') is not False:
        raise ValueError('Native UI input stack is blocked or unavailable')
    if item_id is not None and (menu['open'] is not True or menu['worldPaused'] is not True):
        raise ValueError('Actual paused InventoryMenu is closed or unavailable')
    return observation


def _selected(menu, item_id, *, sky_ui=False):
    item = menu['item']
    if item['formType'] != 'ALCH' or item['poison'] is not False or item['count'] < 1:
        raise ValueError('Inventory activation requires a present non-poison alchemy item')
    return _activation_binding(menu, item_id, sky_ui)


def _activation_binding(menu, item_id, sky_ui):
    if menu['selection'] != {'status': 'selected', 'formId': item_id}:
        raise ValueError('Actual selected Inventory item differs from the exact requested form')
    if sky_ui:
        from .skyui_navigation import selected_for_use
        return selected_for_use(menu, item_id)
    if not menu.get('activation'):
        raise ValueError('Actual Inventory MenuMode Accept input mapping unavailable')
    return menu['activation']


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


def _native_input(backend, world, keyboard, scancode):
    keys = [row for row in keyboard.get('keys', []) if row.get('scancode') == scancode
            and row.get('engineDevice') == 'keyboard']
    if len(keys) != 1:
        raise ValueError('Actual Inventory key missing from the native input catalog')
    _require_neutral_keyboard(backend)

    owner = 'autotest-' + world[0]
    return {'device': 'keyboard', 'action': 'tapUi', 'key': scancode,
            'owner': owner, 'durationMs': 50}


def _record_intent(backend, request, world, actions, keyboard, before, binding):
    native_input = _native_input(backend, world, keyboard, binding['scancode'])
    attempt = {'status': 'intent', 'request': request, 'game': world[1], 'worldGeneration': world[2],
               'port': world[3], 'before': before, 'input': native_input}
    actions[request['actionId']] = attempt
    backend.s.save()
    return attempt


def _dispatch(backend, request, attempt, current):
    native_input = attempt['input']
    attempt.update(inputState='dispatched-or-uncertain', beforeDispatchObservation=current)
    backend.s.save()
    receipt = backend.call('input', native_input)
    attempt.update(inputState='reply-received', inputReceipt=receipt)
    backend.s.save()
    backend.s.log('se-inventory-input', actionId=request['actionId'], before=current, receipt=receipt)
    _verify_keyboard_tap(receipt, native_input['key'], native_input['owner'], 'tapUi')
    _require_neutral_keyboard(backend)
    attempt.update(inputState='acknowledged', keyboardNeutral=True)
    backend.s.save()
    return receipt


def consume_selected(backend, request):
    world, actions, keyboard = _begin(backend, request)
    item_id = request['itemFormId']
    sky_ui = request.get('skyUi', False)
    before = _sample(backend, item_id, world, navigation=sky_ui)
    menu = before['menu']
    binding = _selected(menu, item_id, sky_ui=sky_ui)
    attempt = _record_intent(backend, request, world, actions, keyboard, before, binding)
    current = _sample(backend, item_id, world, menu['sampleId'], navigation=sky_ui)
    current_menu = current['menu']
    if (current_menu['item'] != menu['item'] or _selected(current_menu, item_id, sky_ui=sky_ui) != binding
            or sky_ui and (current_menu['navigation'] != menu['navigation']
                           or current_menu['worldCellFormId'] != menu['worldCellFormId'])):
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
        if sky_ui and observed.get('worldCellFormId') != current_menu['worldCellFormId']:
            raise ValueError('Owned gameplay cell changed during SkyUI activation')
        if observed['item'] != dict(current_menu['item'], count=after_count):
            raise ValueError('Inventory item classification changed after activation')
        if after_count != before_count:
            attempt['quantityObservation'] = {'beforeCount': before_count, 'afterCount': after_count,
                                              'afterObservation': after}
            backend.s.save()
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
    if sky_ui:
        result['inventory']['activation'] = 'skyui-pc-enter'
    attempt.update(status='completed', result=result)
    backend.s.save()
    return result


def _equipment_state(menu, item_id, cell, form_type=None):
    if (not cell or menu.get('worldCellFormId') != cell or menu.get('pausesGame') is not True):
        raise ValueError('Equipment requires a paused Inventory in the same owned gameplay cell')
    item = menu['item']
    if item['count'] != 1 or (form_type is not None and item['formType'] != form_type):
        raise ValueError('Equipment requires the same form type and exactly one inventory copy')
    readback = item['equipment']
    return readback['worn'], [hand for hand in ('right', 'left') if readback[hand + 'HandFormId'] == item_id]


def change_selected_equipment(backend, request):
    world, actions, keyboard = _begin(backend, request)
    item_id = request['itemFormId']
    sky_ui = request.get('skyUi', False)
    want_worn = request['action'] == 'inventory-equip-selected'
    before = _sample(backend, item_id, world, navigation=sky_ui, equipment=True)
    menu = before['menu']
    cell = menu.get('worldCellFormId')
    form_type = menu['item']['formType']
    worn, hands = _equipment_state(menu, item_id, cell)
    if worn is want_worn or (form_type == 'WEAP' and worn != bool(hands)):
        raise ValueError('Equipment action requires the opposite verified worn and hand state')
    binding = _activation_binding(menu, item_id, sky_ui)
    attempt = _record_intent(backend, request, world, actions, keyboard, before, binding)
    current = _sample(backend, item_id, world, menu['sampleId'], navigation=sky_ui, equipment=True)
    current_menu = current['menu']
    _equipment_state(current_menu, item_id, cell, form_type)
    if (current_menu['item'] != menu['item'] or _activation_binding(current_menu, item_id, sky_ui) != binding
            or sky_ui and current_menu['navigation'] != menu['navigation']):
        raise ValueError('Inventory selection, mapping or equipment evidence changed before input')

    receipt = _dispatch(backend, request, attempt, current)
    sample_id = current_menu['sampleId']
    while True:
        after = _sample(backend, item_id, world, sample_id, equipment=True)
        observed = after['menu']
        worn, hands = _equipment_state(observed, item_id, cell, form_type)
        if worn is want_worn and (form_type != 'WEAP' or bool(hands) is want_worn):
            break
        sample_id = observed['sampleId']
        backend.pause(.1)

    result = {'gameplay': {'completed': True, 'action': request['action']},
              'equipment': {'equipped': worn, 'runtimeId': item_id, 'formType': form_type, 'itemCount': 1,
                            'observedHands': hands, 'mechanism': 'inventory-ui', 'menuSelectionProven': True,
                            'activation': 'skyui-pc-enter' if sky_ui else 'menu-mode-accept'},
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
