"""Bounded SkyUI PC Inventory movement against native and Scaleform witnesses."""

from .inventory_actions import _begin, _dispatch, _native_input, _sample
from .platform import inventory_item_id


SCANCODES = {'left': 203, 'right': 205, 'up': 200, 'down': 208, 'accept': 28}
MAX_INPUTS = 32
FOCUS_SETTLE_READS = 5
MOVEMENT_SETTLE_READS = 24
UNAVAILABLE = frozenset(('closed', 'input_blocked', 'world_not_paused', 'updating', 'unsupported_layout',
                         'controls_unavailable', 'focus_unavailable', 'category_unavailable',
                         'rows_unavailable', 'selection_mismatch'))
CLIK_ROUTE = 'clik-keyboard'
COALESCED_ITEM_UPDATE = 'coalesced-item-update'
CLIK_MOVIE_SHA256 = '9225ed93e1589e69f6d5305299e8e6847aaaea1323a3c39ba88360803c3d49a6'
CLIK_ROUTE_ASSETS = {
    'Interface/skyui/InventoryLists.swf': '6a762b62dbc58d8ea871620e181b1e950abd32b0cfd726ed44d1aba350469061',
    'Interface/skyui/ItemCard.swf': 'fbec6dd67ff3811579503ddcc37f7a10d198b6897e911430de70ca26481bb77f',
    'Interface/skyui/BottomBar.swf': '78efbcd3f610f812afc7a657e2c7cea8a37e01ebb93e7669348c43c1dbd0543f',
}
_ROUTE_WITNESSES = {'pinnedMovie', 'movieFocused', 'registeredHandler', 'itemPath', 'searchInactive'}
_NO_SETTLE_EVIDENCE = object()
_SETTLE_FIELDS = {'schemaVersion', 'mode', 'panelState', 'category', 'items'}
_COALESCED_FIELDS = {
    'categoryIndex', 'filterFlag', 'layoutFlag', 'rawRowsMatch', 'visibleBindings', 'routeAssets',
}
_LIST_SETTLE_FIELDS = {'invalidate', 'update', 'suspended', 'invalidateTimer', 'updateTimer'}


def _uint32(value):
    return type(value) is int and 0 <= value <= 0xFFFFFFFF


def validate_target(request):
    if not _uint32(request['categoryFlag']):
        raise ValueError('SkyUI navigation requires an observed unsigned category flag')
    maximum = request['maxInputs']
    if type(maximum) is not int or not 1 <= maximum <= MAX_INPUTS:
        raise ValueError(f'SkyUI navigation maxInputs must be between 1 and {MAX_INPUTS}')


def _ordered_indices(rows, field):
    indices = [row[field] for row in rows]
    return indices == sorted(set(indices))


def _require_clik_route(menu, focus):
    movie = menu.get('assetIdentity')
    if (not isinstance(movie, dict) or movie.get('sha256') != CLIK_MOVIE_SHA256
            or menu.get('pausesGame') is not True
            or not isinstance(focus, dict) or type(focus.get('schemaVersion')) is not int
            or focus['schemaVersion'] != 1 or not _uint32(focus.get('keyboardController'))
            or focus['keyboardController'] != 0 or not _uint32(focus.get('group')) or focus['group'] >= 16
            or not _uint32(focus.get('groupAfter')) or focus['groupAfter'] != focus['group']
            or focus.get('admission') != CLIK_ROUTE
            or focus.get('logical') != {'compound': 'item_list', 'segmented': 'item_list'}
            or focus.get('actual') != {'compound': 'missing_group', 'segmented': 'missing_group'}
            or focus.get('routeAssets') != CLIK_ROUTE_ASSETS):
        raise ValueError('Exact pinned SkyUI keyboard route observation unavailable')
    evidence = focus.get('keyboardRoute')
    if (not isinstance(evidence, dict) or evidence.keys() != _ROUTE_WITNESSES
            or any(value is not True for value in evidence.values())):
        raise ValueError('Exact pinned SkyUI keyboard route observation unavailable')


def _settled_list(evidence, *, update):
    return (isinstance(evidence, dict) and evidence.keys() == _LIST_SETTLE_FIELDS
            and evidence['invalidate'] is False and evidence['update'] is update
            and evidence['suspended'] is False
            and evidence['invalidateTimer'] == 'absent' and evidence['updateTimer'] == 'absent')


