"""Bounded semantic operations over the existing owned game/tool providers.

No subject-name routing. Normalized fields come from observed game state, never
requested target values. Offline validation is not platform qualification.
"""
import math
import re
import time

from . import actor_domain, player_equipment, legacy_adapters
from .component_selection import HAS_SE, HAS_VR, require
from .native_session import settings as native_settings
from .platform_math import number, vector
from .readiness_state import OFFICIAL_MENU_CONTRACT, gameplay_ready

if HAS_VR:
    from .vr_controller import VRController as _Base, ACTIONS as CONTROLLERS
else:
    from .platform_client import PlatformClient as _Base
    CONTROLLERS = frozenset()

VR_OBJECTS = {'place_fixture_reference_in_hand', 'tag_held_reference'}

DEFAULT_PLACEMENT = 'settled reachable surface'
DEFAULT_ZONE = 'release at current pose'
READS = {'state.read', 'player.read', 'world.read', 'menu.read'}
ACTIONS = {
    'input.perform': {'save_game', 'load_game', 'restart_game'},
    'controller.perform': CONTROLLERS,
    'object.perform': {'create_fixture_reference', *VR_OBJECTS,
                       'set_fixture_inventory_quantity', 'set_fixture_health', 'save_game'},
}
FIELDS = {
    'save.state': ({'observation', 'saveTag'}, set()),
    'lifecycle.state': ({'observation', 'afterSaveTag'}, set()),
    'save_game': ({'action', 'saveTag', 'scope'}, set()),
    'load_game': ({'action', 'saveTag', 'scope'}, set()),
    'restart_game': ({'action', 'saveTag', 'scope'}, set()),
    'form.identity': ({'observation', 'form'}, {'requireFullPluginIdentity'}),
    'form.alchemy': ({'observation', 'form'}, set()),
    'hand.held_item': ({'observation', 'hand', 'continuityWindowSeconds'},
                       {'referenceTag', 'item', 'requireQuantity', 'requireHandle'}),
    'inventory.quantity': ({'observation', 'owner', 'item', 'units'}, set()),
    player_equipment.OBSERVATION: ({'observation'}, set()),
    'inventory.alchemy': ({'observation', 'owner'}, set()),
    'reference.state': ({'observation', 'referenceTag'}, set()),
    'reference.physics': ({'observation', 'referenceTag'}, set()),
    'pose_and_grip': ({'action', 'hand', 'grip', 'durationSeconds', 'trackingPosition',
                       'trackingOrientation', 'otherHandPosition', 'referenceHeadPosition'}, set()),
    'reach_and_grip_reference': ({'action', 'hand', 'grip', 'holdSeconds', 'maximumReachMetres', 'referenceTag'}, set()),
    'release_reference': ({'action', 'hand', 'referenceTag', 'settleSeconds', 'zone'}, set()),
    'release_all': ({'action'}, {'settleSeconds'}),
    'release_hand': ({'action','hand','settleSeconds'}, set()),
    'create_fixture_reference': ({'action', 'item', 'quantityItems', 'referenceTag', 'placement'}, set()),
    'place_fixture_reference_in_hand': ({'action', 'hand', 'referenceTag', 'keepGripClosed', 'settleSeconds'},
                                        {'requireQuantity', 'requireHandle'}),
    'tag_held_reference': ({'action', 'hand', 'referenceTag'}, set()),
    'set_fixture_inventory_quantity': ({'action', 'item', 'owner', 'quantityItems'}, set()),
    'set_fixture_health': ({'action', 'actor', 'baseHealthPoints', 'damageHealthPoints', 'restoreBeforeDamage'}, set()),
}
OBSERVATIONS = frozenset(key for key, (required, _) in FIELDS.items() if 'observation' in required)


def inventory_item_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'0x[0-9A-F]{8}', value) or int(value, 16) == 0:
        raise ValueError('Inventory item requires a canonical runtime FormID')
    return value


def _provider(request):
    """Use the same read and action selectors for validation and dispatch."""
    adapter = legacy_adapters.route(request)
    if adapter:
        return adapter
    action = request.get('action')
    if action in actor_domain.ACTIONS or request.get('quantity') in actor_domain.READS:
        return actor_domain
    from . import actor_scene, photography
    for provider in (actor_scene, photography):
        if action in provider.ACTIONS or request.get('observation') in provider.READS:
            return provider


