import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import editions, se_motion
from skyrim_autotest.se_gameplay import INPUT_CONTRACT


PINS = {'devbenchSha256': 'a' * 64, 'locomotionSha256': 'b' * 64}
REQUEST = {'domain': 'se-gameplay', 'action': 'move-hold', 'actionId': 'forward-test',
           'direction': 'forward', 'durationSeconds': 4, 'locomotion': 'not-swimming',
           'minimumTravelGameUnits': 5}
DOWNS = {'action': 'down', 'key': 17, 'owner': 'owned-motion', 'maxHoldMs': 14_000}
WORLD = {'runId': 'test-run', 'game': {'pid': 42, 'birth': 1234}, 'worldGeneration': 1, 'port': 9000}


class MotionPlanTests(unittest.TestCase):
    def setUp(self):
        self.scenario = {'steps': [{'tool': 'platform', 'timeout': 30, 'args': {
            'operation': 'input.perform', 'request': copy.deepcopy(REQUEST)}}]}
        self.config = {'game_edition': 'se', 'se_motion': PINS}

    def test_se_preflight_accepts_only_the_pinned_planned_step(self):
        editions.validate_scenario(self.config, self.scenario, 'none', 'devbench')
        with self.assertRaisesRegex(ValueError, 'SHA-256 pins'):
            editions.validate_scenario({'game_edition': 'se'}, self.scenario, 'none', 'devbench')
        with self.assertRaisesRegex(ValueError, 'standard Skyrim SE'):
            editions.validate_scenario({'game_edition': 'vr'}, self.scenario, 'file', 'driver')

    def test_fail_fast_on_insufficient_time_duplicate_or_post_step(self):
        step = self.scenario['steps'][0]
        with self.assertRaisesRegex(ValueError, 'reserve'):
            se_motion.planned({'steps': [{**step, 'timeout': 20}]}, self.config)
        with self.assertRaisesRegex(ValueError, 'unique actionId'):
            se_motion.planned({'steps': [step, dict(step)]}, self.config)
        with self.assertRaisesRegex(ValueError, 'standard Skyrim SE'):
            se_motion.planned({'postSteps': [step]}, self.config)

    def test_optional_sampling_minimum_must_fit_requested_hold(self):
        se_motion.validate_request({**REQUEST, 'minimumSampledMovementSeconds': 2.5})
        for invalid in (True, 0, 4.01, float('inf')):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'Minimum sampled movement'):
                se_motion.validate_request({**REQUEST, 'minimumSampledMovementSeconds': invalid})


class SampledMovementTests(unittest.TestCase):
    def test_visible_motion_then_stall_and_gap_do_not_add_to_movement(self):
        def measurement(seconds, x, moving=True):
            stamp = se_motion.hold_duration_ns(seconds)
            return {'producerNs': stamp, 'position': [x, 0, 0], 'moving': moving,
                    'hostRequestedNs': stamp + 40_000_000, 'hostReceivedNs': stamp + 49_000_000}

        held = [measurement(.15, 0), measurement(.65, 10), measurement(1.15, 20),
                measurement(1.65, 20), measurement(2.15, 20, False),
                measurement(3.15, 20, False), measurement(39, 20, False)]
        coverage = se_motion.sampled_movement({'heldSamples': held, 'downAcknowledgedHostNs': 0,
                                               'upIntentHostNs': 40_000_000_000})
        self.assertEqual(se_motion._movement(held, 20)['distanceGameUnits'], 20)
        self.assertEqual(coverage['acknowledgementToReleaseRequestNs'], 40_000_000_000)
        self.assertEqual(coverage['sampledMovementNs'], 1_000_000_000)
        self.assertEqual(coverage['intervalCounts'], {'moving': 2, 'stationary': 2, 'stalled': 1, 'cadenceGap': 1})
        self.assertGreater(coverage['maximumProducerGapNs'], 35_000_000_000)
        self.assertFalse(coverage['continuousMovementProven'])

    def test_neutral_stillness_requires_two_nearby_samples(self):
        before = {'producerNs': 12, 'moving': False, 'position': [0, 0, 0]}
        self.assertTrue(se_motion.settled_pair(before, {**before, 'producerNs': 500_000_012}))
        self.assertFalse(se_motion.settled_pair(before, {**before, 'producerNs': 1_500_000_013}))