def _require_list_settle(navigation, menu, category, settle):
    mode = navigation.get('listSettle', _NO_SETTLE_EVIDENCE)
    if mode is _NO_SETTLE_EVIDENCE and settle is _NO_SETTLE_EVIDENCE:
        return

    coalesced = mode == COALESCED_ITEM_UPDATE
    if not coalesced and mode is not _NO_SETTLE_EVIDENCE:
        raise ValueError('Unknown SkyUI list settling mode')
    expected_fields = _SETTLE_FIELDS | _COALESCED_FIELDS if coalesced else _SETTLE_FIELDS
    if (not isinstance(settle, dict) or settle.keys() != expected_fields
            or settle['mode'] != (COALESCED_ITEM_UPDATE if coalesced else 'normal')
            or type(settle['schemaVersion']) is not int or settle['schemaVersion'] != 1
            or type(settle['panelState']) is not int or settle['panelState'] != 1
            or not _settled_list(settle['category'], update=False)
            or not _settled_list(settle['items'], update=coalesced)):
        raise ValueError('Exact SkyUI list settling evidence unavailable')
    if not coalesced:
        return

    movie = menu.get('assetIdentity')
    if (not isinstance(movie, dict) or movie.get('sha256') != CLIK_MOVIE_SHA256
            or menu.get('pausesGame') is not True or settle['routeAssets'] != CLIK_ROUTE_ASSETS
            or not _uint32(settle['categoryIndex']) or settle['categoryIndex'] != category['index']
            or not _uint32(settle['filterFlag']) or settle['filterFlag'] != category['flag']
            or not _uint32(settle['layoutFlag']) or settle['layoutFlag'] != category['flag']
            or settle['rawRowsMatch'] is not True or settle['visibleBindings'] is not True):
        raise ValueError('Exact pinned SkyUI coalesced item-list evidence unavailable')


def parse_navigation(navigation, menu, focus=None, *, settle=_NO_SETTLE_EVIDENCE):
    if not isinstance(navigation, dict):
        raise ValueError('Exact SkyUI navigation observation unavailable')
    if navigation.get('status') == 'unavailable':
        reason = navigation.get('reason')
        if set(navigation) != {'status', 'reason'} or not isinstance(reason, str) or reason not in UNAVAILABLE:
            raise ValueError('Invalid SkyUI navigation availability')
        return navigation
    if (navigation.get('status') != 'ready' or navigation.get('layout') != 'skyui-pc'
            or navigation.get('reportedMovieVersion') != '6.11 SE' or navigation.get('focus') != 'items'
            or navigation.get('scancodes') != SCANCODES or menu['open'] is not True
            or menu['worldPaused'] is not True or menu.get('inputBlocked') is not False):
        raise ValueError('Exact focused SkyUI 6.11 SE PC navigation contract unavailable')
    if 'focusRoute' in navigation:
        if navigation['focusRoute'] != CLIK_ROUTE:
            raise ValueError('Unknown SkyUI focus route')
        _require_clik_route(menu, focus)
    elif isinstance(focus, dict) and (
            focus.get('admission', 'actual-cache') != 'actual-cache'
            or 'keyboardRoute' in focus or 'routeAssets' in focus):
        raise ValueError('SkyUI focus evidence disagrees with the navigation route')

    category = navigation.get('category')
    if not isinstance(category, dict) or not _uint32(category.get('index')) or not _uint32(category.get('flag')):
        raise ValueError('Actual SkyUI current category unavailable')
    categories = category.get('entries')
    if (not isinstance(categories, list) or not 1 <= len(categories) <= 32
            or type(category.get('count')) is not int or category['count'] != len(categories)
            or any(not isinstance(row, dict) or not _uint32(row.get('index')) or not _uint32(row.get('flag'))
                   or type(row.get('selectable')) is not bool for row in categories)
            or not _ordered_indices(categories, 'index')):
        raise ValueError('Complete ordered SkyUI categories unavailable')
    active = [row for row in categories if row['index'] == category['index']]
    if len(active) != 1 or active[0]['flag'] != category['flag'] or active[0]['selectable'] is not True:
        raise ValueError('Actual SkyUI category does not match its selectable entry')

    _require_list_settle(navigation, menu, category, settle)
    rows = navigation.get('rows')
    if (not isinstance(rows, list) or len(rows) > 64
            or any(not isinstance(row, dict) or not _uint32(row.get('rawIndex'))
                   or type(row.get('enabled')) is not bool for row in rows)
            or len({row['rawIndex'] for row in rows}) != len(rows)):
        raise ValueError('Complete ordered SkyUI displayed item rows unavailable')
    for row in rows:
        inventory_item_id(row.get('formId'))
    if 'firstVisibleOrdinal' not in navigation:
        raise ValueError('SkyUI first visible row unavailable')
    first_visible = navigation['firstVisibleOrdinal']
    if (rows and (type(first_visible) is not int or not 0 <= first_visible < len(rows))
            or not rows and first_visible is not None):
        raise ValueError('SkyUI first visible row unavailable')
    if 'selectedOrdinal' not in navigation:
        raise ValueError('SkyUI displayed selection unavailable')
    selected = navigation['selectedOrdinal']
    if selected is None:
        if menu['selection']['status'] != 'unavailable':
            raise ValueError('SkyUI displayed selection differs from native Inventory selection')
    elif (type(selected) is not int or not 0 <= selected < len(rows)
          or menu['selection'] != {'status': 'selected', 'formId': rows[selected]['formId']}):
        raise ValueError('SkyUI displayed selection differs from native Inventory selection')
    return navigation


