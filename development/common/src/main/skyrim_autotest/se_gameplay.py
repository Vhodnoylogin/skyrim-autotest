"""Bounded SE gameplay over native input, with separate witnessed fixtures.

Input acknowledgements are retained separately from actual game observations.
Native Papyrus equipment and ordinary Inventory input have separate receipts.
All fixture tags expire on a load, even if the game later reuses their FormIDs.
"""
from __future__ import annotations

import copy
import math
import re
import time
import uuid

from .session_guard import HTTPResponseError, ToolError
from . import native
from .actor_domain import bounded, form, returned_form
from .readiness_state import OFFICIAL_MENU_CONTRACT, gameplay_ready, menus_block_gameplay

DOMAIN = 'se-gameplay'
INVENTORY_EQUIPMENT_ACTIONS = frozenset(('inventory-equip-selected', 'inventory-unequip-selected'))
INVENTORY_ACTIVATIONS = INVENTORY_EQUIPMENT_ACTIONS | {'inventory-consume-selected'}
ACTIONS = frozenset(('move', 'move-hold', 'look-at-fixture', 'inventory-open', 'inventory-close', 'pickup', 'equip',
                     'inventory-navigate-skyui', 'unequip', 'weapon-draw',
                     'weapon-sheathe', 'attack',
                     'create-pickup-fixture', 'create-combat-fixture',
                     'prepare-combat-lane', 'prepare-shutdown-anchor')) | INVENTORY_ACTIVATIONS
FIXTURES = frozenset(('create-pickup-fixture', 'create-combat-fixture'))
OBJECT_ACTIONS = FIXTURES | {'prepare-combat-lane', 'prepare-shutdown-anchor'}
MAX_FIXTURE_TAGS = 8
INVENTORY_TRANSITIONS = frozenset(('inventory-open', 'inventory-close'))
INPUT_CONTRACT = {'name': 'devbench.input', 'version': {'major': 2, 'minor': 0}}
PLAYER = '0x00000014'
CONTROLS = {'forward': 'Forward', 'back': 'Back', 'left': 'Strafe Left', 'right': 'Strafe Right'}


def planned_inputs(scenario, configuration, matches, reason):
    """Match a provider's requests before checking that the SE executor can run them."""
    for section in ('steps', 'postSteps'):
        for step in scenario.get(section) or ():
            if step.get('tool') != 'platform':
                continue
            args = step.get('args', {})
            req = args.get('request', {})
            if req.get('domain') != DOMAIN or not matches(req):
                continue
            if (section != 'steps' or args.get('operation') != 'input.perform'
                    or configuration.get('game_edition') != 'se'
                    or scenario.get('kind') in ('vr-hand-probe', 'vr-mobility-probe')):
                raise ValueError(reason)
            yield step, req


