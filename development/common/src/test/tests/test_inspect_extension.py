"""Offline inspect-provider contracts exercised through normal scenario dispatch.

All native images, inventories and replies below are synthetic test doubles.
No game, installed provider, endpoint or arbitrary extension Python is executed.
"""
import copy
import hashlib
import json
import ntpath
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_extension, inspect_series, mapped_images, runner, scenarios, test_extension
from skyrim_autotest.initial_world import InitialWorld
from skyrim_autotest.platform import Backend
from skyrim_autotest.restart_budget import digest, step_identity


GAME = {'pid': 41, 'birth': 300, 'path': r'C:\Synthetic\SkyrimSE.exe'}
IMAGE = {'sha256': 'a' * 64, 'bytes': 1234}
MODULE = r'C:\Synthetic\SkyrimWorldObserver.dll'


def mapped_image(path, sha256, *, ordinal=1, size=1234):
    name = ntpath.basename(path)
    return {'path': path, 'sha256': sha256, 'basis': mapped_images.BASIS,
            'backing': {'ntPath': '\\Device\\HarddiskVolume1\\Physical\\' + name,
                        'physicalPath': 'C:\\Physical\\' + name, 'volumeSerial': '1',
                        'fileId': f'{ordinal:016x}', 'size': str(size), 'createdTime': '3', 'lastWriteTime': '4'},
            'mapping': {'base': str(ordinal * 65536), 'size': '65536'}}


