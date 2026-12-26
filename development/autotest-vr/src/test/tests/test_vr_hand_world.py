"""Observe Skyrim-world tracking inside one owned virtual-hand trajectory."""

import copy
import json
import math
import unittest
from unittest.mock import patch

import test_vr_hand_motion as transport_fixture
from skyrim_autotest import editions, inspect_dependencies, inspect_extension, runner, scenarios
from skyrim_autotest.restart_budget import digest


PLAYER = '0x00000014'
CELL = '0x00032AE7'
KIND = 'world_observer'
WIRE = {'kind': KIND, 'refs': [PLAYER], 'timeoutMs': 100}
PROBE = {'kind': KIND, 'action': 'capabilities'}
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['kind'], 'properties': {
    'kind': {'const': KIND}, 'action': {'enum': ['capabilities']},
    'refs': {'type': 'array', 'items': {'type': 'string'}}, 'timeoutMs': {'type': 'integer'},
}}
MODULES = {'devbench.dll': 'a' * 64, 'skyrimworldobserver.dll': 'b' * 64}
ACTION = {'operation': 'controller.perform', 'request': {
    'action': 'move-vive-hand', 'hand': 'right', 'offsetMetres': [0.2, 0.1, 0], 'durationMs': 300,
    'observeWorld': True,
}}
SCENARIO = {'schemaVersion': 1, 'name': 'Observe native wand motion', 'cell': 'RealmLorkhan', 'steps': [
    {'name': 'Observe the entire trajectory', 'tool': 'platform', 'args': ACTION, 'timeout': 16,
     'assert': [
         {'path': 'controllerMotion.completed', 'equals': True},
         {'path': 'controllerMotion.worldObservation.endpointDisplacementGameUnits.right', 'min': 9},
         {'path': 'controllerMotion.worldObservation.returnDisplacementGameUnits.right', 'max': 0.1},
     ]},
]}
NODE_POSITIONS = {'leftWand': ('LeftWandNode', [-22, 75, 10]), 'rightWand': ('RightWandNode', [20, 76, 11]),
                  'uprightHmd': ('UprightHmdNode', [0, 114, 8])}