def _tag(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', value):
        raise ValueError('SE gameplay requires a bounded fixture tag')


def _selector(value, item=False):
    if (type(value) is not dict or set(value) != ({'plugin', 'localId', 'type'} if item else {'plugin', 'localId'})
            or not isinstance(value['plugin'], str)
            or not re.fullmatch(r'[A-Za-z0-9 _.-]+\.(esm|esp)', value['plugin'], re.I)
            or not isinstance(value['localId'], str) or not re.fullmatch(r'[0-9a-fA-F]{1,6}', value['localId'])
            or not int(value['localId'], 16) or item and value['type'] not in ('WEAP', 'ARMO', 'MISC')):
        raise ValueError('SE gameplay requires an exact static plugin/local form selector')


def validate(operation, request):
    """Claim only this domain; reject unknown fields before any provider access."""
    if type(request) is not dict or request.get('domain') != DOMAIN:
        return False
    if operation == 'world.read':
        if (request.get('observation') != 'snapshot' or not {'domain', 'observation'} <= set(request)
                or set(request) - {'domain', 'observation', 'item'}):
            raise ValueError('SE gameplay read supports one current snapshot and optional item')
        if 'item' in request: _selector(request['item'], True)
        return True
    action = request.get('action')
    if action not in ACTIONS or operation != ('object.perform' if action in OBJECT_ACTIONS else 'input.perform'):
        raise ValueError('Unsupported SE gameplay operation/action')
    fields = {
        'move': {'direction', 'durationSeconds'},
        'move-hold': {'actionId', 'direction', 'durationSeconds', 'locomotion', 'minimumTravelGameUnits'},
        'look-at-fixture': {'actionId', 'referenceTag', 'maxPulses'},
        'inventory-navigate-skyui': {'itemFormId', 'actionId', 'categoryFlag', 'maxInputs'},
        'pickup': {'referenceTag'}, 'equip': {'referenceTag', 'mechanism'},
        'unequip': {'referenceTag', 'mechanism'}, 'attack': {'actorTag', 'durationSeconds'},
        'create-pickup-fixture': {'referenceTag', 'item', 'distanceGameUnits'},
        'create-combat-fixture': {'actorTag', 'base', 'distanceGameUnits'},
    }.get(action, set())
    if action in INVENTORY_ACTIVATIONS:
        fields = {'itemFormId', 'actionId'}
        if 'skyUi' in request:
            if request['skyUi'] is not True:
                raise ValueError('SkyUI activation requires skyUi:true')
            fields.add('skyUi')
    if action in INVENTORY_TRANSITIONS and 'nativeUi' in request:
        if request['nativeUi'] is not True:
            raise ValueError('Native Inventory transition requires nativeUi:true')
        fields = {'nativeUi', 'actionId'}
    if action == 'move-hold':
        fields |= set(request) & {'minimumSampledMovementSeconds'}
    if action == 'attack' and 'requireEngineHit' in request:
        if request['requireEngineHit'] is not True:
            raise ValueError('Engine hit confirmation requires requireEngineHit:true')
        fields.add('requireEngineHit')
    if action in ('pickup', 'attack') and 'nativeAim' in request:
        if request['nativeAim'] is not True:
            raise ValueError(f'Native {action} aim requires nativeAim:true')
        fields.add('nativeAim')
    if action in ('look-at-fixture', 'attack') and 'aimPolicy' in request:
        from . import se_combat_lane
        if (request['aimPolicy'] != se_combat_lane.AIM_POLICY
                or request.get('referenceTag' if action == 'look-at-fixture' else 'actorTag') != se_combat_lane.TARGET_TAG
                or action == 'attack' and (request.get('nativeAim') is not True or request.get('requireEngineHit') is not True
                                           or request.get('durationSeconds') != .1)):
            raise ValueError('Level east combat aim requires the standard target, native aim and one 100 ms hit attempt')
        fields.add('aimPolicy')
    if action == 'create-pickup-fixture':
        fields |= set(request) & {'yawOffsetDegrees', 'pitchOffsetDegrees'}
    if set(request) != {'domain', 'action'} | fields:
        raise ValueError('Unsupported/missing SE gameplay request fields')
    for name in ('referenceTag', 'actorTag', 'actionId'):
        if name in request: _tag(request[name])
    if action == 'move':
        if request['direction'] not in CONTROLS: raise ValueError('Unsupported movement direction')
        bounded(request['durationSeconds'], .05, 1)
    if action == 'move-hold':
        from .se_motion import validate_request
        validate_request(request)
    if action == 'look-at-fixture' and (type(request['maxPulses']) is not int or not 3 <= request['maxPulses'] <= 32):
        raise ValueError('SE fixture aim requires maxPulses in [3, 32]')
    if action == 'attack': bounded(request['durationSeconds'], .01, .15)
    if action in ('equip', 'unequip') and request['mechanism'] != 'papyrus-native':
        raise ValueError('Equipment requires the explicit papyrus-native mechanism')
    if action in INVENTORY_ACTIVATIONS or action == 'inventory-navigate-skyui':
        from .platform import inventory_item_id
        inventory_item_id(request['itemFormId'])
    if action == 'inventory-navigate-skyui':
        from .skyui_navigation import validate_target
        validate_target(request)
    if action == 'create-pickup-fixture':
        _selector(request['item'], True)
        bounded(request['distanceGameUnits'], 50, 120)
        bounded(request.get('yawOffsetDegrees', 0), -60, 60)
        bounded(request.get('pitchOffsetDegrees', 0), -25, 25)
    if action == 'create-combat-fixture':
        _selector(request['base']); bounded(request['distanceGameUnits'], 60, 100)
    return True


def _guard(b):
    from .fixture_actors import _owned
    if b.s.state.get('configuration', {}).get('game_edition') != 'se':
        raise ValueError('SE gameplay is unavailable for another game edition')
    _owned(b, b.s.state.get('game'))


def _pap(b, script, function, params, result, args=(), target=None, *, nullable=False):
    """Verify the exact actual native metadata, then issue one typed call."""
    from .interactive_bindings import _metadata, _native_call
    entry = {'script': script, 'function': function, 'scope': 'member' if target else 'global',
             'params': params, 'returnType': result}
    _metadata(b, entry)
    _guard(b)
    if nullable:
        # An empty crosshair is a valid native None, not a form identity.
        response = b.call('papyrus', {'action': 'call', 'script': script, 'function': function,
                         'args': list(args), 'timeoutMs': max(1, min(6000, int(b.remaining() * 1000)))})
        b.remaining()
        returned_type = str(response.get('returnedType', '')).casefold()
        if (response.get('called') is not True or 'returned' not in response
                or returned_type not in (result, 'none')
                or returned_type == 'none' and response['returned'] is not None):
            raise ValueError('Typed native nullable read unavailable')
        if response['returned'] is None: return None
        returned_form(response['returned'])
        return response['returned']
    return _native_call(b, entry, list(args), target)


def _menus(b, inventory=False):
    raw = b.call('menu', {'action': 'list', 'includeFlags': True})
    if raw.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT:
        if not inventory:
            if menus_block_gameplay(raw):
                raise ValueError('SE gameplay is blocked by an unexpected menu')
            return raw, False
        names, blockers = raw.get('openMenus'), raw.get('blockedBy', [])
        if (not isinstance(names, list) or any(not isinstance(name, str) for name in names)
                or len(names) != len(set(names)) or not isinstance(blockers, list)
                or any(not isinstance(row, dict) or not isinstance(row.get('name'), str) for row in blockers)):
            raise ValueError('Complete official menu identities unavailable')
        opened = 'InventoryMenu' in names
        filtered = copy.deepcopy(raw)
        filtered['openMenus'] = [name for name in names if name != 'InventoryMenu']
        filtered['blockedBy'] = [row for row in blockers if row['name'] != 'InventoryMenu']
        if menus_block_gameplay(filtered):
            raise ValueError('SE gameplay is blocked by an unexpected menu')
        from .platform import read_inventory_menu
        observation = read_inventory_menu(b)
        observed = observation['menu']
        if (observed['open'] is not opened or observed['worldPaused'] is not opened
                or observed.get('inputBlocked') is not False
                or type(observed.get('sampleId')) is not int or observed['sampleId'] <= 0
                or opened and (observed.get('pausesGame') is not True
                               or type(observed.get('freezeFramePause')) is not bool)):
            raise ValueError('Exact native Inventory pause, input gate or current open state unavailable')
        # Keep the UI-task evidence distinct; do not invent legacy menu flag rows.
        return dict(raw, inventoryObservation=observation), opened
    names, states = raw.get('openMenus'), raw.get('menuStates')
    if (not isinstance(names, list) or not isinstance(states, list)
            or any(not isinstance(n, str) for n in names)
            or any(not isinstance(r, dict) or not isinstance(r.get('name'), str) for r in states)
            or len(names) != len(set(names)) or len(names) != len(states)
            or set(names) != {r['name'] for r in states}):
        raise ValueError('Complete current native menu identities unavailable')
    opened = 'InventoryMenu' in raw.get('openMenus', [])
    filtered = copy.deepcopy(raw)
    filtered['openMenus'] = [name for name in raw.get('openMenus', []) if name != 'InventoryMenu']
    filtered['menuStates'] = [row for row in raw.get('menuStates', []) if row.get('name') != 'InventoryMenu']
    if menus_block_gameplay(filtered) or (opened and not inventory):
        raise ValueError('SE gameplay is blocked by an unexpected menu')
    # Validate the inventory menu's own native flag record as well.
    if opened:
        rows = [row for row in raw.get('menuStates', []) if row.get('name') == 'InventoryMenu']
        keys = ('alwaysOpen', 'pausesGame', 'modal', 'usesCursor', 'usesMenuContext', 'freezeFramePause')
        if len(rows) != 1 or rows[0].get('available') is not True or any(type(rows[0].get(k)) is not bool for k in keys):
            raise ValueError('Actual inventory menu flag state unavailable')
    return raw, opened


def _ready(b, inventory=False):
    _guard(b)
    scene = b.call('inspect', {'kind': 'scene'})
    menus, opened = _menus(b, inventory)
    filtered = copy.deepcopy(menus)
    if inventory:
        filtered['openMenus'] = [n for n in menus['openMenus'] if n != 'InventoryMenu']
        if menus.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT:
            filtered['blockedBy'] = [r for r in menus.get('blockedBy', []) if r['name'] != 'InventoryMenu']
        else:
            filtered['menuStates'] = [r for r in menus['menuStates'] if r['name'] != 'InventoryMenu']
    if not gameplay_ready(scene, filtered): raise ValueError('Current owned gameplay world is not ready')
    if inventory and menus.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT:
        inventory_cell = menus['inventoryObservation']['menu'].get('worldCellFormId')
        if inventory_cell != form(scene['cell'].get('formId')):
            raise ValueError('Native Inventory sample belongs to a different gameplay cell')
    return scene, opened


def _ref(b, reference):
    raw = b.call('inspect', {'kind': 'refs', 'formId': reference})
    rows = raw.get('refs')
    if not isinstance(rows, list) or len(rows) != 1 or form(rows[0].get('formId')) != reference:
        raise ValueError('Exact native reference readback unavailable')
    return rows[0]


def _vector(value):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError('Actual native position/rotation unavailable')
    return [bounded(v, -1e7, 1e7) for v in value]


def _inventory(b):
    raw = b.call('inspect', {'kind': 'inventory', 'formId': PLAYER, 'limit': 256})
    return require_inventory(raw)


def require_inventory(raw):
    rows = raw.get('items')
    if (not isinstance(raw.get('owner'), dict) or form(raw['owner'].get('formId')) != PLAYER
            or not isinstance(rows, list) or raw.get('truncated') is not False
            or type(raw.get('count')) is not int or raw['count'] != len(rows)
            or type(raw.get('returned')) is not int or raw['returned'] != len(rows)):
        raise ValueError('Complete actual player inventory unavailable')
    ids = set()
    for row in rows:
        fid = form(row.get('formId'))
        if fid in ids or type(row.get('count')) is not int or row['count'] <= 0:
            raise ValueError('Actual inventory item identity/count unavailable')
        ids.add(fid)
    return raw


def _item_count(raw, base):
    rows = [r for r in raw['items'] if form(r['formId']) == base]
    return rows[0]['count'] if rows else 0


def _player(b):
    raw = b.call('inspect', {'kind': 'player'})
    if raw.get('playerLoaded') is not True: raise ValueError('Actual player readback unavailable')
    bounded(raw.get('actorValues', {}).get('health', {}).get('current'), 0, 1e7)
    if type(raw.get('equipped')) is not dict: raise ValueError('Actual player equipment unavailable')
    for hand in ('right', 'left', 'ammo'):
        value = raw['equipped'].get(hand)
        if value is not None:
            if not isinstance(value, dict): raise ValueError('Actual equipped identity unavailable')
            form(value.get('formId'))
        elif hand not in raw['equipped']: raise ValueError('Actual equipped identity unavailable')
    return raw


def _drawn(raw):
    hands = raw.get('hands', {})
    state = hands.get('weaponState')
    if state not in ('sheathed', 'drawing', 'drawn', 'sheathing', 'wantToDraw', 'wantToSheathe'):
        raise ValueError('Actual weapon state unavailable')
    return state == 'drawn', state == 'sheathed'


def _keyboard_capabilities(b, action):
    return require_keyboard_capabilities(b.call('input', {'action': 'capabilities'}), action)


def require_keyboard_capabilities(caps, action):
    if type(caps) is not dict:
        raise ValueError('Qualified native SE input contract unavailable')
    keyboard = caps.get('capabilities', {}).get('keyboard', {})
    if (caps.get('contract') != INPUT_CONTRACT or type(keyboard.get('version')) is not int or keyboard['version'] != 1
            or keyboard.get('available') is not True or keyboard.get('ready') is not True
            or keyboard.get('injection') != 'Skyrim.BSInputEventQueue'
            or keyboard.get('encoding') != 'DirectInputScanCode' or action not in keyboard.get('actions', [])):
        raise ValueError('Qualified native SE input contract unavailable')
    return keyboard


def _require_neutral_keyboard(b):
    status = b.call('input', {'action': 'status'})
    if (status.get('contract') != INPUT_CONTRACT or status.get('ready') is not True
            or not isinstance(status.get('held'), list) or status['held']):
        raise ValueError('Native input must report readiness and no held synthetic controls')


def _verify_keyboard_tap(receipt, code, owner, action):
    if not isinstance(receipt, dict):
        raise ValueError('Native input completion/release unavailable; never replay')
    down, up = receipt.get('down'), receipt.get('up')
    if (receipt.get('contract') != INPUT_CONTRACT or receipt.get('action') != action
            or type(receipt.get('scancode')) is not int or receipt['scancode'] != code
            or receipt.get('stalled', False) is not False
            or any(not isinstance(edge, dict) or type(edge.get('generation')) is not int
                   or edge['generation'] <= 0 or edge.get('owner') != owner or edge.get('accepted') is not True
                   or edge.get('pending') is not False or type(edge.get('scancode')) is not int
                   or edge['scancode'] != code for edge in (down, up))
            or down['generation'] != up['generation'] or up.get('released') is not True):
        raise ValueError('Native input completion/release unavailable; never replay')


def _tap(b, control, seconds=.05, *, inventory=False, target=None, dispatch=None, target_guard=None):
    """Use observed control mapping and native game queue; no desktop input."""
    _guard(b)
    keyboard = _keyboard_capabilities(b, 'tap')
    code = _pap(b, 'Input', 'GetMappedKey', ['string', 'int'], 'int', [control, 0])
    if type(code) is not int or not 1 <= code <= 255:
        code = _pap(b, 'Input', 'GetMappedKey', ['string', 'int'], 'int', [control, 1])
        if type(code) is not int or not 256 <= code <= 258:
            raise ValueError('Control has no supported actual keyboard/mouse mapping: ' + control)
    keys = [r for r in keyboard.get('keys', []) if r.get('scancode') == code]
    if len(keys) != 1: raise ValueError('Observed mapped key is missing from native input catalog')
    owner = 'autotest-' + b.s.state['id']
    _require_neutral_keyboard(b)
    args = {'device': 'keyboard', 'action': 'tap', 'key': code, 'owner': owner,
            'durationMs': max(10, round(seconds * 1000))}
    # Mapping/metadata/status are separate native reads. Recheck the owned scene,
    # current menus and target after those roundtrips, immediately before input.
    if _ready(b, inventory)[1] is not inventory:
        raise ValueError('Inventory state changed before the native input pulse')
    if target_guard is not None:
        target_guard(b)
    elif target is not None:
        _crosshair(b, target)
    _guard(b)
    # The optional witness arms its capture at the input boundary.
    receipt = b.call('input', args) if dispatch is None else dispatch(args)
    b.s.log('se-gameplay-input', control=control, request=args, receipt=receipt, gameplayProven=False)
    _verify_keyboard_tap(receipt, code, owner, 'tap')
    _require_neutral_keyboard(b)
    _guard(b)
    return receipt


def _wait(b, sample, accepted):
    while True:
        _guard(b)
        result = sample()
        if accepted(result): return result
        b.pause(.1)


def _entry(b, tag, kind, *, picked=False):
    _guard(b)
    row = b.s.state.get('seGameplayFixtures', {}).get(tag)
    if (not isinstance(row, dict) or row.get('status') != ('picked-up' if picked else 'created')
            or row.get('kind') != kind or row.get('runId') != b.s.state.get('id')
            or row.get('game') != b.s.state.get('game')
            or row.get('worldGeneration') != b.s.state.get('ownedWorldGeneration')):
        raise ValueError('SE fixture has no current same-run/world creation witness')
    if not picked:
        if b.reference_incarnation(row['reference']) != row.get('incarnation'):
            raise ValueError('SE fixture incarnation changed')
        actual = _ref(b, row['reference'])
        if form(actual.get('base', {}).get('formId')) != row['base']:
            raise ValueError('SE fixture base identity changed')
    return row


def _crosshair(b, ref):
    value = _pap(b, 'Game', 'GetCurrentCrosshairRef', [], 'objectreference', nullable=True)
    if value is None or returned_form(value) != ref:
        raise ValueError('Actual crosshair does not select the exact owned fixture; no input issued')


def _consumed_reference(b, row):
    """A native exact lookup can prove absence without calling a deleted self.

    DevBench's explicit formId branch returns count:0,refs:[] when LookupFormArg
    finds no form. Missing fields, mismatched identities and failed requests are
    unavailable telemetry, never an absent reference. An extant reference still
    needs its actual loaded3D read; input is not repeated while observing it.
    """
    ref = row['reference']
    raw = b.call('inspect', {'kind': 'refs', 'formId': ref})
    if not isinstance(raw, dict) or type(raw.get('count')) is not int or not isinstance(raw.get('refs'), list):
        raise ValueError('Exact post-pickup native reference lookup unavailable')
    if raw['count'] == 0 and raw['refs'] == []:
        return {'consumed': True, 'state': 'absent', 'requestedReference': ref, 'nativeLookup': raw}
    if raw['count'] != 1 or len(raw['refs']) != 1 or not isinstance(raw['refs'][0], dict):
        raise ValueError('Post-pickup native reference count/rows are inconsistent')
    actual = raw['refs'][0]
    if form(actual.get('formId')) != ref or form(actual.get('base', {}).get('formId')) != row['base']:
        raise ValueError('Post-pickup native lookup returned another reference/base')
    loaded = _pap(b, 'ObjectReference', 'Is3DLoaded', [], 'bool', target=ref)
    return {'consumed': loaded is False, 'state': 'loaded' if loaded else 'unloaded', 'requestedReference': ref,
            'nativeLookup': raw, 'loaded3D': loaded}


def _retired_aliases(b, reference, current_tag):
    """Only an explicitly absent consumed item can retire a numeric world ID."""
    aliases = []
    for tag, old in b.s.state.get('seGameplayFixtures', {}).items():
        if tag == current_tag or old.get('reference') != reference:
            continue
        proof, incarnation = old.get('consumedReferenceObservation', {}), old.get('incarnation', {})
        lookup = proof.get('nativeLookup', {}) if isinstance(proof, dict) else {}
        if (old.get('kind') != 'pickup' or old.get('status') != 'picked-up'
                or old.get('retiredWorldReference') is not True
                or old.get('runId') != b.s.state.get('id') or old.get('game') != b.s.state.get('game')
                or type(old.get('worldGeneration')) is not int
                or old['worldGeneration'] != b.s.state.get('ownedWorldGeneration')
                or not isinstance(proof, dict) or proof.get('consumed') is not True
                or proof.get('state') != 'absent' or proof.get('requestedReference') != reference
                or not isinstance(lookup, dict) or type(lookup.get('count')) is not int
                or lookup['count'] != 0 or lookup.get('refs') != []
                or not isinstance(incarnation, dict) or not isinstance(incarnation.get('sessionId'), str)
                or not incarnation['sessionId'] or type(incarnation.get('loadGeneration')) is not int
                or incarnation['loadGeneration'] < 0 or type(incarnation.get('runtimeHandle')) is not int
                or incarnation['runtimeHandle'] <= 0
                or not isinstance(old.get('creationId'), str) or not re.fullmatch(r'[0-9a-f]{32}', old['creationId'])):
            raise ValueError('Created numeric reference collides with an active, stale or unproved retired fixture')
        aliases.append({'tag': tag, 'creationId': old['creationId'], 'reference': reference,
                        'base': old['base'], 'incarnation': copy.deepcopy(incarnation),
                        'consumedReferenceObservation': copy.deepcopy(proof)})
    return aliases


def _combat_state(b, row):
    # The qualified SE Observer exposes identity, not the VR actorState domain.
    # Native SetRestrained completion is fixture preparation only; do not invent
    # a restraint readback. DevBench's native actor snapshot supplies live health.
    raw = _ref(b, row['reference'])
    if form(raw.get('base', {}).get('formId')) != row['base']:
        raise ValueError('Actual combat fixture base differs from its creation witness')
    state = raw.get('actor', {})
    bounded(state.get('health'), 0, 1e7)
    if state.get('alive') is not True or state.get('loaded3D') is not True:
        raise ValueError('Bounded controlled target is not alive/loaded')
    return state


def _attack_player_sample(b, cell):
    # These ticks bracket the HTTP read. DevBench refs has no producer timestamp.
    before = native.qpc_ticks()
    response = b.call('inspect', {'kind': 'refs', 'formId': PLAYER})
    after = native.qpc_ticks()
    rows = response.get('refs') if type(response) is dict else None
    if (not isinstance(rows, list) or len(rows) != 1 or type(rows[0]) is not dict
            or type(response.get('count')) is not int or response['count'] != 1):
        raise ValueError('Exact SE attack player readback unavailable')
    row = rows[0]
    actor, parent = row.get('actor'), row.get('cell')
    state = actor.get('attackState') if type(actor) is dict else None
    if (form(row.get('formId')) != PLAYER or row.get('formType') != 'ACHR'
            or type(parent) is not dict or form(parent.get('formId')) != cell
            or type(state) is not int or not 0 <= state <= 17 or state == 7
            or actor.get('alive') is not True or actor.get('loaded3D') is not True
            or not 0 < before <= after):
        raise ValueError('Exact SE attack player state, cell or clock unavailable')
    return {'attackState': state, 'beforeQpc': before, 'afterQpc': after}


def _wait_attack_health(backend, capture, actor_tag, row, cell, observation):
    from .platform import Backend

    player, health = observation['player'], observation['health']
    watch = Backend(backend.s, min(backend.end, time.monotonic() + .6))
    while True:
        try:
            backend.remaining()
        except TimeoutError:
            break
        if (player['status'] == 'transition-unobserved' and len(player['samples']) < 6
                and time.monotonic() < watch.end):
            try:
                sample = _attack_player_sample(watch, cell)
                previous = player['samples'][-1] if player['samples'] else player['baseline']
                if (sample['beforeQpc'] < max(previous['afterQpc'], capture.pulse_start)
                        or sample['afterQpc'] > capture.arm['deadlineQpc'] or time.monotonic() > watch.end):
                    raise ValueError('SE player attack readback is outside its observation window')
            except (OSError, ValueError, HTTPResponseError, ToolError):
                # The original tool/error row remains in the scoped journal.
                player['status'] = 'unavailable'
            else:
                player['samples'].append(sample)
                if sample['attackState'] in (2, 3, 5):
                    player['status'] = 'melee-state-sampled'
        try:
            _entry(backend, actor_tag, 'combat')
            state = _combat_state(backend, row)
        except Exception:
            health['status'] = 'unavailable'
            raise
        health['sampleCount'] += 1
        health['lastPoints'] = state['health']
        if state['health'] < health['beforePoints']:
            health['status'] = 'loss-observed'
            return state
        try:
            backend.pause(.1)
        except TimeoutError:
            break
    health['status'] = 'window-no-observed-loss' if health['sampleCount'] else 'unavailable'
    raise TimeoutError('Independent health observation did not show damage before its window closed')


def _create(b, request):
    action = request['action']; pickup = action == 'create-pickup-fixture'
    tag = request['referenceTag' if pickup else 'actorTag']
    _ready(b)
    records = b.s.state.setdefault('seGameplayFixtures', {})
    if tag in records or len(records) >= MAX_FIXTURE_TAGS:
        raise ValueError(f'SE fixture tag already attempted or bound{MAX_FIXTURE_TAGS} reached; no replay')
    selector = request['item'] if pickup else dict(request['base'], type='NPC_')
    base = form(b.resolve(selector))
    actual = _ref(b, base)
    if actual.get('formType') != selector['type'] or int(base, 16) >> 24 >= 0xFE:
        raise ValueError('Resolved static fixture type is unavailable or differs')
    player = _ref(b, PLAYER); pos = _vector(player.get('position')); rotation = _vector(player.get('rotation'))
    row = {'kind': 'pickup' if pickup else 'combat', 'runId': b.s.state['id'],
           'game': copy.deepcopy(b.s.state['game']), 'worldGeneration': b.s.state['ownedWorldGeneration'],
           'creationId': uuid.uuid4().hex, 'status': 'creating', 'base': base,
           'baseType': selector['type'], 'steps': {}}
    records[tag] = row; b.s.save()

    def mutate(script, fn, params, args, target=PLAYER, result='none'):
        row['steps'][fn] = 'intent'; b.s.save(); _guard(b)
        value = _pap(b, script, fn, params, result, args, target)
        row['steps'][fn] = 'returned'; b.s.save()
        return value

    ref = returned_form(mutate('ObjectReference', 'PlaceAtMe', ['form', 'int', 'bool', 'bool'],
                              [{'form': base}, 1, False, False], result='objectreference'))
    if int(ref, 16) >> 24 != 0xFF:
        raise ValueError('PlaceAtMe did not return a created dynamic reference')
    row['reference'] = ref; b.s.save()
    retired = _retired_aliases(b, ref, tag)
    _wait(b, lambda: _pap(b, 'ObjectReference', 'Is3DLoaded', [], 'bool', target=ref), lambda v: v is True)
    created = _ref(b, ref)
    if (form(created.get('base', {}).get('formId')) != base
            or created['base'].get('formType') != selector['type']
            or created.get('formType') != ('ACHR' if selector['type'] == 'NPC_' else 'REFR')):
        raise ValueError('Created reference actual base/type differs before fixture mutation')
    incarnation = b.reference_incarnation(ref)
    for old in retired:
        previous = old['incarnation']
        if (incarnation.get('sessionId') != previous['sessionId']
                or incarnation.get('loadGeneration') != previous['loadGeneration']
                or type(incarnation.get('runtimeHandle')) is not int
                or incarnation['runtimeHandle'] <= 0 or incarnation['runtimeHandle'] == previous['runtimeHandle']):
            raise ValueError('Reused numeric reference lacks a fresh runtime handle in the same native world')
    row['incarnation'] = incarnation
    if retired:
        row['referenceReuseWitness'] = {'reference': ref, 'runId': row['runId'],
            'game': copy.deepcopy(row['game']), 'worldGeneration': row['worldGeneration'],
            'newCreationId': row['creationId'], 'newBase': base,
            'newIncarnation': copy.deepcopy(incarnation), 'nativeReferenceObservation': copy.deepcopy(created),
            'retiredAliases': retired,
            'basis': 'one new PlaceAtMe callback; prior exact native absence and distinct observed runtime handle; historical item tag unchanged'}
    b.s.save()
    distance = float(request['distanceGameUnits']); yaw, pitch = rotation[2], rotation[0]
    if pickup:
        camera = b.call('camera', {'action': 'get'})
        if camera.get('freeCam') is not False: raise ValueError('Pickup fixture requires a normal gameplay camera')
        if camera.get('pov') != 'first':
            row['steps']['setPov'] = 'intent'; b.s.save()
            b.call('camera', {'action': 'setPov', 'pov': 'first'})
            camera = _wait(b, lambda: b.call('camera', {'action': 'get'}), lambda r: r.get('pov') == 'first' and r.get('freeCam') is False)
            row['steps']['setPov'] = 'returned'; b.s.save()
        eye = [bounded(camera.get('cam' + axis), -1e7, 1e7) for axis in 'XYZ']
        yaw += math.radians(request.get('yawOffsetDegrees', 0))
        pitch -= math.radians(request.get('pitchOffsetDegrees', 0))
        destination = [eye[0] + math.sin(yaw) * math.cos(pitch) * distance,
                       eye[1] + math.cos(yaw) * math.cos(pitch) * distance,
                       eye[2] - math.sin(pitch) * distance]
        mutate('ObjectReference', 'SetMotionType', ['int', 'bool'], [4, False], ref)
        mutate('ObjectReference', 'SetPosition', ['float'] * 3, destination, ref)
        row['fixturePolicy'] = 'keyframed item at measured first-person eye/player heading; exact crosshair still required'
    else:
        destination = [pos[0] + math.sin(yaw) * distance, pos[1] + math.cos(yaw) * distance, pos[2]]
        mutate('Actor', 'SetRestrained', ['bool'], [True], ref)
        mutate('Actor', 'SetActorValue', ['string', 'float'], ['Health', 1000.0], ref)
        mutate('Actor', 'RestoreActorValue', ['string', 'float'], ['Health', 1000.0], ref)
        mutate('ObjectReference', 'MoveTo', ['objectreference', 'float', 'float', 'float', 'bool'],
               [{'form': PLAYER}, destination[0] - pos[0], destination[1] - pos[1], 0.0, False], ref)
        row['fixturePolicy'] = 'one nonpersistent NPC; SetRestrained native call completed, actual restraint flag unavailable;1000 observed health, collisions retained, no damage mutation'
    placed = _wait(b, lambda: _ref(b, ref), lambda r: math.dist(_vector(r.get('position')), destination) <= 4)
    b.pause(.2)
    settled = _vector(_ref(b, ref).get('position'))
    if math.dist(settled, destination) > 4 or math.dist(settled, _vector(placed.get('position'))) > 1:
        raise ValueError('Created fixture position did not remain stable across200ms')
    if form(_ref(b, ref).get('base', {}).get('formId')) != base or b.reference_incarnation(ref) != row['incarnation']:
        raise ValueError('Created fixture identity changed during placement')
    if not pickup:
        health = _combat_state(b, row)['health']
        if abs(health - 1000) > 1: raise ValueError('Actual prepared combat target health is not1000')
    row['status'] = 'created'; row['position'] = destination; b.s.save()
    return {'fixture': {'created': True, 'kind': row['kind'], 'reference': ref, 'base': base},
            'fixturePolicy': row['fixturePolicy']}


def observe(b, request):
    validate('world.read', request)
    scene, opened = _ready(b, True)
    player, inventory = _player(b), _inventory(b)
    equipment = {hand: form(player['equipped'][hand]['formId']) if player['equipped'][hand] is not None else None
                 for hand in ('right', 'left', 'ammo')}
    result = {'gameplay': {'completed': True, 'observation': 'snapshot'},
              'player': {'currentHealthPoints': player['actorValues']['health']['current'],
                         'positionGameUnits': _vector(scene.get('position'))},
              'inventory': {'open': opened, 'items': copy.deepcopy(inventory['items'])}, 'equipment': equipment}
    if 'item' in request:
        base = form(b.resolve(request['item']))
        rows = [r for r in inventory['items'] if form(r['formId']) == base]
        if rows and type(rows[0].get('equipped')) is not bool: raise ValueError('Actual item worn/equipped state unavailable')
        result['item'] = {'runtimeId': base, 'quantityItems': _item_count(inventory, base),
                          'equipped': rows[0]['equipped'] if rows else False}
    _guard(b)
    return result


def perform(b, request):
    action = request.get('action')
    validate('object.perform' if action in OBJECT_ACTIONS else 'input.perform', request)
    if action == 'prepare-combat-lane':
        from . import se_combat_lane
        return se_combat_lane.prepare(b)
    if action == 'prepare-shutdown-anchor':
        from . import se_standard_shutdown
        return se_standard_shutdown.prepare(b)
    if action == 'move-hold':
        from . import se_motion
        return se_motion.perform(b, request)
    if action == 'look-at-fixture':
        from . import se_look
        return se_look.perform(b, request)
    if (action in INVENTORY_ACTIVATIONS or action == 'inventory-navigate-skyui'
            or action in INVENTORY_TRANSITIONS and request.get('nativeUi')):
        from .inventory_actions import perform as inventory_action
        return inventory_action(b, request)
    gameplay_readiness = _ready(b, action == 'inventory-close')
    if action in FIXTURES:
        result = _create(b, request)
    elif action == 'move':
        before = _vector(_ref(b, PLAYER).get('position'))
        receipt = _tap(b, CONTROLS[request['direction']], request['durationSeconds'])
        after = _wait(b, lambda: _vector(_ref(b, PLAYER).get('position')), lambda p: math.dist(before[:2], p[:2]) >= 1)
        result = {'movement': {'beforeGameUnits': before, 'afterGameUnits': after,
                              'distanceGameUnits': math.dist(before[:2], after[:2])}, 'inputReceipt': receipt}
    elif action in INVENTORY_TRANSITIONS:
        want = action == 'inventory-open'
        observed, opened = _menus(b, True)
        if observed.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT:
            raise ValueError('Official DevBench Inventory input requires explicit nativeUi:true and actionId')
        if opened is want: raise ValueError('Inventory action requires the opposite actual starting state')
        receipt = _tap(b, 'Quick Inventory', inventory=not want)
        _wait(b, lambda: _menus(b, True), lambda pair: pair[1] is want)
        result = {'inventory': {'open': want}, 'inputReceipt': receipt}
    elif action in ('weapon-draw', 'weapon-sheathe'):
        want = action == 'weapon-draw'
        before = _drawn(_player(b))
        if not before[1 if want else 0]: raise ValueError('Weapon action requires the opposite settled native starting state')
        receipt = _tap(b, 'Ready Weapon')
        _wait(b, lambda: _player(b), lambda p: _drawn(p)[0 if want else 1])
        result = {'weapon': {'drawn': want}, 'inputReceipt': receipt}
    elif action == 'pickup':
        row = _entry(b, request['referenceTag'], 'pickup')
        before = _item_count(_inventory(b), row['base'])
        _ref(b, row['reference'])
        target_guard = None
        if request.get('nativeAim'):
            from .se_look import require_selection

            def target_guard(backend):
                return require_selection(backend, row)

            target_guard(b)
        else:
            _crosshair(b, row['reference'])
        row['pickupAttempted'] = True; row['status'] = 'pickup-intent'; b.s.save()
        if target_guard is None:
            receipt = _tap(b, 'Activate', target=row['reference'])
        else:
            receipt = _tap(b, 'Activate', target_guard=target_guard)
        inventory = _wait(b, lambda: _inventory(b), lambda inv: _item_count(inv, row['base']) != before)
        after = _item_count(inventory, row['base'])
        if after - before != 1: raise ValueError('Pickup did not produce the exact actual inventory delta1')
        world = _wait(b, lambda: _consumed_reference(b, row), lambda value: value['consumed'])
        row['status'] = 'picked-up'; row['quantityBeforePickup'] = before; row['quantityAfterPickup'] = after
        row['consumedReferenceObservation'] = copy.deepcopy(world)
        row['retiredWorldReference'] = (world['state'] == 'absent' and type(world['nativeLookup'].get('count')) is int
                                        and world['nativeLookup']['count'] == 0 and world['nativeLookup'].get('refs') == [])
        b.s.save()
        result = {'pickup': {'reference': row['reference'], 'quantityDeltaItems': after - before,
                             'worldReferenceState': world['state']},
                  'consumedReferenceObservation': world, 'inputReceipt': receipt}
    elif action in ('equip', 'unequip'):
        row = _entry(b, request['referenceTag'], 'pickup', picked=True)
        if row.get('equipmentAttempt', {}).get('status') == 'intent':
            raise ValueError('Previous equipment mutation is uncertain; never replay')
        before = _inventory(b); items = [r for r in before['items'] if form(r['formId']) == row['base']]
        want = action == 'equip'
        if len(items) != 1 or type(items[0].get('equipped')) is not bool or items[0]['equipped'] is want:
            raise ValueError('Equipment action requires one owned inventory base in the opposite actual state')
        row['equipmentAttempt'] = {'status': 'intent', 'action': action}; b.s.save()
        _pap(b, 'Actor', 'EquipItem' if want else 'UnequipItem', ['form', 'bool', 'bool'], 'none',
             [{'form': row['base']}, False, False], PLAYER)
        def equipment_state():
            inventory = _inventory(b); player = _player(b)
            matches = [r for r in inventory['items'] if form(r['formId']) == row['base']]
            if len(matches) != 1 or type(matches[0].get('equipped')) is not bool:
                raise ValueError('Equipment readback lost the exact owned inventory item')
            if _item_count(inventory, row['base']) != _item_count(before, row['base']):
                raise ValueError('Equip/unequip changed the actual inventory quantity')
            hands = [form(v['formId']) for v in player['equipped'].values() if v is not None]
            state = matches[0]['equipped'] is want
            if row['baseType'] == 'WEAP': state = state and ((row['base'] in hands) is want)
            return state
        _wait(b, equipment_state, lambda v: v)
        row['equipmentAttempt']['status'] = 'completed'; b.s.save()
        result = {'equipment': {'equipped': want, 'runtimeId': row['base'], 'mechanism': 'papyrus-native', 'menuSelectionProven': False}}
    elif action == 'attack':
        row = _entry(b, request['actorTag'], 'combat')
        if row.get('attackAttempted'): raise ValueError('One attack per owned target; an attempted input is never replayed')
        player = _player(b)
        if not _drawn(player)[0]: raise ValueError('Controlled attack requires an actually settled drawn weapon')
        before = _combat_state(b, row); health = bounded(before['health'], 1, 1e7)
        b.pause(.2)
        _entry(b, request['actorTag'], 'combat')
        settled = _combat_state(b, row)
        if abs(settled['health'] - health) > .01:
            raise ValueError('Controlled target health changed before attack; no input issued')
        target = row['reference']
        target_guard = None
        if request.get('nativeAim'):
            from .se_look import require_selection

            def target_guard(backend):
                if 'aimPolicy' in request:
                    return require_selection(backend, row, aim_policy=request['aimPolicy'])
                return require_selection(backend, row)

            target_guard(b)
            target = None
        else:
            _crosshair(b, target)
        capture = None
        attack_observation = None
        if request.get('requireEngineHit'):
            from .engine_hit_witness import Capture
            weapon = player['equipped']['right']
            if not weapon or weapon.get('formType') != 'WEAP':
                raise ValueError('Engine hit confirmation requires the observed right-hand weapon')
            capture = Capture(b, row['reference'], row['incarnation'], weapon['formId'])
            attack_observation = {
                'schemaVersion': 1, 'captureId': capture.id, 'commandId': capture.command,
                'world': capture.world, 'target': row['reference'], 'fightingControls': 'unobserved',
                'input': 'not-sent',
                'player': {'status': 'unobserved', 'baseline': None, 'samples': [], 'qpcFrequency': None},
                'health': {'status': 'unobserved', 'beforePoints': health, 'lastPoints': None, 'sampleCount': 0},
            }
        hit = None
        try:
            if capture is None:
                row['attackAttempted'] = True; b.s.save()
                receipt = _tap(b, 'Right Attack/Block', request['durationSeconds'],
                               target=target, target_guard=target_guard)

                def health_state():
                    _entry(b, request['actorTag'], 'combat')
                    return _combat_state(b, row)

                after = _wait(b, health_state, lambda r: r['health'] < health)
            else:
                def fire(args):
                    current_player = _player(b)
                    current_weapon = current_player['equipped']['right']
                    if (not _drawn(current_player)[0] or not current_weapon
                            or form(current_weapon['formId']) != capture.weapon):
                        raise ValueError('The observed right-hand weapon changed before input')
                    attack_observation['fightingControls'] = 'unavailable'
                    fighting = _pap(b, 'Game', 'IsFightingControlsEnabled', [], 'bool')
                    if fighting is False:
                        attack_observation['fightingControls'] = 'disabled'
                        raise ValueError('SE fighting controls are disabled; no attack issued')
                    if fighting is not True:
                        raise ValueError('SE fighting controls readback unavailable; no attack issued')
                    attack_observation['fightingControls'] = 'enabled'
                    attack_player = attack_observation['player']
                    attack_player['status'] = 'unavailable'
                    attack_player['qpcFrequency'] = native.qpc_frequency()
                    baseline = _attack_player_sample(b, cell)
                    attack_player['baseline'] = baseline
                    if baseline['attackState'] != 0:
                        attack_player['status'] = 'baseline-busy'
                        raise ValueError('SE player attack state is not idle; no attack issued')
                    attack_player['status'] = 'unobserved'
                    row['attackAttempted'] = True; b.s.save()
                    return capture.pulse(args, target_guard=target_guard)

                scene, _ = gameplay_readiness
                cell = form(scene.get('cell', {}).get('formId'))
                receipt = _tap(b, 'Right Attack/Block', request['durationSeconds'],
                               target=target, dispatch=fire)
                attack_observation['input'] = 'accepted'
                attack_observation['player']['status'] = 'transition-unobserved'
                after = _wait_attack_health(capture.health_backend(), capture, request['actorTag'],
                                            row, cell, attack_observation)
                hit = capture.finish()
        except Exception as error:
            if capture is not None:
                if attack_observation['input'] == 'not-sent' and capture.pulse_start is not None:
                    attack_observation['input'] = 'uncertain'
                capture.retain_failed_evidence(error)
            raise
        finally:
            if capture is not None:
                attack_observation['nativeCapture'] = (capture.close_observation()
                    if attack_observation['input'] == 'accepted' else {'status': 'unavailable'})
                b.s.log('se-attack-observation', **attack_observation)
        result = {'combat': {'reference': row['reference'], 'healthBeforePoints': health,
                             'healthAfterPoints': after['health'], 'healthDeltaPoints': after['health'] - health,
                             'targetAlive': True, 'attackInputs': 1,
                             'stableHealthBeforeInputSeconds': .2, 'matchedPlayerHitObserved': hit is not None,
                             'damageBasis': 'stable preattack health and exact-target health delta after one native player attack pulse'},
                  'inputReceipt': receipt}
        if hit is not None:
            result['combat']['engineHit'] = hit
        else:
            result['combat']['damageBasis'] += '; no matched hit-event provider'
    else:
        raise ValueError('Unsupported SE gameplay action')
    _guard(b)
    result['gameplay'] = {'completed': True, 'action': action}
    b.s.log('se-gameplay-observation', request=request, result=result, mutationReplayAllowed=False)
    return result