def input_schema(provider, geometry=False):
    form = {'oneOf': [{'type': 'integer', 'minimum': 1, 'maximum': 0xffffffff},
                      {'type': 'string', 'pattern': '^0x[0-9a-fA-F]{1,8}$'}]}
    properties = {'kind': {'const': provider},
                  'action': {'enum': ['snapshot', 'capabilities']},
                  'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000}}
    if geometry:
        properties.update({
            'refs': {'type': 'array', 'maxItems': 16, 'items': copy.deepcopy(form)},
            'nodes': {'type': 'array', 'maxItems': 64, 'items': {
                'type': 'object', 'additionalProperties': False, 'required': ['ref', 'name'],
                'properties': {'ref': copy.deepcopy(form),
                               'name': {'type': 'string', 'minLength': 1, 'maxLength': 128},
                               'firstPerson': {'type': 'boolean'}}}},
        })
    return {'type': 'object', 'additionalProperties': False, 'properties': properties}


def observer_export():
    return {'kind': 'devbench-inspect', 'provider': 'world_observer',
            'providerVersion': '0.3.1-se104-candidate',
            'providerModule': {'basename': 'SkyrimWorldObserver.dll', 'sha256': IMAGE['sha256']},
            'inputSchema': input_schema('world_observer', geometry=True),
            'inputs': ['refs', 'nodes'], 'responseContract': 'world-observer-v1',
            'resultTypes': {'refs.0.position': 'number[]',
                            'nodes.0.world.translation': 'number[]'}}


def owned_export():
    return {'kind': 'devbench-inspect', 'provider': 'example_state',
            'providerVersion': '1.2.3',
            'providerModule': {'basename': 'ExampleState.dll', 'sha256': IMAGE['sha256']},
            'inputSchema': input_schema('example_state'), 'inputs': [],
            'responseContract': 'owned-snapshot-v1',
            'resultTypes': {'subject.runtime.assignmentCount': 'integer',
                            'subject.runtime.assignmentCountUnits': 'string'}}


GEOMETRY = {'refs': ['0x00000014'], 'nodes': [
    {'ref': '0x00000014', 'name': 'NPC Root [Root]', 'firstPerson': False}]}


def observer_capabilities():
    # Actual Observer capabilities do not carry a sample, process-birth object,
    # units or producer frame; snapshots do not carry readOnly/provider fields.
    return {'schemaVersion': 1, 'observerVersion': '0.3.1-se104-candidate', 'ok': True,
            'sessionId': 'synthetic-session', 'readOnly': True,
            'phase': 'skse_main_thread_task', 'domains': {'references': True, 'nodes': True},
            'bounds': {'refs': 16, 'nodes': 64, 'requestBytes': 16384,
                       'pendingTasks': 4, 'timeoutMs': [100, 3000]}}


def observer_transform(position=None):
    return {'translation': list(position if position is not None else [1.0, 2.0, 3.0]),
            'rotationRowMajor': [1.0, 0, 0, 0, 1.0, 0, 0, 0, 1.0], 'scale': 1.0}


def observer_snapshot(sequence=1, clock=1000):
    identity = {'form': '0x00000014', 'loadGeneration': 1, 'runtimeHandle': 1048576}
    return {'schemaVersion': 1, 'observerVersion': '0.3.1-se104-candidate', 'ok': True,
            'sessionId': 'synthetic-session', 'loadGeneration': 1, 'sampleId': sequence,
            'producerFrame': None, 'producerMonotonicNs': clock, 'durationUs': 48,
            'phase': 'skse_main_thread_task', 'units': 'skyrim_engine_units', 'space': 'world',
            'coherence': {'mode': 'single_main_thread_task', 'physics': 'not_sampled',
                          'render': 'not_synchronized'}, 'quality': 'complete',
            # Available native reference rows identify their form in identity.
            'refs': [{'identity': copy.deepcopy(identity), 'status': 'available',
                      'loaded3D': True, 'disabled': False, 'deleted': False,
                      'position': [1.0, 2.0, 3.0], 'anglesRadians': [0, 0, 0], 'scale': 1.0,
                      'sceneTransform': observer_transform()}],
            'nodes': [{'form': '0x00000014', 'identity': copy.deepcopy(identity),
                       'name': 'NPC Root [Root]', 'firstPerson': False, 'status': 'available',
                       'world': observer_transform(), 'local': observer_transform([0, 0, 0]),
                       'worldBound': {'center': [1.0, 2.0, 3.0], 'radius': 10.0},
                       'sceneCollisionObjectPresent': False}]}


def owned_capabilities():
    return {'schemaVersion': 1, 'provider': 'example_state', 'providerVersion': '1.2.3',
            'ok': True, 'readOnly': True, 'lifecycleEpoch': 2,
            'process': {'identityAvailable': True, 'pid': GAME['pid'],
                        'createdFileTime100ns': GAME['birth']},
            'actions': ['snapshot', 'capabilities'],
            'bounds': {'requestBytes': 1024, 'pendingTasks': 2, 'timeoutMs': [100, 3000]}}


def owned_snapshot(sequence=1, clock=1000):
    result = owned_capabilities()
    result.pop('actions')
    result.pop('bounds')
    result.update(available=True,
                  sample={'sequence': sequence, 'lifecycleEpoch': 2,
                          'producerMonotonicNs': clock, 'phase': 'skse_main_thread_task',
                          'clock': 'std::chrono::steady_clock nanoseconds; process-local epoch'},
                  subject={'available': True, 'loadGeneration': 1, 'callbackFrame': 7,
                           'runtime': {'assignmentCount': 0,
                                       'assignmentCountUnits': 'assigned_pouches'}})
    return result


class InspectExtensionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='inspect-extension-test-')
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.export = observer_export()
        self.request = copy.deepcopy(GEOMETRY)
        self.registry = None
        self.capabilities = observer_capabilities()
        self.snapshots = [observer_snapshot()]
        self.module_paths = [MODULE]
        self.image = copy.deepcopy(IMAGE)

    def prepare_session(self, repetitions=1, *, sampling=None, subject_sampling=None,
                        timeout=5, edition='se', probe=False):
        manifest = {'abiVersion': 1, 'id': 'example.inspection', 'version': '1.0.0',
                    'editions': ['se', 'vr'], 'exports': {'snapshot': self.export}}
        raw = json.dumps(manifest).encode('utf-8')
        manifest_path = self.directory / 'inspect.json'
        manifest_path.write_bytes(raw)
        # Inspection alone must not require a nativeBindings or native_session.
        configuration = {'game_edition': edition, 'test_extensions': [
            {'path': str(manifest_path), 'sha256': hashlib.sha256(raw).hexdigest()}]}
        assertion = ('result.refs.0.position' if self.export['provider'] == 'world_observer'
                     else 'result.subject.runtime.assignmentCount')
        expected = [1.0, 2.0, 3.0] if self.export['provider'] == 'world_observer' else 0
        steps = [{'name': f'snapshot-{i}', 'tool': 'test-extension', 'timeout': timeout,
                  'args': {'extension': manifest['id'], 'version': '1.0.0',
                           'operation': 'snapshot', 'request': copy.deepcopy(self.request)},
                  'assert': [{'path': assertion, 'equals': expected}]}
                 for i in range(repetitions)]
        if sampling is not None:
            steps[0]['args']['sampling'] = sampling
            steps[0]['assert'] = ([inspect_series.MATCHED_ASSERTION.copy()] if 'until' in sampling else
                                  [{'path': 'result.complete', 'equals': True}])
        if subject_sampling is not None:
            steps[0]['args']['subjectSampling'] = subject_sampling
        self.scenario = ({'schemaVersion': 1, 'kind': 'vr-mobility-probe', 'physicalGrab': True,
                          'cell': 'RealmLorkhan', 'postSteps': steps}
                         if probe else {'schemaVersion': 1, 'steps': steps})
        scenarios.validate(self.scenario)
        plan, sources = test_extension.prepare(configuration, self.scenario)
        session = Mock()
        session.dir = self.directory
        game = {**GAME, 'path': r'C:\Synthetic\SkyrimVR.exe'} if edition == 'vr' else copy.deepcopy(GAME)
        self.owned_game = game.copy()
        session.state = {'id': 'synthetic-run', 'scenarioHash': '1' * 64, 'gameEdition': edition,
                         'scenario': self.scenario,
                         'ownedWorldGeneration': 1, 'game': game, 'port': 8800,
                         'configuration': configuration, 'checks': [], 'testProfile': 'owned',
                         'gameplayBootstrap': {'completed': True}}
        session.state['initialWorldTransition'] = {
            'mode': 'fixture', 'completed': True, 'beforeGame': copy.deepcopy(game),
            'afterGame': copy.deepcopy(game), 'worldGeneration': 1,
            'events': [{'seq': 10, 'topic': 'world_observer.lifecycle',
                        'data': {'schemaVersion': 1, 'sessionId': 'synthetic-session', 'loadGeneration': 1,
                                 'loading': False, 'loadSucceeded': True, 'producerMonotonicNs': 999}}],
        }
        session.phase.side_effect = lambda name, _: session.state.update(phase=name)
        test_extension.preserve(session, plan, sources)
        registered = self.registry if self.registry is not None else {'extensions': [
            {'kind': self.export['provider'], 'descriptor': {'readOnly': True,
                                                          'inputSchema': self.export['inputSchema']}}]}
        replies = iter(self.snapshots)

        def tool(name, args, *, timeout, deadline):
            self.assertEqual(name, 'inspect')
            self.assertLessEqual(timeout, 12)
            self.assertGreater(deadline, time.monotonic())
            if args == {'kind': 'extensions'}:
                return copy.deepcopy(registered)
            self.assertEqual(args['kind'], self.export['provider'])
            if args['action'] == 'capabilities':
                return copy.deepcopy(self.capabilities)
            self.assertEqual(args['action'], 'snapshot')
            self.assertGreaterEqual(args['timeoutMs'], 100)
            self.assertLessEqual(args['timeoutMs'], 3000)
            reply = copy.deepcopy(next(replies))
            if 'requestNonce' in args:
                reply['sample'].setdefault('requestNonce', args['requestNonce'])
            return reply

        session.tool.side_effect = tool
        return session

    def run_scenario(self, session):
        with (patch.object(Backend, 'guard_world'),
              patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(mapped_images, 'collect', side_effect=self.collect_modules)):
            scenarios.execute(session, self.scenario)

    def collect_modules(self, game, pins, deadline):
        self.assertEqual(game, self.owned_game)
        self.assertGreater(deadline, time.monotonic())
        result = {}
        for name, sha in pins.items():
            paths = [path for path in self.module_paths if ntpath.basename(path).casefold() == name]
            if len(paths) != 1 or self.image['sha256'] != sha:
                raise ValueError('Unavailable pinned mapped module: ' + name)
            result[name] = mapped_image(paths[0], sha, size=self.image['bytes'])
        return result

    def use_owned(self):
        self.export, self.request = owned_export(), {}
        self.capabilities, self.snapshots = owned_capabilities(), [owned_snapshot()]
        self.module_paths = [r'C:\Synthetic\ExampleState.dll']

    def use_owned_series(self, times):
        self.use_owned()
        contract = 'owned-snapshot-v2'
        self.export['responseContract'] = contract
        self.export['inputSchema']['properties']['requestNonce'] = {
            'type': 'string', 'pattern': '^[0-9a-f]{32}$'}
        self.capabilities.update(schemaVersion=2, contract=contract)
        self.snapshots = [{**owned_snapshot(i, clock), 'schemaVersion': 2, 'contract': contract}
                          for i, clock in enumerate(times, 1)]

    def prepare_mapped_read(self, response_form, result_type='string'):
        self.use_owned_series([1000])
        path = 'subject.form'
        if result_type is not None:
            self.export['resultTypes'][path] = result_type
        self.export['inputSchema']['properties']['targetForm'] = {'type': 'string'}
        self.export['inputs'].append('targetForm')
        self.request = {'targetForm': '0x14'}
        self.snapshots[0]['subject']['form'] = response_form
        return self.prepare_session(subject_sampling={
            'samples': 4, 'intervalSeconds': .2, 'identityPaths': {path: 'targetForm'}})

    def test_mapped_single_read_retains_the_requested_subject(self):
        session = self.prepare_mapped_read('0x14')
        operation, = test_extension.describe_plan(session.state['testExtensionPlan'])['operations']
        self.assertEqual(operation['sampleWitnessSteps'][0]['witness']['identityPaths'], ['subject.form'])
        self.run_scenario(session)
        result = json.loads((self.directory / 'step-000.json').read_text())
        self.assertEqual(result['result']['subject']['form'], '0x14')
        self.assertEqual(result['evidence']['provider']['witness']['identity'], {'subject.form': '0x14'})
        self.assertEqual(sum(call.args[1].get('action') == 'snapshot'
                             for call in session.tool.call_args_list), 1)

    def test_mapped_single_read_rejects_a_different_subject_even_if_the_assertion_matches(self):
        session = self.prepare_mapped_read('0x15')
        with self.assertRaisesRegex(ValueError, 'subject.form'):
            self.run_scenario(session)
        self.assertEqual(session.state['scenarioStepFailure']['kind'], 'evidence_unavailable')
        self.assertFalse((self.directory / 'step-000.json').exists())
        self.assertEqual(sum(call.args[1].get('action') == 'snapshot'
                             for call in session.tool.call_args_list), 1)

    def test_mapped_single_read_refuses_undeclared_or_incompatible_identity_fields(self):
        for declared_type in (None, 'integer'):
            with self.subTest(declared_type=declared_type):
                self.directory = Path(self.temporary.name) / str(declared_type)
                self.directory.mkdir()
                with self.assertRaisesRegex(ValueError, 'declared .*type'):
                    self.prepare_mapped_read('0x14', declared_type)

    def test_series_retains_individual_nonce_bound_snapshots_and_producer_timing(self):
        self.use_owned_series([1000, 2200, 4900])
        session = self.prepare_session(sampling={'samples': 3, 'intervalSeconds': .2})
        self.run_scenario(session)
        saved = json.loads((self.directory / 'step-000.json').read_text())
        series = saved['result']
        self.assertTrue(series['complete'])
        self.assertEqual(series['count'], 3)
        self.assertEqual(series['producerSpanNs'], 3900)
        self.assertEqual(series['maximumProducerGapNs'], 2700)
        self.assertEqual([row['sample']['sequence'] for row in series['samples']], [1, 2, 3])
        self.assertTrue(all(row['receivedAtMonotonicNs'] >= row['requestedAtMonotonicNs']
                            for row in series['samples']))
        nonces = [row['result']['sample']['requestNonce'] for row in series['samples']]
        self.assertEqual(len(set(nonces)), 3)
        retained = [call.kwargs for call in session.log.call_args_list
                    if call.args[0] == 'test-extension-series-sample']
        self.assertEqual([event['requestNonce'] for event in retained], nonces)
        self.assertEqual([event['sampleNumber'] for event in retained], [1, 2, 3])
        self.assertTrue(all('result' not in event for event in retained))
        self.assertEqual(session.state['testExtensionReadCursors']['example_state']['sequence'], 3)
        self.assertEqual(session.state['testExtensionAttempts']['steps:0']['status'], 'returned')

    def test_series_preserves_only_samples_bracketed_by_admitted_required_modules(self):
        self.use_owned_series([1000, 2000, 3000])
        supporting_dll = r'C:\Synthetic\Support.dll'
        self.module_paths.append(supporting_dll)
        self.export['requiredModules'] = [{'basename': 'support.dll', 'sha256': IMAGE['sha256']}]
        session = self.prepare_session(sampling={'samples': 3, 'intervalSeconds': .2})
        original_tool = session.tool.side_effect

        def tool(name, args, **options):
            reply = original_tool(name, args, **options)
            if args.get('action') == 'snapshot':
                if reply['sample']['sequence'] == 2:
                    self.module_paths.remove(supporting_dll)
                elif reply['sample']['sequence'] == 3:
                    self.module_paths.append(supporting_dll)
            return reply

        session.tool.side_effect = tool
        with self.assertRaisesRegex(ValueError, 'support.dll'):
            self.run_scenario(session)
        snapshots = [call for call in session.tool.call_args_list if call.args[1].get('action') == 'snapshot']
        self.assertEqual(len(snapshots), 2)
        markers = [call.kwargs for call in session.log.call_args_list
                   if call.args[0] == 'test-extension-series-sample']
        self.assertEqual([marker['sampleNumber'] for marker in markers], [1])
        required = session.state['testExtensionAdmission']['requiredModuleImages']
        self.assertEqual(markers[0]['requiredModuleImagesSha256'], digest(required))
        attempt = session.state['testExtensionAttempts']['steps:0']
        partial = json.loads((self.directory / attempt['seriesArtifact']).read_bytes())
        self.assertEqual(partial['failure'], {'stage': 'required_modules_after', 'sampleNumber': 2,
                                              'exceptionType': 'ValueError'})
        self.assertEqual(partial['result']['count'], 1)
        self.assertEqual(partial['result']['samples'][0]['requiredModuleImagesSha256'], digest(required))

    def test_failed_series_preserves_partial_without_dispatching_remaining_samples(self):
        self.use_owned_series([1000, 2000, 3000, 4000])
        self.snapshots[2]['sample']['requestNonce'] = '1' * 32
        session = self.prepare_session(sampling={'samples': 4, 'intervalSeconds': .2})
        with self.assertRaisesRegex(ValueError, 'requestNonce'):
            self.run_scenario(session)
        attempt = session.state['testExtensionAttempts']['steps:0']
        self.assertEqual(attempt['status'], 'failed')
        artifact = json.loads((self.directory / attempt['seriesArtifact']).read_text())
        self.assertEqual(artifact['failure'], {'stage': 'snapshot', 'sampleNumber': 3, 'exceptionType': 'ValueError'})
        self.assertFalse(artifact['result']['complete'])
        self.assertEqual(artifact['result']['count'], 2)
        self.assertEqual(artifact['result']['maximumProducerGapNs'], 1000)
        self.assertFalse((self.directory / 'step-000.json').exists())
        self.assertEqual(sum(c.args[1].get('action') == 'snapshot' for c in session.tool.call_args_list), 3)

    def test_series_rejects_a_distinct_nonce_with_a_nonadvancing_clock(self):
        self.use_owned_series([1000, 1000])
        session = self.prepare_session(sampling={'samples': 2, 'intervalSeconds': .2})
        with self.assertRaisesRegex(ValueError, 'advancing producer monotonic'):
            self.run_scenario(session)
        self.assertEqual(session.state['testExtensionReadCursors']['example_state']['sequence'], 1)

    def test_series_stops_when_a_slow_read_consumes_the_next_slot(self):
        self.use_owned_series([1000, 2000, 3000])
        session = self.prepare_session(sampling={'samples': 3, 'intervalSeconds': .2})
        now = time.monotonic()
        actual_tool = session.tool.side_effect

        def slow(name, args, **kwargs):
            nonlocal now
            if args.get('action') == 'snapshot':
                now += .45
            return actual_tool(name, args, **kwargs)

        session.tool.side_effect = slow
        clock = SimpleNamespace(monotonic=lambda: now, monotonic_ns=lambda: int(now * 1e9))
        with patch.object(inspect_series, 'time', clock):
            with self.assertRaisesRegex(TimeoutError, 'scheduled slot'):
                self.run_scenario(session)
        self.assertEqual(sum(c.args[1].get('action') == 'snapshot' for c in session.tool.call_args_list), 1)

    def test_series_does_not_dispatch_when_runtime_admission_consumes_schedule_slack(self):
        self.use_owned_series([1000, 2000])
        session = self.prepare_session(sampling={'samples': 2, 'intervalSeconds': .2}, timeout=.5)
        clock = SimpleNamespace(monotonic=lambda: time.monotonic() + .3, monotonic_ns=time.monotonic_ns)
        with patch.object(inspect_series, 'time', clock):
            with self.assertRaisesRegex(TimeoutError, 'remaining inspect schedule'):
                self.run_scenario(session)
        self.assertFalse(any(c.args[1].get('action') == 'snapshot' for c in session.tool.call_args_list))

    def test_series_does_not_accept_a_valid_native_sample_across_host_world_change(self):
        self.use_owned_series([1000, 2000, 3000])
        session = self.prepare_session(sampling={'samples': 3, 'intervalSeconds': .2})
        actual_tool = session.tool.side_effect

        def change_world(name, args, **kwargs):
            reply = actual_tool(name, args, **kwargs)
            if reply.get('sample', {}).get('sequence') == 2:
                session.state['ownedWorldGeneration'] += 1
            return reply

        session.tool.side_effect = change_world
        with self.assertRaisesRegex(runner.Blocked, 'endpoint or owned world changed'):
            self.run_scenario(session)
        attempt = session.state['testExtensionAttempts']['steps:0']
        artifact = json.loads((self.directory / attempt['seriesArtifact']).read_text())
        self.assertEqual(artifact['result']['count'], 1)
        self.assertEqual(artifact['failure']['stage'], 'world_after')
        self.assertEqual(session.state['testExtensionReadCursors']['example_state']['sequence'], 1)

    def test_series_persists_partial_on_keyboard_interrupt(self):
        self.use_owned_series([1000, 2000, 3000])
        session = self.prepare_session(sampling={'samples': 3, 'intervalSeconds': .2})
        actual_tool = session.tool.side_effect

        def interrupt(name, args, **kwargs):
            reply = actual_tool(name, args, **kwargs)
            if reply.get('sample', {}).get('sequence') == 2:
                raise KeyboardInterrupt
            return reply

        session.tool.side_effect = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_scenario(session)
        attempt = session.state['testExtensionAttempts']['steps:0']
        artifact = json.loads((self.directory / attempt['seriesArtifact']).read_text())
        self.assertEqual(artifact['result']['count'], 1)
        self.assertEqual(artifact['failure']['exceptionType'], 'KeyboardInterrupt')

    def test_series_requires_explicit_time_and_the_nonce_owned_export(self):
        self.use_owned()
        with self.assertRaisesRegex(ValueError, 'owned-snapshot-v2'):
            self.prepare_session(sampling={'samples': 2, 'intervalSeconds': .2})
        self.use_owned_series([1000, 2000])
        with self.assertRaisesRegex(ValueError, 'explicit timeout'):
            self.prepare_session(sampling={'samples': 3, 'intervalSeconds': .2}, timeout=.5)
        with self.assertRaisesRegex(ValueError, '2..64 samples'):
            self.prepare_session(sampling={'samples': True, 'intervalSeconds': .2})

    def prepare_convergence(self, counts, max_samples):
        self.use_owned_series([1000 * i for i in range(1, len(counts) + 1)])
        count_path = 'subject.runtime.assignmentCount'
        identity_path = 'subject.runtime.actorHandle'
        self.export['resultTypes'][identity_path] = 'integer'
        for count, response in zip(counts, self.snapshots, strict=True):
            response['subject']['runtime'].update(assignmentCount=count, actorHandle=1048576)
        sampling = {'samples': max_samples, 'intervalSeconds': .2,
                    'until': {'consecutiveSamples': 2, 'identityPaths': [identity_path],
                              'assert': [{'path': count_path, 'equals': 1}]}}
        return self.prepare_session(sampling=sampling)

    def prepare_scene_witness(self):
        self.use_owned_series([1000, 2000, 3000])
        identity = 'subject.runtime.actorHandle'
        phase = 'subject.runtime.observationPhase'
        self.export['resultTypes'].update({identity: 'integer', phase: 'string'})
        for response in self.snapshots:
            response['subject']['runtime'].update(actorHandle=1111944, observationPhase='post_scene_update')
        witness = {'identityPaths': [identity],
                   'requireEvidence': [{'path': phase, 'equals': 'post_scene_update'}]}
        return self.prepare_session(sampling={'samples': 3, 'intervalSeconds': .2, 'witness': witness})

    def test_fixed_series_witness_preserves_identity_and_declared_phase_on_every_sample(self):
        session = self.prepare_scene_witness()
        self.run_scenario(session)
        rows = json.loads((self.directory / 'step-000.json').read_text())['result']['samples']
        projection = {'identity': {'subject.runtime.actorHandle': 1111944},
                      'conditions': {'subject.runtime.observationPhase': 'post_scene_update'}}
        self.assertEqual([row['witness'] for row in rows], [projection] * 3)
        self.assertTrue(all(row['receivedAtMonotonicNs'] <= row['acceptedAtMonotonicNs'] for row in rows))
        retained = [call.kwargs['witness'] for call in session.log.call_args_list
                    if call.args[0] == 'test-extension-series-sample']
        self.assertEqual(retained, [projection] * 3)

    def test_changed_phase_or_object_identity_leaves_a_partial_series_and_unavailable_evidence(self):
        for field, value in [('actorHandle', 1111945), ('observationPhase', 'not_synchronized')]:
            with self.subTest(field=field):
                self.directory = Path(self.temporary.name) / field
                self.directory.mkdir()
                session = self.prepare_scene_witness()
                self.snapshots[1]['subject']['runtime'][field] = value
                with self.assertRaisesRegex(ValueError, 'Extension sample'):
                    self.run_scenario(session)
                artifact = session.state['testExtensionAttempts']['steps:0']['seriesArtifact']
                partial = json.loads((self.directory / artifact).read_text())
                self.assertEqual(partial['result']['count'], 1)
                self.assertEqual(partial['failure']['stage'], 'sample_witness')
                self.assertEqual(partial['failure']['assertionPath'], 'subject.runtime.' + field)
                self.assertEqual(session.state['scenarioStepFailure']['kind'], 'evidence_unavailable')
                self.assertEqual(sum(call.args[1].get('action') == 'snapshot'
                                     for call in session.tool.call_args_list), 2)

    def test_sample_witness_paths_must_be_declared_before_the_series_is_admitted(self):
        session = self.prepare_scene_witness()
        self.scenario['steps'][0]['args']['sampling']['witness']['identityPaths'] = ['other.unknown']
        with self.assertRaisesRegex(ValueError, 'declared string or integer result types'):
            test_extension.prepare(session.state['configuration'], self.scenario)

    def test_convergence_records_delayed_effect_once_and_stops_at_the_required_streak(self):
        session = self.prepare_convergence([0, 1, 1], max_samples=5)
        self.run_scenario(session)
        saved = json.loads((self.directory / 'step-000.json').read_text())['result']
        receipts = list(self.directory.glob('scenario-step-*.receipt.json'))
        receipt = json.loads(receipts[0].read_text())
        self.assertEqual(receipt['requestAttempts'], 1)
        self.assertEqual(len(receipts), 1)
        self.assertEqual(saved['convergence'], {'status': 'matched', 'requiredConsecutiveSamples': 2,
                                               'matchingStreak': 2, 'matchedAtSample': 3})
        self.assertEqual([row['comparison']['matchingStreak'] for row in saved['samples']], [0, 1, 2])
        self.assertEqual(sum(call.args[1].get('action') == 'snapshot' for call in session.tool.call_args_list), 3)
        self.assertTrue(all(receipt['startedMonotonicNs'] <= row['requestedAtMonotonicNs'] <=
                            row['receivedAtMonotonicNs'] <= row['acceptedAtMonotonicNs'] <=
                            receipt['finishedMonotonicNs'] for row in saved['samples']))
        markers = [call.kwargs for call in session.log.call_args_list if call.args[0] == 'test-extension-series-sample']
        self.assertEqual([marker['requestNonce'] for marker in markers],
                         [sample['result']['sample']['requestNonce'] for sample in saved['samples']])
        self.assertEqual([marker['comparison'] for marker in markers], [sample['comparison'] for sample in saved['samples']])
        plan = test_extension.describe_plan(session.state['testExtensionPlan'])
        self.assertEqual(plan['operations'][0]['convergenceSteps'][0]['sampling']['samples'], 5)

    def test_convergence_exhausts_on_valid_discontinuous_matches(self):
        session = self.prepare_convergence([1, 0, 1], max_samples=3)
        with self.assertRaisesRegex(AssertionError, 'Assertion failed'):
            self.run_scenario(session)
        receipt_path, = self.directory.glob('scenario-step-*.receipt.json')
        receipt = json.loads(receipt_path.read_text())
        self.assertEqual(receipt['failure']['kind'], 'assertion_failed')
        self.assertEqual(receipt['lastReply']['result']['result']['convergence']['status'], 'exhausted')
        self.assertEqual(receipt['requestAttempts'], 1)

    def test_convergence_stops_before_accepting_a_replacement_subject(self):
        session = self.prepare_convergence([0, 1, 1], max_samples=4)
        self.snapshots[1]['subject']['runtime']['actorHandle'] = 1048577
        with self.assertRaisesRegex(ValueError, 'subject identity changed'):
            self.run_scenario(session)
        attempt = session.state['testExtensionAttempts']['steps:0']
        partial = json.loads((self.directory / attempt['seriesArtifact']).read_text())
        self.assertEqual(partial['failure']['stage'], 'comparison')
        self.assertEqual(partial['result']['convergence']['status'], 'unavailable')
        self.assertEqual(partial['result']['count'], 1)
        self.assertEqual(session.state['scenarioStepFailure']['kind'], 'tool_execution_failed')

    def test_convergence_preserves_unavailable_effect_after_an_initial_mismatch(self):
        session = self.prepare_convergence([0, 0, 1], max_samples=4)
        del self.snapshots[1]['subject']['runtime']['assignmentCount']
        with self.assertRaisesRegex(ValueError, 'result type mismatch'):
            self.run_scenario(session)
        attempt = session.state['testExtensionAttempts']['steps:0']
        partial = json.loads((self.directory / attempt['seriesArtifact']).read_text())
        self.assertEqual(partial['result']['convergence']['status'], 'unavailable')
        self.assertEqual(partial['result']['samples'][0]['comparison']['mismatchPath'], 'subject.runtime.assignmentCount')
        self.assertEqual(partial['failure']['stage'], 'snapshot')
        self.assertEqual(sum(call.args[1].get('action') == 'snapshot' for call in session.tool.call_args_list), 2)

    def test_convergence_refuses_undeclared_values_and_missing_success_assertion_before_admission(self):
        session = self.prepare_convergence([0, 1, 1], max_samples=4)
        step = self.scenario['steps'][0]
        step['assert'] = [{'path': 'result.complete', 'equals': True}]
        with self.assertRaisesRegex(ValueError, 'status equals matched'):
            scenarios.validate(self.scenario)
        step['assert'] = [inspect_series.MATCHED_ASSERTION.copy()]
        step['args']['sampling']['until']['assert'] = [{'path': 'subject.unknown', 'equals': 1}]
        with self.assertRaisesRegex(ValueError, 'declared result type'):
            test_extension.prepare(session.state['configuration'], self.scenario)

    def test_disposable_alias_must_name_an_earlier_fixture(self):
        self.request['refs'] = [{'fixtureTag': 'TestNpc'}]
        with self.assertRaisesRegex(ValueError, 'earlier owned fixture'):
            self.prepare_session()

    def assert_unconfirmed_world(self, session):
        with self.assertRaisesRegex(ValueError, 'current native lifecycle epoch'):
            self.run_scenario(session)
        self.assertNotIn('testExtensionReadCursors', session.state)
        self.assertEqual(session.state['testExtensionAttempts']['steps:0']['status'], 'intent')

    def run_vr_cell_example(self, reply, *, bad_transition=None):
        anchor = observer_snapshot()
        anchor.update(refs=[], nodes=[])
        self.snapshots = [anchor, reply]
        self.export['providerVersion'] = self.capabilities['observerVersion'] = '0.2.6'
        for sample in self.snapshots:
            sample['observerVersion'] = '0.2.6'
        session = self.prepare_session(edition='vr', probe=True)
        self.probe_session = session
        state = session.state
        state['port'] = 8931
        origin = state['initialWorldTransition']
        origin.update(mode='new-game', cursorBefore=8, cursor=9, events=[{
            'seq': 9, 'topic': 'scene.cellLoaded', 'data': {'cell': 'RealmLorkhan'}}])
        bus = []
        native_epoch = {'seq': 10, 'topic': 'world_observer.lifecycle', 'data': {
            'schemaVersion': 1, 'sessionId': 'synthetic-session', 'loadGeneration': 1,
            'loading': False, 'event': 'initialWorldObserved', 'producerMonotonicNs': 999}}
        session.capture_probe_cursor.side_effect = lambda: bus[-1]['seq'] if bus else 9
        regular_answer = session.tool.side_effect

        def answer(name, wire, **kwargs):
            response = regular_answer(name, wire, **kwargs)
            if wire.get('action') == 'snapshot' and 'refs' not in wire:
                bus.append(native_epoch)
            return response

        def events(port, route, *, timeout):
            since = int(route.split('since=')[-1])
            self.assertEqual(port, state['port'])
            return {'events': [row for row in bus if row['seq'] > since], 'headSeq': session.capture_probe_cursor()}

        def probe_to_qasmoke(_session, _scenario):
            transition = InitialWorld(session, 'cell', probe_fixture=True)
            transition.record['cellRequest'] = {'cell': 'QASmoke', 'cursorBefore': transition.record['cursor']}
            bus.append({'seq': 11, 'topic': 'scene.cellLoaded', 'data': {'cell': 'QASmoke'}})
            transition.complete({'playerLoaded': True, 'cell': {'editorId': 'QASmoke'}},
                                {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}, expected_cell='QASmoke')
            if bad_transition:
                bad_transition(transition.record, origin, bus)

        session.tool.side_effect = answer
        with (patch.object(runner.transport, 'request', side_effect=events),
              patch('skyrim_autotest.mobility_probe.execute', side_effect=probe_to_qasmoke),
              patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(mapped_images, 'collect', side_effect=self.collect_modules)):
            test_extension.qualify(session, time.monotonic() + 5)
            self.assertEqual(origin['observerSeedCursor']['sequence'], 1)
            self.assertEqual(origin['observerLifecycleEvents'], [native_epoch])
            scenarios.execute(session, self.scenario)
        return state

    def test_vr_probe_cell_continuation_retains_the_native_epoch(self):
        state = self.run_vr_cell_example(observer_snapshot(sequence=2, clock=2000))
        self.assertEqual(state['checks'][-1]['result'], 'passed')
        self.assertEqual(state['probeFixtureTransition']['worldGeneration'], 2)
        saved = json.loads((self.directory / 'step-000.json').read_bytes())
        cursor = saved['evidence']['provider']['sample']
        self.assertEqual((cursor['worldGeneration'], cursor['epoch'], cursor['sequence']), (2, 1, 2))
        self.assertEqual(cursor['observerLifecycleSequence'], 10)
        self.assertEqual(state['testExtensionAttempts']['postSteps:0']['status'], 'returned')

    def test_vr_probe_cell_refuses_replayed_and_foreign_samples(self):
        bad = [(observer_snapshot(), 'replay'), (observer_snapshot(sequence=2), 'replay')]
        foreign = observer_snapshot(sequence=2, clock=2000)
        foreign['sessionId'] = 'unrelated-session'
        bad.append((foreign, 'session changed'))
        newer = observer_snapshot(sequence=2, clock=2000)
        newer['loadGeneration'] = 2
        for result in newer['refs'] + newer['nodes']:
            result['identity']['loadGeneration'] = 2
        bad.append((newer, 'unexpected native world transition'))
        for reply, reason in bad:
            with self.subTest(reason=reason, sequence=reply['sampleId']):
                with self.assertRaisesRegex(ValueError, reason):
                    self.run_vr_cell_example(reply)
                self.assertNotIn('testExtensionReadCursors', self.probe_session.state)
                for manifest in (self.directory / 'test-extensions').iterdir():
                    manifest.unlink()
                (self.directory / 'test-extensions').rmdir()

    def test_vr_probe_cell_requires_original_native_lifecycle_and_clean_cell_request(self):
        def unexpected_native_load(transition, origin, bus):
            transition['events'][0]['topic'] = 'lifecycle'
            transition['events'][0]['data']['event'] = 'preLoadGame'

        def native_epoch_after_cell(transition, origin, bus):
            bus.append({'seq': 12, 'topic': 'world_observer.lifecycle', 'data': {
                'schemaVersion': 1, 'sessionId': 'synthetic-session', 'loadGeneration': 1, 'loading': False,
                'event': 'initialWorldObserved', 'producerMonotonicNs': 1500}})

        cases = ((lambda t, o, b: t['cellRequest'].update(cursorBefore=11), 'fresh load-free'),
                 (lambda t, o, b: t['beforeGame'].update(birth=999), 'fresh load-free'),
                 (lambda t, o, b: o['observerSeedCursor']['game'].update(birth=999), 'different process'),
                 (lambda t, o, b: o['observerLifecycleEvents'].clear(), 'current native lifecycle epoch'),
                 (unexpected_native_load, 'fresh load-free'),
                 (native_epoch_after_cell, 'Unexpected native World Observer lifecycle'))
        for mutate, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ValueError, reason):
                    self.run_vr_cell_example(observer_snapshot(sequence=2, clock=2000), bad_transition=mutate)
                self.assertNotIn('testExtensionReadCursors', self.probe_session.state)
                for manifest in (self.directory / 'test-extensions').iterdir():
                    manifest.unlink()
                (self.directory / 'test-extensions').rmdir()

    def test_real_save_load_after_the_probe_still_needs_a_new_successful_native_epoch(self):
        state = self.run_vr_cell_example(observer_snapshot(sequence=2, clock=2000))
        previous = state['testExtensionReadCursors']['world_observer']
        state['ownedWorldGeneration'] = 3
        lifecycle = {'schemaVersion': 1, 'sessionId': previous['session'], 'loadGeneration': 2,
                     'loading': False, 'loadSucceeded': True, 'producerMonotonicNs': 2500}
        state['ownedLoadTransition'] = {'completed': True, 'worldGeneration': 3, 'afterGame': state['game'],
                                        'events': [{'seq': 13, 'topic': 'world_observer.lifecycle', 'data': lifecycle}]}
        current = {**previous, 'worldGeneration': 3, 'epoch': 2, 'sequence': 3, 'clock': 3000}
        self.assertEqual(inspect_extension.confirm_observer_epoch(state, current), 13)
        inspect_extension.require_fresh_snapshot(previous, current)
        with self.assertRaisesRegex(ValueError, 'unexpected native world transition'):
            inspect_extension.require_fresh_snapshot(previous, {**current, 'epoch': 1})
        lifecycle['loadSucceeded'] = False
        with self.assertRaisesRegex(ValueError, 'current native lifecycle epoch'):
            inspect_extension.confirm_observer_epoch(state, current)

    def test_first_snapshot_requires_an_observed_lifecycle_event(self):
        session = self.prepare_session()
        session.state['initialWorldTransition']['events'].clear()
        self.assert_unconfirmed_world(session)

    def test_a_first_sample_with_the_right_session_and_wrong_world_is_refused(self):
        self.snapshots[0]['loadGeneration'] = 99
        for row in self.snapshots[0]['refs'] + self.snapshots[0]['nodes']:
            row['identity']['loadGeneration'] = 99
        self.assert_unconfirmed_world(self.prepare_session())

    def test_disposable_alias_rejects_another_incarnation_of_the_same_form(self):
        self.request['refs'] = [{'fixtureTag': 'TestNpc'}]
        self.request['nodes'][0]['ref'] = {'fixtureTag': 'TestNpc'}
        resolve = Mock(return_value=('0xFF000D08', {'sessionId': 'synthetic-session', 'loadGeneration': 1,
                                                  'runtimeHandle': 1048576}))
        concrete, witnesses = inspect_extension.bind_observer_targets(self.export, self.request, resolve)
        self.assertEqual(concrete['refs'], ['0xFF000D08'])
        self.assertEqual(concrete['nodes'][0]['ref'], '0xFF000D08')
        self.assertEqual(resolve.call_count, 2)
        snapshot = observer_snapshot()
        snapshot['refs'][0]['identity']['form'] = snapshot['nodes'][0]['identity']['form'] = '0xFF000D08'
        snapshot['nodes'][0]['form'] = '0xFF000D08'
        inspect_extension._observer_rows(concrete, snapshot, witnesses)
        snapshot['refs'][0]['identity']['runtimeHandle'] = 999
        with self.assertRaisesRegex(ValueError, 'different disposable actor'):
            inspect_extension._observer_rows(concrete, snapshot, witnesses)

    def test_actual_observer_ref_and_node_wire_runs_without_native_bindings(self):
        session = self.prepare_session()
        self.run_scenario(session)
        saved = json.loads((self.directory / 'step-000.json').read_text())
        self.assertIsNone(saved['result']['producerFrame'])
        self.assertNotIn('process', saved['result'])
        self.assertNotIn('readOnly', saved['result'])
        self.assertEqual(saved['result']['nodes'][0]['world']['translation'], [1.0, 2.0, 3.0])
        self.assertEqual(saved['evidence']['provider']['sample']['sequence'], 1)
        self.assertEqual(saved['evidence']['game']['birth'], GAME['birth'])
        self.assertEqual(session.state['checks'][0]['result'], 'passed')
        self.assertEqual([call.args[1]['kind'] for call in session.tool.call_args_list],
                         ['extensions', 'world_observer', 'world_observer'])

    def test_owned_pid_birth_wire_runs_without_native_bindings(self):
        self.use_owned()
        session = self.prepare_session()
        self.run_scenario(session)
        saved = json.loads((self.directory / 'step-000.json').read_text())
        self.assertEqual(saved['result']['process']['createdFileTime100ns'], GAME['birth'])
        self.assertEqual(saved['result']['subject']['runtime']['assignmentCount'], 0)
        self.assertEqual(session.state['testExtensionReadCursors']['example_state']['epoch'], 2)
        self.assertEqual(session.state['checks'][0]['result'], 'passed')

    def test_owned_malformed_foreign_unavailable_or_wrong_typed_reply_fails(self):
        mutations = [
            ('boolean-schema', lambda r: r.update(schemaVersion=True)),
            ('foreign-pid', lambda r: r['process'].update(pid=99)),
            ('foreign-birth', lambda r: r['process'].update(createdFileTime100ns=301)),
            ('wrong-provider', lambda r: r.update(provider='other_state')),
            ('wrong-version', lambda r: r.update(providerVersion='1.2.4')),
            ('unavailable', lambda r: r.update(available=False)),
            ('not-ok', lambda r: r.update(ok=False)),
            ('missing-sample', lambda r: r.pop('sample')),
            ('wrong-phase', lambda r: r['sample'].update(phase='listener_thread')),
            ('wrong-epoch', lambda r: r['sample'].update(lifecycleEpoch=3)),
            ('boolean-sequence', lambda r: r['sample'].update(sequence=True)),
            ('missing-clock', lambda r: r['sample'].pop('producerMonotonicNs')),
            ('missing-clock-basis', lambda r: r['sample'].pop('clock')),
            ('boolean-count', lambda r: r['subject']['runtime'].update(assignmentCount=False)),
        ]
        self.use_owned()
        for name, mutate in mutations:
            with self.subTest(name=name):
                reply = owned_snapshot()
                mutate(reply)
                self.snapshots = [reply]
                session = self.prepare_session()
                with self.assertRaises(ValueError):
                    self.run_scenario(session)
                self.assertEqual(session.state['checks'][-1]['result'], 'failed')
                self.assertEqual(session.state['testExtensionAttempts']['steps:0']['status'], 'intent')
                # Do not keep one subcase's preservation directory in the next.
                for f in (self.directory / 'test-extensions').iterdir():
                    f.unlink()
                (self.directory / 'test-extensions').rmdir()

    def test_observer_foreign_session_or_reference_and_missing_node_are_refused(self):
        mutations = [
            ('foreign-session', lambda r: r.update(sessionId='foreign-session')),
            ('foreign-ref', lambda r: r['refs'][0]['identity'].update(form='0x15')),
            ('wrong-load', lambda r: r['refs'][0]['identity'].update(loadGeneration=2)),
            ('missing-node', lambda r: r.update(nodes=[])),
            ('wrong-tree', lambda r: r['nodes'][0].update(firstPerson=True)),
            ('unavailable-ref', lambda r: r['refs'][0].update(status='unavailable')),
            ('wrong-units', lambda r: r.update(units='metres')),
        ]
        for name, mutate in mutations:
            with self.subTest(name=name):
                reply = observer_snapshot()
                mutate(reply)
                self.snapshots = [reply]
                session = self.prepare_session()
                with self.assertRaises(ValueError):
                    self.run_scenario(session)
                self.assertNotIn('testExtensionReadCursors', session.state)
                for f in (self.directory / 'test-extensions').iterdir():
                    f.unlink()
                (self.directory / 'test-extensions').rmdir()

    def test_replayed_sequence_or_regressed_clock_cannot_be_second_observation(self):
        self.use_owned()
        for sequence, clock in [(1, 2000), (2, 999)]:
            with self.subTest(sequence=sequence, clock=clock):
                self.snapshots = [owned_snapshot(), owned_snapshot(sequence, clock)]
                session = self.prepare_session(repetitions=2)
                with self.assertRaisesRegex(ValueError, 'replay|transition'):
                    self.run_scenario(session)
                self.assertEqual([c['result'] for c in session.state['checks']], ['passed', 'failed'])
                self.assertEqual(session.state['testExtensionReadCursors']['example_state']['sequence'], 1)
                for f in (self.directory / 'test-extensions').iterdir():
                    f.unlink()
                (self.directory / 'test-extensions').rmdir()

    def test_increasing_samples_preserve_raw_observations_and_cursor(self):
        self.use_owned()
        self.snapshots = [owned_snapshot(), owned_snapshot(2, 2000)]
        session = self.prepare_session(repetitions=2)
        self.run_scenario(session)
        self.assertEqual([c['result'] for c in session.state['checks']], ['passed', 'passed'])
        self.assertEqual(session.state['testExtensionReadCursors']['example_state']['sequence'], 2)
        self.assertEqual(json.loads((self.directory / 'step-001.json').read_text())['result']['sample']['sequence'], 2)

    def test_descriptor_ambiguity_schema_change_and_readonly_mismatch_block_snapshot(self):
        self.use_owned()
        descriptor = {'readOnly': True, 'inputSchema': copy.deepcopy(self.export['inputSchema'])}
        registries = [
            {'extensions': []},
            {'extensions': [{'kind': 'example_state', 'descriptor': descriptor},
                            {'kind': 'EXAMPLE_STATE', 'descriptor': descriptor}]},
            {'extensions': [{'kind': 'example_state', 'descriptor': {**descriptor, 'readOnly': False}}]},
            {'extensions': [{'kind': 'example_state', 'descriptor': {
                **descriptor, 'inputSchema': {**descriptor['inputSchema'], 'required': ['kind']}}}]},
        ]
        for registry in registries:
            with self.subTest(registry=registry):
                self.registry = registry
                session = self.prepare_session()
                with self.assertRaisesRegex(ValueError, 'registration'):
                    self.run_scenario(session)
                self.assertEqual(session.tool.call_count, 1)
                self.assertNotIn('testExtensionAdmission', session.state)
                for f in (self.directory / 'test-extensions').iterdir():
                    f.unlink()
                (self.directory / 'test-extensions').rmdir()

    def test_missing_ambiguous_or_hash_mismatched_module_blocks_capabilities(self):
        self.use_owned()
        cases = [([], IMAGE),
                 ([r'C:\One\ExampleState.dll', r'C:\Two\ExampleState.dll'], IMAGE),
                 ([r'C:\Synthetic\ExampleState.dll'], {**IMAGE, 'sha256': 'b' * 64})]
        for paths, image in cases:
            with self.subTest(paths=paths, image=image):
                self.module_paths, self.image = paths, image
                session = self.prepare_session()
                with self.assertRaisesRegex(ValueError, 'module|pin'):
                    self.run_scenario(session)
                self.assertEqual(session.tool.call_count, 1)
                self.assertNotIn('testExtensionAdmission', session.state)
                for f in (self.directory / 'test-extensions').iterdir():
                    f.unlink()
                (self.directory / 'test-extensions').rmdir()

    def test_capability_version_or_missing_observer_domain_blocks_snapshot(self):
        self.capabilities['domains']['nodes'] = False
        session = self.prepare_session()
        with self.assertRaisesRegex(ValueError, 'domains'):
            self.run_scenario(session)
        self.assertEqual(session.tool.call_count, 2)

    def test_provider_image_cannot_change_while_capabilities_are_read(self):
        self.use_owned()
        session = self.prepare_session()
        plain_tool = session.tool.side_effect

        def tool(name, request, **options):
            response = plain_tool(name, request, **options)
            if request.get('action') == 'capabilities':
                self.module_paths.clear()
            return response

        session.tool.side_effect = tool
        with (patch.object(Backend, 'guard_world'),
              patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(mapped_images, 'collect', side_effect=self.collect_modules)):
            with self.assertRaisesRegex(ValueError, 'module'):
                test_extension.qualify(session, time.monotonic() + 5)
        self.assertEqual(session.tool.call_count, 2)
        self.assertNotIn('testExtensionAdmission', session.state)

    def test_world_observer_physics_cannot_be_exported_as_readonly_snapshot(self):
        self.export['inputs'].append('physics')
        self.export['inputSchema']['properties']['physics'] = {
            'type': 'object', 'additionalProperties': False, 'properties': {}}
        with self.assertRaisesRegex(ValueError, 'state-changing'):
            self.prepare_session()

    def test_undeclared_routing_or_physics_arguments_are_rejected_before_dispatch(self):
        for key, value in [('physics', {'captureAction': 'start'}),
                           ('action', 'mutate'), ('kind', 'other_state'), ('timeoutMs', 3000)]:
            with self.subTest(key=key):
                self.request = {**GEOMETRY, key: value}
                with self.assertRaisesRegex(ValueError, 'undeclared'):
                    self.prepare_session()

    def test_uncertain_snapshot_step_is_not_replayed(self):
        self.use_owned()
        session = self.prepare_session()
        self.snapshots = []
        # Force one unknown callback outcome after successful admission.
        original = session.tool.side_effect
        def unavailable(name, args, **kwargs):
            if args.get('action') == 'snapshot':
                raise TimeoutError('snapshot outcome unknown')
            return original(name, args, **kwargs)
        session.tool.side_effect = unavailable
        with (patch.object(Backend, 'guard_world'),
              patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(mapped_images, 'collect', side_effect=self.collect_modules)):
            with self.assertRaisesRegex(TimeoutError, 'outcome unknown'):
                scenarios.execute(session, self.scenario)
            step = self.scenario['steps'][0]
            session.state['activeScenarioStep'] = step_identity('steps', 0, step)
            with self.assertRaisesRegex(ValueError, 'never replay'):
                test_extension.execute(session, step, time.monotonic() + 5)
        self.assertEqual(sum(c.args[1].get('action') == 'snapshot' for c in session.tool.call_args_list), 1)


