"""Self-contained core staging, identity and replay checks for both editions."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import component_selection, inspect_dependencies, launch_vfs, platform, provider_plan, world_state
from skyrim_autotest.storage import sha
from test_inspect_extension import observer_snapshot


class WorldStateTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.reader = self.base / world_state.DLL
        self.reader.write_bytes(b'private')
        self.host = self.base / 'Host' / world_state.HOST
        self.host.parent.mkdir(parents=True)
        self.host.write_bytes(b'host')
        self.cfg = dict(mods=str(self.base), required_mods=['Host'], overwrite=str(self.base/'overwrite'))
        self.req = dict(observation='world.snapshot', refs=['0x14'])
        self.step = dict(tool='platform', args=dict(operation='world.read', request=self.req))
        self.scenario = dict(steps=[self.step])
        self.enterContext(patch.object(world_state, '_private_dll', return_value=self.reader))
        self.enterContext(patch.dict(world_state.BUILDS, {
            ed: (sha(self.reader), schema, version)
            for ed, (_, schema, version) in world_state.BUILDS.items()}))

    def test_staging_for_both_editions_is_minimal_repeatable_and_pinned(self):
        for ed in ('se', 'vr'):
            cfg = dict(self.cfg, game_edition=ed)
            with self.subTest(ed=ed), patch.object(component_selection, 'selected', return_value=(ed,)):
                self.assertIs(provider_plan.prepare(cfg, dict(steps=[])), cfg)
                planned = provider_plan.prepare(cfg, self.scenario)
                self.assertEqual(provider_plan.prepare(planned, self.scenario), planned)
                self.assertNotIn('staged_plugins', cfg)
                proof = {pin['path'].lower(): pin['sha256'] for pin in launch_vfs.configured_plan(planned)}
                self.assertEqual(proof, {world_state.HOST.lower(): sha(self.host),
                                         world_state.DEST.lower(): sha(self.reader)})
                self.assertEqual(provider_plan.prepare(cfg, dict(steps=[], postSteps=[self.step])), planned)
                interactive = provider_plan.prepare(dict(cfg, interactive_session={'enabled': True}), dict(steps=[]))
                self.assertEqual(planned['staged_plugins'], interactive['staged_plugins'])
                inspect_dependencies.planned(self.scenario, planned)
                self.assertEqual(set(planned['inspect_dependencies']), {world_state.KIND})
                with self.assertRaises(ValueError):
                    provider_plan.prepare(dict(cfg, game_edition='vr' if ed == 'se' else 'se'), self.scenario)

    def test_native_agent_resolves_host_from_bridge_without_mutating_dispatch(self):
        for ed in ('se', 'vr'):
            cfg = dict(self.cfg, game_edition=ed, bridge_environment='mo2-environment/1',
                       required_mods=['Core'], interactive_session={'enabled': True})
            with self.subTest(ed=ed), patch.object(component_selection, 'selected', return_value=(ed,)), \
                    patch.object(world_state, '_host', side_effect=AssertionError):
                planned = provider_plan.prepare(cfg, dict(steps=[]))
                self.assertEqual(provider_plan.prepare(planned, self.scenario), planned)
                self.assertNotIn('vfs_pins', planned)
                dependencies = planned['inspect_dependencies']
                provider_plan.validate(planned, self.scenario, {})
                inspect_dependencies.planned(self.scenario, planned)
                before = deepcopy(planned)
                source = dict(path=world_state.HOST, real=str(self.host), sha256=sha(self.host))
                state = dict(configuration=planned, preflight={})
                with self.assertRaisesRegex(ValueError, 'resolved Bridge'):
                    inspect_dependencies.bound(state, dependencies)
                state['preflight']['sourceDevBench'] = source
                proof = inspect_dependencies.bound(state, dependencies)
                self.assertEqual(proof['world_observer']['modules'],
                                 {'devbench.dll':sha(self.host), world_state.DLL.lower():sha(self.reader)})
                self.assertEqual(inspect_dependencies.policy(proof), proof)
                self.assertEqual(planned, before)
                with self.assertRaises(ValueError):
                    inspect_dependencies.policy(dependencies)
                with patch.dict(source, sha256='no digest'), self.assertRaises(ValueError):
                    inspect_dependencies.bound(state, dependencies)
                with patch.dict(dependencies['world_observer']['modules'], {'devbench.dll':'a'*64}), \
                        self.assertRaises(ValueError):
                    inspect_dependencies.bound(state, dependencies)
                pinned = provider_plan.prepare(dict(cfg, vfs_pins=[source]), self.scenario)
                self.assertEqual(pinned['inspect_dependencies'], proof)

    def test_refuse_different_schema_source_or_host(self):
        cfg = dict(self.cfg, game_edition='se')
        planned = provider_plan.prepare(cfg, self.scenario)
        mismatch = deepcopy(planned)
        mismatch['inspect_dependencies'][world_state.KIND]['inputSchemaSha256'] = 'f'*64
        with self.assertRaisesRegex(ValueError, 'schema'):
            provider_plan.prepare(mismatch, self.scenario)
        planned['staged_plugins'][0]['sha256'] = 'f'*64
        with self.assertRaisesRegex(ValueError, 'Conflicting VFS'):
            provider_plan.prepare(planned, self.scenario)
        with self.assertRaisesRegex(ValueError, 'one DevBench'):
            provider_plan.prepare(dict(cfg, required_mods=[]), self.scenario)
        self.reader.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'mismatched'):
            provider_plan.prepare(cfg, self.scenario)

    def test_no_ambient_inspect_or_mutating_calls(self):
        for extra in ({'refs': []}, {'refs': [False]}, {'refs': [0]}, {'action': 'snapshot'},
                      {'physics': {}}, {'kind': 'scene'}, {'timeoutMs': 3001}, {'refs': [20]*17}):
            with self.assertRaises(ValueError):
                platform.validate(dict(operation='world.read', request={**self.req, **extra}))
        with self.assertRaises(ValueError):
            world_state.snapshot_args(self.req, 'se', 1)

    def test_require_admission_native_lifecycle_and_fresh_samples(self):
        for ed in ('se', 'vr'):
            game = {'pid': 1, 'birth': 2}
            payload = observer_snapshot()
            payload.update(observerVersion=world_state.BUILDS[ed][2], nodes=[])
            lifecycle = dict(topic='world_observer.lifecycle', seq=2,
                             data=dict(schemaVersion=1, sessionId=payload['sessionId'], loading=False,
                                       loadGeneration=1, producerMonotonicNs=10))
            state = dict(game=game, configuration=dict(game_edition=ed), ownedWorldGeneration=1,
                         initialWorldTransition=dict(completed=True, afterGame=game, worldGeneration=1,
                                                     events=[lifecycle]), gameplayBootstrap=dict(completed=True))
            session = SimpleNamespace(state=state, save=Mock())
            def read():
                return platform.execute(session, self.step['args'], time.monotonic()+5)
            with patch.object(inspect_dependencies, 'require'), patch.object(
                    inspect_dependencies, 'observe', return_value=payload) as observe:
                with self.assertRaisesRegex(ValueError, 'source'):
                    read()
                observe.assert_not_called()
                state['inspectDependencyAdmission'] = dict(providers={world_state.KIND: dict(session=payload['sessionId'])})
                self.assertEqual(read(), payload)
                with self.assertRaisesRegex(ValueError, 'replay'):
                    read()
                payload['sampleId'] += 1
                lifecycle['data']['loadGeneration'] = 2
                with self.assertRaisesRegex(ValueError, 'lifecycle'):
                    read()
                payload['sessionId'] = 'other'
                with self.assertRaisesRegex(ValueError, 'session'):
                    read()
                session.save.assert_called_once()