class MotionReadinessTests(unittest.TestCase):
    def setUp(self):
        self.image = {'sha256': PINS['devbenchSha256']}
        self.state = {'configuration': {'game_edition': 'se', 'se_motion': PINS},
                      'activeSemanticCommandId': 'registered-step',
                      'seMotionCapability': {'world': WORLD, 'devbenchModule': self.image}}
        self.backend = SimpleNamespace(s=SimpleNamespace(state=self.state))
        self.enterContext(patch.object(se_motion, '_world', return_value=WORLD))
        self.enterContext(patch.object(se_motion.inspect_extension, '_module', return_value=self.image))
        self.enterContext(patch.object(se_motion, '_ready', return_value=({}, False)))
        self.dispatch = self.enterContext(patch.object(se_motion, '_hold', Mock()))

    def test_disabled_movement_is_refused_before_dispatch(self):
        with patch.object(se_motion, '_pap', return_value=False) as read:
            with self.assertRaisesRegex(ValueError, 'controls are currently disabled'):
                se_motion.perform(self.backend, REQUEST)
        read.assert_called_once_with(self.backend, 'Game', 'IsMovementControlsEnabled', [], 'bool')
        self.dispatch.assert_not_called()

    def test_old_action_id_or_unresolved_key_cannot_replay(self):
        for action, status in ((REQUEST['actionId'], 'released'), ('different-action', 'uncertain')):
            with self.subTest(action=action, status=status):
                self.state['seMotionAttempts'] = {action: {'status': status}}
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    se_motion.perform(self.backend, REQUEST)
        self.dispatch.assert_not_called()


class Keyboard:
    def __init__(self):
        self.now = 10.
        self.calls = []
        self.held = False
        self.lose_down = False
        self.pending_up = False
        self.status_generation = 53
        self.world = WORLD

    def monotonic(self):
        return self.now

    def monotonic_ns(self):
        return round(self.now * 1_000_000_000)

    def log(self, *args, **kwargs):
        pass

    def input(self, args):
        action = args['action']
        self.calls.append((self.now, dict(args)))
        reply = {'contract': INPUT_CONTRACT, 'device': 'keyboard'}
        if action == 'status':
            return {**reply, 'ready': True, 'held': [
                {'owner': DOWNS['owner'], 'scancode': DOWNS['key'], 'generation': self.status_generation,
                 'remainingMs': 5000}
            ] if self.held else []}
        if action == 'down':
            self.held = True
            if self.lose_down:
                raise TimeoutError('lost down acknowledgement')
        pending = action == 'up' and self.pending_up
        released = action == 'up' and not pending
        if released:
            self.held = False
        return {**reply, 'action': action, 'owner': DOWNS['owner'], 'scancode': DOWNS['key'],
                'generation': 53, 'pending': pending, 'released': released, 'accepted': True,
                'frame': -1 if pending else 41}


class TimedBackend:
    def __init__(self, session, deadline):
        self.s, self.end = session, deadline

    def remaining(self):
        if self.s.now >= self.end:
            raise TimeoutError('backend deadline')
        return self.end - self.s.now

    def call(self, tool, args):
        if tool != 'input':
            raise AssertionError(tool)
        self.remaining()
        self.s.now += .01
        return self.s.input(args)

    def pause(self, seconds):
        if seconds >= self.remaining():
            raise TimeoutError('backend pause deadline')
        self.s.now += seconds


