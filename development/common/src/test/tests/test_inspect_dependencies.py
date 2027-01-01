"""Offline admission of a provider needed by more than one scenario step."""
import copy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_dependencies, inspect_extension, native, platform_client, runner, scenarios
from skyrim_autotest.restart_budget import digest


PROVIDER = 'fixture_actor_state'
GAME = {'pid': 41, 'birth': 300, 'path': r'C:\Synthetic\SkyrimSE.exe'}
HOST_SHA = 'a' * 64
SUBJECT_SHA = 'b' * 64
REQUEST = {'actorFormId': '0x00000014', 'readGlobals': False}
SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['kind', 'actorFormId'],
    'properties': {'kind': {'const': PROVIDER}, 'actorFormId': {'type': 'string'},
                   'readGlobals': {'type': 'boolean'}},
}


def declaration():
    return {PROVIDER: {
        'inputSchemaSha256': digest(SCHEMA),
        'modules': {'DevBench.dll': HOST_SHA, 'FixtureActorState.dll': SUBJECT_SHA},
        'probe': {'args': copy.deepcopy(REQUEST),
                  'equals': {'schemaVersion': 1, 'status.available': True,
                             'actorFormId': REQUEST['actorFormId']}},
    }}


def scenario(with_hit=False):
    steps = [{'name': 'read-actor', 'tool': 'inspect', 'args': {'kind': PROVIDER, **REQUEST},
              'assert': [{'path': 'status.available', 'equals': True}]}]
    if with_hit:
        steps.append({'name': 'hit', 'tool': 'platform', 'args': {'operation': 'input.perform', 'request': {
            'domain': 'se-gameplay', 'action': 'attack', 'actorTag': 'target',
            'durationSeconds': 0.05, 'requireEngineHit': True}}, 'observe': True})
    return {'schemaVersion': 1, 'steps': steps}


