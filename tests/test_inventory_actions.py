import copy
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inventory_actions, platform, se_gameplay


APPLE = '0x00064B2E'
POTION = '0x0003EADD'
REQUEST = {'domain': 'se-gameplay', 'action': 'inventory-consume-selected',
           'actionId': 'known-apple', 'itemFormId': APPLE}
CELL = '0x00032AE7'
OPEN = {'domain': 'se-gameplay', 'action': 'inventory-open', 'actionId': 'open-apple', 'nativeUi': True}
CLOSE = dict(OPEN, action='inventory-close', actionId='close-apple')


def sample(sample_id, count=1, item=APPLE, selected=APPLE, *, open=True, paused=True, poison=False):
    selection = {'status': 'closed'} if not open else {'status': 'selected', 'formId': selected}
    inventory = {'open': open, 'selection': selection}
    if open:
        inventory.update(pausesGame=True, freezeFramePause=False, inputBlocked=False,
                         activation={'event': 'Accept', 'context': 'MenuMode',
                                     'device': 'keyboard', 'scancode': 18})
    return {'contract': 'devbench.inventory_menu', 'phase': 'skse_ui_task', 'schemaVersion': 1,
            'sampleId': sample_id, 'worldPaused': paused, 'inventory': inventory,
            'item': {'formId': item, 'ownerFormId': '0x00000014', 'formType': 'ALCH',
                     'count': count, 'food': item == APPLE and not poison, 'poison': poison}}


def transition_sample(sample_id, opened, *, paused=None, blocked=False, cell=CELL, open_key=23, close_key=15):
    raw = sample(sample_id, open=opened, paused=opened if paused is None else paused)
    del raw['item']
    raw['worldCellFormId'] = cell
    raw['inventory'].update(inputBlocked=blocked, transitionControls={
        'open': {'event': 'Quick Inventory', 'context': 'Gameplay', 'device': 'keyboard', 'scancode': open_key},
        'close': {'event': 'Cancel', 'context': 'MenuMode', 'device': 'keyboard', 'scancode': close_key},
    })
    return raw


class Backend:
    def __init__(self, samples, actions=None):
        self.s = self
        self.state = {'id': 'test', 'game': {'pid': 52}, 'ownedWorldGeneration': 2}
        self.calls = []
        self.logs = []
        self.saved = []
        self.samples = iter(samples)
        self.actions = ['tapUi', 'tap'] if actions is None else actions
        self.keys = (15, 18, 23, 24)
        self.key_timeout = False
        self.change_world_on_input = False
        self.uncertain_release = False
        self.timeout_on_pause = False

    def call(self, tool, args):
        self.calls.append((tool, args))
        if tool == 'inventory_menu':
            return next(self.samples)
        if args['action'] == 'capabilities':
            return {'contract': se_gameplay.INPUT_CONTRACT, 'capabilities': {'keyboard': {
                'version': 1, 'available': True, 'ready': True, 'injection': 'Skyrim.BSInputEventQueue',
                'encoding': 'DirectInputScanCode', 'actions': self.actions,
                'keys': [{'scancode': key, 'engineDevice': 'keyboard'} for key in self.keys]}}}
        if args['action'] == 'status':
            return {'contract': se_gameplay.INPUT_CONTRACT, 'ready': True, 'held': []}
        if args['action'] != 'tapUi':
            raise AssertionError('Unexpected mutation')
        attempts = self.saved[-1]['seInventoryActions'].values() if self.saved else []
        if not any(attempt['status'] == 'intent' and
                   (attempt.get('input') == args or (attempt.get('steps') or [{}])[-1].get('input') == args)
                   for attempt in attempts):
            raise AssertionError('Input dispatched before durable intent')
        if self.key_timeout:
            raise TimeoutError('dispatch completion unknown')
        if self.change_world_on_input:
            self.state['ownedWorldGeneration'] += 1
        edge = {'generation': 1, 'accepted': True, 'pending': False, 'owner': args['owner'], 'scancode': args['key']}
        return {'contract': se_gameplay.INPUT_CONTRACT, 'action': 'tapUi', 'scancode': args['key'],
                'down': edge, 'up': dict(edge, released=not self.uncertain_release)}

    def save(self):
        self.saved.append(copy.deepcopy(self.state))

    def pause(self, seconds):
        if self.timeout_on_pause:
            raise TimeoutError('remaining deadline exhausted')

    def log(self, event, **fields):
        self.logs.append((event, fields))

    def dispatched(self):
        return [args for tool, args in self.calls if tool == 'input' and args.get('action') == 'tapUi']


