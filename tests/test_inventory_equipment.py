"""The UI pulse and the engine's resulting equipment state are separately witnessed."""
import copy
import unittest
from unittest.mock import patch

from skyrim_autotest import editions, inventory_actions, platform, se_gameplay
from test_inventory_actions import Backend, CELL, sample
from test_skyui_navigation import pinned_backend, sky_sample, with_list_settle
from skyrim_autotest.skyui_navigation import CLIK_MOVIE_SHA256


ITEM = '0x0001397E'
OTHER = '0x00013790'
EQUIP = {'domain': 'se-gameplay', 'action': 'inventory-equip-selected',
         'actionId': 'equip-one-item', 'itemFormId': ITEM}
UNEQUIP = dict(EQUIP, action='inventory-unequip-selected', actionId='unequip-one-item')


def equipment_sample(number, worn=False, *, right=None, left=None, count=1, selected=ITEM,
                     cell=CELL, kind='WEAP', sky=False):
    raw = copy.deepcopy(sky_sample(number)) if sky else sample(number, selected=selected)
    raw['worldCellFormId'] = cell
    raw['inventory']['selection'] = {'status': 'selected', 'formId': selected}
    if sky:
        raw['inventory']['navigation']['rows'][1]['formId'] = ITEM
    raw['item'] = {'formId': ITEM, 'ownerFormId': '0x00000014', 'formType': kind, 'count': count,
                   'equipment': {'worn': worn, 'rightHandFormId': right, 'leftHandFormId': left}}
    return raw


