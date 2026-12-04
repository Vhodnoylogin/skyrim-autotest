import unittest
from unittest.mock import patch

from skyrim_autotest import inventory_actions, platform, se_gameplay, skyui_navigation
from test_inventory_actions import APPLE, CELL, POTION, REQUEST, Backend, sample
from test_inventory_movie import DIGEST as MOVIE_SHA256, sample as movie_sample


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


def routed_sky_sample(sample_id, **selection):
    raw = sky_sample(sample_id, **selection)
    inventory = raw['inventory']
    inventory['navigation']['focusRoute'] = skyui_navigation.CLIK_ROUTE
    inventory['navigationFocus'] = {
        'schemaVersion': 1, 'keyboardController': 0, 'group': 2, 'groupAfter': 2,
        'logical': {'compound': 'item_list', 'segmented': 'item_list'},
        'actual': {'compound': 'missing_group', 'segmented': 'missing_group'},
        'admission': skyui_navigation.CLIK_ROUTE,
        'keyboardRoute': {
            'pinnedMovie': True, 'movieFocused': True, 'registeredHandler': True, 'itemPath': True, 'searchInactive': True,
        },
        'routeAssets': dict(skyui_navigation.CLIK_ROUTE_ASSETS),
    }
    return raw


def with_list_settle(raw, *, coalesced=True):
    inventory = raw['inventory']
    navigation = inventory['navigation']
    idle = {'invalidate': False, 'update': False, 'suspended': False,
            'invalidateTimer': 'absent', 'updateTimer': 'absent'}
    mode = skyui_navigation.COALESCED_ITEM_UPDATE if coalesced else 'normal'
    witness = {'schemaVersion': 1, 'mode': mode, 'panelState': 1,
               'category': idle, 'items': dict(idle, update=coalesced)}
    if coalesced:
        category = navigation['category']
        navigation['listSettle'] = mode
        witness.update(categoryIndex=category['index'], filterFlag=category['flag'], layoutFlag=category['flag'],
                       rawRowsMatch=True, visibleBindings=True, routeAssets=dict(skyui_navigation.CLIK_ROUTE_ASSETS))
    inventory['navigationSettle'] = witness
    return raw


def backend(samples):
    result = Backend(samples)
    result.keys += tuple(skyui_navigation.SCANCODES.values())
    return result


