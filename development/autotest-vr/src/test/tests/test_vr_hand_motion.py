"""Exercise a bounded VR tracked-set sequence through the normal platform route."""

import copy
import math
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from skyrim_autotest import editions, hardware, runner
from skyrim_autotest.readiness_state import OFFICIAL_MENU_CONTRACT


GAME = {'pid': 9237, 'birth': 22}
CONTRACT = {'name': 'devbench.input.vrTrackedSet', 'version': {'major': 1, 'minor': 1}}
CONTROL_TOKEN = 'c' * 32
ACTION = {'operation': 'controller.perform', 'request': {
    'action': 'move-vive-hand', 'hand': 'left', 'offsetMetres': [0.15, -0.05, 0.1], 'durationMs': 300,
}}
SCENARIO = {'schemaVersion': 1, 'name': 'Bounded hand motion', 'cell': 'RealmLorkhan', 'steps': [
    {'name': 'Move one virtual controller and return to the neutral pose', 'tool': 'platform', 'args': ACTION,
     'assert': [{'path': 'controllerMotion.completed', 'equals': True}]},
]}


class VrHandMotionTests(unittest.TestCase):
    def setUp(self):
        session = runner.Session.__new__(runner.Session)
        self.session = session
        session.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        session.state = {
            'id': 'hand-motion-fixture', 'game': GAME.copy(), 'port': 9876, 'ownedWorldGeneration': 1,
            'gameplayBootstrap': {'completed': True}, 'configuration': {'game_edition': 'vr'},
            'driverBackend': 'file', 'inputBackend': 'driver', 'checks': [], 'hardwareOwner': 'a' * 32,
            'initialWorldTransition': {'completed': True, 'afterGame': GAME.copy(), 'worldGeneration': 1, 'cursor': 3},
            'hardwareFrame': dict(hardware.neutral(), _owner='a' * 32, _command='b' * 32),
        }
        session.heartbeat_failed = threading.Event()
        session.save, session.log, session.phase = Mock(), Mock(), Mock()
        session.driver_tool = self.driver
        self.clock = 100.0
        self.mode = 'normal'
        self.playback = None
        self.stopped = False
        self.driver_calls = []
        self.input_calls = []
        self.observations = []
        self.playback_reads = 0
        self.enterContext(patch('skyrim_autotest.runner.native.alive', return_value=True))
        self.focus = self.enterContext(patch('skyrim_autotest.native.focus_owned', return_value={'focused': True}))
        self.enterContext(patch('skyrim_autotest.transport.request', side_effect=self.http_request))
        self.enterContext(patch('skyrim_autotest.owned_saves.Events.read', autospec=True, return_value=[]))
        self.enterContext(patch('skyrim_autotest.hardware.tick_ms', side_effect=self.tick))
        self.enterContext(patch('time.monotonic', side_effect=lambda: self.clock))
        self.enterContext(patch('time.sleep', side_effect=self.advance))

    def advance(self, seconds):
        self.clock += seconds

    def tick(self):
        return round(self.clock * 1000)

    def driver(self, args, *, deadline=None):
        self.driver_calls.append(copy.deepcopy(args))
        self.assertEqual(args, {'action': 'status'})
        frame = self.session.state['hardwareFrame']
        return {'publication': {'version': 2, 'owner': frame['_owner'], 'command': frame['_command'],
                                'sequence': 1, 'publishedTickMs': self.tick(), 'expiresTickMs': self.tick() + 2000},
                'acknowledgedByDriver': True, 'gameConsumptionProven': False, 'protocolVersion': 2,
                'command': frame['_command'], 'sequence': 1, 'rolesUpdated': 7, 'errorRoles': 0,
                'expired': False, 'acknowledgedTickMs': self.tick(), 'driverInstance': '55-8',
                'controlsNeutral': not hardware.active(frame)}

    def dispatch(self, args=ACTION, timeout=10):
        return self.session.tool('platform', args, deadline=time.monotonic() + timeout)

    def calls(self, action):
        return [row for row in self.input_calls if row['action'] == action]

    def http_request(self, port, route, args=None, **kwargs):
        self.assertEqual(port, 9876)
        if route == 'api/health':
            return {'pid': GAME['pid']}
        if route == 'api/tool/inspect':
            self.assertEqual(args, {'kind': 'scene'})
            return {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan', 'formId': '0x00032AE7'}}
        if route == 'api/tool/menu':
            return {'openMenus': ['HUD Menu'], 'blockedBy': [], 'messageBoxOpen': False,
                    'menuObservationContract': OFFICIAL_MENU_CONTRACT}
        self.assertEqual(route, 'api/tool/input')
        self.assertEqual(args['device'], 'vrTrackedSet')
        self.input_calls.append(copy.deepcopy(args))
        action = args['action']
        if action == 'status':
            return self.status()
        if action == 'observe':
            return self.observe()
        if action == 'sequence':
            return self.sequence(args)
        self.assertEqual(action, 'stop')
        self.assertEqual(args['owner'], self.playback['owner'])
        self.assertEqual(args['controlToken'], CONTROL_TOKEN)
        self.assertIsNot(args.get('all'), True)
        self.stopped = True
        return {**self.status(), 'action': 'stop', 'stopped': True}

    def observe(self):
        # Native `observe` directly samples OpenVR, outside the playback hook.
        baseline = self.session.state['hardwareFrame']
        frame = {'originCode': baseline['originCode'], 'seq': 1, 'tMs': 0}
        for index, role in enumerate(('hmd', 'left', 'right')):
            row = {'index': index, 'available': True, 'connected': True, 'valid': True, 'trackingResult': 200,
                   'matrix': baseline[role]['matrix'].copy(), 'velocity': [0.0] * 3, 'angularVelocity': [0.0] * 3}
            if role != 'hmd':
                row['controller'] = dict(copy.deepcopy(baseline[role]['controller']), packetNumber=3)
            frame[role] = row
        if self.mode == 'changed-neutral' and self.playback:
            frame['left']['matrix'][3] += 0.2
        if self.mode == 'active-baseline':
            frame['left']['controller']['pressed'] = 1 << 2
        if self.mode == 'malformed-pose':
            frame['left']['matrix'][3] = math.nan
        self.observations.append(frame)
        return {'contract': CONTRACT, 'device': 'vrTrackedSet', 'action': 'observe', 'source': 'physical_openvr',
                'frame': copy.deepcopy(frame)}

    def sequence(self, args):
        self.assertIsNone(self.playback)
        self.assertTrue(args['owner'].startswith('autotest-hand-'))
        if self.mode == 'lost-start-before-dispatch':
            raise TimeoutError('Modeled loss before the sequence reached DevBench')
        duration = args['frames'][-1]['tMs'] + args.get('tailMs', 0)
        self.playback = {'owner': args['owner'], 'frameCount': len(args['frames']), 'started': self.clock,
                         'durationMs': duration, 'frames': copy.deepcopy(args['frames'])}
        if self.mode in ('lost-start-ack', 'lost-start-foreign-terminal'):
            raise TimeoutError('Modeled loss of the sequence POST response')
        return {'contract': CONTRACT, 'device': 'vrTrackedSet', 'action': 'sequence', 'queued': True,
                'owner': args['owner'], 'controlToken': CONTROL_TOKEN, 'generation': 8,
                'frameCount': self.playback['frameCount'], 'durationMs': duration, 'surviveLifecycle': False}

    def status(self):
        status = {'contract': CONTRACT, 'device': 'vrTrackedSet', 'ready': True, 'active': False,
                  'starting': False, 'restoring': False, 'restorationAttemptActive': False, 'generation': 7}
        if self.playback is None:
            if self.mode == 'foreign-busy':
                status.update(active=True, owner='foreign-owner')
            if self.mode == 'old-contract':
                status['contract'] = {**CONTRACT, 'version': {'major': 1, 'minor': 0}}
            if self.mode == 'malformed-major':
                status['contract'] = {**CONTRACT, 'version': {'major': True, 'minor': 1}}
            return status
        self.playback_reads += 1
        if self.mode == 'lost-status' and self.playback_reads == 1:
            raise TimeoutError('Modeled loss of one owned status response')
        status['generation'] = 8
        playback = self.playback
        elapsed = max(0, round((self.clock - playback['started']) * 1000))
        if not self.stopped and elapsed < playback['durationMs']:
            frame_index = max(index for index, frame in enumerate(playback['frames']) if frame['tMs'] <= elapsed)
            current = playback['frames'][frame_index]
            owner = 'foreign-owner' if self.mode == 'foreign-active' else playback['owner']
            status.update(active=True, owner=owner, surviveLifecycle=False, frameIndex=frame_index,
                          frameCount=playback['frameCount'], elapsedMs=elapsed, durationMs=playback['durationMs'],
                          current={key: current[key] for key in ('tMs', 'seq', 'originCode')})
        else:
            owner = 'foreign-owner' if self.mode == 'lost-start-foreign-terminal' else playback['owner']
            status['lastCompletion'] = {'owner': owner, 'generation': 8, 'completed': not self.stopped,
                                        'reason': 'request' if self.stopped else 'complete',
                                        'controllerIndicesRestored': True, 'frameCount': playback['frameCount']}
        return status

    def test_declared_scenario_accepts_only_the_virtual_driver(self):
        editions.validate_scenario({'game_edition': 'vr'}, SCENARIO, 'file', 'driver')
        for edition, backend, input_backend in (('se', 'file', 'driver'), ('vr', 'hardware', 'driver'),
                                               ('vr', 'file', 'devbench')):
            with self.subTest(edition=edition, backend=backend, input_backend=input_backend):
                with self.assertRaises(ValueError):
                    editions.validate_scenario({'game_edition': edition}, SCENARIO, backend, input_backend)

    def test_invalid_offsets_and_durations_never_reach_native_input(self):
        for key, value in (('offsetMetres', [0, 0, 0]), ('offsetMetres', [0.32, 0.32, 0]),
                           ('offsetMetres', [False, 0.2, 0]), ('offsetMetres', [math.inf, 0, 0]),
                           ('durationMs', True), ('durationMs', 150.0), ('durationMs', 149), ('durationMs', 1201)):
            with self.subTest(key=key, value=value):
                args = copy.deepcopy(ACTION)
                args['request'][key] = value
                with self.assertRaises(ValueError):
                    self.dispatch(args)
        self.assertEqual(len(self.input_calls), 0)

    def test_background_motion_requires_one_complete_return_in_the_owned_driver(self):
        self.session.state['configuration']['allow_background_physical_vr'] = True
        self.focus.return_value = {'focused': False, 'requested': False}
        self.assertTrue(self.dispatch()['controllerMotion']['completed'])
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(self.observations[0], self.observations[-1])
        self.assertFalse(self.focus.call_args.kwargs['activate'])

    def test_one_owned_neutral_excursion_with_valid_terminal(self):
        motion = self.dispatch()['controllerMotion']
        self.assertTrue(motion['completed'])
        self.assertEqual(motion['hand'], 'left')
        self.assertEqual(motion['durationMs'], ACTION['request']['durationMs'] + 200 + 1200 + 100)
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(len(self.calls('stop')), 0)
        self.assertGreaterEqual(len(self.observations), 2)
        self.assertEqual(self.observations[0], self.observations[-1])
        sequence = self.calls('sequence')[0]
        self.assertEqual(motion['terminal']['owner'], sequence['owner'])
        self.assertEqual(motion['terminal']['generation'], 8)
        self.assertTrue(motion['terminal']['controllerIndicesRestored'])
        frames = sequence['frames']
        first, last = frames[0], frames[-1]
        translation = (3, 7, 11)
        self.assertEqual(first['tMs'], 0)
        self.assertEqual(len(frames), motion['terminal']['frameCount'])
        self.assertEqual(first['left']['matrix'], last['left']['matrix'])
        self.assertEqual(sequence['tailMs'], 100)
        gaps = []
        for lhs, rhs in zip(frames, frames[1:]):
            self.assertGreater(rhs['tMs'], lhs['tMs'])
            self.assertGreater(rhs['seq'], lhs['seq'])
            if rhs['tMs'] - lhs['tMs'] > 25:
                gaps.append((lhs['tMs'], rhs['tMs']))
        self.assertEqual(gaps, [(ACTION['request']['durationMs'], ACTION['request']['durationMs'] + 200)])
        for frame in frames:
            self.assertEqual(frame['originCode'], first['originCode'])
            for role in ('hmd', 'right'):
                self.assertEqual(frame[role]['matrix'], first[role]['matrix'])
            for role in ('left', 'right'):
                c = frame[role]['controller']
                self.assertEqual((c['pressed'], c['touched'], c['axes']), (0, 0, [[0, 0]] * 5))
        peak = next(frame for frame in frames if frame['tMs'] == ACTION['request']['durationMs'])
        for index, change in zip(translation, ACTION['request']['offsetMetres']):
            self.assertAlmostEqual(peak['left']['matrix'][index] - first['left']['matrix'][index], change)
        self.assertEqual(last['tMs'] - peak['tMs'], 200 + 1200)

    def test_bad_or_busy_baseline_refuses_before_any_mutation(self):
        for mode in ('foreign-busy', 'old-contract', 'malformed-major', 'active-baseline', 'malformed-pose'):
            with self.subTest(mode=mode):
                self.mode = mode
                with self.assertRaises((ValueError, runner.Blocked)):
                    self.dispatch()
        self.assertEqual(len(self.calls('sequence')), 0)
        self.assertEqual(len(self.calls('stop')), 0)

    def test_deadline_reserves_the_full_bounded_return_and_cleanup(self):
        with self.assertRaisesRegex(TimeoutError, 'does not fit before reserved cleanup'):
            self.dispatch(timeout=9.7)
        self.assertEqual(len(self.calls('sequence')), 0)
        self.assertEqual(len(self.calls('stop')), 0)

    def test_known_token_cancels_only_the_same_generation_on_read_error(self):
        self.mode = 'lost-status'
        with self.assertRaises((TimeoutError, ValueError, runner.Blocked)):
            self.dispatch()
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(len(self.calls('stop')), 1)
        self.assertTrue(self.stopped)

    def test_lost_start_ack_observes_own_terminal_without_retry_or_stop(self):
        self.mode = 'lost-start-ack'
        with self.assertRaisesRegex(TimeoutError, 'loss of the sequence POST response'):
            self.dispatch()
        settlements = [row.kwargs['terminal'] for row in self.session.log.call_args_list
                       if row.args[0] == 'vr-motion-settled-after-error']
        self.assertEqual(len(settlements), 1)
        self.assertTrue(settlements[0]['controllerIndicesRestored'])
        self.assertEqual(settlements[0]['owner'], self.playback['owner'])
        self.assertGreater(self.playback_reads, 1)
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(len(self.calls('stop')), 0)

    def test_lost_start_ack_cannot_use_another_owners_terminal(self):
        self.mode = 'lost-start-foreign-terminal'
        with self.assertRaises((TimeoutError, ValueError, runner.Blocked)):
            self.dispatch()
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(len(self.calls('stop')), 0)

    def test_lost_start_without_a_native_generation_remains_unverified(self):
        self.mode = 'lost-start-before-dispatch'
        with self.assertRaisesRegex(TimeoutError, 'before the sequence reached DevBench'):
            self.dispatch()
        labels = [row.args[0] for row in self.session.log.call_args_list]
        self.assertIn('vr-motion-cleanup-unverified', labels)
        self.assertNotIn('vr-motion-settled-after-error', labels)
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(len(self.calls('stop')), 0)

    def test_known_token_never_cancels_a_foreign_active_owner(self):
        self.mode = 'foreign-active'
        with self.assertRaisesRegex(ValueError, 'generation or owner changed'):
            self.dispatch()
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(len(self.calls('stop')), 0)

    def test_unrestored_neutral_pose_is_a_failure_even_after_valid_terminal(self):
        self.mode = 'changed-neutral'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.dispatch()
        self.assertEqual(len(self.calls('sequence')), 1)
        self.assertEqual(len(self.calls('stop')), 0)
        self.assertGreaterEqual(len(self.observations), 2)


if __name__ == '__main__':
    unittest.main()
