"""Offline planning for provider declarations that share a loaded DLL basename."""

from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, config, provider_plan, runner
from skyrim_autotest.restart_budget import digest
from test_inspect_dependencies import PROVIDER, REQUEST, declaration
from test_inspect_extension import input_schema, owned_export


def platform_step(operation, domain=None, **fields):
    request = fields if domain is None else {'domain': domain, **fields}
    return {'name': fields['action'], 'tool': 'platform', 'timeout': 25,
            'args': {'operation': operation, 'request': request}, 'observe': True}


class ProviderPlanTests(unittest.TestCase):
    def test_one_se_devbench_image_must_satisfy_active_movement_and_engine_hit(self):
        move = platform_step('input.perform', 'se-gameplay', action='move-hold', actionId='walk',
                             direction='forward', durationSeconds=4, locomotion='not-swimming',
                             minimumTravelGameUnits=1)
        hit = platform_step('input.perform', 'se-gameplay', action='attack', actorTag='target',
                            durationSeconds=.5, requireEngineHit=True)
        cfg = {'game_edition': 'se', 'engine_hit_witness': {'devbenchSha256': 'a' * 64},
               'se_motion': {'devbenchSha256': 'b' * 64, 'locomotionSha256': 'c' * 64}}
        with self.assertRaisesRegex(ValueError, r'devbench\.dll: SE engine hit witness and SE movement hold'):
            provider_plan.validate(cfg, {'steps': [move, hit]}, {})
        provider_plan.validate(cfg, {'steps': [move]}, {})
        cfg['se_motion']['devbenchSha256'] = cfg['engine_hit_witness']['devbenchSha256']
        provider_plan.validate(cfg, {'steps': [move, hit]}, {})

    def test_interactive_movement_compares_pins_without_a_scripted_hold(self):
        cfg = {'game_edition': 'se', 'interactive_session': {'seMoveHold': True},
               'se_motion': {'devbenchSha256': 'a' * 64, 'locomotionSha256': 'b' * 64},
               'vfs_pins': [{'path': 'SKSE/Plugins/AutotestSELocomotionObserver.dll', 'absent': True}]}
        with self.assertRaisesRegex(ValueError, 'VFS requires autotestselo.* to be absent, but SE movement hold requires it'):
            provider_plan.validate(cfg, {}, {})
        cfg['interactive_session']['seMoveHold'] = False
        provider_plan.validate(cfg, {}, {})
        cfg['interactive_session']['seMoveHold'] = True
        cfg['vfs_pins'] = [{'path': 'SKSE/Plugins/DevBench.dll', 'sha256': 'c' * 64}]
        with self.assertRaisesRegex(ValueError, 'Conflicting DLL SHA-256 pins for devbench.dll'):
            provider_plan.validate(cfg, {}, {})

    def test_owner_capture_pins_participate_without_scenario_steps(self):
        cfg = {'game_edition': 'se',
               'interactive_session': {'ownerScene': {'capture': {'provider': 'openshaders',
                   'devbenchSha256': 'a' * 64, 'module': {'basename': 'CommunityShaders.dll',
                   'sha256': 'b' * 64, 'descriptorSha256': 'c' * 64}}}},
               'vfs_pins': [{'path': 'SKSE/Plugins/CommunityShaders.dll', 'absent': True}]}
        with self.assertRaisesRegex(ValueError, 'communityshaders.dll.*Owner original PNG capture requires it'):
            provider_plan.validate(cfg, {}, {})
        cfg['vfs_pins'].clear()
        provider_plan.validate(cfg, {}, {})

    def test_vr_interactive_provider_pins_participate_before_any_scenario_motion(self):
        cfg = {'game_edition': 'vr', 'interactive_session': {'vrMoveHold': {
            'role': 'left', 'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64}},
            'vfs_pins': [{'path': 'SKSE/Plugins/SkyrimWorldObserver.dll', 'absent': True}]}
        with self.assertRaisesRegex(ValueError, 'skyrimworldobserver.dll.*VR movement hold requires it'):
            provider_plan.validate(cfg, {}, {})
        cfg['vfs_pins'].clear()
        provider_plan.validate(cfg, {}, {})
        from skyrim_autotest.editions import validate_scenario

        with self.assertRaisesRegex(ValueError, 'virtual OpenVR file adapter'):
            validate_scenario(cfg, {}, 'stock', 'devbench')
        validate_scenario(cfg, {}, 'file', 'driver')

    def test_native14_and_save_mapping_are_compared_only_when_they_will_run(self):
        inspect = {'tool': 'native14', 'args': {'select': {'enabled': 'frame.holstersEnabled'}}}
        save = platform_step('input.perform', action='save_game', scope='owned-disposable-profile', saveTag='a')
        cfg = {'game_edition': 'vr', 'allow_owned_save_load': True,
               'vr_save_mapping': {'devbenchSha256': 'a' * 64, 'providerSha256': 'c' * 64},
               'native14_live': {'maxAgeMicros': 1_000_000, 'absentModules': ['BodySlots.dll'],
                                 'modules': [{'path': r'C:\Synthetic\DevBench.dll', 'sha256': 'b' * 64},
                                             {'path': r'C:\Synthetic\VRIK.dll', 'sha256': 'd' * 64}]}}
        with self.assertRaisesRegex(ValueError, r'devbench\.dll: VR save mapping and VR Native14 observation'):
            provider_plan.validate(cfg, {'steps': [inspect, save]}, {})
        provider_plan.validate(cfg, {'steps': [inspect]}, {})
        provider_plan.validate(cfg, {'steps': [save]}, {})
        cfg['native14_live']['modules'][0]['sha256'] = cfg['vr_save_mapping']['devbenchSha256']
        provider_plan.validate(cfg, {'steps': [inspect, save]}, {})

    def test_only_root_skse_dll_staging_contributes_module_declarations(self):
        steps = [{'tool': 'inspect', 'args': {'kind': {'$state': 'DynamicProvider'}}},
                 {'tool': 'inspect', 'args': {'kind': PROVIDER}}]
        cfg = {'inspect_dependencies': declaration(), 'staged_plugins': [
            {'destination': 'docs/FixtureActorState.dll', 'sha256': 'd' * 64},
            {'destination': 'SKSE/Plugins/subfolder/FixtureActorState.dll', 'sha256': 'd' * 64},
            {'destination': r'skse\PLUGINS\FIXTUREACTORSTATE.DLL', 'sha256': 'b' * 64},
        ]}
        provider_plan.validate(cfg, {'steps': steps}, {})
        cfg['staged_plugins'][-1]['sha256'] = 'd' * 64
        with self.assertRaisesRegex(ValueError, r'fixtureactorstate\.dll: staged .* and inspect dependency'):
            provider_plan.validate(cfg, {'steps': steps}, {})

    def test_selected_extension_dlls_share_the_staged_and_cross_provider_pins(self):
        export = {'requiredModules': [{'basename': 'subject.dll', 'sha256': 'a' * 64}]}
        plan = {'steps:0': {'extension': 'example.subject', 'operation': 'check', 'export': export}}
        cfg = {'staged_plugins': [{'destination': r'skse\Plugins\Subject.DLL', 'sha256': 'a' * 64}]}
        provider_plan.validate(cfg, {}, plan)
        cfg['staged_plugins'][0]['sha256'] = 'b' * 64
        with self.assertRaisesRegex(ValueError, r'subject\.dll: staged .* and test extension example\.subject/check'):
            provider_plan.validate(cfg, {}, plan)
        provider_plan.validate(cfg, {}, {})
        conflicting = {'extension': 'example.other', 'operation': 'read',
                       'export': {'requiredModules': [{'basename': 'subject.dll', 'sha256': 'b' * 64}]}}
        with self.assertRaisesRegex(ValueError, r'subject\.dll: test extension example\.subject/check and test extension example\.other/read'):
            provider_plan.validate({}, {}, {**plan, 'steps:1': conflicting})

    def test_selected_extension_dll_limit_is_checked_before_admission(self):
        plan = {}
        for index in range(5):
            pins = [{'basename': f'dependency-{index}-{number}.dll', 'sha256': 'a' * 64} for number in range(16)]
            plan[f'steps:{index}'] = {'extension': 'example.multiple', 'operation': f'read-{index}',
                                      'export': {'requiredModules': pins}}
        with self.assertRaisesRegex(ValueError, 'more than 64 distinct DLLs'):
            provider_plan.validate({}, {}, plan)

    def test_native14_expected_absence_conflicts_with_an_active_module(self):
        sample = {'tool': 'native14', 'args': {'select': {'enabled': 'frame.holstersEnabled'}}}
        passive = {'tool': 'inspect', 'args': {'kind': 'scene'}}
        steps = {'steps': [sample]}
        cfg = {'game_edition': 'vr',
               'native14_live': {'maxAgeMicros': 1_000_000, 'absentModules': ['Bodyslots.DLL'],
                                 'modules': [{'path': 'C:/Synthetic/DevBench.dll', 'sha256': 'a' * 64},
                                             {'path': 'C:/Synthetic/VRIK.dll', 'sha256': 'b' * 64}]},
               'staged_plugins': [{'destination': 'SKSE/Plugins/resources/BodySlots.dll', 'sha256': 'c' * 64}]}
        provider_plan.validate(cfg, steps, {})

        cfg['staged_plugins'][0]['destination'] = 'skse/PLUGINS/BodySlots.DlL'
        provider_plan.validate(cfg, {'steps': [passive]}, {})
        with self.assertRaisesRegex(ValueError, r'Native14 requires bodyslots\.dll to be absent, but staged '):
            provider_plan.validate(cfg, steps, {})

        cfg['staged_plugins'].clear()
        extension = {'steps:1': {'extension': 'example.body', 'operation': 'observe',
                                  'export': {'providerModule': {'basename': 'BodySlots.dll', 'sha256': 'c' * 64}}}}
        extension_step = {'tool': 'test-extension', 'args': {'extension': 'example.body',
                                                            'operation': 'observe', 'request': {}}}
        with self.assertRaisesRegex(ValueError, r'test extension example\.body/observe requires it'):
            provider_plan.validate(cfg, {'steps': [sample, extension_step]}, extension)

    def test_config_check_and_runner_reject_the_same_abi_and_raw_inspect_conflict(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            export = {**owned_export(), 'providerModule': {'basename': 'fixtureACTORstate.dll', 'sha256': 'c' * 64}}
            manifest = folder / 'manifest.json'
            manifest.write_text(json.dumps({'abiVersion': 1, 'id': 'engine.reader', 'version': '1.0.0',
                                           'editions': ['se'], 'exports': {'read': export}}), encoding='utf-8')
            cfg = {**config.template('se'), 'runtime': str(folder / 'runtime'),
                   'inspect_dependencies': declaration(),
                   'test_extensions': [{'path': str(manifest),
                                        'sha256': hashlib.sha256(manifest.read_bytes()).hexdigest()}]}
            config_file = folder / 'config.json'
            config_file.write_text(json.dumps(cfg), encoding='utf-8')
            scenario_file = folder / 'scenario.json'
            scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
                {'name': 'Read actor', 'tool': 'inspect', 'args': {'kind': PROVIDER, **REQUEST},
                 'assert': [{'path': 'status.available', 'equals': True}]},
                {'name': 'Read extension', 'tool': 'test-extension', 'observe': True,
                 'args': {'extension': 'engine.reader', 'version': '1.0.0', 'operation': 'read', 'request': {}}}]}
            scenario_file.write_text(json.dumps(scenario), encoding='utf-8')
            with (patch.object(config.P, 'value', config.P.snapshot()),
                  patch.object(runner, 'ROOT', runner.ROOT), patch.object(runner, 'RUNS', runner.RUNS),
                  redirect_stdout(io.StringIO()) as stdout):
                status = cli.main(['--config', str(config_file), 'config-check', '--scenario', str(scenario_file)])
            self.assertEqual(status, 2)
            reason = json.loads(stdout.getvalue())['reason']
            self.assertIn(f'fixtureactorstate.dll: inspect dependency {PROVIDER} and test extension engine.reader/read',
                          reason)
            paths = SimpleNamespace(snapshot=lambda: cfg, value=cfg)
            with (patch.object(runner, 'P', paths), patch.object(runner, 'recover') as recover,
                  patch.object(runner, 'preflight') as preflight, self.assertRaises(ValueError) as refused):
                runner.run('Source', scenario_file)
            self.assertEqual(str(refused.exception), reason)
            recover.assert_not_called()
            preflight.assert_not_called()
            receipt_path, = (folder / 'runtime/admission-receipts').glob('*.json')
            self.assertEqual(json.loads(receipt_path.read_bytes())['stage'], 'provider_plan')

    def test_config_check_requires_one_registry_schema_for_raw_and_extension_reads(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            export = owned_export()
            kind = export['provider']
            schema = export['inputSchema']
            changed_schema = input_schema(kind)
            changed_schema['properties']['timeoutMs']['maximum'] = 2500
            manifest = folder / 'manifest.json'
            manifest.write_text(json.dumps({'abiVersion': 1, 'id': 'engine.reader', 'version': '1.0.0',
                                           'editions': ['se'], 'exports': {'read': export}}), encoding='utf-8')
            image = export['providerModule']
            config_file = folder / 'config.json'
            scenario_file = folder / 'scenario.json'
            cases = [
                (kind, changed_schema, 2),
                (kind, schema, 0),
                (PROVIDER, input_schema(PROVIDER), 0),
            ]
            for raw_kind, raw_schema, expected in cases:
                with self.subTest(raw_kind=raw_kind, expected=expected):
                    cfg = {**config.template('se'), 'runtime': str(folder / 'runtime'), 'inspect_dependencies': {
                        raw_kind: {'inputSchemaSha256': digest(raw_schema),
                                   'modules': {'DevBench.dll': 'b' * 64, image['basename']: image['sha256']},
                                   'probe': {'args': {'action': 'capabilities'}, 'equals': {'readOnly': True}}},
                    }, 'test_extensions': [{'path': str(manifest),
                                            'sha256': hashlib.sha256(manifest.read_bytes()).hexdigest()}]}
                    scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
                        {'name': 'Read raw provider', 'tool': 'inspect',
                         'args': {'kind': raw_kind, 'action': 'capabilities'},
                         'assert': [{'path': 'readOnly', 'equals': True}]},
                        {'name': 'Read extension', 'tool': 'test-extension', 'observe': True,
                         'args': {'extension': 'engine.reader', 'version': '1.0.0', 'operation': 'read', 'request': {}}}]}
                    config_file.write_text(json.dumps(cfg), encoding='utf-8')
                    scenario_file.write_text(json.dumps(scenario), encoding='utf-8')
                    with (patch.object(config.P, 'value', config.P.snapshot()),
                          patch.object(runner, 'ROOT', runner.ROOT), patch.object(runner, 'RUNS', runner.RUNS),
                          redirect_stdout(io.StringIO()) as stdout):
                        status = cli.main(['--config', str(config_file), 'config-check', '--scenario', str(scenario_file)])
                    self.assertEqual(status, expected, stdout.getvalue())
                    reply = json.loads(stdout.getvalue())
                    if status == 0:
                        self.assertTrue(reply['scenarioValid'])
                        self.assertEqual(reply['extensionSteps'], 1)
                    else:
                        self.assertIn(f'Conflicting inspect registry schema pins for {kind}', reply['reason'])
                        self.assertIn('test extension engine.reader/read', reply['reason'])
