"""The one shutdown MoveTo requires an owned fixture and observed earlier floor."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import se_fixture_retirement as retire


GAME = {'pid': 40936, 'birth': 134408762081344995, 'path': 'SkyrimSE.exe'}
WORLD = {'game': GAME, 'worldGeneration': 1, 'runId': 'test-se', 'port': 8920}
CELL = '0x00032AE7'
REFERENCE = '0xFF000897'
INCARNATION = {'sessionId': 'owned-world', 'loadGeneration': 1, 'runtimeHandle': 1112867}
ACTOR = {'tag': 'cycle-target', 'reference': REFERENCE, 'base': '0x00013475',
         'creationId': 'a' * 32, 'incarnation': INCARNATION}
PLAYER = [-2203.72290, 1535.99548, 6976.43262]
ORIGIN = [-2203.72266, 1535.99561, 7096.93262]
ACTOR_BEFORE = [-2142.745640, 1513.483847, 6976.432617]
FLOOR = [-2457.31933594, 1535.99987793, 6976.44775391]
VIEW = {'playerPosition': PLAYER, 'playerHandle': 1048576}
CACHE = {'called': True, 'returnedType': 'ObjectReference', 'returned': {'formId': REFERENCE}}
SAMPLE = {'player': '0x00000014', 'base': '0x00000007', 'handle': VIEW['playerHandle'], 'cell': CELL,
          'worldspace': '0x00000000', 'position': FLOOR, 'swimming': False,
          'epoch': 1, 'sequence': 3, 'nonce': '6' * 32}
NATIVE_AFTER = {'camera': {'origin': ORIGIN, 'forward': [0.897441685, -0.320350647, -0.303272605]},
                'target': {'center': [-2139.32031, 1513.66956, 7036.08496], 'radius': 80.99858}}
COMPARISON = {'status': 'compared', 'classification': 'engine-and-cache-select-fixture',
              'fixture': ACTOR, 'nativeAfter': NATIVE_AFTER, 'typedCache': CACHE}


class FixtureRetirementTests(unittest.TestCase):
    def setUp(self):
        row = {key: value for key, value in ACTOR.items() if key != 'tag'}
        row.update(status='created', kind='combat', baseType='NPC_', steps={'PlaceAtMe': 'returned'},
                   game=GAME, worldGeneration=1, runId=WORLD['runId'])
        motion = {'world': WORLD, 'actionId': 'cycle-forward', 'evidenceVersion': 1, 'baseline': {'epoch': 1},
                  'status': 'completed', 'keyboardNeutral': True, 'heldSamples': [SAMPLE]}
        self.state = deepcopy({'seGameplayFixtures': {ACTOR['tag']: row},
                               'seMotionAttempts': {'cycle-forward': motion}})
        self.order = []
        self.backend = SimpleNamespace(
            s=SimpleNamespace(state=self.state, save=Mock()), end=145.,
            remaining=Mock(return_value=8.), call=Mock(), pause=Mock(side_effect=lambda seconds: self.order.append(seconds)),
            reference_incarnation=Mock(return_value=INCARNATION))
        self.motion = self.state['seMotionAttempts']['cycle-forward']
        self.observe = Mock(return_value=VIEW)
        self.read_cache = Mock(return_value=CACHE)
        self.confirm = self.enterContext(patch.object(retire.menu_pick_comparison, 'compare', return_value=COMPARISON))
        self.metadata = self.enterContext(patch.object(retire, '_metadata', return_value={'native': True}))
        self.keyboard = self.enterContext(patch.object(retire.se_gameplay, '_require_neutral_keyboard'))
        positions = [ACTOR_BEFORE, ACTOR_BEFORE, FLOOR, FLOOR]
        self.refs = self.enterContext(patch.object(retire.se_gameplay, '_ref', side_effect=self.actors(positions)))
        self.dispatch = Mock(return_value={'called': True, 'returnedType': 'None', 'returned': None})
        self.receipt = {}

    def actors(self, positions, *, cell=CELL):
        for point in positions:
            yield {'formType': 'ACHR', 'actor': {'loaded3D': True}, 'base': {'formId': ACTOR['base']},
                   'cell': {'formId': cell}, 'position': point}

    def mutate(self, stage, tool, wire, *, action_call, guard):
        self.assertEqual((stage, tool, action_call), ('crosshairFixtureMove', 'papyrus', self.backend.call))
        guard()
        self.order.append('dispatch')
        return self.dispatch(wire)

    def run_relocation(self, comparison=COMPARISON):
        retire.relocate(self.backend, WORLD, int(CELL, 16), VIEW, comparison, self.receipt,
                        self.observe, self.read_cache, self.mutate)

    def test_one_guarded_move_uses_live_walk_point_then_verifies_placement(self):
        self.run_relocation()
        self.metadata.assert_called_once_with(self.backend, retire.MOVE)
        self.confirm.assert_called_once_with(self.backend.s, WORLD, int(CELL, 16), VIEW, CACHE,
                                             self.backend.end, self.read_cache)
        self.assertEqual(self.order, ['dispatch', .2])
        self.dispatch.assert_called_once()
        wire, = self.dispatch.call_args.args
        self.assertEqual(wire['self'], {'form': REFERENCE})
        self.assertEqual(wire['args'][0], {'form': '0x00000014'})
        offsets = wire['args'][1:4]
        self.assertEqual([p + offset for p, offset in zip(PLAYER, offsets)], FLOOR)
        self.assertIs(wire['args'][-1], False)
        result = self.receipt['fixtureRelocation']
        self.assertEqual(result['status'], 'observed')
        self.assertEqual([row['position'] for row in result['observations']], [FLOOR, FLOOR])
        self.assertGreater(result['destination']['rearClearanceGameUnits'], 120.)
        with self.assertRaisesRegex(ValueError, 'No unique'):
            self.run_relocation()
        self.dispatch.assert_called_once()

    def test_unowned_form_or_current_incarnation_drift_refuses_before_dispatch(self):
        self.state['seGameplayFixtures'][ACTOR['tag']]['steps']['PlaceAtMe'] = 'intent'
        with self.assertRaisesRegex(ValueError, 'original disposable'):
            self.run_relocation()
        self.state['seGameplayFixtures'][ACTOR['tag']]['steps']['PlaceAtMe'] = 'returned'
        self.backend.reference_incarnation.return_value = {**INCARNATION, 'runtimeHandle': 1112864}
        with self.assertRaisesRegex(ValueError, 'incarnation changed'):
            self.run_relocation()
        self.dispatch.assert_not_called()

    def test_requires_a_current_rear_interior_floor_sample(self):
        for overrides in ({'cell': '0x00032AE8'}, {'worldspace': '0x0000003C'},
                          {'handle': 3}, {'position': [-1960., 1536., 6976.44]},
                          {'position': [-2457., 1536., 6990.]}):
            with self.subTest(overrides=overrides):
                self.refs.side_effect = self.actors([ACTOR_BEFORE])
                self.motion['heldSamples'] = [{**SAMPLE, **overrides}]
                with self.assertRaisesRegex(ValueError, 'same-floor position'):
                    self.run_relocation()
        self.dispatch.assert_not_called()

    def test_rebound_to_different_cache_before_dispatch_does_not_move(self):
        self.confirm.return_value = {'status': 'compared', 'classification': 'native-other-cache-occupied'}
        with self.assertRaisesRegex(ValueError, 'selection|selected camera'):
            self.run_relocation()
        self.dispatch.assert_not_called()

    def test_move_timeout_does_not_read_or_replay_and_retains_prepared_scope(self):
        self.dispatch.side_effect = TimeoutError('uncertain')
        with self.assertRaisesRegex(TimeoutError, 'uncertain'):
            self.run_relocation()
        self.assertEqual(self.refs.call_count, 2)
        self.assertEqual(self.receipt['fixtureRelocation']['observations'], [])
        with self.assertRaisesRegex(ValueError, 'No unique'):
            self.run_relocation()
        self.dispatch.assert_called_once()

    def test_ack_without_actual_placement_refuses_and_does_not_repeat(self):
        self.refs.side_effect = self.actors([ACTOR_BEFORE] * 3)
        with self.assertRaisesRegex(ValueError, 'did not settle'):
            self.run_relocation()
        self.dispatch.assert_called_once()
        self.assertEqual(self.receipt['fixtureRelocation']['status'], 'prepared')


if __name__ == '__main__':
    unittest.main()
