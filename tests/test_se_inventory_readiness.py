"""Offline compatibility for official menu lists plus typed Inventory UI reads."""
import copy
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import se_gameplay
from skyrim_autotest.readiness_state import OFFICIAL_MENU_CONTRACT


SCENE = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': '0x00032AE7'},
         'position': [1.0, 2.0, 3.0]}


def official(opened=False):
    result = {'messageBoxOpen': False, 'openMenus': ['HUD Menu'],
              'menuObservationContract': OFFICIAL_MENU_CONTRACT}
    if opened:
        result['openMenus'].append('InventoryMenu')
        result['blockedBy'] = [{'name': 'InventoryMenu', 'hint': 'close the inventory'}]
    return result


def native(opened=False):
    inventory = {'open': opened, 'inputBlocked': False,
                 'selection': {'status': 'unavailable', 'reason': 'selected_form_unavailable'}
                 if opened else {'status': 'closed'}}
    if opened:
        inventory.update(pausesGame=True, freezeFramePause=False)
    return {'contract': 'devbench.inventory_menu', 'schemaVersion': 1, 'phase': 'skse_ui_task',
            'sampleId': 7, 'worldPaused': opened, 'inventory': inventory,
            'worldCellFormId': SCENE['cell']['formId']}


class OfficialInventoryReadinessTests(unittest.TestCase):
    def backend(self, menus, probe, *, movie=None):
        backend = Mock()
        if movie is not None:
            backend.s.state = {'configuration': {'inventory_movie': {'sha256': movie}}}
        def call(tool, args):
            if tool == 'menu':
                return copy.deepcopy(menus)
            if tool == 'inventory_menu':
                self.assertEqual(args, {'assetIdentity': True} if movie is not None else {})
                return copy.deepcopy(probe)
            if tool == 'inspect' and args == {'kind': 'scene'}:
                return copy.deepcopy(SCENE)
            raise AssertionError(('Unexpected offline call', tool, args))
        backend.call.side_effect = call
        return backend

    def test_open_and_closed_official_inventory_use_real_ui_evidence_without_fake_flags(self):
        for opened in (False, True):
            with self.subTest(opened=opened):
                probe = native(opened)
                b = self.backend(official(opened), probe)
                raw, actual = se_gameplay._menus(b, True)
                self.assertIs(actual, opened)
                self.assertEqual(raw['inventoryObservation']['providerObservation'], probe)
                self.assertNotIn('menuStates', raw)
                self.assertEqual([call.args[0] for call in b.call.call_args_list], ['menu', 'inventory_menu'])

    def test_pinned_inventory_attaches_movie_identity_without_changing_menu_readiness(self):
        pin = 'a' * 64
        probe = native(True)
        probe['assetIdentity'] = {'status': 'available', 'resourcePath': 'Interface/InventoryMenu.swf',
                                  'source': 'bethesda-resource-stream', 'sha256': pin, 'bytes': 70488,
                                  'movieUrl': 'Interface/InventoryMenu.swf'}
        observed, opened = se_gameplay._menus(self.backend(official(True), probe, movie=pin), True)
        self.assertIs(opened, True)
        self.assertEqual(observed['inventoryObservation']['menu']['assetIdentity']['sha256'], pin)
        probe['assetIdentity']['sha256'] = 'b' * 64
        with self.assertRaisesRegex(ValueError, 'SHA-256 differs'):
            se_gameplay._menus(self.backend(official(True), probe, movie=pin), True)

    def test_readiness_allows_only_the_typed_inventory_pause_exception(self):
        for opened in (False, True):
            with self.subTest(opened=opened):
                b = self.backend(official(opened), native(opened))
                with patch.object(se_gameplay, '_guard'):
                    scene, actual = se_gameplay._ready(b, True)
                self.assertEqual(scene, SCENE)
                self.assertIs(actual, opened)

    def test_real_se_snapshot_works_with_official_menu_data_and_independent_inventory_read(self):
        player = {'actorValues': {'health': {'current': 1000.0}},
                  'equipped': {'right': None, 'left': None, 'ammo': None}}
        for opened in (False, True):
            with self.subTest(opened=opened):
                b = self.backend(official(opened), native(opened))
                with (patch.object(se_gameplay, '_guard'), patch.object(se_gameplay, '_player', return_value=player),
                      patch.object(se_gameplay, '_inventory', return_value={'items': []})):
                    result = se_gameplay.observe(b, {'domain': 'se-gameplay', 'observation': 'snapshot'})
                self.assertTrue(result['gameplay']['completed'])
                self.assertIs(result['inventory']['open'], opened)
                self.assertEqual(result['player']['currentHealthPoints'], 1000.0)

    def test_missing_flags_pause_or_input_evidence_is_never_inferred_from_a_menu_name(self):
        mutations = [lambda r: r.pop('sampleId'), lambda r: r.update(sampleId=True),
                     lambda r: r.update(worldPaused=False),
                     lambda r: r['inventory'].pop('inputBlocked'),
                     lambda r: r['inventory'].update(inputBlocked=True),
                     lambda r: r['inventory'].pop('pausesGame'),
                     lambda r: r['inventory'].update(pausesGame=False),
                     lambda r: r['inventory'].pop('freezeFramePause'),
                     lambda r: r['inventory'].update(freezeFramePause=0)]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                probe = native(True)
                mutate(probe)
                with self.assertRaises(ValueError):
                    se_gameplay._menus(self.backend(official(True), probe), True)

    def test_transition_disagreement_or_closed_but_paused_world_refuses(self):
        for listed, observed in ((False, True), (True, False)):
            with self.subTest(listed=listed, observed=observed), self.assertRaises(ValueError):
                se_gameplay._menus(self.backend(official(listed), native(observed)), True)
        probe = native(False)
        probe['worldPaused'] = True
        with self.assertRaises(ValueError):
            se_gameplay._menus(self.backend(official(False), probe), True)

    def test_native_inventory_cell_must_match_scene_cell(self):
        for cell in (None, '0xFF000001'):
            with self.subTest(cell=cell):
                probe = native(True)
                if cell is None:
                    probe.pop('worldCellFormId')
                else:
                    probe['worldCellFormId'] = cell
                with patch.object(se_gameplay, '_guard'), self.assertRaisesRegex(ValueError, 'gameplay cell'):
                    se_gameplay._ready(self.backend(official(True), probe), True)

    def test_foreign_modals_unknown_menus_and_malformed_lists_still_block(self):
        menus = []
        for name in ('MessageBoxMenu', 'Console', 'UnknownModMenu'):
            value = official(True)
            value['openMenus'].append(name)
            if name == 'MessageBoxMenu':
                value['messageBoxOpen'] = True
            menus.append(value)
        value = official(True)
        value['blockedBy'].append({'name': 'UnobservedBlockingMenu'})
        menus.extend([value, {**official(True), 'blockedBy': [{}]},
                      {**official(True), 'openMenus': ['InventoryMenu', 'InventoryMenu']}])
        for index, menu in enumerate(menus):
            with self.subTest(index=index):
                b = self.backend(menu, native(True))
                with self.assertRaises(ValueError):
                    se_gameplay._menus(b, True)
                self.assertEqual(b.call.call_count, 1)

    def test_official_gameplay_without_inventory_does_not_require_the_new_probe(self):
        b = self.backend(official(False), None)
        self.assertEqual(se_gameplay._menus(b, False), (official(False), False))
        self.assertEqual(b.call.call_count, 1)

    def test_existing_legacy_flags_path_is_preserved(self):
        row = {'name': 'InventoryMenu', 'available': True, 'alwaysOpen': False,
               'pausesGame': True, 'modal': False, 'usesCursor': True,
               'usesMenuContext': True, 'freezeFramePause': False}
        menus = {'messageBoxOpen': False, 'openMenus': ['InventoryMenu'], 'menuStates': [row]}
        b = self.backend(menus, None)
        self.assertEqual(se_gameplay._menus(b, True), (menus, True))
        self.assertEqual(b.call.call_count, 1)

    def test_unmarked_legacy_inventory_input_refuses_instead_of_switching_to_tap_ui(self):
        for action, opened in (('inventory-open', False), ('inventory-close', True)):
            with self.subTest(action=action):
                b = self.backend(official(opened), native(opened))
                with (patch.object(se_gameplay, '_guard'), patch.object(se_gameplay, '_tap') as tap,
                      self.assertRaisesRegex(ValueError, 'explicit nativeUi:true and actionId')):
                    se_gameplay.perform(b, {'domain': 'se-gameplay', 'action': action})
                tap.assert_not_called()

    def test_explicit_native_ui_transition_keeps_its_existing_dispatch_route(self):
        from skyrim_autotest import inventory_actions
        request = {'domain': 'se-gameplay', 'action': 'inventory-open', 'nativeUi': True, 'actionId': 'open-once'}
        b = Mock()
        with (patch.object(inventory_actions, 'transition', return_value={'completed': True}) as transition,
              patch.object(se_gameplay, '_ready') as ready, patch.object(se_gameplay, '_tap') as tap):
            self.assertEqual(se_gameplay.perform(b, request), {'completed': True})
        transition.assert_called_once_with(b, request)
        ready.assert_not_called()
        tap.assert_not_called()


if __name__ == '__main__':
    unittest.main()
