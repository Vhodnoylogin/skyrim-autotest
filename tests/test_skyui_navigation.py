import unittest
from unittest.mock import patch

from skyrim_autotest import inventory_actions, platform, se_gameplay, skyui_navigation
from test_inventory_actions import APPLE, CELL, POTION, REQUEST, Backend, sample


NAVIGATE = {'domain': 'se-gameplay', 'action': 'inventory-navigate-skyui',
            'actionId': 'select-apple', 'itemFormId': APPLE, 'categoryFlag': 16, 'maxInputs': 4}
CATEGORIES = [{'index': 0, 'flag': 0xFFFFFFFF, 'selectable': True},
              {'index': 1, 'flag': 32, 'selectable': False},
              {'index': 2, 'flag': 16, 'selectable': True}]
ROWS = [{'formId': POTION, 'rawIndex': 5, 'enabled': True},
        {'formId': APPLE, 'rawIndex': 2, 'enabled': True}]


def sky_sample(sample_id, *, category=2, selected=1, first_visible=0, count=1, unavailable=None, cell=CELL):
    raw = sample(sample_id, count)
    raw['worldCellFormId'] = cell
    raw['inventory']['selection'] = (
        {'status': 'unavailable', 'reason': 'selected_form_unavailable'} if selected is None
        else {'status': 'selected', 'formId': ROWS[selected]['formId']})
    raw['inventory']['navigation'] = (
        {'status': 'unavailable', 'reason': unavailable} if unavailable else
        {'status': 'ready', 'layout': 'skyui-pc', 'reportedMovieVersion': '6.11 SE', 'focus': 'items',
         'category': {'index': category, 'flag': CATEGORIES[category]['flag'], 'count': len(CATEGORIES),
                      'entries': CATEGORIES},
         'selectedOrdinal': selected, 'firstVisibleOrdinal': first_visible, 'rows': ROWS,
         'scancodes': dict(skyui_navigation.SCANCODES)})
    return raw


def backend(samples):
    result = Backend(samples)
    result.keys += tuple(skyui_navigation.SCANCODES.values())
    return result


class SkyUiNavigationTests(unittest.TestCase):
    def perform(self, game, request=NAVIGATE):
        se_gameplay.validate('input.perform', request)
        with patch.object(inventory_actions, '_guard'):
            return se_gameplay.perform(game, request)

    def test_category_settles_then_each_adjacent_pulse_requires_an_exact_selection(self):
        game = backend([sky_sample(1, category=0), sky_sample(2, category=0),
                        sky_sample(3, selected=None, unavailable='updating'),
                        sky_sample(4, selected=None), sky_sample(5, selected=None),
                        sky_sample(6, selected=0), sky_sample(7, selected=0),
                        sky_sample(8), sky_sample(9)])
        result = self.perform(game)
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [205, 208, 208])
        self.assertEqual(result['inventory']['navigation'], {'selected': True, 'categoryFlag': 16, 'inputCount': 3})
        self.assertEqual(result['afterObservation']['menu']['selection']['formId'], APPLE)
        self.assertTrue(all(args == {'itemFormId': APPLE, 'navigation': True}
                            for tool, args in game.calls if tool == 'inventory_menu'))

    def test_changed_category_requires_cleared_selection_and_reset_scroll_without_replay(self):
        for invalid in (sky_sample(3), sky_sample(3, selected=0),
                        sky_sample(3, selected=None, first_visible=1)):
            with self.subTest(invalid=invalid):
                game = backend([sky_sample(1, category=0), sky_sample(2, category=0), invalid])
                with self.assertRaisesRegex(ValueError, 'exact expected adjacent movement'):
                    self.perform(game)
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    self.perform(game)
                self.assertEqual([pulse['key'] for pulse in game.dispatched()], [205])

    def test_empty_category_reset_is_observed_before_absent_target_refuses(self):
        empty = sky_sample(3, selected=None)
        empty['inventory']['navigation'].update(rows=[], firstVisibleOrdinal=None)
        game = backend([sky_sample(1, category=0), sky_sample(2, category=0), empty])
        with self.assertRaisesRegex(ValueError, 'one enabled displayed item row'):
            self.perform(game)
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [205])

    def test_no_selection_uses_top_visible_row_at_nonzero_scroll_position(self):
        game = backend([sky_sample(1, selected=None, first_visible=1),
                        sky_sample(2, selected=None, first_visible=1),
                        sky_sample(3, first_visible=1), sky_sample(4, first_visible=1)])
        self.perform(game, dict(NAVIGATE, maxInputs=1))
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [208])

    def test_stale_view_wrong_adjacent_row_changed_count_or_cell_never_replays(self):
        for invalid in (sky_sample(2), sky_sample(3), sky_sample(3, selected=0, count=2),
                        sky_sample(3, selected=0, cell='0x00032AE8')):
            with self.subTest(invalid=invalid):
                game = backend([sky_sample(1, selected=None), sky_sample(2, selected=None), invalid])
                with self.assertRaises(ValueError):
                    self.perform(game)
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    self.perform(game)
                self.assertEqual([pulse['key'] for pulse in game.dispatched()], [208])

    def test_cap_or_non_ready_layout_stop_without_ui_input(self):
        for before in (sky_sample(1, selected=None), sky_sample(1, unavailable='unsupported_layout')):
            game = backend([before])
            with self.assertRaises(ValueError):
                self.perform(game, dict(NAVIGATE, maxInputs=1))
            self.assertEqual(game.dispatched(), [])

    def test_activation_uses_physical_enter_and_checks_exact_count(self):
        final = sky_sample(3, selected=0, count=0)
        del final['inventory']['navigation']
        game = backend([sky_sample(1), sky_sample(2), final])
        result = self.perform(game, dict(REQUEST, skyUi=True))
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [28])
        self.assertEqual(result['inventory']['activation'], 'skyui-pc-enter')
        self.assertEqual(result['inventory']['quantityDeltaItems'], -1)
        self.assertEqual([args for tool, args in game.calls if tool == 'inventory_menu'],
                         [{'itemFormId': APPLE, 'navigation': True}] * 2 + [{'itemFormId': APPLE}])

    def test_untrusted_selection_is_rejected_before_activation(self):
        raw = sky_sample(1)
        raw['inventory']['selection']['formId'] = POTION
        game = backend([raw])
        with self.assertRaisesRegex(ValueError, 'differs from native'):
            self.perform(game, dict(REQUEST, skyUi=True))
        self.assertEqual(game.dispatched(), [])

    def test_malformed_first_visible_row_or_scan_code_is_rejected(self):
        for field, value in (('firstVisibleOrdinal', 2), ('scancodes', {'accept': 18})):
            raw = sky_sample(1)
            raw['inventory']['navigation'][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                platform.read_inventory_menu(backend([raw]), APPLE, navigation=True)
