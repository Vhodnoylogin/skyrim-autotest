"""Exercise declarative extensions through the normal scenario executor offline."""
import copy
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import tempfile
import time
from types import MethodType
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import effect_archive, inspect_extension, mapped_images, runner, scenario_evidence, scenarios, test_extension
from skyrim_autotest.platform import Backend
from skyrim_autotest.restart_budget import digest, step_identity
from test_inspect_extension import IMAGE, mapped_image, owned_capabilities, owned_export, owned_snapshot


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

    def test_native_module_declarations_are_frozen_for_selected_operations(self):
        clause = [{'basename': 'subject.dll', 'sha256': 'a' * 64}]
        self.manifest['exports']['mod-index']['requiredModules'] = clause
        self.manifest['exports']['spawn']['requiredModules'] = [{'basename': 'other.dll', 'sha256': 'b' * 64}]
        self.write_manifest()
        plan, sources = self.prepare()
        self.assertEqual(plan['steps:0']['export']['requiredModules'], clause)
        self.assertEqual(sources[plan['steps:0']['manifestSha256']], self.manifest_path.read_bytes())
        described, = test_extension.describe_plan(plan)['operations']
        self.assertEqual(described['requiredModules'], clause)
        self.assertEqual(described['operation'], 'mod-index')
        self.assertEqual(described['steps'], [plan['steps:0']['step']])

    def test_invalid_or_ambiguous_native_module_declarations_are_refused(self):
        valid = {'basename': 'subject.dll', 'sha256': 'a' * 64}
        cases = ([], None, [valid] * 17, [valid, valid],
                 [{**valid, 'basename': 'Subject.DLL'}], [{**valid, 'basename': 'Data/subject.dll'}],
                 [{**valid, 'basename': 'subject.exe'}], [{**valid, 'sha256': 'A' * 64}],
                 [{**valid, 'path': 'subject.dll'}])
        for clause in cases:
            with self.subTest(clause=clause):
                self.manifest['exports']['mod-index']['requiredModules'] = clause
                self.write_manifest()
                with self.assertRaisesRegex(ValueError, 'Extension requiredModules|Duplicate extension requiredModules'):
                    self.prepare()

    def test_repeated_reads_keep_step_details_and_check_other_provider_declarations(self):
        self.manifest['exports'] = {'first': owned_export(), 'second': owned_export()}
        self.scenario['steps'] = [step(name, {}, **{'assert': [{'path': 'result.ok', 'equals': True}]})
                                  for name in ('first', 'first', 'second')]
        self.write_manifest()
        plan, _ = self.prepare()
        first, second = test_extension.describe_plan(plan)['operations']
        self.assertEqual([s['index'] for s in first['steps']], [0, 1])
        self.assertEqual(second['steps'], [plan['steps:2']['step']])
        self.assertEqual(first['provider'], second['provider'])
        self.manifest['exports']['second']['providerVersion'] = '1.2.4'
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, 'Conflicting contracts'):
            self.prepare()

    def test_required_modules_extend_the_strict_inspect_export_without_weakening_it(self):
        export = owned_export()
        export['requiredModules'] = [{'basename': 'subject.dll', 'sha256': 'a' * 64}]
        self.manifest['exports']['mod-index'] = export
        self.scenario['steps'][0]['args']['request'] = {}
        self.write_manifest()
        plan, _ = self.prepare()
        operation, = test_extension.describe_plan(plan)['operations']
        self.assertEqual(operation['provider']['module'], export['providerModule'])
        self.assertEqual(operation['requiredModules'], export['requiredModules'])
        export['extraField'] = True
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, 'exact provider and snapshot contract'):
            self.prepare()

    def session(self, plan, sources):
        game = {'pid': 41, 'birth': 300, 'path': 'SkyrimSE.exe'}
        session = Mock()
        session.dir = self.directory
        session.state = {'id': 'fixture-run', 'scenarioHash': '1' * 64, 'gameEdition': self.configuration['game_edition'],
                         'ownedWorldGeneration': 1, 'game': game, 'port': 8800, 'configuration': self.configuration,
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
        self.assertEqual(saved['evidence']['port'], 8800)
        self.assertEqual(saved['evidence']['manifestSha256'], hashlib.sha256(original).hexdigest())
        saved_manifest = self.directory / 'test-extensions' / (hashlib.sha256(original).hexdigest() + '.json')
        self.assertEqual(saved_manifest.read_bytes(), original)
        self.assertEqual([item.args[1]['action'] for item in session.tool.call_args_list], ['describe', 'describe', 'call'])
        self.assertEqual(session.state['checks'][0]['result'], 'passed')

    def test_changed_listener_requires_fresh_admission_before_dispatch(self):
        session = self.session(*self.prepare())
        ports = []

        def send(name, args, **kwargs):
            port, fenced = runner.devbench_endpoint(session)
            self.assertTrue(fenced)
            ports.append((args['action'], port))
            return DESCRIPTION if args['action'] == 'describe' else {
                'called': True, 'returnedType': 'int', 'returned': 0}

        session.tool.side_effect = send
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True)):
            test_extension.qualify(session, time.monotonic() + 10)
            session.state['port'] = 8801
            scenarios.execute(session, self.scenario)
        admissions = [call.kwargs['port'] for call in session.log.call_args_list
                      if call.args[0] == 'test-extension-admitted']
        self.assertEqual(admissions, [8800, 8801])
        self.assertEqual(ports, [('describe', 8800), ('describe', 8801), ('describe', 8801), ('call', 8801)])
        self.assertEqual(session.state['testExtensionAdmission']['port'], 8801)
        self.assertEqual(runner.devbench_endpoint(session), (8801, False))

    def test_cannot_dispatch_after_port_changes_during_health_check(self):
        session = self.session(*self.prepare())
        session.heartbeat_failed.is_set.return_value = False
        received = []

        def request(port, route, *args, **kwargs):
            received.append((port, route))
            if route == 'api/health':
                session.state['port'] = 8801
                return {'pid': session.state['game']['pid']}
            self.fail('Tool request must not be sent after changing listener')

        with (runner.fence_devbench(session), patch.object(runner.transport, 'request', side_effect=request),
              patch.object(runner.native, 'alive', return_value=True)):
            with self.assertRaisesRegex(runner.Blocked, 'endpoint or owned world changed'):
                runner.Session.tool(session, 'papyrus', {'action': 'call'})
        self.assertEqual(received, [(8800, 'api/health')])

    def test_reply_keeps_dispatched_port_when_listener_changes_before_return(self):
        session = self.session(*self.prepare())
        session.heartbeat_failed.is_set.return_value = False
        calls = []

        def request(port, route, *args, **kwargs):
            calls.append((port, route))
            if route == 'api/health':
                return {'pid': session.state['game']['pid']}
            session.state['port'] = 8801
            return {'called': True}

        with (runner.fence_devbench(session), patch.object(runner.transport, 'request', side_effect=request),
              patch.object(runner.native, 'alive', return_value=True)):
            with self.assertRaisesRegex(runner.Blocked, 'endpoint or owned world changed'):
                runner.Session.tool(session, 'papyrus', {'action': 'call'})
        self.assertEqual(calls, [(8800, 'api/health'), (8800, 'api/tool/papyrus')])
        self.assertEqual(session.log.call_args.kwargs['port'], 8800)
        self.assertEqual(session.log.call_args.kwargs['result'], {'called': True})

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

    def test_declared_provider_refuses_a_different_dll_pin_at_the_staged_target(self):
        export = owned_export()
        self.manifest['exports']['inspect'] = export
        self.write_manifest()
        self.scenario['steps'] = [step('inspect', {})]
        self.scenario['steps'][0]['assert'] = [{'path': 'result.subject.runtime.assignmentCount', 'min': 1}]
        self.prepare()  # A provider already installed in MO2 is checked inside the owned game.
        self.configuration['staged_plugins'] = [
            {'destination': r'skse\PLUGINS\EXAMPLESTATE.DLL', 'source': 'offline-fixture.dll', 'sha256': IMAGE['sha256']},
            {'destination': 'docs/ExampleState.dll', 'source': 'unused-fixture.dll', 'sha256': 'e' * 64},
        ]
        self.prepare()
        self.configuration['staged_plugins'][0]['sha256'] = 'e' * 64
        with self.assertRaisesRegex(ValueError, 'Staged DLL SHA-256 conflicts with the test extension provider pin: ExampleState.dll'):
            self.prepare()

    def test_different_selected_inspect_providers_can_share_only_one_digest_for_a_dll(self):
        first, second = owned_export(), owned_export()
        second['provider'] = 'example_alternate'
        second['inputSchema']['properties']['kind']['const'] = second['provider']
        second['providerModule']['basename'] = 'examplestate.dll'
        self.manifest['exports'].update(first=first, second=second)
        self.scenario['steps'] = [step(operation, {}, observe=True) for operation in ('first', 'second')]
        self.scenario['steps'][-1]['assert'] = [{'path': 'result.subject.runtime.assignmentCount', 'min': 1}]
        self.write_manifest()
        self.prepare()
        second['providerModule']['sha256'] = 'b' * 64
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, 'Conflicting test extension provider SHA-256 pins: ExampleState.dll'):
            self.prepare()

    def test_selected_dependencies_must_agree_with_each_other_and_staging(self):
        first, second = owned_export(), owned_export()
        second['provider'] = 'another_probe'
        second['inputSchema']['properties']['kind']['const'] = second['provider']
        for export in (first, second):
            export['requiredModules'] = [{'basename': 'solver.dll', 'sha256': 'b' * 64}]
        self.manifest['exports'].update(first=first, second=second)
        self.scenario['steps'] = [step(op, {}, observe=True) for op in ('first', 'second')]
        self.scenario['steps'][-1]['assert'] = [{'path': 'result.subject.runtime.assignmentCount', 'min': 1}]
        self.write_manifest()
        self.prepare()
        self.configuration['staged_plugins'] = [
            {'destination': 'SKSE/Plugins/SOLVER.DLL', 'source': 'unused.dll', 'sha256': 'c' * 64}]
        with self.assertRaisesRegex(ValueError, 'SHA-256 conflicts.*solver.dll'):
            self.prepare()
        self.configuration['staged_plugins'].clear()
        second['requiredModules'][0]['sha256'] = 'a' * 64
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, 'Conflicting.*SHA-256 pins.*solver.dll'):
            self.prepare()
        # An operation absent from the plan imposes no dependency.
        self.scenario['steps'] = [self.scenario['steps'][1]]
        self.prepare()

    def agent_session(self):
        self.configuration.pop('native_session')
        self.configuration['interactive_session'] = {'allowedTools': ['test-extension']}
        export = inspect_extension.snapshot_export('example_state', 'ExampleState.dll', IMAGE['sha256'],
                                                   {'playerCell': 'integer'})
        self.manifest['exports']['read'] = export
        self.write_manifest()
        self.scenario['steps'] = [step('read', {}, **{'assert': [{'path': 'result.playerCell', 'min': 1}]})]
        session = self.session(*self.prepare())
        state = session.state
        state['phase'] = 'interactive-session'
        record = state['testExtensionPlan']['steps:0']
        state['testExtensionAdmission'] = dict(game=state['game'], worldGeneration=1, port=state['port'],
                                               planSha256=state['testExtensionPlanSha256'],
                                               observations={'example_state': dict(module=IMAGE, inputSchemaSha256='a' * 64)})
        proof = dict(step=record['step'], manifestSha256=record['manifestSha256'], runId=state['id'],
                     game=state['game'], worldGeneration=1)
        state['testExtensionAttempts'] = {'steps:0': {'status': 'returned', 'evidence': proof}}
        return session

    def test_agent_snapshot_has_independent_intent_and_fresh_command_id(self):
        from skyrim_autotest import interactive
        session = self.agent_session()
        state = session.state
        original = copy.deepcopy(state['testExtensionAttempts'])
        args = {'step': 0}
        wire = json.dumps(dict(schemaVersion=1, operation='tool', tool='test-extension', args=args,
                               timeoutSeconds=10))
        self.assertEqual(interactive._request(wire, state['configuration']['interactive_session'], session)['args'], args)
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(inspect_extension, 'snapshot', side_effect=[
                  ({'playerCell': 100}, {'sequence': 2}), ({'playerCell': 100}, {'sequence': 3})]) as read):
            for i, command in enumerate(('a' * 32, 'b' * 32)):
                reply = test_extension.agent_read(session, args, command, time.monotonic() + 15)
                self.assertEqual(reply['evidence']['interactiveCommandId'], command)
                self.assertEqual(reply['evidence']['sourceStep']['index'], 0)
                self.assertNotIn('step', reply['evidence'])
                self.assertEqual(reply['evidence']['provider']['sample']['sequence'], i + 2)
                self.assertEqual(state['interactiveExtensionAttempts'][command]['status'], 'returned')
                self.assertEqual(read.call_args.args[2], {})
                with self.assertRaisesRegex(ValueError, 'already attempted'):
                    test_extension.agent_read(session, args, command, time.monotonic() + 15)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(state['testExtensionAttempts'], original)
        self.assertNotIn('activeScenarioStep', state)

    def test_agent_snapshot_never_replays_an_uncertain_command(self):
        session = self.agent_session()
        command = 'a' * 32
        args = {'step': 0}
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(inspect_extension, 'snapshot', side_effect=TimeoutError('unknown')) as read):
            with self.assertRaises(TimeoutError):
                test_extension.agent_read(session, args, command, time.monotonic() + 10)
            with self.assertRaisesRegex(ValueError, 'already attempted'):
                test_extension.agent_read(session, args, command, time.monotonic() + 10)
        self.assertEqual(read.call_count, 1)
        self.assertEqual(session.state['interactiveExtensionAttempts'][command]['status'], 'intent')
        self.assertEqual(session.state['testExtensionAttempts']['steps:0']['status'], 'returned')

    def test_agent_rejects_retargeting_and_unavailable_or_mutating_templates(self):
        session = self.agent_session()
        state = session.state
        for args in ({'step': -1}, {'step': 1}, {'step': False}, {'step': 0, 'targetFormId': 20}, {}):
            with self.assertRaises(ValueError):
                test_extension.agent_template(state, args)
        for change in ({'ownedWorldGeneration': 2}, {'testExtensionPlanSha256': '0' * 64},
                       {'testExtensionAttempts': {}}, {'game': {'pid': 42}}):
            with self.assertRaises(ValueError):
                test_extension.agent_template(state | change, {'step': 0})
        for fields in ({'export': {'kind': 'fixture-npc'}}, {'export': EXTENSION['exports']['mod-index']},
                       {'export': owned_export()}, {test_extension.effect_witness.FIELD: {}}):
            plan = copy.deepcopy(state['testExtensionPlan'])
            plan['steps:0'].update(fields)
            changed = state | dict(testExtensionPlan=plan, testExtensionPlanSha256=digest(plan))
            with self.assertRaises(ValueError):
                test_extension.agent_template(changed, {'step': 0})
        state['configuration']['interactive_session']['allowedTools'] = ['inspect']
        with self.assertRaisesRegex(ValueError, 'unpaired'):
            test_extension.agent_read(session, {'step': 0}, 'a' * 32, time.monotonic() + 10)
        self.assertNotIn('interactiveExtensionAttempts', state)

    def test_interactive_plugin_opt_in_requires_a_frozen_template(self):
        from skyrim_autotest import interactive
        settings = dict(sourceId='operator.actions', channelConfig=str(self.directory / 'channel.json'),
                        maximumSeconds=100, allowedTools=['test-extension'])
        with self.assertRaisesRegex(ValueError, 'unpaired'):
            interactive.validate(settings | {'agentInput': {}})
        with self.assertRaisesRegex(ValueError, 'prepared read-only'):
            test_extension.prepare({'interactive_session': settings}, {'steps': []})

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

    def test_subject_sampling_policy_cannot_poll_fixture_creation(self):
        spawn = step('spawn', {'tag': 'TestNpc', 'base': '0x000A2C91'}, poll=True, timeout=5)
        spawn['args']['subjectSampling'] = {'samples': 2, 'intervalSeconds': .2,
                                             'identityPaths': {'actor.form': 'base'}}
        spawn['assert'] = [{'path': 'result.actor.ready', 'equals': True}]
        self.scenario['steps'] = [spawn]
        with self.assertRaisesRegex(ValueError, 'read-only owned-snapshot-v2 inspect export'):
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
              patch.object(test_extension.fixture_actors, 'require_fixture', return_value=actor) as witness,
              patch.object(test_extension.actor_domain, 'observe_actor', return_value=observed)):
            test_extension.qualify(session, time.monotonic() + 10)
            scenarios.execute(session, self.scenario)
        self.assertEqual([request['function'] for request in calls], ['Transform', 'IsTransformed'])
        self.assertEqual(calls[0]['args'], [{'form': actor['reference']}])
        self.assertEqual(witness.call_args.args[1], actor)
        self.assertEqual(session.state['checks'][1]['result'], 'observed')
        self.assertEqual(session.state['checks'][1]['observation']['result']['domainCompletion'], 'unverified')
        self.assertEqual(session.state['checks'][2]['result'], 'passed')

    def effect_fixture(self, *, producer_timing=False):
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
        if producer_timing:
            mutation.update(params=['actor', 'string'], returnType='bool')
            action['args']['request']['args'].append(None)
            pin = export['providerModule']
            self.manifest['exports']['change']['requiredModules'] = [
                {**pin, 'basename': pin['basename'].casefold()}]
            export['inputs'].append('operationNonce')
            export['inputSchema']['properties']['operationNonce'] = {
                'type': 'string', 'pattern': '^[0-9a-f]{32}$'}
            export['resultTypes'].update({'timing': 'object', 'timing.status': 'string'})
            after['args']['effectWitness']['producerTiming'] = {
                'schemaVersion': 1, 'nonceArgument': 1, 'nonceInput': 'operationNonce', 'resultPath': 'timing'}
            after['args']['sampling']['until']['assert'].append({'path': 'timing.status', 'equals': 'completed'})
            self.write_manifest()
        return export

    def run_effect_fixture(self, session, export, *, replace_at=None, damage_baseline=False, archive=False,
                           live_probe=False, timing_capability=True, timing_override=None, mutation_return=True,
                           mutation_timeout=False, replace_provider_after_baseline=False):
        actor = {'reference': '0xFF000D08', 'base': '0x000A2C91', 'loaded3D': True, 'sex': 'female'}
        incarnation = {'sessionId': 'synthetic-observer', 'loadGeneration': 2, 'runtimeHandle': 124}
        registry = {'extensions': [
            {'kind': 'world_observer', 'descriptor': {'readOnly': True, 'inputSchema': {'properties': {
                'kind': {'const': 'world_observer'}, 'refs': {'type': 'array', 'maxItems': 16}}}}},
            {'kind': export['provider'], 'descriptor': {'readOnly': True, 'inputSchema': export['inputSchema']}},
        ]}
        capability = {**owned_capabilities(), 'schemaVersion': 2, 'contract': 'owned-snapshot-v2'}
        producer_timing = 'operationNonce' in export['inputs']
        if producer_timing and timing_capability:
            capability['producerTimingContract'] = 'owned-producer-edges-v1'
        description = {'name': 'SyntheticQuestNative', 'globalFunctions': [
            {'name': 'ChangeQuantity', 'params': [{'type': 'Actor'}], 'returnType': 'None', 'native': True}]}
        if producer_timing:
            method = description['globalFunctions'][0]
            method.update(params=[{'type': 'Actor'}, {'type': 'String'}], returnType='Bool')
        sequence, observer_sequence, probe_created = 0, 0, False
        self.native_calls, self.observation_requests, self.rows = [], [], []
        game = session.state['game']
        image = IMAGE
        if archive:
            game['path'] = (r'C:\Synthetic\SkyrimVR.exe' if session.state['gameEdition'] == 'vr' else r'C:\Synthetic\SkyrimSE.exe')
            scenario_bytes = json.dumps(self.scenario, indent=2).encode('utf-8')
            (self.directory / 'scenario.json').write_bytes(scenario_bytes)
            session.state.update(id='20261123-120000-abc123', port=8800, scenarioHash=hashlib.sha256(scenario_bytes).hexdigest(),
                                 initialWorldTransition={'completed': True, 'afterGame': game, 'worldGeneration': 1, 'cursor': 10})
            image = {'path': r'C:\Synthetic\ExampleState.dll', 'sha256': IMAGE['sha256'],
                     'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
                     'basis': 'unique loaded module path and stable disk image'}
        pin = export['providerModule']
        required_modules = self.manifest['exports']['change'].get('requiredModules', ())
        if any(required['basename'].casefold() == pin['basename'].casefold() for required in required_modules):
            image = mapped_image('C:\\Synthetic\\' + pin['basename'].casefold(), pin['sha256'])

        def log(kind, **data):
            self.rows.append((kind, copy.deepcopy(data), scenario_evidence.journal_context(session)))

        def tool(name, request, *, timeout, deadline):
            nonlocal sequence, observer_sequence, probe_created
            if request == {'kind': 'extensions'}:
                response = registry
            elif request.get('kind') == 'world_observer':
                observer_sequence += 1
                response = {'ok': True, **incarnation, 'sampleId': observer_sequence, 'refs': [{
                    'identity': {'form': actor['reference'], **incarnation}, 'status': 'available',
                    'deleted': False, 'disabled': False, 'loaded3D': True, 'baseForm': actor['base']}]}
            elif request['action'] == 'capabilities':
                response = capability
            elif name == 'inspect':
                self.observation_requests.append(request)
                sequence += 1
                response = {**owned_snapshot(sequence, sequence * 1000), 'schemaVersion': 2,
                            'contract': 'owned-snapshot-v2', 'actor': {**actor, 'handle': 125 if sequence == replace_at else 124},
                            'quantity': int(sequence < 3)}
                response['sample']['requestNonce'] = request['requestNonce']
                if producer_timing:
                    response['timing'] = {'status': 'idle'}
                    if sequence == 2:
                        response['timing'] = {'status': 'pending'}
                    if sequence >= 3:
                        timing = {'schemaVersion': 1, 'status': 'completed',
                                  'operationNonce': self.native_calls[0]['args'][1],
                                  'actor': {'reference': actor['reference'], 'base': actor['base'], 'runtimeHandle': 124},
                                  'sessionId': f'{game["pid"]}:{game["birth"]}',
                                  'lifecycleEpoch': response['sample']['lifecycleEpoch'], 'clock': response['sample']['clock'],
                                  'edges': [{'kind': 'applied', 'sequence': 1, 'producerMonotonicNs': 1500},
                                            {'kind': 'reset', 'sequence': 2, 'producerMonotonicNs': 2500}]}
                        if timing_override is not None:
                            timing_override(timing)
                        response['timing'] = timing
            elif request['action'] == 'describe':
                response = description
            elif request.get('script') in ('Actor', 'ActorBase'):
                response = {'returned': {'GetSex': 1, 'GetRace': {'formId': '0x00013746'}, 'GetWeight': 50}[request['function']]}
            elif request.get('script') == 'ObjectReference' and request.get('function') == 'PlaceAtMe':
                probe_created = True
                response = {'called': True, 'returnedType': 'form', 'returned': {'formId': '0xFF001234'}}
            else:
                self.native_calls.append(request)
                if mutation_timeout:
                    raise TimeoutError('Synthetic producer dispatch response lost')
                response = {'called': True, 'returnedType': 'bool' if producer_timing else 'none',
                            'returned': mutation_return if producer_timing else None}
            port, fenced = runner.devbench_endpoint(session)
            session.log('tool', tool=name, args=request, result=response, **({'port': port} if fenced else {}))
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

        def events(_port, route, *, timeout):
            prefix = 'api/events?since='
            self.assertTrue(route.startswith(prefix))
            cursor = int(route.removeprefix(prefix))
            index = session.state.get('activeScenarioStep', {}).get('index', 0)
            one = 11 if probe_created else 10
            possible = [(one + 1, 'InventoryMenu', False), (one + 2, 'InventoryMenu', True)]
            if probe_created:
                possible.insert(0, (11, 'HUD Menu', True))
            events = [{'seq': number, 'topic': 'menu', 'data': {'name': menu, 'opening': opening}}
                      for number, menu, opening in possible if cursor < number <= one + max(0, index - 1)]
            return {'headSeq': events[-1]['seq'] if events else cursor, 'events': events}

        def setup_probe(_session, _scenario):
            for name in ('prepare_probe_reference', 'bind_probe_reference', 'validate_probe_reference', 'invalidate_probe_reference'):
                setattr(session, name, MethodType(getattr(runner.Session, name), session))
            cursor = session.prepare_probe_reference()
            result = session.tool('papyrus', {'action': 'call', 'script': 'ObjectReference', 'function': 'PlaceAtMe',
                                              'args': [{'form': '0x0006F993'}, 1, True, True], 'self': {'form': '0x14'}},
                                  timeout=3, deadline=time.monotonic() + 3)
            session.bind_probe_reference(result['returned']['formId'], cursor)

        session.tool.side_effect = tool
        session.log.side_effect = log
        guarded = nullcontext() if archive else patch.object(Backend, 'guard_world')
        observation = nullcontext() if archive else patch.object(test_extension.actor_domain, 'observe_actor',
                                                                  return_value={'actor': actor, 'incarnation': incarnation})
        physical_fixture = patch('skyrim_autotest.vr_probe.execute', side_effect=setup_probe) if live_probe else nullcontext()

        def required_images(owned_game, pins, deadline):
            self.assertEqual(owned_game, game)
            self.assertGreater(deadline, time.monotonic())
            return {name: mapped_image('C:\\Synthetic\\' + name, sha, ordinal=slot)
                    for slot, (name, sha) in enumerate(pins.items(), 1)}

        def provider_image(*_):
            index = session.state.get('activeScenarioStep', {}).get('index', 0)
            if replace_provider_after_baseline and index >= 2:
                return {**image, 'path': r'C:\Replacement\ExampleState.dll'}
            return image

        with (guarded, observation, physical_fixture, patch('skyrim_autotest.transport.request', side_effect=events),
              patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(inspect_extension, '_module', side_effect=provider_image),
              patch.object(mapped_images, 'collect', side_effect=required_images),
              patch.object(test_extension.fixture_actors, '_qualify'),
              patch.object(test_extension.fixture_actors, 'create', side_effect=spawn),
              patch('skyrim_autotest.boundary_collection.after_step', side_effect=boundary)):
            if mutation_timeout:
                with self.assertRaisesRegex(TimeoutError, 'producer dispatch response lost'):
                    scenarios.execute(session, self.scenario)
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    test_extension.execute(session, self.scenario['steps'][2], time.monotonic() + 10)
            else:
                scenarios.execute(session, self.scenario)
        if archive:
            source = self.directory / 'executor-source'
            source.mkdir()
            catalogue = {}
            platform = 'vr_driver.py' if session.state['gameEdition'] == 'vr' else 'se_motion.py'
            files = ['runner.py', platform, 'scenario_evidence.py', 'test_extension.py', 'effect_witness.py']
            if producer_timing:
                files.extend(('producer_timing.py', 'inspect_extension.py', 'interactive_bindings.py', 'effect_archive.py'))
            for name in files:
                raw = (Path(scenarios.__file__).parent / name).read_bytes()
                (source / name).write_bytes(raw)
                catalogue[name] = hashlib.sha256(raw).hexdigest()
            session.state.update(done=True, executorHashes=catalogue)
            (self.directory / 'state.json').write_text(json.dumps(session.state), encoding='utf-8')
            self.write_effect_journal(self.rows)

    def test_no_fixture_when_provider_image_changes_during_later_native_metadata(self):
        export = self.effect_fixture()
        session = self.session(*self.prepare())
        registry = {'extensions': [
            {'kind': 'world_observer', 'descriptor': {'readOnly': True, 'inputSchema': {'properties': {
                'kind': {'const': 'world_observer'}, 'refs': {'type': 'array', 'maxItems': 16}}}}},
            {'kind': export['provider'], 'descriptor': {'readOnly': True, 'inputSchema': export['inputSchema']}},
        ]}
        capability = {**owned_capabilities(), 'schemaVersion': 2, 'contract': 'owned-snapshot-v2'}
        description = {'name': 'SyntheticQuestNative', 'globalFunctions': [
            {'name': 'ChangeQuantity', 'params': [{'type': 'Actor'}], 'returnType': 'None', 'native': True}]}
        image = {**IMAGE, 'path': r'C:\Synthetic\ExampleState.dll'}
        live_image = copy.deepcopy(image)

        def tool(name, request, **options):
            if name == 'papyrus':
                live_image['path'] = r'C:\Replacement\ExampleState.dll'
                return description
            return capability if request.get('action') == 'capabilities' else registry

        session.tool.side_effect = tool
        with (patch.object(Backend, 'guard_world'), patch.object(test_extension.native, 'alive', return_value=True),
              patch.object(inspect_extension, '_module', side_effect=lambda *args: copy.deepcopy(live_image)),
              patch.object(test_extension.fixture_actors, '_qualify'),
              patch.object(test_extension.fixture_actors, 'create',
                           side_effect=AssertionError('Fixture mutation dispatched before provider verification')) as create):
            with self.assertRaisesRegex(ValueError, 'module changed'):
                test_extension.qualify(session, time.monotonic() + 5)
                scenarios.execute(session, self.scenario)
            create.assert_not_called()
        self.assertNotIn('testExtensionAdmission', session.state)
        self.assertNotIn('testExtensionAttempts', session.state)

    def write_effect_journal(self, rows):
        with (self.directory / 'steps.jsonl').open('w', encoding='utf-8') as stream:
            for kind, data, scope in rows:
                row = {'kind': kind, **data}
                if scope is not None:
                    row['scenarioStep'] = scope
                stream.write(json.dumps(row) + '\n')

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

    def test_untimed_effect_refuses_changed_observation_image_before_mutation(self):
        export = self.effect_fixture()
        session = self.session(*self.prepare())
        with self.assertRaisesRegex(ValueError, 'observation provider changed after the baseline'):
            self.run_effect_fixture(session, export, replace_provider_after_baseline=True)
        self.assertEqual(self.native_calls, [])
        self.assertNotIn('steps:2', session.state['testExtensionAttempts'])
        self.assertEqual(len(self.observation_requests), 1)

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

    def test_effect_archive_replays_original_scoped_samples_and_world_guards(self):
        export = self.effect_fixture()
        self.run_effect_fixture(self.session(*self.prepare()), export, archive=True)
        checked = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(checked['status'], 'verified', checked)
        self.assertEqual(checked['effectWitness']['delta'], -1)
        self.assertEqual(checked['devbenchEndpoint'], {'status': 'verified', 'port': 8800})
        self.assertEqual(len(checked['readbackNativeLines']), 2)
        self.assertEqual(len(checked['mutation']['actorGuardLines']), 3)
        self.assertEqual([m['data']['opening'] for m in checked['lifecycle']['transitions']], [False, True])
        self.assertFalse(checked['lifecycle']['continuousPauseProven'])

    def test_producer_timing_joins_original_mutation_nonce_and_ordered_edges(self):
        export = self.effect_fixture(producer_timing=True)
        session = self.session(*self.prepare())
        self.run_effect_fixture(session, export, archive=True)
        mutation = json.loads((self.directory / 'step-002.json').read_bytes())
        saved = json.loads((self.directory / 'step-003.json').read_bytes())
        witness = saved['evidence']['effectWitness']
        nonce = witness['mutation']['receiptId']
        self.assertEqual(witness['operationNonce'], nonce)
        self.assertEqual(mutation['evidence']['effectWitness']['operationNonce'], nonce)
        self.assertEqual(mutation['result']['domainCompletion'], 'unverified')
        self.assertEqual(witness['producerTiming']['durationNs'], 1000)
        self.assertEqual(witness['delta'], -1)
        native_call, = self.native_calls
        self.assertEqual(native_call['args'], [{'form': witness['actor']['reference']}, nonce])
        baseline, pending, readback = self.observation_requests
        self.assertNotIn('operationNonce', baseline)
        self.assertEqual([pending['operationNonce'], readback['operationNonce']], [nonce, nonce])
        self.assertNotIn(nonce, {req['requestNonce'] for req in self.observation_requests})
        self.assertEqual([row['result']['timing']['status'] for row in saved['result']['samples']],
                         ['pending', 'completed'])
        verified = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(verified['status'], 'verified', verified)
        self.assertEqual(verified['effectWitness'], witness)

        state_path = self.directory / 'state.json'
        original_state = state_path.read_bytes()
        state = json.loads(original_state)
        del state['executorHashes']['producer_timing.py']
        state_path.write_text(json.dumps(state), encoding='utf-8')
        missing = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(missing['status'], 'unverified', missing)
        self.assertRegex(missing['reason'], r'(?i)producer.timing|source')
        state_path.write_bytes(original_state)

        # A changed edge in the original transport must be detected even if the
        # archived scenario response still claims the expected duration.
        rows = copy.deepcopy(self.rows)
        original = next(row for kind, row, _ in rows if kind == 'tool'
                        and row.get('result', {}).get('timing', {}).get('status') == 'completed')
        original['result']['timing']['edges'][1]['producerMonotonicNs'] = 1500
        self.write_effect_journal(rows)
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['status'], 'unverified', rejected)

    def test_producer_timing_requires_capability_before_fixture_or_mutation(self):
        export = self.effect_fixture(producer_timing=True)
        session = self.session(*self.prepare())
        with self.assertRaisesRegex(ValueError, r'(?i)capabilit|producer timing'):
            self.run_effect_fixture(session, export, timing_capability=False)
        self.assertEqual(self.native_calls, [])
        self.assertEqual(self.observation_requests, [])
        self.assertNotIn('interactiveActorFixtures', session.state)

    def test_producer_timing_lost_mutation_reply_is_not_replayed(self):
        export = self.effect_fixture(producer_timing=True)
        session = self.session(*self.prepare())
        self.run_effect_fixture(session, export, mutation_timeout=True)
        self.assertEqual(len(self.native_calls), 1)
        self.assertEqual(len(self.observation_requests), 1)
        original, = self.directory.glob('scenario-step-steps-002-*.receipt.json')
        receipt = json.loads(original.read_bytes())
        self.assertEqual(receipt['status'], 'failed')
        self.assertEqual(self.native_calls[0]['args'][1], receipt['receiptId'])

    def test_producer_timing_dispatch_must_be_explicitly_accepted(self):
        export = self.effect_fixture(producer_timing=True)
        with self.assertRaisesRegex(ValueError, r'(?i)accept|admit|producer|timed'):
            self.run_effect_fixture(self.session(*self.prepare()), export, mutation_return=False)
        self.assertEqual(len(self.native_calls), 1)
        self.assertEqual(len(self.observation_requests), 1)

    def test_producer_timing_refuses_wrong_nonces_identities_and_edges(self):
        export = self.effect_fixture(producer_timing=True)
        plan = self.prepare()
        cases = (
            ('foreign-nonce', lambda data: data.update(operationNonce='b' * 32)),
            ('wrong-actor', lambda data: data['actor'].update(runtimeHandle=125)),
            ('wrong-epoch', lambda data: data.update(lifecycleEpoch=3)),
            ('wrong-clock', lambda data: data.update(clock='other clock')),
            ('duplicate-sequence', lambda data: data['edges'][1].update(sequence=1)),
            ('wrong-edge-kind', lambda data: data['edges'][1].update(kind='applied')),
            ('apply-at-baseline', lambda data: data['edges'][0].update(producerMonotonicNs=1000)),
            ('reset-in-future', lambda data: data['edges'][1].update(producerMonotonicNs=3001)),
            ('reset-before-apply', lambda data: data['edges'][1].update(producerMonotonicNs=1400)),
        )
        original_directory = self.directory
        for name, change in cases:
            with self.subTest(case=name):
                self.directory = original_directory / name
                self.directory.mkdir()
                session = self.session(*plan)
                with self.assertRaisesRegex(ValueError, r'(?i)producer|nonce|edge|epoch|clock|timing'):
                    self.run_effect_fixture(session, export, timing_override=change)
                self.assertEqual(len(self.native_calls), 1)
                self.assertFalse((self.directory / 'step-003.json').exists())
        self.directory = original_directory

    def test_producer_timing_rejects_caller_nonce_and_missing_provider_pin(self):
        self.effect_fixture(producer_timing=True)
        action = self.scenario['steps'][2]['args']['request']['args']
        action[1] = 'b' * 32
        with self.assertRaisesRegex(ValueError, r'(?i)nonce|null|producer timing'):
            self.prepare()
        action[1] = None
        self.manifest['exports']['change'].pop('requiredModules')
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, r'(?i)pin|producer timing'):
            self.prepare()

    def test_effect_archive_checks_required_module_image_against_admission(self):
        export = self.effect_fixture()
        name = export['providerModule']['basename'].casefold()
        pin = {**export['providerModule'], 'basename': name}
        self.manifest['exports']['change']['requiredModules'] = [pin]
        self.write_manifest()
        self.run_effect_fixture(self.session(*self.prepare()), export, archive=True)
        checked = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(checked['status'], 'verified', checked)
        self.assertEqual(checked['requiredModuleImages'][name]['sha256'], pin['sha256'])
        self.assertEqual(checked['requiredModuleImages'][name]['basis'], mapped_images.BASIS)
        changed = copy.deepcopy(self.rows)
        recorded = next(value for kind, value, _ in changed if kind == 'test-extension-admitted')
        recorded['requiredModuleImages'][name]['path'] = r'C:\Other\ExampleState.dll'
        self.write_effect_journal(changed)
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['status'], 'unverified', rejected)
        self.assertIn('required module image differs from admission', rejected['reason'])

    def test_effect_archive_requires_original_required_module_digest_for_each_sample(self):
        export = self.effect_fixture()
        export['requiredModules'] = [{'basename': 'support.dll', 'sha256': 'a' * 64}]
        self.write_manifest()
        self.run_effect_fixture(self.session(*self.prepare()), export, archive=True)
        checked = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(checked['status'], 'verified', checked)
        rows = copy.deepcopy(self.rows)
        marker = next(value for kind, value, _ in rows if kind == 'test-extension-series-sample')
        self.assertRegex(marker.pop('requiredModuleImagesSha256'), '[0-9a-f]{64}')
        self.write_effect_journal(rows)
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['status'], 'unverified', rejected)
        self.assertIn('sample lacks its admitted required module digest', rejected['reason'])

    def test_effect_archive_refuses_conflicting_endpoint_evidence_or_stripped_version(self):
        export = self.effect_fixture()
        self.run_effect_fixture(self.session(*self.prepare()), export, archive=True)
        for selector in ('capabilities', 'snapshot', 'lifecycle'):
            with self.subTest(selector=selector):
                changed = copy.deepcopy(self.rows)
                selected = next(value for kind, value, _ in changed if (
                    (selector == 'lifecycle' and kind == 'owned-save-lifecycle-envelope'
                     and value['cursorRequested'] > 10)
                    or (kind == 'tool' and value['args'].get('action') == selector)))
                if selector == 'snapshot':
                    del selected['port']
                else:
                    selected['port'] = 8801
                self.write_effect_journal(changed)
                proof = effect_archive.verify(self.directory, 'steps', 3)
                self.assertEqual(proof['status'], 'unverified', proof)
        self.write_effect_journal(self.rows)
        state_path = self.directory / 'state.json'
        state = json.loads(state_path.read_bytes())
        del state['testExtensionEvidenceVersion']
        state_path.write_text(json.dumps(state), encoding='utf-8')
        proof = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('differs from its producer', proof['reason'])

    def test_effect_archive_refuses_unscoped_replay_and_missing_guard_envelope(self):
        export = self.effect_fixture()
        self.run_effect_fixture(self.session(*self.prepare()), export, archive=True)
        rows = list(self.rows)
        i = next(i for i, (kind, value, _) in enumerate(rows) if kind == 'tool'
                 and value['args'].get('function') == 'ChangeQuantity')
        repeat = (rows[i][0], rows[i][1], None)
        self.write_effect_journal([*rows[:i], repeat, *rows[i:]])
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['status'], 'unverified')
        self.assertIn('repeated, failed or missing native mutation', rejected['reason'])

        without = [row for row in rows if not (row[0] == 'owned-save-lifecycle-envelope' and
                                              row[1]['envelope']['events'] and row[1]['cursorRequested'] == 10)]
        self.write_effect_journal(without)
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['status'], 'unverified')
        self.assertEqual(rejected['observations'], 'verified')
        self.assertEqual(rejected['lifecycle']['reason'], 'unreconciled-world-guard')

        changed = copy.deepcopy(rows)
        original_events = next(value['envelope']['events'] for kind, value, _ in changed
                               if kind == 'owned-save-lifecycle-envelope' and value['envelope']['events'])
        original_events[0].update(topic='lifecycle', data={'event': 'postLoadGame'})
        self.write_effect_journal(changed)
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['observations'], 'verified')
        self.assertIn('load crossed the original effect interval', rejected['lifecycle']['reason'])

    def test_effect_archive_replays_a_regular_vr_world_and_only_needs_used_manifests(self):
        self.configuration['game_edition'] = 'vr'
        export = self.effect_fixture()
        session = self.session(*self.prepare())
        self.run_effect_fixture(session, export, archive=True)
        path = self.directory / 'state.json'
        state = json.loads(path.read_bytes())
        state['configuration']['test_extensions'].append({'path': 'unused-and-unavailable.json', 'sha256': 'f' * 64})
        path.write_text(json.dumps(state), encoding='utf-8')
        checked = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(checked['status'], 'verified', checked)

    def test_effect_archive_rejects_edited_comparison_even_with_original_snapshot(self):
        export = self.effect_fixture()
        self.run_effect_fixture(self.session(*self.prepare()), export, archive=True)
        mark = next(value for kind, value, scope in self.rows if kind == 'test-extension-series-sample')
        mark['comparison']['matchingStreak'] = 1
        self.write_effect_journal(self.rows)
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['status'], 'unverified')
        self.assertIn('comparison differs from the native reply', rejected['reason'])

    def test_effect_archive_reconstructs_the_native_target_even_when_altered_hashes_match(self):
        export = self.effect_fixture()
        self.run_effect_fixture(self.session(*self.prepare()), export, archive=True)
        original = next(value for kind, value, scope in self.rows if kind == 'tool'
                        and value['args'].get('function') == 'ChangeQuantity')
        original['args']['args'][0]['form'] = '0xFF000D09'
        new_hash = digest(original['args'])
        next(value for kind, value, scope in self.rows if kind == 'interactive-binding-invocation')['requestSha256'] = new_hash
        reply = self.directory / 'step-002.json'
        response = json.loads(reply.read_bytes())
        response['result']['invocation']['requestSha256'] = new_hash
        reply.write_text(json.dumps(response), encoding='utf-8')
        path, = self.directory.glob('scenario-step-steps-002-*.receipt.json')
        receipt = json.loads(path.read_bytes())
        receipt['response']['sha256'] = hashlib.sha256(reply.read_bytes()).hexdigest()
        path.write_text(json.dumps(receipt), encoding='utf-8')
        self.write_effect_journal(self.rows)
        rejected = effect_archive.verify(self.directory, 'steps', 3)
        self.assertEqual(rejected['status'], 'unverified')
        self.assertIn('Native callback differs from the frozen typed mutation, target or original hashes', rejected['reason'])

    def test_effect_archive_checks_a_retained_vr_probe_across_poststeps(self):
        self.configuration['game_edition'] = 'vr'
        export = self.effect_fixture()
        self.scenario.update(kind='vr-hand-probe', postSteps=self.scenario.pop('steps'))
        session = self.session(*self.prepare())
        self.run_effect_fixture(session, export, archive=True, live_probe=True)
        checked = effect_archive.verify(self.directory, 'postSteps', 3)
        self.assertEqual(checked['status'], 'verified', checked)
        stream = checked['lifecycle']
        self.assertEqual((stream['probeBinding']['creationCursor'], stream['cursorBefore'], stream['cursorAfter']), (10, 11, 13))
        self.assertEqual(stream['probeBinding']['reference'], '0xFF001234')
        self.assertNotEqual(stream['probeBinding']['reference'], checked['effectWitness']['actor']['reference'])
        self.assertEqual([event['seq'] for event in stream['transitions']], [12, 13])
        self.assertEqual(session.state['probeEventCursor'], session.state['initialWorldTransition']['cursor'])

        rows = [entry for entry in self.rows if entry[0] != 'probe-reference-bind-intent']
        self.write_effect_journal(rows)
        absent = effect_archive.verify(self.directory, 'postSteps', 3)
        self.assertEqual(absent['observations'], 'verified')
        self.assertIn('original probe binding intent', absent['lifecycle']['reason'])

        rows = copy.deepcopy(self.rows)
        misplaced = next(row['envelope']['events'][0] for kind, row, _ in rows
                         if kind == 'owned-save-lifecycle-envelope' and row.get('probeBinding') and row['envelope']['events'])
        misplaced.update(topic='scene.cellLoaded', data={'cell': 'ChangedDuringSpawn'})
        self.write_effect_journal(rows)
        crossing = effect_archive.verify(self.directory, 'postSteps', 3)
        self.assertIn('cell change crossed the bound probe', crossing['lifecycle']['reason'])
