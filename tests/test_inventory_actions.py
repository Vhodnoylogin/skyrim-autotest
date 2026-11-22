import copy
import unittest
from unittest.mock import patch

from skyrim_autotest import inventory_actions, platform, se_gameplay


APPLE = '0x00064B2E'
POTION = '0x0003EADD'
REQUEST = {'domain': 'se-gameplay', 'action': 'inventory-consume-selected',
           'actionId': 'known-apple', 'itemFormId': APPLE}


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


class Backend:
    def __init__(self, samples, actions=None):
        self.s = self
        self.state = {'id': 'test', 'game': {'pid': 52}, 'ownedWorldGeneration': 2}
        self.calls = []
        self.logs = []
        self.saved = []
        self.samples = iter(samples)
        self.actions = ['tapUi', 'tap'] if actions is None else actions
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
                'keys': [{'scancode': 18, 'engineDevice': 'keyboard'}]}}}
        if args['action'] == 'status':
            return {'contract': se_gameplay.INPUT_CONTRACT, 'ready': True, 'held': []}
        if args['action'] != 'tapUi':
            raise AssertionError('Unexpected mutation')
        if not self.saved or self.saved[-1]['seInventoryActions']['known-apple']['status'] != 'intent':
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