class ObserverGeometryContractTests(unittest.TestCase):
    """Native geometry is stricter than an export's arbitrary number[] fields."""

    def validate(self, raw, request=GEOMETRY):
        inspect_extension._observer_rows(request, raw, {})

    @staticmethod
    def replace(raw, path, value):
        for key in path[:-1]:
            raw = raw[key]
        raw[path[-1]] = value

    def test_all_native_vectors_require_exact_three_finite_numbers(self):
        paths = [('refs', 0, 'position'), ('refs', 0, 'anglesRadians'),
                 ('refs', 0, 'sceneTransform', 'translation'),
                 ('nodes', 0, 'world', 'translation'), ('nodes', 0, 'local', 'translation'),
                 ('nodes', 0, 'worldBound', 'center')]
        for path in paths:
            for value in ([], [1, 2], [1, 2, 3, 4], [True, 2, 3], ['1', 2, 3],
                          [float('nan'), 2, 3], [1, float('inf'), 3], [1, 2, -float('inf')]):
                with self.subTest(path=path, value=value):
                    raw = observer_snapshot()
                    self.replace(raw, path, value)
                    with self.assertRaisesRegex(ValueError, 'finite native'):
                        self.validate(raw)

    def test_all_transform_matrices_and_scales_are_checked(self):
        paths = [('refs', 0, 'sceneTransform'), ('nodes', 0, 'world'), ('nodes', 0, 'local')]
        for path in paths:
            for field, values in (
                ('rotationRowMajor', ([], [1] * 8, [1] * 10, [True] + [0] * 8,
                                      [float('nan')] + [0] * 8, [float('inf')] + [0] * 8)),
                ('scale', (None, True, '1', float('nan'), float('inf'))),
            ):
                for value in values:
                    with self.subTest(path=path, field=field, value=value):
                        raw = observer_snapshot()
                        self.replace(raw, (*path, field), value)
                        with self.assertRaises(ValueError):
                            self.validate(raw)
        for value in (None, True, '1', float('nan'), float('inf')):
            with self.subTest(referenceScale=value):
                raw = observer_snapshot()
                raw['refs'][0]['scale'] = value
                with self.assertRaisesRegex(ValueError, 'finite native reference scale'):
                    self.validate(raw)

    def test_native_zero_and_signed_scene_scales_remain_observable(self):
        raw = observer_snapshot()
        raw['refs'][0]['scale'] = 0
        raw['refs'][0]['sceneTransform']['scale'] = 0
        raw['nodes'][0]['local']['scale'] = -1
        raw['nodes'][0]['world']['scale'] = -1
        self.validate(raw)

    def test_native_fields_cannot_be_omitted_or_retyped(self):
        fields = {'refs': ('position', 'anglesRadians', 'scale', 'sceneTransform', 'loaded3D', 'deleted', 'disabled'),
                  'nodes': ('world', 'local', 'worldBound', 'sceneCollisionObjectPresent')}
        for kind, names in fields.items():
            for name in names:
                with self.subTest(kind=kind, missing=name):
                    raw = observer_snapshot()
                    raw[kind][0].pop(name)
                    with self.assertRaises(ValueError):
                        self.validate(raw)
        for field in ('loaded3D', 'deleted', 'disabled'):
            for value in (0, 1, 'false', None):
                with self.subTest(flag=field, value=value):
                    raw = observer_snapshot()
                    raw['refs'][0][field] = value
                    with self.assertRaisesRegex(ValueError, 'native booleans'):
                        self.validate(raw)
        for value in (0, 1, 'false', None):
            with self.subTest(collisionFlag=value):
                raw = observer_snapshot()
                raw['nodes'][0]['sceneCollisionObjectPresent'] = value
                with self.assertRaisesRegex(ValueError, 'native boolean'):
                    self.validate(raw)

    def test_bound_radius_is_nonnegative_and_transform_objects_are_complete(self):
        for value in (-1, True, '1', None, float('nan'), float('inf')):
            with self.subTest(radius=value):
                raw = observer_snapshot()
                raw['nodes'][0]['worldBound']['radius'] = value
                with self.assertRaisesRegex(ValueError, 'finite and nonnegative'):
                    self.validate(raw)
        for path in (('refs', 0, 'sceneTransform'), ('nodes', 0, 'world'), ('nodes', 0, 'local')):
            for value in (None, [], {'translation': [1, 2, 3]},
                          {'translation': [1, 2, 3], 'rotationRowMajor': [1] * 9}):
                with self.subTest(path=path, transform=value):
                    raw = observer_snapshot()
                    self.replace(raw, path, value)
                    with self.assertRaisesRegex(ValueError, 'native .* transform'):
                        self.validate(raw)

    def test_shape_checks_apply_even_when_result_types_do_not_select_the_field(self):
        export = observer_export()
        export['resultTypes'] = {'refs.0.position': 'number[]'}
        raw = observer_snapshot()
        raw['nodes'][0]['world']['rotationRowMajor'] = [1, 0]
        with self.assertRaisesRegex(ValueError, 'rotationRowMajor'):
            inspect_extension.snapshot_cursor(export, GEOMETRY, raw, GAME, 1,
                                              {'session': 'synthetic-session'}, None)

    def test_unloaded_reference_is_valid_readable_state_without_node_geometry(self):
        raw = observer_snapshot()
        raw['refs'][0].update(loaded3D=False, sceneTransform=None,
                              rootIdentity={'sampledRootToken': None, 'firstPerson': False})
        raw['nodes'] = []
        self.validate(raw, {'refs': ['0x00000014']})
        older = copy.deepcopy(raw)
        older['refs'][0].pop('rootIdentity')
        self.validate(older, {'refs': ['0x00000014']})
        for loaded, transform in ((True, None), (False, observer_transform())):
            with self.subTest(loaded=loaded):
                invalid = copy.deepcopy(raw)
                invalid['refs'][0].update(loaded3D=loaded, sceneTransform=transform)
                with self.assertRaises(ValueError):
                    self.validate(invalid, {'refs': ['0x00000014']})

    def test_old_native_format_without_new_root_tokens_and_zero_bound_remain_valid(self):
        for version in ('0.1.0', '0.2.6', '0.3.0-se104', '0.3.1-se104-candidate'):
            with self.subTest(version=version):
                raw = observer_snapshot()
                raw['observerVersion'] = version
                raw['nodes'][0]['worldBound']['radius'] = 0
                raw['refs'][0]['disabled'] = True
                raw['physics'] = {'status': 'unavailable', 'reason': 'Not sampled'}
                raw['render'] = {'status': 'unavailable', 'reason': 'Not sampled'}
                original = copy.deepcopy(raw)
                export = observer_export()
                export['providerVersion'] = version
                inspect_extension.snapshot_cursor(export, GEOMETRY, raw, GAME, 1,
                                                  {'session': 'synthetic-session'}, None)
                self.assertEqual(raw, original)
                self.assertIs(raw['nodes'][0]['sceneCollisionObjectPresent'], False)

    def test_optional_sampled_root_identity_must_agree_with_loaded_tree(self):
        raw = observer_snapshot()
        for kind in ('refs', 'nodes'):
            raw[kind][0]['rootIdentity'] = {'sampledRootToken': 1, 'firstPerson': False}
        self.validate(raw)
        for kind in ('refs', 'nodes'):
            for root in ({'sampledRootToken': None, 'firstPerson': False},
                         {'sampledRootToken': True, 'firstPerson': False},
                         {'sampledRootToken': 0, 'firstPerson': False},
                         {'sampledRootToken': 1, 'firstPerson': True}, None):
                with self.subTest(kind=kind, root=root):
                    invalid = copy.deepcopy(raw)
                    invalid[kind][0]['rootIdentity'] = root
                    with self.assertRaisesRegex(ValueError, 'root availability or tree'):
                        self.validate(invalid)


if __name__ == '__main__':
    unittest.main()