class InspectDependencyTests(unittest.TestCase):
    def setUp(self):
        self.config = {'game_edition': 'se', 'inspect_dependencies': inspect_dependencies.policy(declaration())}
        self.session = Mock()
        self.session.state = {
            'id': 'test-run', 'configuration': self.config, 'game': copy.deepcopy(GAME), 'port': 31337,
            'owned': [{'role': 'game', 'identity': copy.deepcopy(GAME)}], 'scenario': scenario(),
            'gameplayBootstrap': {'completed': True}, 'ownedWorldGeneration': 4, 'testProfile': 'owned',
        }
        self.registry = {'extensions': [{'kind': PROVIDER, 'descriptor': {'inputSchema': SCHEMA, 'readOnly': True}}]}
        self.probe_reply = {'schemaVersion': 1, 'status': {'available': True}, 'actorFormId': REQUEST['actorFormId']}
        self.on_probe = None
        self.events = []
        self.backend = Mock()
        self.backend.s = self.session
        self.backend.end = self.deadline()
        self.backend.remaining.return_value = 4
        self.backend.guard_world.return_value = []
        self.backend.call.side_effect = self.call
        self.session.tool.side_effect = self.call
        self.module = Mock(side_effect=self.image)
        self.session.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for target in (
            patch.object(platform_client, 'PlatformClient', return_value=self.backend),
            patch.object(native, 'alive', return_value=True),
            patch.object(inspect_extension, '_module', self.module),
        ):
            target.start()
            self.addCleanup(target.stop)

    @staticmethod
    def deadline():
        return time.monotonic() + 8

    def test_se_motion_and_raw_inspection_cannot_select_conflicting_host_pins(self):
        self.config['se_motion'] = {'devbenchSha256': HOST_SHA, 'locomotionSha256': 'c' * 64}
        inspect_dependencies.planned(scenario(), self.config)
        self.config['se_motion']['devbenchSha256'] = 'f' * 64
        with self.assertRaisesRegex(ValueError, 'SE movement hold pin'):
            inspect_dependencies.planned(scenario(), self.config)

    def call(self, tool, args, **kwargs):
        self.assertEqual(tool, 'inspect')
        self.events.append(copy.deepcopy(args))
        if args == {'kind': 'extensions'}:
            return copy.deepcopy(self.registry)
        self.assertEqual(args, {'kind': PROVIDER, **REQUEST})
        if self.on_probe is not None:
            self.on_probe()
        return copy.deepcopy(self.probe_reply)

    def image(self, backend, game, pin):
        self.assertIs(backend, self.backend)
        self.assertEqual(game, self.session.state['game'])
        name = pin['basename'].casefold()
        expected = {'devbench.dll': HOST_SHA, 'fixtureactorstate.dll': SUBJECT_SHA, 'skyrimworldobserver.dll': SUBJECT_SHA}
        self.assertEqual(pin['sha256'], expected[name])
        return {'path': 'C:/Synthetic/' + name, 'sha256': pin['sha256'], 'bytes': 128}

    def test_available_probe_binds_both_module_pins_before_raw_dispatch(self):
        inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}, {'kind': PROVIDER, **REQUEST}])
        names = {call.args[2]['basename'].casefold() for call in self.module.call_args_list}
        self.assertEqual(names, {'devbench.dll', 'fixtureactorstate.dll'})
        self.session.save.assert_called()
        self.assertIn('inspectDependencyAdmission', self.session.state)
        inspect_dependencies.validate_request(self.session, {'kind': PROVIDER, **REQUEST})
        with self.assertRaises((ValueError, RuntimeError)):
            inspect_dependencies.validate_request(self.session, {'kind': PROVIDER, **REQUEST, 'extra': False})

    def _bridge_world(self):
        from skyrim_autotest import world_state
        schema = copy.deepcopy(SCHEMA)
        schema['properties']['kind']['const'] = 'world_observer'
        self.registry['extensions'] = [dict(kind='world_observer', descriptor=dict(inputSchema=schema, readOnly=True))]
        entry = declaration()[PROVIDER]
        entry.update(inputSchemaSha256=digest(schema), devbenchSource='bridge',
                     modules={'skyrimworldobserver.dll':SUBJECT_SHA})
        self.config.update(bridge_environment='mo2-environment/1', inspect_dependencies={'world_observer':entry})
        host = dict(path=world_state.HOST, real='D:/Host/' + world_state.HOST, sha256=HOST_SHA)
        self.session.state.update(preflight={'sourceDevBench':host}, scenario={'steps':[]})
        def read(tool, args):
            if args == {'kind':'extensions'}:
                return self.registry
            self.assertEqual(args, {'kind':'world_observer', **REQUEST})
            if self.on_probe:
                self.on_probe()
            return dict(self.probe_reply, sessionId='world-1')
        self.backend.call.side_effect = read
        return host

    def test_bridge_observer_resolves_both_sides_of_admission_without_mutating_the_plan(self):
        self._bridge_world()
        original = copy.deepcopy(self.config)
        inspect_dependencies.ensure(self.session, self.deadline())
        inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.backend.call.call_count, 2)
        self.assertEqual(self.config, original)
        admission = inspect_dependencies.validate_request(self.session, {'kind':'world_observer', **REQUEST})
        self.assertEqual(admission['providers']['world_observer']['session'], 'world-1')
        self.assertEqual(admission['modules']['devbench.dll']['sha256'], HOST_SHA)

    def test_changed_bridge_host_during_observation_cannot_be_admitted(self):
        host = self._bridge_world()
        self.on_probe = lambda: host.update(sha256='c'*64)
        with self.assertRaisesRegex(ValueError, 'world changed during admission'):
            inspect_dependencies.ensure(self.session, self.deadline())
        self.assertNotIn('inspectDependencyAdmission', self.session.state)

    def test_missing_registration_is_detected_before_probing_the_actor(self):
        self.registry['extensions'].clear()
        with self.assertRaises((ValueError, RuntimeError)):
            inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}])
        self.assertNotIn('inspectDependencyAdmission', self.session.state)

    def test_mismatched_schema_is_detected_before_probing_the_actor(self):
        self.registry['extensions'][0]['descriptor']['inputSchema'] = {**SCHEMA, 'required': ['kind']}
        with self.assertRaises((ValueError, RuntimeError)):
            inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}])
        self.assertNotIn('inspectDependencyAdmission', self.session.state)

    def test_world_change_rechecks_the_registry_and_probe(self):
        inspect_dependencies.ensure(self.session, self.deadline())
        first = copy.deepcopy(self.session.state['inspectDependencyAdmission'])
        self.events.clear()
        self.session.state['ownedWorldGeneration'] += 1
        inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}, {'kind': PROVIDER, **REQUEST}])
        self.assertNotEqual(self.session.state['inspectDependencyAdmission'], first)

    def test_reused_pid_with_new_birth_rechecks_the_registry_and_probe(self):
        inspect_dependencies.ensure(self.session, self.deadline())
        first = copy.deepcopy(self.session.state['inspectDependencyAdmission'])
        self.events.clear()
        game = {**GAME, 'birth': GAME['birth'] + 1}
        self.session.state.update(game=game, owned=[{'role': 'game', 'identity': game}])
        inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}, {'kind': PROVIDER, **REQUEST}])
        self.assertNotEqual(self.session.state['inspectDependencyAdmission'], first)

    def test_changed_listener_requalifies_inspect_in_the_same_owned_world(self):
        inspect_dependencies.ensure(self.session, self.deadline())
        state = self.session.state
        self.assertEqual(state['inspectDependencyEndpointEvidenceVersion'], 1)
        self.events.clear()
        state['port'] += 1
        inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}, {'kind': PROVIDER, **REQUEST}])
        self.assertEqual(state['inspectDependencyAdmission']['context']['port'], state['port'])

    def test_readback_refuses_transient_transport_retarget_between_world_guards(self):
        inspect_dependencies.ensure(self.session, self.deadline())
        state = self.session.state
        checkpoint = {**state['inspectDependencyAdmission']['context'], 'transitionKey': 'ownedLoadTransition'}
        self.session.heartbeat_failed.is_set.return_value = False

        def retarget(name, args):
            state['port'] += 1
            try:
                return runner.Session.tool(self.session, name, args)
            finally:
                state['port'] -= 1

        self.backend.call.side_effect = retarget
        with (patch('skyrim_autotest.initial_world.guard_checkpoint', return_value=checkpoint),
              patch.object(runner.transport, 'request') as request):
            with self.assertRaisesRegex(runner.Blocked, 'endpoint or owned world changed'):
                inspect_dependencies.observe(self.session, {'kind': PROVIDER, **REQUEST}, self.deadline())
        request.assert_not_called()
        self.assertFalse(any(call.args[0] == 'inspect-dependency-observed' for call in self.session.log.call_args_list))

    def test_world_change_during_probe_cannot_be_committed(self):
        state = self.session.state
        self.on_probe = lambda: state.update(ownedWorldGeneration=state['ownedWorldGeneration'] + 1)
        with self.assertRaises((ValueError, RuntimeError)):
            inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}, {'kind': PROVIDER, **REQUEST}])
        self.assertNotIn('inspectDependencyAdmission', state)

    def test_scenario_refuses_missing_provider_before_a_preceding_fixture_mutation(self):
        ordered = scenario(with_hit=True)
        ordered['steps'].insert(0, {'name': 'spawn', 'tool': 'platform', 'observe': True, 'args': {
            'operation': 'object.perform', 'request': {'domain': 'se-gameplay', 'action': 'create-combat-fixture',
                'actorTag': 'target', 'base': {'plugin': 'Skyrim.esm', 'localId': '013475'},
                'distanceGameUnits': 80}}})
        scenarios.validate(ordered)
        self.config['engine_hit_witness'] = {'devbenchSha256': HOST_SHA}
        inspect_dependencies.planned(ordered, self.config)
        self.session.state['scenario'] = ordered
        self.registry['extensions'].clear()
        with patch.object(scenarios, 'scenario_platform_call') as mutate:
            with self.assertRaises(runner.Blocked):
                scenarios.execute(self.session, ordered)
        mutate.assert_not_called()
        self.assertEqual(self.events, [{'kind': 'extensions'}])

    def test_scenario_refuses_incompatible_later_read_before_an_earlier_mutation(self):
        ordered = scenario()
        ordered['steps'][0]['args']['readGlobals'] = 'false'
        ordered['steps'].insert(0, {'name': 'spawn', 'tool': 'platform', 'observe': True, 'args': {
            'operation': 'object.perform', 'request': {'domain': 'se-gameplay', 'action': 'create-combat-fixture',
                'actorTag': 'target', 'base': {'plugin': 'Skyrim.esm', 'localId': '013475'},
                'distanceGameUnits': 80}}})
        scenarios.validate(ordered)
        self.session.state['scenario'] = ordered
        with patch.object(scenarios, 'scenario_platform_call') as mutate:
            with self.assertRaisesRegex(runner.Blocked, r'violates its pinned schema at steps\[1\] \(read-actor\)'):
                scenarios.execute(self.session, ordered)
        mutate.assert_not_called()
        self.assertEqual(self.events, [{'kind': 'extensions'}])
        self.assertNotIn('inspectDependencyAdmission', self.session.state)

    def test_admission_resolves_run_id_and_defers_the_future_probe_reference(self):
        ordered = scenario()
        known, deferred = (copy.deepcopy(ordered['steps'][0]) for _ in range(2))
        known['args']['actorFormId'] = {'$state': 'id'}
        deferred['args']['actorFormId'] = {'$state': 'probeObject'}
        ordered['steps'] = [known, {'name': 'Unconfigured inspect', 'tool': 'inspect', 'observe': True}, deferred]
        self.session.state['scenario'] = ordered
        inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}, {'kind': PROVIDER, **REQUEST}])
        state = self.session.state
        state['probeObject'] = '0xFF000001'
        args = scenarios.resolve_args(deferred['args'], state)
        inspect_dependencies.validate_request(self.session, args)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            inspect_dependencies.validate_request(self.session, {**args, 'actorFormId': {'unexpected': 'object'}})

    def test_probe_boolean_is_not_satisfied_by_a_number(self):
        self.probe_reply['status']['available'] = 1
        with self.assertRaises((ValueError, RuntimeError)):
            inspect_dependencies.ensure(self.session, self.deadline())
        self.assertEqual(self.events, [{'kind': 'extensions'}, {'kind': PROVIDER, **REQUEST}])
        self.assertNotIn('inspectDependencyAdmission', self.session.state)

    def test_undeclared_or_mutable_provider_refused_before_probe(self):
        descriptor = self.registry['extensions'][0]['descriptor']
        for flag in (None, False, 1):
            with self.subTest(flag=flag):
                descriptor.pop('readOnly', None)
                if flag is not None:
                    descriptor['readOnly'] = flag
                self.events.clear()
                with self.assertRaisesRegex(ValueError, 'ambiguous or mutable'):
                    inspect_dependencies.ensure(self.session, self.deadline())
                self.assertEqual(self.events, [{'kind': 'extensions'}])

    def test_native_reply_is_not_accepted_if_followup_world_guard_fails(self):
        inspect_dependencies.ensure(self.session, self.deadline())
        admission = self.session.state['inspectDependencyAdmission']['context']
        self.events.clear()
        with patch('skyrim_autotest.initial_world.guard_checkpoint',
                   side_effect=[admission, ValueError('Later world transition invalidates current world lifecycle')]):
            with self.assertRaisesRegex(ValueError, 'Later world transition'):
                inspect_dependencies.observe(self.session, {'kind': PROVIDER, **REQUEST}, self.deadline())
        self.assertEqual(self.events, [{'kind': PROVIDER, **REQUEST}])
        self.assertFalse(any(call.args[0] == 'inspect-dependency-observed' for call in self.session.log.call_args_list))

    def test_changed_provider_identity_at_either_read_boundary_invalidates_observation(self):
        inspect_dependencies.ensure(self.session, self.deadline())
        admission = self.session.state['inspectDependencyAdmission']
        checkpoint = {**admission['context'], 'transitionKey': 'ownedLoadTransition'}
        changed = False

        def observe_image(backend, game, pin):
            original = self.image(backend, game, pin)
            if changed and pin['basename'] == 'fixtureactorstate.dll':
                return {**original, 'path': 'C:/Changed/fixtureactorstate.dll'}
            return original

        def switch_image():
            nonlocal changed
            changed = True

        self.module.side_effect = observe_image
        with patch('skyrim_autotest.initial_world.guard_checkpoint', return_value=checkpoint):
            for timing, calls, reason in (('before', [], 'before reading'),
                                          ('while', [{'kind': PROVIDER, **REQUEST}], 'while reading')):
                with self.subTest(boundary=timing):
                    self.events.clear()
                    changed = timing == 'before'
                    self.on_probe = switch_image
                    with self.assertRaisesRegex(ValueError, 'module binding changed ' + reason):
                        inspect_dependencies.observe(self.session, {'kind': PROVIDER, **REQUEST}, self.deadline())
                    self.assertEqual(self.events, calls)
            self.assertFalse(any(call.args[0] == 'inspect-dependency-observed' for call in self.session.log.call_args_list))
            changed = False
            self.on_probe = None
            self.assertEqual(
                inspect_dependencies.observe(self.session, {'kind': PROVIDER, **REQUEST}, self.deadline()),
                self.probe_reply,
            )
        self.assertEqual(self.session.state['inspectDependencyModuleEvidenceVersion'], 1)
        accepted = self.session.log.call_args.kwargs
        self.assertEqual(accepted['modulesBefore'], admission['modules'])
        self.assertEqual(accepted['modulesAfter'], admission['modules'])

    def test_scenario_refuses_unused_pin_and_a_different_hit_provider_image(self):
        with self.assertRaises(ValueError):
            inspect_dependencies.planned({'steps': []}, self.config)
        bad = {**self.config, 'engine_hit_witness': {'devbenchSha256': 'c' * 64}}
        with self.assertRaises(ValueError):
            inspect_dependencies.planned(scenario(with_hit=True), bad)
        current = {**self.config, 'engine_hit_witness': {'devbenchSha256': HOST_SHA}}
        inspect_dependencies.planned(scenario(with_hit=True), current)


if __name__ == '__main__':
    unittest.main()
