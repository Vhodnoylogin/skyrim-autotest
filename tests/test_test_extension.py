"""Exercise declarative extensions through the normal scenario executor offline."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_extension, scenario_evidence, scenarios, test_extension
from skyrim_autotest.platform import Backend
from skyrim_autotest.restart_budget import digest, step_identity
from test_inspect_extension import IMAGE, owned_capabilities, owned_export, owned_snapshot


BINDING = {
    'id': 'load-order.mod-index', 'script': 'Game', 'function': 'GetModByName',
    'scope': 'global', 'params': ['string'], 'returnType': 'int', 'effect': 'read',
    'actorSelf': False, 'actorArgs': [], 'raceArgs': [], 'completion': 'native-return',
}
EXTENSION = {
    'abiVersion': 1, 'id': 'example.load-order', 'version': '1.0.0', 'editions': ['se', 'vr'],
    'exports': {'mod-index': {'kind': 'native-binding', 'binding': BINDING},
                'spawn': {'kind': 'fixture-npc'}},
}
DESCRIPTION = {'name': 'Game', 'globalFunctions': [
    {'name': 'GetModByName', 'params': [{'type': 'String'}], 'returnType': 'Int', 'native': True},
]}


def step(operation='mod-index', request=None, **fields):
    return {'name': operation, 'tool': 'test-extension',
            'args': {'extension': EXTENSION['id'], 'version': '1.0.0', 'operation': operation,
                     'request': {'args': ['Skyrim.esm']} if request is None else request},
            **fields}


class TestExtensionTests(unittest.TestCase):
    def setUp(self):
        self.sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(self.sandbox.cleanup)
        self.directory = Path(self.sandbox.name)
        self.manifest = copy.deepcopy(EXTENSION)
        self.binding_policy = {'schemaVersion': 1, 'fixtureActorBases': ['0x000A2C91'],
                               'allowedRaceForms': [], 'bindings': [copy.deepcopy(BINDING)]}
        self.configuration = {'game_edition': 'se', 'native_session': {'nativeBindings': self.binding_policy}}
        self.manifest_path = self.directory / 'manifest.json'
        read = step()
        read['assert'] = [{'path': 'result.returned', 'equals': 0}]
        self.scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [read]}
        self.write_manifest()

    def write_manifest(self):
        data = json.dumps(self.manifest).encode('utf-8')
        self.manifest_path.write_bytes(data)
        self.configuration['test_extensions'] = [{'path': str(self.manifest_path),
                                                 'sha256': hashlib.sha256(data).hexdigest()}]

    def prepare(self):
        scenarios.validate(self.scenario)
        return test_extension.prepare(self.configuration, self.scenario)

    def session(self, plan, sources):
        game = {'pid': 41, 'birth': 300, 'path': 'SkyrimSE.exe'}
        session = Mock()
        session.dir = self.directory
        session.state = {'id': 'fixture-run', 'scenarioHash': '1' * 64, 'gameEdition': 'se',
                         'ownedWorldGeneration': 1, 'game': game, 'configuration': self.configuration,
                         'checks': [], 'testProfile': 'owned', 'gameplayBootstrap': {'completed': True},
                         'scenario': self.scenario}
        def set_phase(name, _):
            session.state['phase'] = name
        session.phase.side_effect = set_phase
        test_extension.preserve(session, plan, sources)
        return session

    def test_pinned_external_manifest_runs_as_typed_scenario_step(self):
        plan, sources = self.prepare()
        original = self.manifest_path.read_bytes()
        self.manifest_path.write_text('changed after admission', encoding='utf-8')
        session = self.session(plan, sources)
        session.tool.side_effect = [DESCRIPTION, DESCRIPTION, {'called': True, 'returnedType': 'int', 'returned': 0}]
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True)):
            test_extension.qualify(session, time.monotonic() + 10)
            scenarios.execute(session, self.scenario)
        saved = json.loads((self.directory / 'step-000.json').read_bytes())
        self.assertEqual(saved['result']['returned'], 0)
        self.assertEqual(saved['evidence']['runId'], 'fixture-run')
        self.assertEqual(saved['evidence']['game']['birth'], 300)
        self.assertEqual(saved['evidence']['worldGeneration'], 1)
        self.assertEqual(saved['evidence']['manifestSha256'], hashlib.sha256(original).hexdigest())
        saved_manifest = self.directory / 'test-extensions' / (hashlib.sha256(original).hexdigest() + '.json')
        self.assertEqual(saved_manifest.read_bytes(), original)
        self.assertEqual([item.args[1]['action'] for item in session.tool.call_args_list], ['describe', 'describe', 'call'])
        self.assertEqual(session.state['checks'][0]['result'], 'passed')

    def test_refuses_pin_version_edition_and_unauthorized_binding(self):
        self.manifest_path.write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'differs from its pin'):
            self.prepare()
        self.write_manifest()
        self.scenario['steps'][0]['args']['version'] = '2.0.0'
        with self.assertRaisesRegex(ValueError, 'version or edition'):
            self.prepare()
        self.scenario['steps'][0]['args']['version'] = '1.0.0'
        self.manifest['editions'] = ['vr']
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, 'version or edition'):
            self.prepare()
        self.manifest['editions'] = ['se']
        self.manifest['exports']['mod-index']['binding']['function'] = 'OtherFunction'
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, 'operator-approved binding'):
            self.prepare()

    def test_bad_runtime_metadata_blocks_before_any_native_callback(self):
        session = self.session(*self.prepare())
        bad = copy.deepcopy(DESCRIPTION)
        bad['globalFunctions'][0]['returnType'] = 'Float'
        session.tool.return_value = bad
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True)):
            with self.assertRaisesRegex(ValueError, 'signature'):
                test_extension.qualify(session, time.monotonic() + 10)
        self.assertNotIn('testExtensionAdmission', session.state)
        self.assertEqual([item.args[1]['action'] for item in session.tool.call_args_list], ['describe'])

    def test_uncertain_callback_is_never_replayed_on_same_step(self):
        session = self.session(*self.prepare())
        run_step = self.scenario['steps'][0]
        session.state['activeScenarioStep'] = step_identity('steps', 0, run_step)
        session.state['phase'] = 'scenario: mod-index'
        session.tool.side_effect = [DESCRIPTION, DESCRIPTION, TimeoutError('callback outcome unknown')]
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True)):
            deadline = time.monotonic() + 10
            test_extension.qualify(session, deadline)
            with self.assertRaisesRegex(TimeoutError, 'outcome unknown'):
                test_extension.execute(session, run_step, deadline)
            with self.assertRaisesRegex(ValueError, 'never replay'):
                test_extension.execute(session, run_step, deadline)
        self.assertEqual(session.state['testExtensionAttempts']['steps:0']['status'], 'intent')
        self.assertEqual([item.args[1]['action'] for item in session.tool.call_args_list], ['describe', 'describe', 'call'])

    def test_mutation_needs_earlier_fixture_and_separate_assertion(self):
        mutation = dict(BINDING, id='example.transform', script='SyntheticQuestNative', function='Transform',
                        params=['actor'], returnType='none', effect='mutate', actorArgs=[0])
        self.binding_policy['bindings'].append(mutation)
        self.manifest['exports']['transform'] = {'kind': 'native-binding', 'binding': mutation}
        self.write_manifest()
        asserted = self.scenario['steps'][0]
        mutate = step('transform', {'args': [{'fixtureTag': 'TestNpc'}]}, observe=True)
        self.scenario['steps'] = [mutate, asserted]
        with self.assertRaisesRegex(ValueError, 'earlier owned fixture'):
            self.prepare()
        spawn = step('spawn', {'tag': 'TestNpc', 'base': '0x000A2C91', 'forwardGameUnits': 80,
                              'rightGameUnits': 0}, observe=True)
        self.scenario['steps'] = [spawn, asserted, mutate]
        with self.assertRaisesRegex(ValueError, 'later asserted observation'):
            self.prepare()
        self.scenario['steps'] = [spawn, mutate, asserted]
        plan, _ = self.prepare()
        self.assertEqual(plan['steps:1']['export']['binding']['id'], mutation['id'])

    def test_rejects_polling_and_primitive_type_coercion(self):
        call = self.scenario['steps'][0]
        call['poll'] = True
        with self.assertRaisesRegex(ValueError, 'single-attempt'):
            self.prepare()
        call.pop('poll')
        call['args']['request']['args'] = [False]
        with self.assertRaisesRegex(ValueError, 'bounded UTF-8 String'):
            self.prepare()

    def test_scenario_resolves_fixture_tag_for_single_native_mutation(self):
        mutation = dict(BINDING, id='example.transform', script='SyntheticQuestNative', function='Transform',
                        params=['actor'], returnType='none', effect='mutate', actorArgs=[0])
        observation = dict(mutation, id='example.is-transformed', function='IsTransformed',
                           returnType='bool', effect='read')
        self.binding_policy['bindings'].extend([mutation, observation])
        self.manifest['exports']['transform'] = {'kind': 'native-binding', 'binding': mutation}
        self.manifest['exports']['is-transformed'] = {'kind': 'native-binding', 'binding': observation}
        self.write_manifest()
        fixture = step('spawn', {'tag': 'TestNpc', 'base': '0x000A2C91', 'forwardGameUnits': 80,
                                'rightGameUnits': 0}, observe=True)
        mutate = step('transform', {'args': [{'fixtureTag': 'TestNpc'}]}, observe=True)
        read = step('is-transformed', {'args': [{'fixtureTag': 'TestNpc'}]})
        read['assert'] = [{'path': 'result.returned', 'equals': True}]
        self.scenario['steps'] = [fixture, mutate, read]
        session = self.session(*self.prepare())
        actor = {'reference': '0xFF000D08', 'base': '0x000A2C91'}
        observed = {'actor': {**actor, 'loaded3D': True}, 'incarnation': {'runtimeHandle': 124}}
        registry = {'extensions': [{'kind': 'world_observer', 'descriptor': {'readOnly': True,
                     'inputSchema': {'properties': {'kind': {'const': 'world_observer'},
                                                    'refs': {'type': 'array', 'maxItems': 16}}}}}]}
        transform = {'name': 'SyntheticQuestNative', 'globalFunctions': [
            {'name': 'Transform', 'params': [{'type': 'Actor'}], 'returnType': 'None', 'native': True},
            {'name': 'IsTransformed', 'params': [{'type': 'Actor'}], 'returnType': 'Bool', 'native': True},
        ]}
        calls = []

        def tool(name, request, *, timeout, deadline):
            self.assertLessEqual(timeout, 12)
            self.assertGreater(deadline, time.monotonic())
            if name == 'inspect':
                return registry
            if request['action'] == 'describe':
                return transform if request['script'] == 'SyntheticQuestNative' else DESCRIPTION
            calls.append(request)
            if request['function'] == 'Transform':
                return {'called': True, 'returnedType': 'none', 'returned': None}
            return {'called': True, 'returnedType': 'bool',
                    'returned': any(call['function'] == 'Transform' and call['args'] == request['args'] for call in calls)}

        def spawn(_, request, _deadline, _policy):
            session.state['interactiveActorFixtures'] = {request['tag']: actor}
            return {'fixture': actor}

        session.tool.side_effect = tool
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(test_extension.fixture_actors, '_qualify'),
              patch.object(test_extension.fixture_actors, 'create', side_effect=spawn),
              patch.object(test_extension.fixture_actors, 'require_fixture') as witness,
              patch.object(test_extension.actor_domain, 'observe_actor', return_value=observed)):
            test_extension.qualify(session, time.monotonic() + 10)
            scenarios.execute(session, self.scenario)
        self.assertEqual([request['function'] for request in calls], ['Transform', 'IsTransformed'])
        self.assertEqual(calls[0]['args'], [{'form': actor['reference']}])
        self.assertEqual(witness.call_args.args[1], actor)
        self.assertEqual(session.state['checks'][1]['result'], 'observed')
        self.assertEqual(session.state['checks'][1]['observation']['result']['domainCompletion'], 'unverified')
        self.assertEqual(session.state['checks'][2]['result'], 'passed')

    def effect_fixture(self):
        mutation = dict(BINDING, id='example.mutate', script='SyntheticQuestNative', function='ChangeQuantity',
                        params=['actor'], returnType='none', effect='mutate', actorArgs=[0])
        export = owned_export()
        export.update(inputs=['ref'], responseContract='owned-snapshot-v2',
                      resultTypes={'actor.reference': 'string', 'actor.base': 'string',
                                   'actor.handle': 'integer', 'quantity': 'integer'})
        export['inputSchema']['properties'].update(ref={'type': 'integer', 'minimum': 1, 'maximum': 0xffffffff},
                                                   requestNonce={'type': 'string', 'pattern': '^[0-9a-f]{32}$'})
        self.binding_policy['bindings'].append(mutation)
        self.manifest['exports'].update(change={'kind': 'native-binding', 'binding': mutation}, measure=export)
        self.write_manifest()
        fixture = step('spawn', {'tag': 'TestNpc', 'base': '0x000A2C91', 'forwardGameUnits': 80,
                                'rightGameUnits': 0}, observe=True)
        before = step('measure', {})
        before['assert'] = [{'path': 'result.quantity', 'equals': 1}]
        action = step('change', {'args': [{'fixtureTag': 'TestNpc'}]}, observe=True)
        after = step('measure', {}, timeout=4)
        after['args'].update(effectWitness={'fixtureTag': 'TestNpc', 'referenceInput': 'ref', 'paths': {
            'reference': 'actor.reference', 'base': 'actor.base', 'runtimeHandle': 'actor.handle', 'value': 'quantity'}},
            sampling={'samples': 3, 'intervalSeconds': .2, 'until': {
                'identityPaths': ['actor.handle'], 'assert': [{'path': 'quantity', 'equals': 0}],
                'consecutiveSamples': 1}})
        after['assert'] = [{'path': 'result.convergence.status', 'equals': 'matched'},
                           {'path': 'evidence.effectWitness.delta', 'equals': -1}]
        self.scenario['steps'] = [fixture, before, action, after]
        return export

    def run_effect_fixture(self, session, export, *, replace_at=None, damage_baseline=False):
        actor = {'reference': '0xFF000D08', 'base': '0x000A2C91', 'loaded3D': True, 'sex': 'female'}
        incarnation = {'sessionId': 'synthetic-observer', 'loadGeneration': 2, 'runtimeHandle': 124}
        registry = {'extensions': [
            {'kind': 'world_observer', 'descriptor': {'readOnly': True, 'inputSchema': {'properties': {
                'kind': {'const': 'world_observer'}, 'refs': {'type': 'array', 'maxItems': 16}}}}},
            {'kind': export['provider'], 'descriptor': {'readOnly': True, 'inputSchema': export['inputSchema']}},
        ]}
        capability = {**owned_capabilities(), 'schemaVersion': 2, 'contract': 'owned-snapshot-v2'}
        description = {'name': 'SyntheticQuestNative', 'globalFunctions': [
            {'name': 'ChangeQuantity', 'params': [{'type': 'Actor'}], 'returnType': 'None', 'native': True}]}
        sequence = 0
        self.native_calls, self.observation_requests, self.rows = [], [], []

        def log(kind, **data):
            self.rows.append((kind, copy.deepcopy(data), scenario_evidence.journal_context(session)))

        def tool(name, request, *, timeout, deadline):
            nonlocal sequence
            if request == {'kind': 'extensions'}:
                response = registry
            elif request['action'] == 'capabilities':
                response = capability
            elif name == 'inspect':
                self.observation_requests.append(request)
                sequence += 1
                response = {**owned_snapshot(sequence, sequence * 1000), 'schemaVersion': 2,
                            'contract': 'owned-snapshot-v2', 'actor': {**actor, 'handle': 125 if sequence == replace_at else 124},
                            'quantity': int(sequence < 3)}
                response['sample']['requestNonce'] = request['requestNonce']
            elif request['action'] == 'describe':
                response = description
            else:
                self.native_calls.append(request)
                response = {'called': True, 'returnedType': 'none', 'returned': None}
            session.log('tool', tool=name, args=request, result=response)
            return response

        def spawn(_, request, _deadline, _policy):
            identifier = 'a' * 32
            session.state['interactiveActorFixtures'] = {request['tag']: {
                **actor, 'status': 'created', 'actor': actor, 'incarnation': incarnation, 'runId': session.state['id'],
                'game': session.state['game'], 'worldGeneration': 1, 'creationId': identifier,
                'creationWitness': {'method': 'ObjectReference.PlaceAtMe', 'runId': session.state['id'],
                                    'creationId': identifier, 'reference': actor['reference'], 'base': actor['base'],
                                    'anchor': '0x00000014', 'count': 1, 'nativeReturned': True, 'priorActorCount': 0,
                                    'priorActorsSha256': 'b' * 64}}}
            return {'fixture': actor}

        def boundary(_, index, step):
            if damage_baseline and index == 1:
                (session.dir / 'step-001.json').write_text('{}', encoding='utf-8')

        session.tool.side_effect = tool
        session.log.side_effect = log
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(inspect_extension, '_module', return_value=IMAGE),
              patch.object(test_extension.fixture_actors, '_qualify'),
              patch.object(test_extension.fixture_actors, 'create', side_effect=spawn),
              patch.object(test_extension.actor_domain, 'observe_actor', return_value={'actor': actor, 'incarnation': incarnation}),
              patch('skyrim_autotest.boundary_collection.after_step', side_effect=boundary)):
            scenarios.execute(session, self.scenario)

    def test_effect_witness_joins_receipts_and_awaits_the_same_npc_after_one_mutation(self):
        export = self.effect_fixture()
        session = self.session(*self.prepare())
        self.run_effect_fixture(session, export)
        saved = json.loads((self.directory / 'step-003.json').read_bytes())
        witness = saved['evidence']['effectWitness']
        self.assertEqual((witness['beforeValue'], witness['afterValue'], witness['delta']), (1, 0, -1))
        for key in ('baseline', 'mutation'):
            for pin in ('receipt', 'response'):
                file = witness[key][pin]
                self.assertEqual(hashlib.sha256((self.directory / file['file']).read_bytes()).hexdigest(), file['sha256'])
        self.assertEqual(len(self.native_calls), 1)
        self.assertEqual(self.native_calls[0]['args'], [{'form': witness['actor']['reference']}])
        self.assertEqual([req['ref'] for req in self.observation_requests], [int(witness['actor']['reference'], 16)] * 3)
        native, scope = next((row, scope) for kind, row, scope in self.rows
                             if kind == 'tool' and row['args'].get('function') == 'ChangeQuantity')
        invocation, mark_scope = next((row, scope) for kind, row, scope in self.rows if kind == 'interactive-binding-invocation')
        self.assertEqual(scope, mark_scope)
        self.assertEqual(scope['receiptId'], witness['mutation']['receiptId'])
        self.assertEqual(invocation['requestSha256'], digest(native['args']))
        self.assertEqual(invocation['responseSha256'], digest(native['result']))

    def test_effect_witness_refuses_modified_baseline_before_mutation(self):
        export = self.effect_fixture()
        with self.assertRaisesRegex(ValueError, 'response byte hash differs'):
            self.run_effect_fixture(self.session(*self.prepare()), export, damage_baseline=True)
        self.assertEqual(self.native_calls, [])

    def test_effect_plan_refuses_mutating_a_different_declared_fixture(self):
        self.effect_fixture()
        second = copy.deepcopy(self.scenario['steps'][0])
        second['args']['request']['tag'] = 'OtherNpc'
        self.scenario['steps'][2]['args']['request']['args'] = [{'fixtureTag': 'OtherNpc'}]
        self.scenario['steps'].insert(1, second)
        with self.assertRaisesRegex(ValueError, 'exactly its declared actor fixture'):
            self.prepare()

    def test_effect_witness_stops_delayed_readback_at_wrong_actor(self):
        export = self.effect_fixture()
        session = self.session(*self.prepare())
        with self.assertRaisesRegex(ValueError, 'different native actor'):
            self.run_effect_fixture(session, export, replace_at=3)
        partial = json.loads((session.dir / session.state['testExtensionAttempts']['steps:3']['seriesArtifact']).read_bytes())
        self.assertEqual(len(self.native_calls), 1)
        self.assertEqual(partial['failure']['stage'], 'effect_witness')
        self.assertEqual(partial['result']['count'], 1)
        self.assertEqual(partial['result']['convergence']['status'], 'unavailable')
        self.assertIn('mutation', partial['evidence']['effectWitness'])
