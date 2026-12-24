"""The terminal comparison brackets a separate typed cache without changing world authority."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import menu_pick_comparison as pick


CELL = '0x00032AE7'
TARGET = '0xFF000842'
OTHER = '0x0402A1C2'
GAME = {'pid': 42, 'birth': 431, 'path': 'SkyrimSE.exe'}
WORLD = {'game': GAME, 'worldGeneration': 1, 'runId': 'r1', 'port': 8920}
INCARNATION = {'sessionId': 'observed-world', 'loadGeneration': 3, 'runtimeHandle': 1112876}
CACHE = {'called': True, 'returnedType': 'ObjectReference', 'returned': {'formId': TARGET}}
SETTLED = {'yaw': 0., 'pitch': 0., 'playerHandle': 1048576, 'position': [1., 2., 3.]}
PINS = {'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64}
FIXTURE = {'status': 'created', 'kind': 'combat', 'runId': WORLD['runId'], 'game': GAME,
           'worldGeneration': 1, 'reference': TARGET, 'base': '0x00013475', 'incarnation': INCARNATION,
           'creationId': 'e' * 32}


def snapshot(sequence, status, form='0x00000000', handle=0):
    raw = {'protocol': 'se-gameplay-aim/1', 'edition': 'se', 'runtimeVersion': '1.7.104.0',
           'units': 'skyrim_engine_units',
           'player': {'formId': '0x00000014', 'baseFormId': '0x00000007', 'runtimeHandle': 1048576, 'cellFormId': CELL},
           'camera': {'origin': [1., 2., 3.], 'forward': [0., 1., 0.], 'right': [1., 0., 0.], 'up': [0., 0., 1.]},
           'target': {'formId': TARGET, 'baseFormId': FIXTURE['base'], 'runtimeHandle': INCARNATION['runtimeHandle'],
                      'cellFormId': CELL, 'center': [0., 75., 3.], 'radius': 40.},
           'crosshair': {'status': status, 'formId': form, 'runtimeHandle': handle},
           'sample': {'requestNonce': f'{sequence:032x}'}}
    return raw, {'sequence': sequence, 'epoch': 2, 'clock': sequence * 10}


class TerminalPickComparisonTests(unittest.TestCase):
    def setUp(self):
        self.session = SimpleNamespace(state={'id': WORLD['runId'], 'port': WORLD['port'], 'game': GAME,
            'ownedWorldGeneration': 1, 'gameplayBootstrap': {'completed': True},
            'initialWorldTransition': {'completed': True, 'afterGame': GAME, 'worldGeneration': 1, 'cursor': 23},
            'configuration': {'se_look': PINS}, 'seLookCapability': {'world': WORLD, 'observer': {'module': 'admitted'}},
            'seGameplayFixtures': {'combat': deepcopy(FIXTURE), 'older': {**deepcopy(FIXTURE), 'status': 'retired'}}})
        self.order = []
        self.backend = self.enterContext(patch.object(pick, 'Backend'))
        self.backend.side_effect = self.bounded_backend
        self.backend.return_value.reference_incarnation.return_value = deepcopy(INCARNATION)
        self.stream = self.enterContext(patch.object(pick, 'Events')).return_value
        self.stream.cursor = 27
        self.stream.read.return_value = []
        self.samples = iter((snapshot(8, 'none'), snapshot(9, 'none')))
        self.read = self.enterContext(patch.object(pick.inspect_extension, 'snapshot', side_effect=self.read_snapshot))
        self.cache = Mock(side_effect=self.read_cache)

    def bounded_backend(self, session, deadline):
        backend = self.backend.return_value
        backend.s, backend.end = session, deadline
        return backend

    def read_snapshot(self, _backend, export, request, game, world_generation, admission):
        self.assertEqual((request, game, world_generation), ({'targetFormId': TARGET}, GAME, 1))
        self.assertEqual(export['providerModule']['sha256'], PINS['observerSha256'])
        self.assertEqual(admission, {'module': 'admitted'})
        self.order.append('pick')
        return next(self.samples)

    def read_cache(self, _call):
        self.order.append('cache')
        return deepcopy(CACHE)

    def compare(self, deadline=None):
        return pick.compare(self.session, WORLD, int(CELL, 16), SETTLED, CACHE,
                            pick.time.monotonic() + 1 if deadline is None else deadline, self.cache)

    def test_native_none_brackets_same_typed_cache_without_advancing_primary_world(self):
        result = self.compare()
        self.assertEqual(result['status'], 'compared')
        self.assertEqual(result['classification'], 'native-none-cache-occupied')
        self.assertEqual(self.order, ['pick', 'cache', 'pick'])
        self.assertEqual(result['typedCache'], CACHE)
        self.assertEqual(result['fixture']['tag'], 'combat')
        self.assertEqual(result['lifecycle'], {'transitionKey': 'initialWorldTransition', 'fromCursor': 23, 'toCursor': 27})
        self.assertEqual(self.session.state['initialWorldTransition']['cursor'], 23)
        self.assertEqual(self.session.state['testExtensionReadCursors']['autotest_se_look']['sequence'], 9)

    def test_agreeing_fixture_and_a_different_live_pick_classify_separately(self):
        for form, handle, expected in (
                (TARGET, INCARNATION['runtimeHandle'], 'engine-and-cache-select-fixture'),
                (OTHER, 123456, 'native-other-cache-occupied')):
            with self.subTest(form=form):
                self.samples = iter((snapshot(8, 'available', form, handle), snapshot(9, 'available', form, handle)))
                self.assertEqual(self.compare()['classification'], expected)

    def test_unstable_pick_unavailable_pick_and_incorrect_current_handle_never_compare(self):
        for events in (
                (snapshot(8, 'none'), snapshot(9, 'available', OTHER, 123456)),
                (snapshot(8, 'unavailable'), snapshot(9, 'unavailable')),
                (snapshot(8, 'available', TARGET, 99), snapshot(9, 'available', TARGET, 99))):
            with self.subTest(events=events):
                self.samples = iter(events)
                result = self.compare()
                self.assertEqual(result['status'], 'unavailable')
                self.assertNotIn('classification', result)

    def test_wrong_view_and_world_transition_refuse(self):
        wrong, cursor = snapshot(8, 'none')
        wrong['camera']['origin'] = [23., 2., 3.]
        self.samples = iter(((wrong, cursor),))
        self.assertEqual(self.compare()['status'], 'unavailable')
        self.cache.assert_not_called()
        self.samples = iter((snapshot(9, 'none'), snapshot(10, 'none')))
        self.stream.read.return_value = [{'topic': 'lifecycle', 'data': {'event': 'preLoadGame'}}]
        self.assertEqual(self.compare()['status'], 'unavailable')
        self.assertNotIn('worldInvalidated', self.session.state['initialWorldTransition'])

    def test_reused_fixture_or_deadline_stops_before_read_and_does_not_extend_grace(self):
        deadline = pick.time.monotonic() + 1
        self.backend.return_value.reference_incarnation.return_value = {**INCARNATION, 'runtimeHandle': 9}
        self.assertEqual(self.compare(deadline)['status'], 'unavailable')
        self.read.assert_not_called()
        self.backend.assert_called_once_with(self.session, deadline)
        self.backend.return_value.reference_incarnation.side_effect = TimeoutError('diagnostic request expired')
        self.assertEqual(self.compare(deadline)['errorType'], 'TimeoutError')
        self.cache.assert_not_called()

    def test_absent_or_ambiguous_fixture_cannot_bind_from_a_dynamic_form_alone(self):
        for known in ({}, {'combat': deepcopy(FIXTURE), 'duplicate': deepcopy(FIXTURE)}):
            with self.subTest(known=known):
                self.session.state['seGameplayFixtures'] = known
                self.assertEqual(self.compare()['status'], 'not-applicable')
        self.read.assert_not_called()
        self.cache.assert_not_called()


if __name__ == '__main__':
    unittest.main()