def semantic_domain(operation, request):
    """Validate a shared actor domain or an explicitly installed test extension."""
    if 'domain' in request:
        from . import fixture_request, legacy_adapters
        if fixture_request.validate(operation, request):
            return fixture_request
        if request['domain'] in ('actor-fixture-visibility', 'actor-fixture-inspection', 'actor-visual-freeze'):
            from . import fixture_visibility, actor_inspection, visual_freeze
            domain = {'actor-fixture-visibility': fixture_visibility, 'actor-fixture-inspection': actor_inspection,
                      'actor-visual-freeze': visual_freeze}[request['domain']]
            domain.validate(operation, request)
            return domain
        for domain in legacy_adapters.features('domain'):
            if domain.validate(operation, request):
                return domain


def check_target(args, edition):
    """Enforce the selected game even when the developer kit contains both editions."""
    operation, req = args.get('operation'), args.get('request', {})
    if edition is not None:
        legacy_adapters.check_edition(req, edition)
    if not HAS_SE or edition == 'vr':
        if req.get('domain') == 'se-gameplay':
            raise ValueError('The se-gameplay domain requires the Skyrim SE target')
        if operation == 'menu.read' and ('navigation' in req or 'inventoryEquipment' in req):
            raise ValueError('Inventory navigation and equipment require Skyrim SE')
    if not HAS_VR or edition == 'se':
        action = req.get('action')
        if operation == 'controller.perform':
            raise ValueError('Controller automation requires Skyrim VR with the virtual OpenVR file adapter')
        if (action in VR_OBJECTS or action in ('release_reference', 'observe_vr_hardware_pickup')
                or action == 'create_fixture_reference' and req.get('placement') != DEFAULT_PLACEMENT
                or req.get('observation') == 'hand.held_item'):
            raise ValueError('Hand fixtures and controllers require Skyrim VR')