class InventoryActionTests(unittest.TestCase):
    def perform(self, backend, request=REQUEST):
        with patch.object(inventory_actions, '_guard'):
            return inventory_actions.consume_selected(backend, request)

    def test_consumes_once_and_reads_exact_requested_item_after_selection_changes(self):
        backend = Backend([sample(1), sample(2), sample(3), sample(4, 0, selected=POTION)])
        se_gameplay.validate('input.perform', REQUEST)
        result = self.perform(backend)
        self.assertEqual(result['inventory'], {'consumed': True, 'itemFormId': APPLE, 'beforeCount': 1,
                                               'afterCount': 0, 'quantityDeltaItems': -1, 'open': True, 'paused': True})
        self.assertEqual(result['afterObservation']['menu']['selection']['formId'], POTION)
        self.assertTrue(result['beforeObservation']['menu']['item']['food'])
        self.assertEqual(backend.dispatched(), [{'device': 'keyboard', 'action': 'tapUi', 'key': 18,
                                                'owner': 'autotest-test', 'durationMs': 50}])
        self.assertEqual([args for tool, args in backend.calls if tool == 'inventory_menu'], [{'itemFormId': APPLE}] * 4)
        with self.assertRaisesRegex(ValueError, 'never replay'):
            self.perform(backend)
        self.assertEqual(len(backend.dispatched()), 1)

    def test_non_food_potion_uses_the_same_ordinary_activation(self):
        backend = Backend([sample(1, item=POTION, selected=POTION), sample(2, item=POTION, selected=POTION),
                           sample(3, 0, item=POTION)])
        result = self.perform(backend, dict(REQUEST, itemFormId=POTION))
        self.assertFalse(result['beforeObservation']['menu']['item']['food'])
        self.assertEqual(result['inventory']['afterCount'], 0)
        self.assertEqual(len(backend.dispatched()), 1)

    def test_pre_dispatch_mismatch_stale_samples_or_unsupported_provider_fail_closed(self):
        candidates = [Backend([sample(1, selected=POTION)]), Backend([sample(1, poison=True)]),
                      Backend([sample(1), sample(1)]), Backend([sample(1), sample(2, 2)]),
                      Backend([sample(1), sample(2, selected=POTION)]), Backend([], ['tap'])]
        for backend in candidates:
            with self.subTest(backend=backend), self.assertRaises(ValueError):
                self.perform(backend)
            self.assertEqual(backend.dispatched(), [])

    def test_timeout_uncertain_release_and_world_change_never_replay_the_mutation(self):
        for problem in ('key_timeout', 'uncertain_release', 'change_world_on_input', 'timeout_on_pause'):
            with self.subTest(problem=problem):
                backend = Backend([sample(1), sample(2), sample(3)])
                setattr(backend, problem, True)
                with self.assertRaises((ValueError, TimeoutError)):
                    self.perform(backend)
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    self.perform(backend)
                self.assertEqual(len(backend.dispatched()), 1)

    def test_count_timeout_preserves_the_paused_selection_and_verified_input(self):
        backend = Backend([sample(1), sample(2), sample(3)])
        backend.timeout_on_pause = True
        with self.assertRaisesRegex(TimeoutError, 'remaining deadline'):
            self.perform(backend)
        attempt, = backend.saved[-1]['seInventoryActions'].values()
        self.assertEqual('intent', attempt['status'])
        self.assertEqual('acknowledged', attempt['inputState'])
        self.assertEqual(2, attempt['beforeDispatchObservation']['menu']['sampleId'])
        self.assertTrue(attempt['inputReceipt']['up']['released'])
        self.assertTrue(attempt['keyboardNeutral'])
        self.assertNotIn('quantityObservation', attempt)

    def test_wrong_delta_or_inconsistent_paused_read_prevents_success(self):
        for final in (sample(3, 0), sample(2, 1), sample(3, 1, open=False), sample(3, 1, paused=False)):
            with self.subTest(final=final), self.assertRaises(ValueError):
                backend = Backend([sample(1, 2), sample(2, 2), final])
                self.perform(backend)
            self.assertEqual(len(backend.dispatched()), 1)

    def test_exact_item_count_requires_live_identity_boolean_classification_and_fresh_sample_id(self):
        for bad in (sample(1, item=POTION), sample(1, count=True), sample(0)):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'exact|Exact'):
                platform.read_inventory_menu(Backend([bad]), APPLE)
        bad = sample(1)
        bad['item']['food'] = 1
        with self.assertRaisesRegex(ValueError, 'classification'):
            platform.read_inventory_menu(Backend([bad]), APPLE)
        with self.assertRaisesRegex(ValueError, 'native InventoryMenu read'):
            platform.validate({'operation': 'menu.read', 'request': {'menu': 'InventoryMenu', 'itemFormId': APPLE}})


