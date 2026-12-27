"""Regressions from checking the standalone SE and VR archives."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from skyrim_autotest import platform, editions, interactive, model_guide
from skyrim_autotest.exit_projection import process_identity


class AdmissionTests(unittest.TestCase):
    def test_inventory_menu_targets_match_in_both_edition_kits(self):
        basic = dict(menu='InventoryMenu', inventorySelection=True)
        for extra in ({'navigation': True}, {'inventoryEquipment': True, 'itemFormId': '0x0001397E'}):
            args = dict(operation='menu.read', request={**basic, **extra})
            step = dict(tool='platform', args=args)
            platform.validate(args)
            editions.validate_scenario({'game_edition': 'se'}, {'steps': [step]}, 'none', 'devbench')
            for section in ('steps', 'postSteps'):
                with self.subTest(section=section, option=extra), self.assertRaisesRegex(ValueError, 'Skyrim SE'):
                    editions.validate_scenario({'game_edition': 'vr'}, {section: [step]}, 'file', 'driver')
            with patch.object(platform, 'HAS_SE', False), self.assertRaisesRegex(ValueError, 'Skyrim SE'):
                platform.validate(args)

    def test_vr_rejects_pc_navigation_before_reading_the_inventory(self):
        session = SimpleNamespace(state={'configuration': {'game_edition': 'vr'}, 'gameplayBootstrap': {'completed': True}})
        request = dict(menu='InventoryMenu', inventorySelection=True)
        args = dict(operation='menu.read', request=request)
        message = dict(schemaVersion=1, operation='tool', tool='platform', args=args, timeoutSeconds=3)
        policy = {'allowedTools': ['platform']}
        self.assertEqual(interactive._request(json.dumps(message), policy, session), message)
        request['navigation'] = True
        with self.assertRaisesRegex(ValueError, 'Skyrim SE'):
            interactive._request(json.dumps(message), policy, session)
        with patch.object(platform, 'Backend') as backend:
            with self.assertRaisesRegex(ValueError, 'Skyrim SE'):
                platform.execute(session, args, 99)
            backend.assert_not_called()

    def test_hand_requests_stay_vr_only_in_the_dual_edition_kit(self):
        for op, req in (
            ('controller.perform', {'action': 'pose_and_grip'}),
            ('world.read', {'observation': 'hand.held_item'}),
            ('object.perform', {'action': 'place_fixture_reference_in_hand'}),
            ('object.perform', {'action': 'tag_held_reference'}),
            ('object.perform', {'action': 'create_fixture_reference', 'placement': 'hand'}),
            ('world.read', {'action': 'observe_vr_hardware_pickup'}),
        ):
            args = dict(operation=op, request=req)
            with self.subTest(request=req):
                platform.check_target(args, 'vr')
                with self.assertRaisesRegex(ValueError, 'Skyrim VR'):
                    platform.check_target(args, 'se')
        ordinary = dict(action='create_fixture_reference', placement=platform.DEFAULT_PLACEMENT)
        platform.check_target(dict(operation='object.perform', request=ordinary), 'se')

    def test_declared_semantic_selectors_have_one_handler(self):
        from skyrim_autotest import actor_domain, actor_scene, photography
        selectors = set()
        for provider in (actor_domain, actor_scene, photography):
            key = 'quantity' if provider is actor_domain else 'observation'
            for field, names in ((key, provider.READS), ('action', provider.ACTIONS)):
                for name in names:
                    self.assertNotIn((field, name), selectors)
                    selectors.add((field, name))
                    self.assertIs(platform._provider({field: name}), provider)

    def test_read_cannot_select_an_action_schema(self):
        for action in ('', 'bad', [], True, None, 'load_game'):
            with self.subTest(action=action), self.assertRaises(ValueError):
                platform.validate(dict(operation='world.read', request=dict(observation='form.identity', action=action)))
        for key in ('observation', 'action', 'domain', 'quantity'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                platform.validate(dict(operation='world.read', request={key: []}))

    def test_unrecognized_domains_and_malformed_routes_are_refused(self):
        with self.assertRaisesRegex(ValueError, 'Unsupported semantic domain'):
            platform.validate(dict(operation='world.read', request=dict(domain='missing', observation='form.identity')))
        with self.assertRaises(ValueError):
            platform.legacy_adapters.check_edition({'action': []}, 'se')

    def test_exact_save_and_load_counts_and_typed_actors(self):
        for key, params in [('maximumSaves', dict(action='save-disposable-once', actors=['a','b'],
                                                  scope='current-temporary-profile')),
                            ('maximumLoads', dict(action='load-owned-disposable-once', processRestart=False))]:
            req = dict(domain='save-state', saveLabel='Test', **params)
            args = dict(operation='object.perform', request=req)
            for value in (True, False, 1., 0, 2, {}, None):
                req[key] = value
                with self.subTest(value=value), self.assertRaises(ValueError):
                    platform.validate(args)
            req[key] = 1
            platform.validate(args)
            if 'actors' in req:
                for actors in ([{}, {}], ['a','a'], [1,'b'], [None, 'b']):
                    req['actors'] = actors
                    with self.assertRaises(ValueError):
                        platform.validate(args)

    def test_visibility_has_own_route_and_needs_frozen_persistence(self):
        req = dict(domain='actor-fixture-visibility', action='read', actor={'fixtureTag':'probe'})
        args = dict(operation='world.read', request=req)
        platform.validate(args)
        self.assertEqual(platform.semantic_domain('world.read', req).DOMAIN, req['domain'])
        for edition in ('se', 'vr'):
            with self.assertRaisesRegex(ValueError, 'visibility requires'):
                editions.validate_scenario(dict(game_edition=edition), dict(steps=[dict(tool='platform', args=args)]),
                                           *editions.input_route(dict(game_edition=edition)))
        with self.assertRaises(ValueError):
            platform.validate(dict(operation='object.perform', request=req))

    def test_guide_and_init_share_the_complete_example(self):
        for edition in ('se', 'vr'):
            installed = {f.name for f in model_guide.resources_for(edition)}
            for kind in ('manifest', 'scenario'):
                self.assertIn('test-extension-load-order.' + kind + '.json', installed)
            self.assertTrue(model_guide._examples(edition).keys() <= installed)

    def test_windows_pid_bounds(self):
        for pid in (0, True, 1.0, 2**32, -1):
            self.assertFalse(process_identity(dict(pid=pid, birth=1, path='g')))
        self.assertTrue(process_identity(dict(pid=2**32-1, birth=1, path='g')))
