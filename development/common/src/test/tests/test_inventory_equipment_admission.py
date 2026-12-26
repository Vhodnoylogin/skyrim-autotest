"""Offline admission of the owned SE native inventory equipment contracts."""
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest.api_contract import qualify_inventory_equipment
from skyrim_autotest.runner import Blocked, HTTPResponseError


GAME = {'pid': 41, 'birth': 300, 'path': r'C:\Synthetic\SkyrimSE.exe'}
PORT = 8921


def platform_step(operation, **request):
    return {'name': 'probe', 'tool': 'platform', 'args': {'operation': operation, 'request': request}}


def equipment_step(action='inventory-equip-selected'):
    return platform_step('input.perform', domain='se-gameplay', action=action, itemFormId='0x0001397E',
                         actionId=action)


class InventoryEquipmentAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.state = {'id': 'synthetic-run', 'game': dict(GAME), 'port': PORT,
                              'configuration': {'game_edition': 'se'}, 'ownedWorldGeneration': 7,
                              'gameplayBootstrap': {'completed': True}, 'testProfile': 'owned'}
        self.readback = {'name': 'inventory_menu', 'readOnly': True, 'inputSchema': {
            'type': 'object', 'properties': {'equipment': {'type': 'boolean'}, 'itemFormId': {'type': 'string'}}}}
        self.input = {'name': 'input', 'readOnly': False, 'inputSchema': {
            'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['capabilities', 'tapUi']}}}}
        self.health = {'ok': True, 'pid': GAME['pid'], 'port': PORT, 'exe': 'SkyrimSE.exe', 'vr': False}

    def qualify(self, steps, *, post_steps=(), tools=None, response=None, movie_sample=False):
        if tools is None:
            tools = [self.readback, self.input]
        if response is None:
            response = [{'tools': tools}, self.health]
        with (patch('skyrim_autotest.native.alive', return_value=True),
              patch('skyrim_autotest.platform_client.PlatformClient.guard_world') as world,
              patch('skyrim_autotest.transport.request', side_effect=response) as transport):
            qualify_inventory_equipment(self.session, {'steps': steps, 'postSteps': post_steps})
        if not movie_sample:
            self.session.tool.assert_not_called()
        return transport, world

    def test_old_scenarios_do_not_contact_the_registry_or_create_admission_evidence(self):
        transport, world = self.qualify([
            platform_step('input.perform', domain='se-gameplay', action='equip', mechanism='papyrus-native'),
            platform_step('menu.read', menu='InventoryMenu'),
            platform_step('input.perform', domain='se-gameplay', action='inventory-open'),
            platform_step('input.perform', domain='unrelated', action='inventory-equip-selected'),
        ])
        transport.assert_not_called()
        world.assert_not_called()
        self.session.phase.assert_not_called()
        self.session.save.assert_not_called()
        self.assertNotIn('inventoryEquipmentCapability', self.session.state)

    def test_selection_only_requires_inventory_registry_without_input(self):
        step = platform_step('menu.read', menu='InventoryMenu', inventorySelection=True)
        with self.assertRaisesRegex(Blocked, 'tool-not-registered'):
            self.qualify([step], tools=[])
        self.assertEqual(self.session.state['inventoryEquipmentCapability']['tool'], 'inventory_menu')
        selection = dict(self.readback, inputSchema={'type': 'object', 'properties': {}})
        self.qualify([step], tools=[selection])
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['requested'], ['inventory-selection-read'])
        self.assertEqual(set(receipt['tools']), {'inventory_menu'})

    def test_post_steps_require_declared_count_and_navigation_fields(self):
        step = platform_step('menu.read', menu='InventoryMenu', inventorySelection=True,
                             itemFormId='0x0001397E', navigation=True)
        with self.assertRaisesRegex(Blocked, 'navigation'):
            self.qualify([], post_steps=[step], tools=[self.readback])
        props = self.readback['inputSchema']['properties']
        props['navigation'] = {'type': 'boolean', 'enum': [False]}
        with self.assertRaisesRegex(Blocked, 'navigation'):
            self.qualify([], post_steps=[step], tools=[self.readback])
        props['navigation']['enum'].append(True)
        item_id = props.pop('itemFormId')
        with self.assertRaisesRegex(Blocked, 'itemFormId'):
            self.qualify([], post_steps=[step], tools=[self.readback])
        props['itemFormId'] = item_id
        self.qualify([], post_steps=[step], tools=[self.readback])

    def test_required_field_must_be_sent_by_every_read(self):
        self.readback['inputSchema']['required'] = ['itemFormId']
        selection = platform_step('menu.read', menu='InventoryMenu', inventorySelection=True)
        count = platform_step('menu.read', menu='InventoryMenu', inventorySelection=True,
                              itemFormId='0x0001397E')
        self.qualify([count], tools=[self.readback])
        with self.assertRaisesRegex(Blocked, 'required'):
            self.qualify([count], post_steps=[selection], tools=[self.readback])

    def test_native_inventory_actions_require_tap_ui_without_equipment_for_open_or_consume(self):
        open_step = platform_step('input.perform', domain='se-gameplay', action='inventory-open',
                                  nativeUi=True, actionId='open')
        consume_step = platform_step('input.perform', domain='se-gameplay', action='inventory-consume-selected',
                                     itemFormId='0x00064B2E', actionId='consume')
        del self.readback['inputSchema']['properties']['equipment']
        with self.assertRaisesRegex(Blocked, 'input: tool-not-registered'):
            self.qualify([open_step], post_steps=[consume_step], tools=[self.readback])
        self.qualify([open_step], post_steps=[consume_step])
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['requested'], ['inventory-consume-selected', 'inventory-open'])
        self.assertEqual(receipt['tools']['input']['action'], 'tapUi')
        consume_step['args']['request']['skyUi'] = True
        with self.assertRaisesRegex(Blocked, 'navigation'):
            self.qualify([consume_step])

    def test_native_navigation_requires_navigation_field(self):
        navigate = platform_step('input.perform', domain='se-gameplay', action='inventory-navigate-skyui',
                                 itemFormId='0x0001397E', actionId='navigate')
        with self.assertRaisesRegex(Blocked, 'navigation'):
            self.qualify([navigate])
        self.readback['inputSchema']['properties']['navigation'] = {'type': 'boolean'}
        self.qualify([navigate])

    def test_vr_selection_does_not_use_the_se_admission(self):
        self.session.state['configuration']['game_edition'] = 'vr'
        transport, world = self.qualify([
            platform_step('menu.read', menu='InventoryMenu', inventorySelection=True),
        ])
        transport.assert_not_called()
        world.assert_not_called()
        self.assertNotIn('inventoryEquipmentCapability', self.session.state)

    def test_read_only_request_does_not_require_input_or_inventory_descriptor_version(self):
        transport, world = self.qualify([platform_step('menu.read', menu='InventoryMenu', inventorySelection=True,
                                                       itemFormId='0x0001397E', inventoryEquipment=True)],
                                        tools=[self.readback])
        self.assertEqual([call.args[:2] for call in transport.call_args_list],
                         [(PORT, 'api/tools'), (PORT, 'api/health')])
        self.assertTrue(all(0 < call.kwargs['timeout'] <= 3 for call in transport.call_args_list))
        self.assertEqual(world.call_count, 2)
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['outcome'], 'schema-compatible')
        self.assertEqual(receipt['requested'], ['inventory-equipment-read'])
        self.assertEqual(receipt['game'], GAME)
        self.assertEqual(receipt['worldGeneration'], 7)
        self.assertEqual(set(receipt['tools']), {'inventory_menu'})
        self.assertIsNone(receipt['tools']['inventory_menu']['advertisedSchemaVersion'])

    def test_equip_and_unequip_require_exact_tap_ui_and_retain_schema_pins(self):
        self.readback['schemaVersion'] = 1
        self.health['version'] = '1.36.0'
        self.qualify([equipment_step(), equipment_step('inventory-unequip-selected')])
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['requested'], ['inventory-equip-selected', 'inventory-unequip-selected'])
        self.assertEqual(receipt['tools']['input']['action'], 'tapUi')
        self.assertEqual(receipt['tools']['inventory_menu']['advertisedSchemaVersion'], 1)
        self.assertEqual(receipt['devbenchVersion'], '1.36.0')
        for tool in receipt['tools'].values():
            self.assertRegex(tool['inputSchemaSha256'], r'^[0-9a-f]{64}$')
        self.session.log.assert_called_once_with('inventory-equipment-capability', **receipt)

    def test_old_wrong_or_ambiguous_inventory_descriptor_blocks_before_action(self):
        self.qualify([equipment_step()])
        props = self.readback['inputSchema']['properties']
        cases = [
            ([self.input], 'tool-not-registered', None),
            ([self.readback, dict(self.readback, name='INVENTORY_MENU'), self.input], 'ambiguous-registration', None),
            ([dict(self.readback, readOnly=1), self.input], 'incompatible-schema', 'readOnly'),
            ([dict(self.readback, schemaVersion=True), self.input], 'incompatible-schema', 'schemaVersion'),
            ([dict(self.readback, inputSchema={'type': 'object', 'properties': {'itemFormId': props['itemFormId']}}),
              self.input], 'incompatible-schema', 'equipment'),
            ([dict(self.readback, inputSchema={'type': 'object', 'properties': {
                **props, 'equipment': {'type': 'boolean', 'const': False}}}), self.input],
             'incompatible-schema', 'equipment'),
        ]
        for tools, outcome, field in cases:
            with self.subTest(outcome=outcome, field=field), self.assertRaisesRegex(Blocked, outcome):
                self.qualify([equipment_step()], tools=tools)
            receipt = self.session.state['inventoryEquipmentCapability']
            self.assertEqual(receipt['outcome'], outcome)
            self.assertEqual(receipt['tool'], 'inventory_menu')
            if field:
                self.assertIn(field, receipt['mismatchedFields'])
            self.session.tool.assert_not_called()

    def test_missing_or_incompatible_input_registry_only_blocks_mutating_route(self):
        missing_tap = dict(self.input, inputSchema={'type': 'object', 'properties': {
            'action': {'type': 'string', 'enum': ['tap']}}})
        for tools, outcome in [([self.readback], 'tool-not-registered'),
                               ([self.readback, self.input, self.input], 'ambiguous-registration'),
                               ([self.readback, missing_tap], 'incompatible-schema')]:
            with self.subTest(outcome=outcome), self.assertRaisesRegex(Blocked, outcome):
                self.qualify([equipment_step('inventory-unequip-selected')], tools=tools)
            self.assertEqual(self.session.state['inventoryEquipmentCapability']['tool'], 'input')
            self.session.tool.assert_not_called()

    def test_foreign_endpoint_or_changed_world_never_admits_registry(self):
        self.health['pid'] += 1
        with self.assertRaisesRegex(Blocked, 'endpoint-identity-unverified'):
            self.qualify([equipment_step()])
        self.health['pid'] = GAME['pid']

        def change_world(port, route, *, timeout):
            if route == 'api/tools':
                self.session.state['ownedWorldGeneration'] += 1
                return {'tools': [self.readback, self.input]}
            return self.health

        with self.assertRaisesRegex(Blocked, 'endpoint-identity-unverified'):
            self.qualify([equipment_step()], response=change_world)
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['outcome'], 'endpoint-identity-unverified')
        self.assertNotIn('tools', receipt)
        self.session.tool.assert_not_called()

    def test_unavailable_or_timed_out_registry_retains_typed_evidence(self):
        for error, expected in [(OSError('not listening'), 'registry-unavailable'),
                                (TimeoutError('expired'), 'deadline-exceeded')]:
            with self.subTest(expected=expected), self.assertRaisesRegex(Blocked, expected):
                self.qualify([equipment_step()], response=error)
            receipt = self.session.state['inventoryEquipmentCapability']
            self.assertEqual(receipt['outcome'], expected)
            self.assertEqual(receipt['exceptionType'], type(error).__name__)
            self.session.tool.assert_not_called()

        with self.assertRaisesRegex(Blocked, 'registry-unavailable'):
            self.qualify([equipment_step()], response=HTTPResponseError(404, 'api/tools', 'private details'))
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['httpStatus'], 404)
        self.assertEqual(receipt['route'], 'api/tools')
        self.assertNotIn('private details', repr(receipt))

    def test_movie_pin_rejects_old_registry_before_querying_the_movie(self):
        self.session.state['configuration']['inventory_movie'] = {'sha256': 'a' * 64}
        with self.assertRaisesRegex(Blocked, 'assetIdentity'):
            self.qualify([equipment_step()])
        self.session.tool.assert_not_called()

    def test_movie_pin_retains_raw_result_and_refuses_different_resource_before_input(self):
        pin = 'a' * 64
        self.session.state['configuration']['inventory_movie'] = {'sha256': pin}
        self.readback['inputSchema']['properties']['assetIdentity'] = {'type': 'boolean'}
        result = {'contract': 'devbench.inventory_menu', 'phase': 'skse_ui_task', 'schemaVersion': 1,
                  'sampleId': 2, 'worldPaused': False, 'inventory': {'open': False}, 'assetIdentity': {
                      'status': 'available', 'resourcePath': 'Interface/InventoryMenu.swf',
                      'source': 'bethesda-resource-stream', 'sha256': pin, 'bytes': 70488, 'movieUrl': None}}
        self.session.tool.return_value = result
        self.qualify([equipment_step()], movie_sample=True)
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['assetObservation'], result)
        self.assertEqual(receipt['inventoryMovie']['sha256'], pin)
        self.session.tool.assert_called_once()
        self.session.tool.reset_mock()
        result['assetIdentity']['sha256'] = 'b' * 64
        with self.assertRaisesRegex(Blocked, 'SHA-256 differs'):
            self.qualify([equipment_step()], movie_sample=True)
        receipt = self.session.state['inventoryEquipmentCapability']
        self.assertEqual(receipt['outcome'], 'inventory-movie-unverified')
        self.session.tool.assert_called_once()
        self.assertEqual(self.session.tool.call_args.args, ('inventory_menu', {'assetIdentity': True}))


if __name__ == '__main__':
    unittest.main()