def validate(args, *, edition=None):
    if not isinstance(args, dict) or not isinstance(args.get('operation'), str):
        raise ValueError('Platform operation must be a string')
    operation = args['operation']
    if set(args) - {'operation', 'request'} or operation not in READS | ACTIONS.keys():
        raise ValueError('Unsupported platform operation')
    req = args.get('request', {})
    if not isinstance(req, dict):
        raise ValueError('Semantic request must be an object')
    if any(not isinstance(req[key], str) or not req[key] for key in ('observation', 'action', 'domain', 'quantity') if key in req):
        raise ValueError('Platform selectors must be nonempty strings')
    if 'observation' in req and ('action' in req or operation != 'world.read'):
        raise ValueError('An observation requires an unambiguous world.read request')
    check_target(args, edition)
    from . import world_state
    if req.get('observation') == world_state.SNAPSHOT:
        world_state.snapshot_args(req, edition or 'vr')
        return
    from . import game_wait
    if game_wait.validate(operation, req):
        return
    if HAS_VR:
        from . import vr_controller
        if vr_controller.validate(operation, req):
            return
    if operation == 'menu.read':
        if req:
            name = req.get('menu')
            if (set(req) - {'menu', 'inventorySelection', 'itemFormId', 'navigation', 'inventoryEquipment'}
                    or not isinstance(name, str) or not 1 <= len(name) <= 128
                    or name != name.strip() or not name.isprintable()):
                raise ValueError('Named menu read requires one exact menu name')
            if 'inventorySelection' in req and (name != 'InventoryMenu' or req['inventorySelection'] is not True):
                raise ValueError('Native selection read requires inventorySelection:true for InventoryMenu')
            if 'itemFormId' in req:
                if req.get('inventorySelection') is not True:
                    raise ValueError('Exact item count requires the native InventoryMenu read')
                inventory_item_id(req['itemFormId'])
            if 'navigation' in req and (req.get('inventorySelection') is not True or req['navigation'] is not True):
                raise ValueError('SkyUI navigation requires the native InventoryMenu read and navigation:true')
            if 'inventoryEquipment' in req and (req['inventoryEquipment'] is not True or
                                                req.get('inventorySelection') is not True or 'itemFormId' not in req):
                raise ValueError('Inventory equipment observation requires inventoryEquipment:true and an exact itemFormId')
        return
    from . import frame_progress
    if frame_progress.validate(operation, req): return
    if req.get('domain') == 'se-gameplay':
        from . import se_gameplay
        if se_gameplay.validate(operation, req):
            return
    if semantic_domain(operation, req):
        return
    if 'domain' in req:
        raise ValueError('Unsupported semantic domain')
    if provider := _provider(req):
        if provider.validate(operation, req) is False:
            raise ValueError('Unsupported operation for this semantic selector')
        return
    from . import runtime_items
    if operation in ('state.read', 'player.read') and req:
        raise ValueError('State/player read takes no request')
    if operation == 'world.read' and req.get('observation') not in OBSERVATIONS:
        raise ValueError('Unsupported world observation')
    if operation in ACTIONS and req.get('action') not in ACTIONS[operation]:
        raise ValueError('Unsupported semantic action')
    selector = req.get('observation' if operation == 'world.read' else 'action')
    if selector is not None:
        required, optional = FIELDS[selector]
        if not required <= set(req) or set(req) - required - optional:
            raise ValueError('Semantic request contains unsupported/missing fields')
    if 'requireFullPluginIdentity' in req and type(req['requireFullPluginIdentity']) is not bool:
        raise ValueError('Full plugin identity requires a boolean opt-in')
    for field in ('requireQuantity', 'requireHandle'):
        if field in req and type(req[field]) is not bool:
            raise ValueError(field + ' requires a boolean')
    if (operation == 'input.perform' or req.get('action') == 'save_game') and req.get('scope') != 'owned-disposable-profile':
        raise ValueError('Save/load requires owned-disposable-profile scope')
    for key in ('saveTag', 'afterSaveTag'):
        if key in req and (not isinstance(req[key], str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,31}', req[key])):
            raise ValueError('Invalid owned save tag')
    if 'owner' in req and req['owner'] != 'player': raise ValueError('Only player inventory supported')
    if req.get('action') == 'create_fixture_reference' and req.get('placement') != DEFAULT_PLACEMENT and req.get('placement') not in legacy_adapters.require('PLACEMENTS'):
        raise ValueError('Unsupported fixture placement specification')
    if req.get('action') == 'place_fixture_reference_in_hand' and req.get('keepGripClosed') is not True:
        raise ValueError('Fixture hand seed requires explicit closed grip')
    if req.get('action') == 'release_reference' and req.get('zone') != DEFAULT_ZONE and req.get('zone') not in legacy_adapters.require('RELEASE_ZONES'):
        raise ValueError('Unsupported release zone')
    if req.get('action') == 'set_fixture_health' and (req.get('actor') != 'player' or req.get('restoreBeforeDamage') is not True):
        raise ValueError('Unsupported health fixture target/policy')
    if 'hand' in req and req['hand'] not in ('left', 'right'):
        raise ValueError('Explicit left/right hand required')
    if 'grip' in req and req['grip'] not in ('closed', 'open'):
        raise ValueError('Explicit open/closed grip required')
    if 'referenceTag' in req and (not isinstance(req['referenceTag'], str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', req['referenceTag'])):
        raise ValueError('Invalid reference tag')
    for key in ('item', 'form'):
        if key in req:
            form = req[key]
            if key == 'form' and req.get('requireFullPluginIdentity') is True:
                from .plugin_forms import full_form_local_id
                if not isinstance(form, dict):
                    raise ValueError('Full plugin identity requires an installed form selector')
                full_form_local_id(form.get('plugin'), form.get('localId'))
                continue
            if runtime_items.selector(form):continue
            if (not isinstance(form, dict) or not isinstance(form.get('plugin'), str)
                    or not isinstance(form.get('localId'), str) or not re.fullmatch(r'[A-Za-z0-9 _.-]+\.(esm|esp)', form['plugin'], re.I)
                    or not re.fullmatch(r'[0-9a-fA-F]{1,6}', form['localId'])):
                raise ValueError('Form requires plugin and local hex ID')
    if 'quantityItems' in req and (type(req['quantityItems']) is not int or not 0 <= req['quantityItems'] <= 1000):
        raise ValueError('Bounded item quantity required')
    for key in ('durationSeconds', 'holdSeconds', 'settleSeconds', 'continuityWindowSeconds'):
        if key in req: number(req[key], 0, 10)
    if 'maximumReachMetres' in req: number(req['maximumReachMetres'], .01, 1)
    if req.get('action') == 'pose_and_grip':
        for key in ('trackingPosition', 'otherHandPosition', 'referenceHeadPosition'): vector(req[key])
        orientation = req.get('trackingOrientation')
        q = orientation.get('quaternionXYZW') if isinstance(orientation, dict) else None
        if not isinstance(q, list) or len(q) != 4 or abs(sum(number(v, -1, 1)**2 for v in q) - 1) > .001:
            raise ValueError('Normalized tracking quaternion required')
    if req.get('action') == 'set_fixture_health':
        number(req['baseHealthPoints'], 1, 10000)
        number(req['damageHealthPoints'], 0, req['baseHealthPoints'] - 1)


class Backend(_Base):
    def alchemy(self, spec):
        # The ALCH check is mandatory even if the caller omitted form.type:
        # native null/wrong-self defaults must not masquerade as observations.
        form = self.resolve(dict(spec, type='ALCH'))
        flags = {}
        for key, function in (('poison', 'IsPoison'), ('hostile', 'IsHostile'), ('food', 'IsFood')):
            value = self.pap('Potion', function, target=form)
            if type(value) is not bool:
                raise ValueError('Actual alchemy flag unavailable: ' + key)
            flags[key] = value
        count = self.pap('Potion', 'GetNumEffects', target=form)
        if type(count) is not int or not 0 <= count <= 32:
            raise ValueError('Alchemy effect count unavailable or exceeds bound32')
        effects = []
        for index in range(count):
            effect = self.pap('Potion', 'GetNthEffectMagicEffect', [index], form)
            if not isinstance(effect, dict) or not effect.get('formId'):
                raise ValueError('Actual magic effect identity unavailable')
            eid = effect['formId']
            rows = self.call('inspect', {'kind': 'refs', 'formId': eid}).get('refs', [])
            if len(rows) != 1 or rows[0].get('formType') != 'MGEF':
                raise ValueError('Actual magic effect type unavailable')
            harmful = self.pap('MagicEffect', 'IsEffectFlagSet', [4], eid)
            hostile = self.pap('MagicEffect', 'IsEffectFlagSet', [1], eid)
            if type(harmful) is not bool or type(hostile) is not bool:
                raise ValueError('Actual magic effect flags unavailable')
            magnitude = self.pap('Potion', 'GetNthEffectMagnitude', [index], form)
            area = self.pap('Potion', 'GetNthEffectArea', [index], form)
            duration = self.pap('Potion', 'GetNthEffectDuration', [index], form)
            number(magnitude, -1e12, 1e12)
            if any(type(v) is not int or not 0 <= v <= 0xFFFFFFFF for v in (area, duration)):
                raise ValueError('Actual magic effect area/duration unavailable')
            effects.append({'index': index, 'runtimeId': eid, 'detrimental': harmful,
                            'hostile': hostile, 'magnitude': magnitude,
                            'area': area, 'durationSeconds': duration})
        return {'alchemy': {'runtimeId': form, **flags, 'effectCount': count,
                            'effects': effects, 'hasDetrimentalEffect': any(e['detrimental'] for e in effects),
                            'basis': 'native Potion and MagicEffect queries; sequential non-atomic snapshot'}}

    def observe(self, req):
        if provider := _provider(req):
            return provider.observe(self, req)
        kind = req['observation']
        if kind in ('save.state', 'lifecycle.state'):
            from .owned_saves import observe
            return observe(self, req)
        if kind == player_equipment.OBSERVATION:
            return player_equipment.observe(self)
        if kind == 'hand.held_item': return self.held(req)
        if kind == 'form.alchemy': return self.alchemy(req['form'])
        if kind == 'form.identity':
            if req.get('requireFullPluginIdentity') is True:
                return {'form': self.resolve_full_plugin_form(req['form'])}
            return {'form': {'runtimeId': self.resolve(req['form'])}}
        if kind == 'inventory.alchemy':
            raw = self.call('inspect', {'kind': 'inventory', 'formType': 'ALCH', 'limit': 100})
            return {'inventory': {'entries': raw['items']}, 'providerObservation': raw}
        if kind == 'inventory.quantity':
            if req.get('owner') != 'player' or req.get('units') != 'items': raise ValueError('Unsupported inventory owner/units')
            count = self.pap('ObjectReference', 'GetItemCount', [{'form': self.resolve(req['item'])}], '0x14')
            if type(count) is not int or count < 0: raise ValueError('Inventory count unavailable')
            return {'inventory': {'quantity': {'items': count}}}
        if kind == 'reference.state':
            from .reference_state import read
            return read(self, req)
        ref = self.tagged(req)
        if kind == 'reference.physics':
            raw = self.call('inspect', {'kind': 'world_observer', 'physics': {'refs': [ref]}})
            return {'reference': {'id': ref, 'physics': raw}}
        raise ValueError('Unsupported reference observation')

    def mutate(self, req):
        if provider := _provider(req):
            return provider.perform(self, req)
        action = req['action']
        if action in VR_OBJECTS:
            return self.hand_fixture(req)
        if action == 'set_fixture_inventory_quantity':
            base = self.resolve(req['item'])
            before = self.pap('ObjectReference', 'GetItemCount', [{'form': base}], '0x14')
            if type(before) is not int or before < 0: raise ValueError('Fixture inventory unavailable')
            delta = req['quantityItems'] - before
            if delta > 0: self.pap('ObjectReference', 'AddItem', [{'form': base}, delta, True], '0x14')
            # DevBench accepts no JSON-null argument. Omit only the trailing
            # akOtherContainer, whose reviewed ObjectReference.psc default is
            # None, and explicitly permit its neutral VM default.
            if delta < 0: self.pap('ObjectReference', 'RemoveItem', [{'form': base}, -delta, True], '0x14', fill_neutral=True)
            after = self.pap('ObjectReference', 'GetItemCount', [{'form': base}], '0x14')
            if after != req['quantityItems']: raise AssertionError('Fixture inventory quantity did not settle')
            return {'inventory': {'quantity': {'items': after}}, 'beforeItems': before}
        if action == 'set_fixture_health':
            self.pap('Actor', 'SetActorValue', ['Health', float(req['baseHealthPoints'])], '0x14')
            self.pap('Actor', 'RestoreActorValue', ['Health', 10000.], '0x14')
            self.pap('Actor', 'DamageActorValue', ['Health', float(req['damageHealthPoints'])], '0x14')
            return {'player': {'health': {'points': self.pap('Actor', 'GetActorValue', ['Health'], '0x14')}}}
        references = self.s.state.get('platformReferences', {})
        if req['referenceTag'] in self.s.state.get('invalidatedReferenceTags', []):
            raise ValueError('Old-world reference tag is invalidated; choose a new tag')
        if req['referenceTag'] in references:
            raise ValueError('Fixture reference tag already exists; mutation refused')
        if len(references) >= 16:
            raise ValueError('Fixture reference limit16 reached')
        placement_slot=len(references)
        placement = req.get('placement')
        if placement != DEFAULT_PLACEMENT:
            placement_slot = legacy_adapters.require('placement_index')(self, placement, placement_slot)
        preserve_probe = bool(references) or self.s.state.get('probeObjectLive') is True
        if preserve_probe:
            self.guard_world()
        if req['quantityItems'] not in (1, 5): raise ValueError('Only fixture reference quantities1or5 are supported')
        base = self.resolve(req['item'])
        cursor = self.s.prepare_probe_reference(timeout=min(self.remaining(), 3)) if not preserve_probe else None
        if req['quantityItems'] == 1:
            observed = self.pap('ObjectReference', 'PlaceAtMe', [{'form': base}, 1, True, True], '0x14')
        else:
            # Owned disposable fixture only. DropObject returns one actual ref;
            # its native quantity, never its requested count, gates acceptance.
            before = self.pap('ObjectReference', 'GetItemCount', [{'form': base}], '0x14')
            if type(before) is not int or before < 0:
                raise ValueError('Fixture pre-drop inventory quantity unavailable')
            self.pap('ObjectReference', 'AddItem', [{'form': base}, 5, True], '0x14')
            after_add = self.pap('ObjectReference', 'GetItemCount', [{'form': base}], '0x14')
            if type(after_add) is not int or after_add != before + 5:
                raise ValueError('Fixture stack inventory staging did not produce exact delta5')
            observed = self.pap('ObjectReference', 'DropObject', [{'form': base}, 5], '0x14')
            after_drop = self.pap('ObjectReference', 'GetItemCount', [{'form': base}], '0x14')
            if type(after_drop) is not int or after_drop != before:
                raise ValueError('Fixture stack drop did not restore exact inventory baseline')
        if not isinstance(observed, dict) or not observed.get('formId'): raise ValueError('Fixture spawn identity missing')
        ref = observed['formId']
        if any(int(entry['id'], 16) == int(ref, 16) for entry in references.values()):
            raise ValueError('Fixture reference ID reused; incarnation cannot be established')
        if not preserve_probe:
            self.s.bind_probe_reference(ref, cursor, timeout=min(self.remaining(), 3))
        else:
            # Keep the original world cursor, including creation-time events.
            # probeObject is a legacy lifecycle anchor, never an existence check.
            self.guard_world()
        self.s.state.setdefault('platformReferences', {})[req['referenceTag']] = {'id': ref}
        self.s.save()
        if req['quantityItems'] == 5:
            count = actor_domain.reference(self.call, ref, strict=False).get('quantityItems')
            if type(count) is not int or count != 5:
                raise ValueError('Actual single-reference stack quantity is not 5')
        heading = math.radians(self.pap('ObjectReference', 'GetAngleZ', target='0x14'))
        from .platform_math import fixture_offset
        offset=fixture_offset(placement_slot,heading)
        self.s.log('platform-fixture-placement',reference=ref,slot=placement_slot,offsetGameUnits=offset,
                   basis='separate initial slots; settling/reach remain observed, not promised by requested offset')
        self.pap('ObjectReference', 'MoveTo', [{'form': '0x14'}, *offset, False], ref)
        self.pap('ObjectReference', 'Enable', [False], ref)
        last, stable = None, None
        while True:
            if self.pap('ObjectReference', 'Is3DLoaded', target=ref) is True:
                mass = self.pap('ObjectReference', 'GetMass', target=ref)
                point = self.xyz(ref)
                if type(mass) in (int, float) and mass > 0 and last and math.dist(last, point) < .2:
                    stable = stable or time.monotonic()
                    if time.monotonic()-stable >= .5: break
                else: stable = None
                last = point
            self.pause(.1)
        self.guard_world()
        if placement != DEFAULT_PLACEMENT:
            legacy_adapters.require('verify_placement')(self, placement, ref)
        return {'reference': {'id': ref, 'settledPositionGameUnits': last}}


def initialize_controllers(session, configuration):
    if configuration.get('controller_start_positions_metres') is not None:
        require('vr')
        from .vr_controller import initialize
        initialize(session, configuration)


def execute(session, args, deadline):
    validate(args, edition=session.state.get('configuration', {}).get('game_edition', 'vr'))
    if not session.state.get('gameplayBootstrap', {}).get('completed'):
        raise ValueError('Common gameplay bootstrap must precede semantic actions')
    backend = Backend(session, deadline)
    op, req = args['operation'], args.get('request', {})
    from . import world_state
    if req.get('observation') == world_state.SNAPSHOT:
        return world_state.snapshot(session, req, deadline)
    from . import game_wait
    if game_wait.validate(op, req):
        return game_wait.observe(backend) if op == 'world.read' else game_wait.perform(backend, req)
    if HAS_VR:
        from . import vr_hardware_pickup
        if vr_hardware_pickup.validate(op, req):
            return vr_hardware_pickup.observe(backend, req)
    from . import frame_progress
    if frame_progress.validate(op, req): return frame_progress.observe(backend, req)
    if req.get('domain') == 'se-gameplay':
        from . import se_gameplay
        return se_gameplay.observe(backend, req) if op == 'world.read' else se_gameplay.perform(backend, req)
    if domain := semantic_domain(op, req):
        settings = native_settings(session.state.get('configuration', {}))
        policy = settings.get('nativeBindings')
        from . import npc_persistence
        if req.get('domain') in ('save-state', 'actor-fixture', 'actor-fixture-identity') and npc_persistence.generic_roster(session.state.get('configuration', {})) is not None:
            return npc_persistence.execute_generic(session,args,deadline,policy)
        if handler := legacy_adapters.native_policy(settings):
            return handler.domain.execute(session, args, deadline, policy)
        else:
            from .interactive_bindings import child_deadline
            if req['domain'] == 'actor-fixture-visibility':
                return domain.perform(session, req, child_deadline(deadline), policy)
            if req['domain'] in ('actor-visual-freeze', 'actor-fixture-inspection'):
                return domain.execute(session, args, child_deadline(deadline), policy)
        raise ValueError('No private policy was enabled for this fixture domain')
    if op == 'state.read':
        scene = backend.call('inspect', {'kind': 'scene'})
        menus = backend.call('menu', {'action': 'list', 'includeFlags': True})
        ready = gameplay_ready(scene, menus)
        return {'world': {'ready': ready}, 'scene': scene, 'menus': menus}
    if op == 'player.read':
        raw = backend.call('inspect', {'kind': 'player'})
        from .actor_domain import observe_actor
        result = observe_actor(backend, {'reference': '0x00000014', 'base': '0x00000007'})
        result.update(player={'health': {'points': raw['actorValues']['health']['current']}}, playerObservation=raw)
        return result
    if op == 'input.perform' or (op == 'object.perform' and req['action'] == 'save_game'):
        from .owned_saves import perform
        return perform(backend, req)
    if op == 'world.read': return backend.observe(req)
    if op == 'menu.read':
        if not req:
            return backend.call('menu', {'action': 'list'})
        if req.get('inventorySelection'):
            equipment = req.get('inventoryEquipment', False)
            if equipment:
                require('se')
                from .se_gameplay import _guard
                _guard(backend)
            return read_inventory_menu(backend, req.get('itemFormId'), navigation=req.get('navigation', False),
                                       equipment=equipment)
        return _read_named_menu(backend, req['menu'])
    if op == 'controller.perform': return backend.controller(req)
    return backend.mutate(req)


def _read_named_menu(backend, name):
    raw = backend.call('menu', {'action': 'list', 'includeFlags': True})
    names = raw.get('openMenus') if isinstance(raw, dict) else None
    if (not isinstance(names, list) or any(not isinstance(n, str) or not n for n in names)
            or len(names) != len(set(names)) or type(raw.get('messageBoxOpen')) is not bool
            or raw['messageBoxOpen'] != ('MessageBoxMenu' in names)):
        raise ValueError('Complete current native menu identities unavailable')

    menu = {'open': name in names, 'flagsAvailable': False}
    if raw.get('menuObservationContract') != OFFICIAL_MENU_CONTRACT:
        states = raw.get('menuStates')
        if (not isinstance(states, list) or len(states) != len(names)
                or any(not isinstance(row, dict) or not isinstance(row.get('name'), str) for row in states)
                or {row['name'] for row in states} != set(names)):
            raise ValueError('Native menu flags do not match the open menu identities')
        if menu['open']:
            row = next(row for row in states if row['name'] == name)
            flags = ('pausesGame', 'freezeFramePause')
            available = row.get('available')
            if (type(available) is not bool
                    or available and any(type(row.get(flag)) is not bool for flag in flags)
                    or not available and any(flag in row for flag in flags)):
                raise ValueError('Invalid native pause flags for the named menu')
            if available:
                menu.update(flagsAvailable=True, **{flag: row[flag] for flag in flags})
    return {'menu': menu, 'providerObservation': raw}


def _inventory_binding(binding, event, context):
    if (not isinstance(binding, dict) or binding.get('event') != event or binding.get('context') != context
            or binding.get('device') != 'keyboard' or type(binding.get('scancode')) is not int
            or not 1 <= binding['scancode'] <= 254):
        raise ValueError('Exact native InventoryMenu control mapping unavailable')
    return binding


def read_inventory_menu(backend, item_id=None, *, navigation=False, equipment=False):
    args = {'itemFormId': item_id} if item_id is not None else {}
    state = getattr(getattr(backend, 's', None), 'state', None)
    movie = state.get('configuration', {}).get('inventory_movie') if isinstance(state, dict) else None
    if movie is not None:
        args['assetIdentity'] = True
    if navigation:
        args['navigation'] = True
    if equipment:
        inventory_item_id(item_id)
        args['equipment'] = True
    raw = backend.call('inventory_menu', args)
    if (not isinstance(raw, dict) or raw.get('contract') != 'devbench.inventory_menu'
            or type(raw.get('schemaVersion')) is not int or raw['schemaVersion'] != 1
            or raw.get('phase') != 'skse_ui_task' or type(raw.get('worldPaused')) is not bool):
        raise ValueError('Exact native InventoryMenu UI-queue observation unavailable')

    inventory = raw.get('inventory')
    if not isinstance(inventory, dict) or type(inventory.get('open')) is not bool:
        raise ValueError('Native InventoryMenu open state unavailable')
    selection = inventory.get('selection')
    if not isinstance(selection, dict):
        raise ValueError('Native InventoryMenu selection unavailable')

    opened = inventory['open']
    flags = ('pausesGame', 'freezeFramePause')
    menu = {'open': opened, 'worldPaused': raw['worldPaused'], 'flagsAvailable': opened, 'selection': selection}
    if movie is not None:
        from .inventory_movie import validate as validate_movie
        menu['assetIdentity'] = validate_movie(raw, movie['sha256'])
    if 'sampleId' in raw:
        if type(raw['sampleId']) is not int or raw['sampleId'] <= 0:
            raise ValueError('Exact native Inventory sample identity unavailable')
        menu['sampleId'] = raw['sampleId']
    if 'worldCellFormId' in raw:
        menu['worldCellFormId'] = inventory_item_id(raw['worldCellFormId'])
    if 'inputBlocked' in inventory:
        if type(inventory['inputBlocked']) is not bool:
            raise ValueError('Native InventoryMenu input gate unavailable')
        menu['inputBlocked'] = inventory['inputBlocked']
    if 'transitionControls' in inventory:
        bindings = inventory['transitionControls']
        allowed = {'open': ('Quick Inventory', 'Gameplay'), 'close': ('Cancel', 'MenuMode')}
        if not isinstance(bindings, dict) or set(bindings) - allowed.keys():
            raise ValueError('Native InventoryMenu transition mappings unavailable')
        menu['transitionControls'] = {name: _inventory_binding(binding, *allowed[name])
                                      for name, binding in bindings.items()}
    if item_id is not None:
        item = raw.get('item')
        if ('sampleId' not in menu or not isinstance(item, dict)
                or item.get('formId') != item_id or item.get('ownerFormId') != '0x00000014'
                or type(item.get('count')) is not int or item['count'] < 0
                or not isinstance(item.get('formType'), str) or not re.fullmatch(r'[A-Z0-9_]{4}', item['formType'])):
            raise ValueError('Exact native paused player inventory count unavailable')
        if item['formType'] == 'ALCH' and (type(item.get('food')) is not bool or type(item.get('poison')) is not bool
                                           or (item['food'] and item['poison'])):
            raise ValueError('Exact native alchemy food/poison classification unavailable')
        if equipment:
            readback = item.get('equipment')
            if (item['formType'] not in ('WEAP', 'ARMO') or not isinstance(readback, dict)
                    or set(readback) != {'worn', 'rightHandFormId', 'leftHandFormId'}
                    or type(readback['worn']) is not bool):
                raise ValueError('Exact native weapon or armor equipment observation unavailable')
            for slot in ('rightHandFormId', 'leftHandFormId'):
                if readback[slot] is not None:
                    inventory_item_id(readback[slot])
        menu['item'] = item
    if not opened:
        if selection != {'status': 'closed'} or any(flag in inventory for flag in flags):
            raise ValueError('Closed InventoryMenu returned an inconsistent observation')
        if navigation:
            from .skyui_navigation import parse_navigation
            menu['navigation'] = parse_navigation(inventory.get('navigation'), menu)
        return {'menu': menu, 'providerObservation': raw}

    if any(type(inventory.get(flag)) is not bool for flag in flags):
        raise ValueError('Native InventoryMenu pause flags unavailable')
    menu.update({flag: inventory[flag] for flag in flags})
    if 'activation' in inventory:
        menu['activation'] = _inventory_binding(inventory['activation'], 'Accept', 'MenuMode')
    status = selection.get('status')
    if status == 'selected':
        form_id = selection.get('formId')
        if (set(selection) != {'status', 'formId'} or not isinstance(form_id, str)
                or not re.fullmatch(r'0x[0-9A-F]{8}', form_id) or int(form_id, 16) == 0):
            raise ValueError('Native selected InventoryMenu FormID unavailable')
    elif (status != 'unavailable' or set(selection) != {'status', 'reason'}
          or selection['reason'] not in ('item_list_unavailable_or_updating', 'selected_form_unavailable')):
        raise ValueError('Invalid native InventoryMenu selection status')
    if navigation:
        from .skyui_navigation import parse_navigation
        settle = {'settle': inventory['navigationSettle']} if 'navigationSettle' in inventory else {}
        menu['navigation'] = parse_navigation(inventory.get('navigation'), menu, inventory.get('navigationFocus'), **settle)
    return {'menu': menu, 'providerObservation': raw}