class InventoryTransitionTests(unittest.TestCase):
    def perform(self, backend, request=OPEN, scene_cell=CELL):
        scene = {'playerLoaded': True, 'cell': {'formId': scene_cell, 'editorId': 'QASmoke'}}
        with patch.object(inventory_actions, '_guard'), patch.object(inventory_actions, '_ready', return_value=(scene, False)):
            return inventory_actions.transition(backend, request)

    def test_open_and_close_each_use_one_observed_context_specific_pulse(self):
        for request, start, ending, key in [(OPEN, False, True, 23), (CLOSE, True, False, 15)]:
            with self.subTest(action=request['action']):
                backend = Backend([transition_sample(1, start), transition_sample(2, start),
                                   transition_sample(3, start), transition_sample(4, ending)])
                self.assertTrue(se_gameplay.validate('input.perform', request))
                result = self.perform(backend, request)
                self.assertEqual(result['inventory'], {'open': ending, 'paused': ending, 'worldCellFormId': CELL})
                self.assertEqual(backend.dispatched(), [{'device': 'keyboard', 'action': 'tapUi', 'key': key,
                                                        'owner': 'autotest-test', 'durationMs': 50}])
                self.assertEqual(result['beforeObservation']['menu']['sampleId'], 2)
                self.assertEqual(result['afterObservation']['menu']['sampleId'], 4)

    def test_blocked_stale_remapped_or_wrong_cell_preflight_never_dispatches(self):
        cases = [[transition_sample(1, False, blocked=True)], [transition_sample(1, True)],
                 [transition_sample(1, False, paused=True)], [transition_sample(1, False, cell='0x00000001')],
                 [transition_sample(1, False), transition_sample(1, False)],
                 [transition_sample(1, False), transition_sample(2, False, open_key=24)],
                 [transition_sample(1, False), transition_sample(2, False, blocked=True)]]
        no_mapping = transition_sample(1, False)
        del no_mapping['inventory']['transitionControls']
        cases.append([no_mapping])
        for observations in cases:
            with self.subTest(observations=observations):
                backend = Backend(observations)
                with self.assertRaises(ValueError):
                    self.perform(backend)
                self.assertEqual(backend.dispatched(), [])

    def test_diverged_world_or_closed_without_readiness_fails_after_one_dispatch(self):
        samples = [transition_sample(1, True), transition_sample(2, True), transition_sample(3, False)]
        for bad_cell in ('0x00000001', '0x00000002'):
            with self.subTest(bad_cell=bad_cell):
                backend = Backend(samples)
                with self.assertRaisesRegex(ValueError, 'readable owned gameplay world'):
                    self.perform(backend, CLOSE, scene_cell=bad_cell)
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    self.perform(backend, CLOSE)
                self.assertEqual(len(backend.dispatched()), 1)
        backend = Backend([*samples[:2], transition_sample(3, False, cell='0x00000001')])
        with self.assertRaisesRegex(ValueError, 'cell changed'):
            self.perform(backend, CLOSE)
        self.assertEqual(len(backend.dispatched()), 1)

    def test_timeout_or_blocker_after_input_never_replays(self):
        for ending in (transition_sample(3, False), transition_sample(3, True, blocked=True)):
            with self.subTest(ending=ending):
                backend = Backend([transition_sample(1, False), transition_sample(2, False), ending])
                backend.timeout_on_pause = True
                with self.assertRaises((TimeoutError, ValueError)):
                    self.perform(backend)
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    self.perform(backend)
                self.assertEqual(len(backend.dispatched()), 1)

    def test_opt_in_validation_preserves_existing_transition_dispatch(self):
        legacy = {'domain': 'se-gameplay', 'action': 'inventory-open'}
        for malformed in (dict(legacy, nativeUi=False, actionId='other'), dict(legacy, nativeUi=True),
                          dict(legacy, actionId='unmarked'), dict(legacy, nativeUi=True, actionId='bad ID')):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                se_gameplay.validate('input.perform', malformed)
        backend = Mock()
        with (patch.object(se_gameplay, '_ready'), patch.object(se_gameplay, '_menus', return_value=({}, False)),
              patch.object(se_gameplay, '_tap', return_value={'legacy': True}) as old_tap,
              patch.object(se_gameplay, '_wait'), patch.object(se_gameplay, '_guard')):
            result = se_gameplay.perform(backend, legacy)
        old_tap.assert_called_once_with(backend, 'Quick Inventory', inventory=False)
        self.assertEqual(result['inputReceipt'], {'legacy': True})