class VrHandWorldTests(unittest.TestCase):
    def setUp(self):
        # Compose the normal hand-motion wire fixture without rediscovering its tests.
        self.transport = transport_fixture.VrHandMotionTests()
        self.addCleanup(self.transport.doCleanups)
        self.transport.setUp()
        self.session = self.transport.session
        self.scenario = copy.deepcopy(SCENARIO)
        state = self.session.state
        state.update(testProfile='owned-fixture', scenario=self.scenario)
        self.config = state['configuration']
        self.config['inspect_dependencies'] = inspect_dependencies.policy({KIND: {
            'inputSchemaSha256': digest(SCHEMA), 'modules': MODULES,
            'probe': {'args': {'action': 'capabilities'}, 'equals': {'ok': True, 'domains.vrPicking': True}},
        }})
        self.registry = {'extensions': [{'kind': KIND, 'descriptor': {'inputSchema': SCHEMA, 'readOnly': True}}]}
        self.reads = []
        self.wire_order = []
        self.mode = None
        self.enterContext(patch.object(inspect_extension, '_module', side_effect=self.module))
        self.enterContext(patch.object(runner.transport, 'request', side_effect=self.request))

    def module(self, backend, game, pin):
        self.assertIs(backend.s, self.session)
        self.assertEqual(game, transport_fixture.GAME)
        name = pin['basename'].casefold()
        self.assertEqual(pin['sha256'], MODULES[name])
        return {'path': 'C:/Synthetic/' + name, 'sha256': pin['sha256'], 'bytes': 128}

    def request(self, port, route, args=None, **kwargs):
        if route == 'api/tool/inspect':
            if args == {'kind': 'extensions'}:
                self.wire_order.append(('registry', args))
                return copy.deepcopy(self.registry)
            if args == PROBE:
                self.wire_order.append(('probe', args))
                return {'ok': True, 'schemaVersion': 1, 'domains': {'vrPicking': True}}
            if args.get('kind') == KIND:
                self.assertEqual(args, WIRE)
                return self.sample()
        if route == 'api/tool/input' and args['action'] == 'status':
            if self.transport.playback and self.transport.playback_reads == 0:
                if self.mode == 'missed-endpoint':
                    self.transport.advance((self.transport.playback['durationMs'] + 1) / 1000)
                if self.mode == 'crossed-endpoint':
                    self.transport.advance(1.6)
            status = self.transport.http_request(port, route, args, **kwargs)
            if self.mode == 'post-generation' and len(self.reads) == 3:
                status['generation'] += 1
            if self.mode == 'baseline-generation' and len(self.reads) == 1 and not self.transport.playback:
                status['generation'] += 1
            self.wire_order.append(('status', copy.deepcopy(status)))
            return status
        return self.transport.http_request(port, route, args, **kwargs)

    def sample(self):
        index = len(self.reads)
        number = index + 10
        cell = '0x0000003C' if self.mode == 'stale-cell' and index == 1 else CELL
        handle = 28 if self.mode == 'stale-handle' and index == 1 else 27
        generation = 5 if self.mode == 'stale-generation' and index == 1 else 4
        sample_id = number - 1 if self.mode == 'stale-sample' and index == 1 else number
        clock = number - 1 if self.mode == 'stale-clock' and index == 1 else number
        session_id = 'foreign-observer' if self.mode == 'foreign-observer' and index == 1 else 'observer-fixture'
        raw = {'ok': True, 'schemaVersion': 1, 'observerVersion': '0.2.6', 'sessionId': session_id,
               'sampleId': sample_id, 'producerMonotonicNs': clock * 10_000,
               'loadGeneration': generation, 'phase': 'skse_main_thread_task',
               'space': 'world', 'units': 'skyrim_engine_units', 'coherence': {'mode': 'single_main_thread_task'},
               'refs': [{'identity': {'form': PLAYER, 'runtimeHandle': handle, 'loadGeneration': generation},
                         'status': 'available', 'baseForm': '0x00000007', 'cellForm': cell,
                         'loaded3D': True, 'deleted': False, 'disabled': False}], 'nodes': [],
               'vrPicking': {'status': 'available', 'phase': 'skse_main_thread_task',
                             'space': 'world', 'units': 'skyrim_engine_units', 'nodes': {}}}
        for key, (name, origin) in NODE_POSITIONS.items():
            position = origin.copy()
            # These native game-unit samples are independent of requested metres and OpenVR input.
            if index == 1 and key == 'rightWand':
                position[0] += 9
                position[1] += 4
            raw['vrPicking']['nodes'][key] = {'name': name, 'status': 'available', 'world': {'translation': position}}
        if self.mode == 'bad-node' and index == 0:
            raw['vrPicking']['nodes']['rightWand'] = {'status': 'unavailable', 'reason': 'VR node missing'}
        if index == 1:
            if self.mode == 'crossed-endpoint':
                self.transport.advance(0.3)
            if self.mode == 'foreign-endpoint':
                self.transport.mode = 'foreign-active'
        self.wire_order.append(('world', number))
        self.reads.append(copy.deepcopy(raw))
        return raw

    def execute(self):
        scenarios.validate(self.scenario)
        editions.validate_scenario(self.config, self.scenario, 'file', 'driver')
        inspect_dependencies.planned(self.scenario, self.config)
        scenarios.execute(self.session, self.scenario)

    def assert_submissions(self, expected):
        self.assertEqual(len(self.transport.calls('sequence')), expected)

    def test_scenario_records_actual_samples_inside_one_owned_endpoint_frame(self):
        self.execute()
        result = json.loads((self.session.dir / 'step-000.json').read_text(encoding='utf-8'))
        motion = result['controllerMotion']
        world = motion['worldObservation']
        self.assertEqual(motion['durationMs'], 300 + 1500 + 1200 + 100)
        self.assertEqual(self.session.state['checks'][-1]['result'], 'passed')
        (path,) = self.session.dir.glob('scenario-step-*.receipt.json')
        receipt = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual((receipt['status'], receipt['requestAttempts']), ('passed', 1))
        self.assertEqual(receipt['response']['file'], 'step-000.json')
        self.assert_submissions(1)
        self.assertEqual(len(self.transport.calls('stop')), 0)
        self.assertEqual(len(self.reads), 3)
        for name, raw in zip(('before', 'endpoint', 'after'), self.reads, strict=True):
            observed = world[name]
            self.assertEqual(observed['raw'], raw)
            self.assertEqual(observed['player'], {'formId': PLAYER, 'runtimeHandle': 27, 'cellFormId': CELL})
            self.assertEqual(observed['sampleId'], raw['sampleId'])
            self.assertEqual(observed['producerMonotonicNs'], raw['producerMonotonicNs'])
        bracket = world['endpointStatus']
        native = self.transport.calls('sequence')[0]
        for side in ('before', 'after'):
            self.assertTrue(bracket[side]['active'])
            self.assertEqual(bracket[side]['owner'], native['owner'])
            self.assertEqual(bracket[side]['generation'], motion['terminal']['generation'])
        self.assertEqual(bracket['before']['current'], bracket['after']['current'])
        self.assertEqual(bracket['before']['current']['tMs'], ACTION['request']['durationMs'])
        index = self.wire_order.index(('world', 11))
        self.assertEqual(self.wire_order[index - 1], ('status', bracket['before']))
        self.assertEqual(self.wire_order[index + 1], ('status', bracket['after']))
        self.assertAlmostEqual(world['endpointDisplacementGameUnits']['right'], math.hypot(9, 4))
        self.assertEqual(world['endpointDisplacementGameUnits']['left'], 0)
        self.assertEqual(world['endpointDisplacementGameUnits']['head'], 0)
        self.assertEqual(world['returnDisplacementGameUnits'], {'left': 0, 'right': 0, 'head': 0})

    def test_missing_or_incomplete_provider_policy_refuses_before_dispatch(self):
        del self.config['inspect_dependencies'][KIND]['modules']['skyrimworldobserver.dll']
        with self.assertRaises(ValueError):
            self.execute()
        self.config.pop('inspect_dependencies')
        with self.assertRaises(ValueError):
            self.execute()
        self.assert_submissions(0)

    def test_missing_live_registration_refuses_before_dispatch(self):
        self.registry['extensions'].clear()
        with self.assertRaises(runner.Blocked):
            self.execute()
        self.assert_submissions(0)
        self.assertEqual(len(self.reads), 0)

    def test_unavailable_baseline_node_refuses_before_dispatch(self):
        self.mode = 'bad-node'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(0)
        self.assertEqual(len(self.reads), 1)

    def test_changed_idle_generation_after_baseline_refuses_before_dispatch(self):
        self.mode = 'baseline-generation'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(0)
        self.assertEqual(len(self.reads), 1)

    def test_stale_sample_id_and_producer_clock_are_refused(self):
        self.assert_sample_refusals('stale-sample', 'stale-clock')

    def test_foreign_incarnation_cell_or_observer_session_is_refused(self):
        self.assert_sample_refusals('stale-handle', 'stale-cell', 'stale-generation', 'foreign-observer')

    def assert_sample_refusals(self, *modes):
        for mode in modes:
            with self.subTest(mode=mode):
                self.mode = mode
                with self.assertRaises((ValueError, runner.Blocked)):
                    self.execute()
                self.assert_submissions(1)
                self.assertEqual(len(self.reads), 2)
                self.assertFalse((self.session.dir / 'step-000.json').exists())
                self.transport.input_calls.clear()
                self.transport.playback = None
                self.transport.playback_reads = 0
                self.transport.stopped = False
                self.reads.clear()

    def test_finished_sequence_without_endpoint_sample_is_refused_without_replay(self):
        self.mode = 'missed-endpoint'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.reads), 1)
        self.assertEqual(len(self.transport.calls('stop')), 0)

    def test_endpoint_sample_requires_same_active_frame_after_reading(self):
        self.mode = 'crossed-endpoint'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.reads), 2)
        self.assertLessEqual(len(self.transport.calls('stop')), 1)

    def test_endpoint_sample_cannot_be_bracketed_by_a_foreign_owner(self):
        self.mode = 'foreign-endpoint'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.reads), 2)
        self.assertEqual(len(self.transport.calls('stop')), 0)

    def test_post_sample_does_not_accept_a_newer_native_generation(self):
        self.mode = 'post-generation'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.reads), 3)
        self.assertEqual(len(self.transport.calls('stop')), 0)

    def test_ordinary_motion_needs_no_observer_module(self):
        self.config.pop('inspect_dependencies')
        self.scenario['steps'][0]['args']['request'].pop('observeWorld')
        self.scenario['steps'][0]['assert'] = [{'path': 'controllerMotion.completed', 'equals': True}]
        self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.reads), 0)
        self.assertFalse(any(phase in ('registry', 'probe') for phase, _ in self.wire_order))


if __name__ == '__main__':
    unittest.main()
