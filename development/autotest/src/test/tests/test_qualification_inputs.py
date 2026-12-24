"""Reject insufficient qualification inputs before opening a testing session."""

import copy
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import qualification_inputs, runner, test_extension
from skyrim_autotest.restart_budget import step_identity


def example_input(edition, scenario, dll_pin, *, provider='autotest_example_player',
                  basename='AutotestExampleObserver.dll'):
    export = {
        'kind': 'devbench-inspect', 'provider': provider, 'providerVersion': '1.0.0',
        'providerModule': {'basename': basename, 'sha256': dll_pin},
        'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['kind', 'action'],
                        'properties': {'kind': {'const': provider},
                                       'action': {'enum': ['snapshot', 'capabilities']},
                                       'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
                                       'requestNonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}},
        'inputs': [], 'responseContract': 'owned-snapshot-v2',
        'resultTypes': {'player.formId': 'string', 'player.loaded3D': 'boolean',
                        'player.position': 'number[]', 'units': 'string'},
    }
    manifest = {'abiVersion': 1, 'id': 'example.owned-snapshot', 'version': '1.0.0',
                'editions': [edition], 'exports': {'player': export}}
    manifest_hash = hashlib.sha256(json.dumps(manifest, indent=2).encode('utf-8') + b'\n').hexdigest()
    section = 'steps' if edition == 'se' else 'postSteps'
    extensions = {f'{section}:{index}': {
        'step': step_identity(section, index, step), 'extension': manifest['id'],
        'abiVersion': manifest['abiVersion'], 'version': manifest['version'], 'operation': 'player',
        'manifestSha256': manifest_hash, 'request': {}, 'export': copy.deepcopy(export),
    } for index, step in enumerate(scenario[section]) if step['tool'] == 'test-extension'}
    return extensions, [{'path': str(Path('example.manifest.json').resolve()), 'sha256': manifest_hash}]


def se_inputs():
    scenario = json.loads(files('skyrim_autotest').joinpath('examples', 'se-full-cycle.scenario.json').read_bytes())
    names = ('devbench.dll', 'skyrimworldobserver.dll', 'autotestexampleobserver.dll',
             'autotestselookobserver.dll', 'autotestselocomotionobserver.dll')
    pins = {name: f'{index:064x}' for index, name in enumerate(names, 1)}
    host = pins['devbench.dll']
    configuration = {
        'game_edition': 'se',
        'se_new_game_ui': True,
        'se_fixture_transition': 'qasmoke-marker-moveto-v1',
        'se_fixture_anchor': 'qasmoke-west-navmesh-v1',
        'se_shutdown': 'window-close-v1',
        'allow_owned_save_load': True,
        'inventory_movie': {'sha256': '9' * 64},
        'se_look': {'devbenchSha256': host, 'observerSha256': pins['autotestselookobserver.dll']},
        'se_motion': {'devbenchSha256': host, 'locomotionSha256': pins['autotestselocomotionobserver.dll']},
        'engine_hit_witness': {'devbenchSha256': host},
        'staged_plugins': [{'source': 'synthetic/' + name, 'destination': 'SKSE/Plugins/' + name,
                            'sha256': pin} for name, pin in pins.items()],
    }
    extensions, configuration['test_extensions'] = example_input('se', scenario, pins['autotestexampleobserver.dll'])
    return configuration, scenario, extensions, pins


class QualificationInputsTests(unittest.TestCase):
    def test_standard_se_keeps_the_timed_appendix_and_pins_the_post_load_return(self):
        from skyrim_autotest import qualification_example, qualification_run, qualification_timing

        scenario = qualification_run.packaged_scenario('se', timed=True, standard_se=True)
        self.assertTrue(qualification_run.canonical_scenario('se', scenario))
        self.assertFalse(qualification_run.canonical_scenario('vr', scenario))
        self.assertEqual(qualification_timing.span(scenario), ('steps', 26, 29))
        self.assertEqual(scenario['steps'][-1], qualification_timing.SE_SHUTDOWN_ANCHOR)
        configuration, _, _, pins = se_inputs()
        with self.assertRaisesRegex(ValueError, 'se_shutdown=main-menu-v1'):
            qualification_inputs.plan(configuration, scenario, {})
        prepared, _ = example_input('se', scenario, pins['autotestexampleobserver.dll'])
        self.assertEqual(qualification_example.require_plan(scenario, prepared), prepared['steps:1'])
        prepared['steps:30'] = {}
        with self.assertRaisesRegex(ValueError, 'both prepared standalone ABI'):
            qualification_example.require_plan(scenario, prepared)
        scenario['steps'][-1]['timeout'] += 1
        self.assertFalse(qualification_run.canonical_scenario('se', scenario))

    def test_se_plan_pins_the_exact_expected_module_set(self):
        configuration, scenario, extensions, pins = se_inputs()
        plan = qualification_inputs.plan(configuration, scenario, extensions)
        self.assertEqual(plan['edition'], 'se')
        self.assertEqual(plan['moduleSha256'], pins)
        self.assertEqual(plan['inventoryMovieSha256'], configuration['inventory_movie']['sha256'])

    def test_other_se_shutdown_routes_and_absent_fixture_recipe_are_refused(self):
        for field, value in [('se_shutdown', 'main-menu-v1'), ('se_shutdown', 'console-qqq'),
                             ('se_fixture_transition', None), ('se_fixture_anchor', None),
                             ('inventory_movie', None)]:
            with self.subTest(field=field, value=value):
                configuration, scenario, extensions, _ = se_inputs()
                if value is None:
                    configuration.pop(field)
                else:
                    configuration[field] = value
                with self.assertRaisesRegex(ValueError, field):
                    qualification_inputs.plan(configuration, scenario, extensions)

    def test_world_observer_without_a_pin_cannot_reach_module_capture(self):
        configuration, scenario, extensions, _ = se_inputs()
        configuration['staged_plugins'] = [row for row in configuration['staged_plugins']
                                            if not row['destination'].endswith('/skyrimworldobserver.dll')]
        with self.assertRaisesRegex(ValueError, 'skyrimworldobserver.dll'):
            qualification_inputs.plan(configuration, scenario, extensions)

    def test_interactive_stage_is_outside_the_packaged_qualification_scope(self):
        configuration, scenario, extensions, _ = se_inputs()
        configuration['interactive_session'] = {'intent': 'manual turn'}
        with self.assertRaisesRegex(ValueError, 'interactive'):
            qualification_inputs.plan(configuration, scenario, extensions)

    def test_runner_refuses_invalid_exact_se_input_before_recovery_or_preflight(self):
        configuration, scenario, extensions, _ = se_inputs()
        configuration['se_shutdown'] = 'main-menu-v1'
        self.assert_refused_before_recovery(configuration, scenario, extensions, 'se_shutdown')

    def test_runner_refuses_missing_or_substituted_example_before_recovery_or_preflight(self):
        configuration, scenario, _, pins = se_inputs()
        with self.subTest(substitution='missing plan'):
            self.assert_refused_before_recovery(configuration, scenario, {}, '(?i)example')
        for substitution in ({'provider': 'unrelated_provider'}, {'basename': 'UnrelatedObserver.dll'}):
            with self.subTest(substitution=substitution):
                # The actual example remains staged even when a foreign provider is declared.
                extensions, configuration['test_extensions'] = example_input(
                    'se', scenario, pins['autotestexampleobserver.dll'], **substitution)
                self.assert_refused_before_recovery(configuration, scenario, extensions, '(?i)example')

    def assert_refused_before_recovery(self, configuration, scenario, extensions, message):
        admission = SimpleNamespace(data={})
        paths = SimpleNamespace(snapshot=lambda: configuration, value=configuration)
        with tempfile.TemporaryDirectory() as temporary:
            scenario_path = Path(temporary) / 'scenario.json'
            scenario_path.write_text(json.dumps(scenario), encoding='utf-8')
            with (patch.object(runner, 'P', paths),
                  patch.object(test_extension, 'prepare', return_value=(extensions, {})),
                  patch.object(runner, 'recover', side_effect=AssertionError('unexpected recovery')) as recover,
                  patch.object(runner, 'preflight', side_effect=AssertionError('unexpected preflight')) as preflight,
                  self.assertRaisesRegex(ValueError, message)):
                runner._run(admission, 'Source', scenario_path, None, False, None, None, None)
            recover.assert_not_called()
            preflight.assert_not_called()

    def test_runner_uses_ordinary_admission_for_a_nonqualification_scenario(self):
        configuration, _, _, _ = se_inputs()
        configuration['se_shutdown'] = 'main-menu-v1'
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
            {'name': 'Read world', 'tool': 'inspect', 'args': {'kind': 'scene'}, 'assert': [{'exists': True}]}]}
        admission = SimpleNamespace(data={})
        paths = SimpleNamespace(snapshot=lambda: configuration, value=configuration)
        with tempfile.TemporaryDirectory() as temporary:
            scenario_path = Path(temporary) / 'scenario.json'
            scenario_path.write_text(json.dumps(scenario), encoding='utf-8')
            with (patch.object(runner, 'P', paths),
                  patch.object(runner, 'recover', side_effect=ValueError('stopped at recovery probe')) as recover,
                  self.assertRaisesRegex(ValueError, 'stopped at recovery probe')):
                runner._run(admission, 'Source', scenario_path, None, False, None, None, None)
            recover.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