def pinned_backend(samples, sha256=MOVIE_SHA256):
    for raw in samples:
        raw.setdefault('assetIdentity', dict(movie_sample()['assetIdentity'], sha256=sha256))
    game = backend(samples)
    game.state['configuration'] = {'inventory_movie': {'sha256': sha256}}
    return game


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

    def test_coalesced_category_update_allows_one_right_and_one_verified_down(self):
        initial = [with_list_settle(routed_sky_sample(i, category=0), coalesced=False) for i in (1, 2)]
        updating = sky_sample(3, selected=None, unavailable='updating')
        updating['inventory']['navigationSettle'] = {'items': {'invalidateTimer': 'present'}}
        moved = []
        for sample_id in (4, 5, 6, 7):
            chosen = sample_id >= 6
            sample = routed_sky_sample(sample_id, selected=1 if chosen else None)
            sample['inventory']['navigation'].update(rows=[ROWS[1]], selectedOrdinal=0 if chosen else None)
            moved.append(with_list_settle(sample))
        game = pinned_backend([*initial, updating, *moved], skyui_navigation.CLIK_MOVIE_SHA256)

        result = self.perform(game, dict(NAVIGATE, maxInputs=2))
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [205, 208])
        right, down = result['inputSteps']
        self.assertEqual(right['after']['menu']['sampleId'], 4)
        self.assertIsNone(right['after']['menu']['navigation']['selectedOrdinal'])
        self.assertEqual(down['beforeDispatchObservation']['menu']['sampleId'], 5)
        self.assertEqual(down['after']['menu']['selection'], {'status': 'selected', 'formId': APPLE})
        witness = down['beforeDispatchObservation']['providerObservation']['inventory']['navigationSettle']
        self.assertTrue(witness['visibleBindings'])
        self.assertEqual(result['afterObservation']['menu']['sampleId'], 7)

    def test_ready_settle_marker_and_raw_evidence_must_agree(self):
        no_marker = with_list_settle(sky_sample(1))
        del no_marker['inventory']['navigation']['listSettle']
        forged_normal = with_list_settle(sky_sample(1))
        del forged_normal['inventory']['navigation']['listSettle']
        forged_normal['inventory']['navigationSettle']['mode'] = 'normal'
        no_evidence = with_list_settle(sky_sample(1))
        del no_evidence['inventory']['navigationSettle']
        null_evidence = sky_sample(1)
        null_evidence['inventory']['navigationSettle'] = None
        normal_with_pending_update = with_list_settle(sky_sample(1), coalesced=False)
        normal_with_pending_update['inventory']['navigationSettle']['items']['update'] = True

        for frame in (no_marker, forged_normal, no_evidence, null_evidence, normal_with_pending_update):
            with self.subTest(frame=frame):
                game = pinned_backend([frame], skyui_navigation.CLIK_MOVIE_SHA256)
                with self.assertRaisesRegex(ValueError, 'SkyUI list settling evidence'):
                    self.perform(game)
                self.assertEqual(game.state['seInventoryActions'], {})
                self.assertEqual(game.dispatched(), [])

    def test_invalid_coalesced_evidence_blocks_first_and_second_reads(self):
        mutations = {
            'timer id zero': lambda proof: proof['items'].update(updateTimer=0),
            'unreadable timer': lambda proof: proof['items'].update(invalidateTimer='unknown'),
            'active category timer': lambda proof: proof['category'].update(updateTimer='present'),
            'numeric flag': lambda proof: proof['items'].update(update=1),
            'invalidating item list': lambda proof: proof['items'].update(invalidate=True),
            'suspended item list': lambda proof: proof['items'].update(suspended=True),
            'boolean panel state': lambda proof: proof.update(panelState=True),
            'wrong filter': lambda proof: proof.update(filterFlag=32),
            'wrong layout': lambda proof: proof.update(layoutFlag=32),
            'unverified rows': lambda proof: proof.update(rawRowsMatch=False),
            'unverified clips': lambda proof: proof.update(visibleBindings=False),
            'changed route asset': lambda proof: proof['routeAssets'].update({'Interface/skyui/ItemCard.swf': 'a' * 64}),
        }
        for name, mutate in mutations.items():
            for index in (0, 1):
                with self.subTest(evidence=name, read=index + 1):
                    frames = [with_list_settle(sky_sample(i, selected=None)) for i in (1, 2)]
                    mutate(frames[index]['inventory']['navigationSettle'])
                    game = pinned_backend(frames, skyui_navigation.CLIK_MOVIE_SHA256)
                    with self.assertRaisesRegex(ValueError, 'SkyUI .*evidence'):
                        self.perform(game)
                    self.assertEqual(game.dispatched(), [])

    def test_coalesced_evidence_requires_a_pinned_approved_movie_and_pause(self):
        false_pause = with_list_settle(sky_sample(1))
        false_pause['inventory']['pausesGame'] = False
        for game in (backend([with_list_settle(sky_sample(1))]),
                     pinned_backend([with_list_settle(sky_sample(1))]),
                     pinned_backend([false_pause], skyui_navigation.CLIK_MOVIE_SHA256)):
            with self.subTest(configuration=game.state.get('configuration')):
                with self.assertRaisesRegex(ValueError, 'Exact pinned SkyUI coalesced item-list evidence'):
                    self.perform(game)
                self.assertEqual(game.dispatched(), [])

    def test_motion_settle_is_bounded_without_retransmitting_the_pulse(self):
        cap = skyui_navigation.MOVEMENT_SETTLE_READS
        for unavailable in ('updating', None):
            with self.subTest(unavailable=unavailable):
                frames = [sky_sample(1, category=0), sky_sample(2, category=0)]
                frames.extend(sky_sample(i, category=0, unavailable=unavailable) for i in range(3, 3 + cap))
                frames.append(sky_sample(3 + cap, selected=None))
                game = backend(frames)
                with self.assertRaisesRegex(ValueError, f'{cap} fresh post-input observations'):
                    self.perform(game)
                self.assertEqual(sum(tool == 'inventory_menu' for tool, _ in game.calls), cap + 2)
                step, = game.state['seInventoryActions'][NAVIGATE['actionId']]['steps']
                self.assertTrue(step['inputReceipt']['up']['released'])
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    self.perform(game)
                self.assertEqual([pulse['key'] for pulse in game.dispatched()], [205])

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

    def test_proven_keyboard_route_selects_the_actual_row_after_a_fresh_read(self):
        game = pinned_backend([routed_sky_sample(1, selected=None, first_visible=1),
                               routed_sky_sample(2, selected=None, first_visible=1),
                               routed_sky_sample(3, first_visible=1), routed_sky_sample(4, first_visible=1)],
                              skyui_navigation.CLIK_MOVIE_SHA256)
        result = self.perform(game, dict(NAVIGATE, maxInputs=1))
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [208])
        witness = result['inputSteps'][0]['beforeDispatchObservation']
        self.assertEqual(witness['menu']['sampleId'], 2)
        self.assertEqual(witness['providerObservation']['inventory']['navigationFocus']['admission'],
                         skyui_navigation.CLIK_ROUTE)
        self.assertEqual(result['afterObservation']['menu']['selection'], {'status': 'selected', 'formId': APPLE})

    def test_explicit_actual_cache_admission_keeps_the_original_navigation_path(self):
        frames = [sky_sample(1, selected=None, first_visible=1), sky_sample(2, selected=None, first_visible=1),
                  sky_sample(3, first_visible=1), sky_sample(4, first_visible=1)]
        for frame in frames:
            frame['inventory']['navigationFocus'] = {
                'schemaVersion': 1, 'keyboardController': 0, 'group': 0, 'groupAfter': 0,
                'logical': {'compound': 'item_list', 'segmented': 'item_list'},
                'actual': {'compound': 'item_list', 'segmented': 'item_list'},
                'admission': 'actual-cache',
            }
        game = backend(frames)
        result = self.perform(game, dict(NAVIGATE, maxInputs=1))
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [208])
        self.assertEqual(result['afterObservation']['menu']['selection']['formId'], APPLE)

    def test_missing_keyboard_route_marker_cannot_downgrade_an_alternate_claim(self):
        frames = [routed_sky_sample(1, selected=None, first_visible=1),
                  routed_sky_sample(2, selected=None, first_visible=1),
                  routed_sky_sample(3, first_visible=1), routed_sky_sample(4, first_visible=1)]
        for frame in frames:
            del frame['inventory']['navigation']['focusRoute']
            frame['inventory']['navigationFocus']['keyboardRoute']['registeredHandler'] = False
        game = pinned_backend(frames, skyui_navigation.CLIK_MOVIE_SHA256)
        with self.assertRaises(ValueError):
            self.perform(game)
        self.assertEqual(game.state['seInventoryActions'], {})
        self.assertEqual(game.dispatched(), [])

    def test_unproven_keyboard_route_refuses_initial_and_predispatch_reads(self):
        mutations = {
            'changed focus group': lambda proof: proof.update(groupAfter=3),
            'out of range group': lambda proof: proof.update(group=16, groupAfter=16),
            'unreadable actual entry': lambda proof: proof['actual'].update(compound='unreadable_group'),
            'competing actual focus': lambda proof: proof['actual'].update(segmented='different_object'),
            'unregistered handler': lambda proof: proof['keyboardRoute'].update(registeredHandler=False),
            'missing item path': lambda proof: proof['keyboardRoute'].pop('itemPath'),
            'changed imported movie': lambda proof: proof['routeAssets'].update({'Interface/skyui/ItemCard.swf': 'a' * 64}),
        }
        for property_name, mutate in mutations.items():
            for index in (0, 1):
                with self.subTest(property_name=property_name, read=index + 1):
                    frames = [routed_sky_sample(1, selected=None, first_visible=1),
                              routed_sky_sample(2, selected=None, first_visible=1)]
                    mutate(frames[index]['inventory']['navigationFocus'])
                    game = pinned_backend(frames, skyui_navigation.CLIK_MOVIE_SHA256)
                    with self.assertRaisesRegex(ValueError, 'Exact pinned SkyUI keyboard route'):
                        self.perform(game)
                    self.assertEqual(game.dispatched(), [])

    def test_alternate_route_requires_the_approved_pinned_base_movie(self):
        for game in (backend([routed_sky_sample(1)]), pinned_backend([routed_sky_sample(1)])):
            with self.subTest(configuration=game.state.get('configuration')):
                with self.assertRaisesRegex(ValueError, 'Exact pinned SkyUI keyboard route'):
                    self.perform(game)
                self.assertEqual(game.dispatched(), [])

    def test_transient_focus_refreshes_read_only_then_requires_exact_adjacent_selection(self):
        raw = sky_sample(1, unavailable='focus_unavailable')
        raw['inventory']['navigationFocus'] = {'schemaVersion': 1, 'keyboardController': 0, 'group': 2,
                                               'groupAfter': 2, 'actual': {'compound': 'missing_path'}}
        game = pinned_backend([raw, sky_sample(2, unavailable='updating'),
                               sky_sample(3, selected=None, first_visible=1),
                               sky_sample(4, selected=None, first_visible=1),
                               sky_sample(5, first_visible=1), sky_sample(6, first_visible=1)])
        result = self.perform(game, dict(NAVIGATE, maxInputs=1))
        self.assertEqual(result['beforeObservation']['menu']['sampleId'], 3)
        self.assertEqual(result['afterObservation']['menu']['sampleId'], 6)
        self.assertEqual([pulse['key'] for pulse in game.dispatched()], [208])
        first_press = next(i for i, (_, args) in enumerate(game.calls) if args.get('action') == 'tapUi')
        self.assertEqual(sum(tool == 'inventory_menu' for tool, _ in game.calls[:first_press]), 4)

    def test_unsettled_focus_stops_after_bounded_reads_without_intent_or_input(self):
        game = pinned_backend([sky_sample(i, unavailable='focus_unavailable')
                               for i in range(1, skyui_navigation.FOCUS_SETTLE_READS + 2)])
        with self.assertRaisesRegex(ValueError, 'Settled SkyUI item-list focus'):
            self.perform(game)
        self.assertEqual(sum(tool == 'inventory_menu' for tool, _ in game.calls), 6)
        self.assertEqual(game.state['seInventoryActions'], {})
        self.assertEqual(game.dispatched(), [])

    def test_focus_refresh_rejects_a_changed_cell_item_movie_or_world_before_input(self):
        movie_changed = sky_sample(2)
        movie_changed['assetIdentity'] = movie_sample()['assetIdentity']
        movie_changed['assetIdentity']['movieUrl'] = 'data/Interface/InventoryMenu.swf'
        for changed in (sky_sample(2, cell='0x00032AE8'), sky_sample(2, count=2), movie_changed):
            with self.subTest(changed=changed):
                game = pinned_backend([sky_sample(1, unavailable='focus_unavailable'), changed])
                with self.assertRaisesRegex(ValueError, 'SkyUI navigation changed'):
                    self.perform(game)
                self.assertEqual(game.dispatched(), [])
        game = pinned_backend([sky_sample(1, unavailable='focus_unavailable'), sky_sample(2)])
        with patch.object(game, 'pause', side_effect=lambda _: game.state.update(ownedWorldGeneration=3)):
            with self.assertRaisesRegex(ValueError, 'Owned Inventory world changed'):
                self.perform(game)
        self.assertEqual(game.dispatched(), [])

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