class EquipmentTests(unittest.TestCase):
    def perform(self, game, request=EQUIP):
        with patch.object(inventory_actions, '_guard'):
            return se_gameplay.perform(game, request)

    def test_one_stock_input_each_with_exact_worn_and_actual_hand_evidence(self):
        game = Backend([equipment_sample(1), equipment_sample(2), equipment_sample(3),
                        equipment_sample(4, True, left=ITEM, selected=OTHER),
                        equipment_sample(5, True, left=ITEM), equipment_sample(6, True, left=ITEM),
                        equipment_sample(7)])
        equip = self.perform(game)
        self.assertEqual(equip['equipment'], {'equipped': True, 'runtimeId': ITEM, 'formType': 'WEAP', 'itemCount': 1,
                                             'observedHands': ['left'], 'mechanism': 'inventory-ui',
                                             'menuSelectionProven': True, 'activation': 'menu-mode-accept'})
        self.assertEqual(equip['beforeObservation']['menu']['selection']['formId'], ITEM)
        self.assertEqual(equip['afterObservation']['menu']['selection']['formId'], OTHER)
        unequip = self.perform(game, UNEQUIP)
        self.assertFalse(unequip['equipment']['equipped'])
        self.assertEqual(unequip['equipment']['observedHands'], [])
        self.assertEqual([args['key'] for args in game.dispatched()], [18, 18])
        self.assertTrue(all(args == {'itemFormId': ITEM, 'equipment': True}
                            for tool, args in game.calls if tool == 'inventory_menu'))
        self.assertEqual(set(tool for tool, _ in game.calls), {'inventory_menu', 'input'})

    def test_skyui_requires_focused_row_and_uses_the_physical_enter_key(self):
        game = Backend([equipment_sample(1, sky=True), equipment_sample(2, sky=True),
                        equipment_sample(3, True, right=ITEM)])
        game.keys += (28,)
        result = self.perform(game, dict(EQUIP, skyUi=True))
        self.assertEqual(game.dispatched()[0]['key'], 28)
        self.assertEqual(result['equipment']['activation'], 'skyui-pc-enter')
        self.assertEqual(result['equipment']['observedHands'], ['right'])
        self.assertEqual([args for tool, args in game.calls if tool == 'inventory_menu'], [
            {'itemFormId': ITEM, 'equipment': True, 'navigation': True}] * 2
            + [{'itemFormId': ITEM, 'equipment': True}])

    def test_coalesced_skyui_row_uses_enter_and_verifies_the_actual_worn_edge(self):
        frames = [with_list_settle(equipment_sample(i, sky=True)) for i in (1, 2)]
        game = pinned_backend([*frames, equipment_sample(3, True, right=ITEM)], CLIK_MOVIE_SHA256)
        result = self.perform(game, dict(EQUIP, skyUi=True))
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [28])
        self.assertEqual(result['beforeObservation']['menu']['sampleId'], 2)
        self.assertEqual(result['equipment']['observedHands'], ['right'])

        bad = copy.deepcopy(frames[1])
        bad['inventory']['navigationSettle']['items']['updateTimer'] = 'present'
        game = pinned_backend([copy.deepcopy(frames[0]), bad], CLIK_MOVIE_SHA256)
        with self.assertRaisesRegex(ValueError, 'SkyUI list settling evidence'):
            self.perform(game, dict(EQUIP, skyUi=True))
        self.assertEqual(game.dispatched(), [])

    def test_armor_requires_native_worn_edge_without_a_hand_assertion(self):
        game = Backend([equipment_sample(1, kind='ARMO'), equipment_sample(2, kind='ARMO'),
                        equipment_sample(3, True, kind='ARMO')])
        result = self.perform(game)
        self.assertTrue(result['equipment']['equipped'])
        self.assertEqual(result['equipment']['formType'], 'ARMO')
        self.assertEqual(result['equipment']['observedHands'], [])

    def test_ambiguous_start_or_changed_preinput_evidence_refuses_without_dispatch(self):
        blocked = equipment_sample(1)
        blocked['inventory']['inputBlocked'] = True
        unobserved = equipment_sample(1)
        del unobserved['item']['equipment']
        unfocused = equipment_sample(2, sky=True)
        unfocused['inventory']['navigation'] = {'status': 'unavailable', 'reason': 'focus_unavailable'}
        for samples, request in (
                ([equipment_sample(1, count=2)], EQUIP), ([equipment_sample(1, right=ITEM)], EQUIP),
                ([equipment_sample(1, True, right=ITEM)], EQUIP), ([blocked], EQUIP), ([unobserved], EQUIP),
                ([equipment_sample(1), equipment_sample(1)], EQUIP),
                ([equipment_sample(1), equipment_sample(2, selected=OTHER)], EQUIP),
                ([equipment_sample(1), equipment_sample(2, cell=OTHER)], EQUIP),
                ([equipment_sample(1, sky=True), unfocused], dict(EQUIP, skyUi=True))):
            with self.subTest(samples=samples):
                game = Backend(samples)
                game.keys += (28,)
                with self.assertRaises(ValueError):
                    self.perform(game, request)
                self.assertEqual(game.dispatched(), [])

    def test_after_input_wrong_count_identity_or_worn_cannot_be_replayed(self):
        for after in (equipment_sample(3), equipment_sample(3, True, right=OTHER),
                      equipment_sample(3, False, right=ITEM), equipment_sample(3, True, right=ITEM, count=2),
                      equipment_sample(3, True, right=ITEM, cell=OTHER)):
            with self.subTest(after=after):
                game = Backend([equipment_sample(1), equipment_sample(2), after])
                game.timeout_on_pause = True
                with self.assertRaises((TimeoutError, ValueError)):
                    self.perform(game)
                self.assertIn('inputReceipt', game.state['seInventoryActions'][EQUIP['actionId']])
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    self.perform(game, UNEQUIP)
                self.assertEqual(len(game.dispatched()), 1)

    def test_lost_input_reply_keeps_intent_and_cannot_be_replayed(self):
        game = Backend([equipment_sample(1), equipment_sample(2)])
        game.key_timeout = True
        with self.assertRaises(TimeoutError):
            self.perform(game)
        self.assertEqual(game.state['seInventoryActions'][EQUIP['actionId']]['status'], 'intent')
        with self.assertRaisesRegex(ValueError, 'never replay'):
            self.perform(game)
        self.assertEqual(len(game.dispatched()), 1)

    def test_equipment_observation_validates_slot_types_and_requires_se(self):
        request = {'operation': 'menu.read', 'request': {'menu': 'InventoryMenu', 'inventorySelection': True,
                                                        'inventoryEquipment': True, 'itemFormId': ITEM}}
        platform.validate(request)
        with self.assertRaisesRegex(ValueError, 'Skyrim SE'):
            editions.validate_scenario({'game_edition': 'vr'}, {'steps': [{'tool': 'platform', 'args': request}]},
                                      'file', 'driver')
        for corrupt in ({'worn': 1}, {'rightHandFormId': '0x0'}, {'leftHandFormId': False}):
            raw = equipment_sample(1)
            raw['item']['equipment'].update(corrupt)
            with self.subTest(corrupt=corrupt), self.assertRaises(ValueError):
                platform.read_inventory_menu(Backend([raw]), ITEM, equipment=True)