def _ready(menu):
    observed = menu['navigation']
    if observed['status'] != 'ready' or not menu.get('worldCellFormId'):
        raise ValueError('Settled SkyUI item-list focus and native gameplay cell required')
    return observed


def _target_row(navigation, item_id):
    matches = [index for index, row in enumerate(navigation['rows']) if row['formId'] == item_id]
    if len(matches) != 1 or not navigation['rows'][matches[0]]['enabled']:
        raise ValueError('SkyUI target must identify one enabled displayed item row')
    return matches[0]


def selected_for_use(menu, item_id):
    navigation = _ready(menu)
    if navigation['selectedOrdinal'] != _target_row(navigation, item_id):
        raise ValueError('Actual focused SkyUI row differs from the requested item')
    return {'scancode': navigation['scancodes']['accept']}


def _next_movement(navigation, request, remaining):
    category = navigation['category']
    categories = [entry for entry in category['entries'] if entry['selectable']]
    targets = [position for position, entry in enumerate(categories) if entry['flag'] == request['categoryFlag']]
    if len(targets) != 1:
        raise ValueError('SkyUI target category flag must identify one selectable category')
    current = next(position for position, entry in enumerate(categories) if entry['index'] == category['index'])
    distance = targets[0] - current
    if distance:
        if abs(distance) > remaining:
            raise ValueError('SkyUI navigation input cap cannot reach the requested category')
        direction = 'right' if distance > 0 else 'left'
        return {'axis': 'category', 'direction': direction, 'expected': categories[current + (1 if distance > 0 else -1)]}
    target = _target_row(navigation, request['itemFormId'])
    current = navigation['selectedOrdinal']
    if current is None:
        first_visible = navigation['firstVisibleOrdinal']
        if 1 + abs(target - first_visible) > remaining:
            raise ValueError('SkyUI navigation input cap cannot reach the requested row')
        # Down with no selection chooses the top visible row in this movie.
        return {'axis': 'row', 'direction': 'down', 'expected': first_visible}
    distance = target - current
    if abs(distance) > remaining:
        raise ValueError('SkyUI navigation input cap cannot reach the requested row')
    if not distance:
        return None
    direction = 'down' if distance > 0 else 'up'
    return {'axis': 'row', 'direction': direction, 'expected': current + (1 if distance > 0 else -1)}


def _expected_movement(before, after, movement):
    if movement['axis'] == 'category':
        expected = movement['expected']
        return (after['category']['entries'] == before['category']['entries']
                and after['category']['index'] == expected['index'] and after['category']['flag'] == expected['flag']
                and after['selectedOrdinal'] is None
                and after['firstVisibleOrdinal'] == (0 if after['rows'] else None))
    return (after['category'] == before['category'] and after['rows'] == before['rows']
            and after['selectedOrdinal'] == movement['expected'])