class MotionLeaseTests(unittest.TestCase):
    def setUp(self):
        self.device = Keyboard()
        self.record = {'actionId': 'test', 'heldSamples': []}
        self.backend = TimedBackend(self.device, 38.)
        self.enterContext(patch.object(se_motion, 'PlatformClient', TimedBackend))
        self.enterContext(patch.object(se_motion, 'time', self.device))
        self.enterContext(patch.object(se_motion, '_world', lambda backend: self.device.world))

    def _hold(self, observe=None):
        def save(status, **fields):
            self.record.update(status=status, **fields)

        def sample(backend):
            backend.pause(.02)
            n = len(self.record['heldSamples'])
            return {'producerNs': self.device.monotonic_ns(), 'position': [n * 3, 0, 0], 'moving': True}

        return se_motion._hold(self.backend, WORLD, DOWNS, 4, observe or sample, self.record, save)

    def _mutations(self):
        return [args for _, args in self.device.calls if args['action'] in ('up', 'down')]

    def test_every_sample_is_bracketed_and_release_is_generation_fenced(self):
        self._hold()
        self.assertEqual([DOWNS, {'action': 'up', 'key': 17, 'owner': 'owned-motion',
                                  'expectedGeneration': 53}], self._mutations())
        self.assertEqual('released', self.record['status'])
        self.assertTrue(self.record['keyboardNeutral'])
        self.assertGreaterEqual(len(self.record['heldSamples']), 3)
        for row in self.record['heldSamples']:
            self.assertLess(self.record['downAcknowledgedHostNs'], row['hostRequestedNs'])
            self.assertLess(row['hostReceivedNs'], self.record['upIntentHostNs'])
            self.assertEqual(53, row['leaseGeneration'])
            for side in ('Before', 'After'):
                raw = row[f'lease{side}Status']
                self.assertTrue(raw['ready'])
                self.assertEqual(53, raw['held'][0]['generation'])
                self.assertEqual(row[f'lease{side}RemainingMs'], raw['held'][0]['remainingMs'])
        self.assertEqual([], self.record['releaseKeyboardStatus']['held'])
        up_at = next(at for at, args in self.device.calls if args['action'] == 'up')
        self.assertAlmostEqual(up_at, 14.02)

    def test_lost_down_ack_uses_exact_live_lease_for_cleanup_and_never_retries(self):
        self.device.lose_down = True
        with self.assertRaisesRegex(TimeoutError, 'lost down'):
            self._hold()
        self.assertEqual([('down', None), ('up', 53)],
                         [(args['action'], args.get('expectedGeneration')) for args in self._mutations()])
        self.assertEqual('released', self.record['status'])
        self.assertFalse(self.record['heldSamples'])

    def test_replaced_lease_after_sample_does_not_count_as_observation(self):
        def moved_to_different_generation(backend):
            self.device.status_generation = 54
            return {}

        with self.assertRaisesRegex(ValueError, 'exact owner, key and generation'):
            self._hold(moved_to_different_generation)
        self.assertFalse(self.record['heldSamples'])
        self.assertEqual(53, self._mutations()[-1]['expectedGeneration'])
        partial = self.record['incompleteSample']
        self.assertEqual(53, partial['leaseBeforeStatus']['held'][0]['generation'])
        self.assertEqual(54, partial['leaseAfterStatus']['held'][0]['generation'])
        self.assertEqual('released', self.record['status'])

    def test_native_remaining_time_cannot_increase_within_one_sample(self):
        original = self.device.input

        def reported(args):
            raw = original(args)
            if args['action'] == 'status' and raw['held'] and self.record['incompleteSample'].get('observation') is not None:
                raw['held'][0]['remainingMs'] += 1
            return raw

        self.device.input = reported
        with self.assertRaisesRegex(ValueError, 'lease grew'):
            self._hold()
        self.assertEqual([], self.record['heldSamples'])
        self.assertEqual('released', self.record['status'])

    def test_pending_release_does_not_prove_release(self):
        self.device.pending_up = True
        with self.assertRaisesRegex(ValueError, 'up did not confirm'):
            self._hold()
        self.assertEqual('uncertain', self.record['status'])
        self.assertEqual(['down', 'up'], [request['action'] for request in self._mutations()])

    def test_lease_cannot_grow_between_individually_valid_brackets(self):
        original = self.device.input

        def reported(args):
            raw = original(args)
            if args['action'] == 'status' and raw['held'] and self.record['heldSamples']:
                raw['held'][0]['remainingMs'] += 1
            return raw

        self.device.input = reported
        with self.assertRaisesRegex(ValueError, 'lease grew'):
            self._hold()
        self.assertEqual(1, len(self.record['heldSamples']))
        self.assertEqual(5001, self.record['incompleteSample']['leaseAfterStatus']['held'][0]['remainingMs'])
        self.assertEqual(['down', 'up'], [request['action'] for request in self._mutations()])
        self.assertTrue(self.record['keyboardNeutral'])

    def test_world_replacement_prevents_release_into_later_world(self):
        def replaced(backend):
            self.device.world = {**WORLD, 'worldGeneration': 2}
            raise ValueError('native epoch changed')

        with self.assertRaisesRegex(ValueError, 'native epoch changed'):
            self._hold(replaced)
        self.assertEqual('uncertain', self.record['status'])
        self.assertEqual([DOWNS], self._mutations())
        self.assertIn('different world', self.record['releaseError']['reason'])