def _fresh(backend, request, world, previous_id, baseline=None):
    result = _sample(backend, request['itemFormId'], world, previous_id, navigation=True)
    observed = result['menu']
    if baseline is not None and (observed.get('worldCellFormId') != baseline['worldCellFormId']
                                 or observed['item'] != baseline['item']):
        raise ValueError('SkyUI navigation changed the owned cell or exact target item count/identity')
    if baseline is not None and (movie := baseline.get('assetIdentity')) is not None:
        current = observed.get('assetIdentity', {})
        if any(current.get(key) != movie[key] for key in ('resourcePath', 'movieUrl', 'sha256', 'bytes', 'source')):
            raise ValueError('SkyUI navigation changed the pinned Inventory movie observation')
    return result


def _settle_initial_focus(backend, request, world, first):
    baseline = first['menu']
    if not baseline.get('assetIdentity') or not baseline.get('worldCellFormId') or baseline['item']['count'] <= 0:
        return first
    observed = first
    for _ in range(FOCUS_SETTLE_READS):
        menu = observed['menu']
        if menu['navigation'].get('reason') not in ('updating', 'focus_unavailable'):
            break
        backend.pause(.1)
        observed = _fresh(backend, request, world, menu['sampleId'], baseline)
    return observed


def _observe_movement(backend, request, world, previous, movement, baseline):
    initial = previous['menu']['navigation']
    for read in range(1, MOVEMENT_SETTLE_READS + 1):
        after = _fresh(backend, request, world, previous['menu']['sampleId'], baseline)
        observed = after['menu']['navigation']
        if observed['status'] == 'ready' and _expected_movement(initial, observed, movement):
            return after
        if observed != initial and observed != {'status': 'unavailable', 'reason': 'updating'}:
            raise ValueError('SkyUI input did not produce the exact expected adjacent movement')
        previous = after
        if read < MOVEMENT_SETTLE_READS:
            backend.pause(.1)
    raise ValueError(f'SkyUI input did not settle within {MOVEMENT_SETTLE_READS} fresh post-input observations')


def navigate(backend, request):
    world, actions, keyboard = _begin(backend, request)
    before = _fresh(backend, request, world, 0)
    before = _settle_initial_focus(backend, request, world, before)
    baseline = before['menu']
    _ready(baseline)
    if baseline['item']['count'] <= 0:
        raise ValueError('Exact SkyUI target item is absent from player inventory')

    steps = []
    attempt = {'status': 'intent', 'request': request, 'worldGeneration': world[2],
               'before': before, 'steps': steps}
    actions[request['actionId']] = attempt
    current = before
    while (movement := _next_movement(current['menu']['navigation'], request, request['maxInputs'] - len(steps))) is not None:
        direction = movement['direction']
        native_input = _native_input(backend, world, keyboard, SCANCODES[direction])
        step = {'movement': movement, 'before': current, 'input': native_input}
        steps.append(step)
        backend.s.save()
        pre_input = _fresh(backend, request, world, current['menu']['sampleId'], baseline)
        if pre_input['menu']['navigation'] != current['menu']['navigation']:
            raise ValueError('SkyUI focus, categories or visible rows changed before input')

        receipt = _dispatch(backend, request, step, pre_input)
        current = _observe_movement(backend, request, world, pre_input, movement, baseline)
        step.update(after=current, receipt=receipt)
        backend.s.save()

    final = _fresh(backend, request, world, current['menu']['sampleId'], baseline)
    if current['menu']['navigation'] != final['menu']['navigation']:
        raise ValueError('Final SkyUI selection or visible rows changed before completion')
    selected_for_use(final['menu'], request['itemFormId'])
    result = {'gameplay': {'completed': True, 'action': request['action']},
              'inventory': {'itemFormId': request['itemFormId'], 'open': True, 'paused': True,
                            'worldCellFormId': baseline['worldCellFormId'], 'navigation': {
                                'selected': True, 'categoryFlag': request['categoryFlag'], 'inputCount': len(steps)}},
              'beforeObservation': before, 'afterObservation': final, 'inputSteps': steps}
    attempt.update(status='completed', result=result)
    backend.s.save()
    return result
