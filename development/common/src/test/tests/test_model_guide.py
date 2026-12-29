"""Exercise the public offline model guide using the normal command parser."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, component_selection, scenarios


class ModelGuideTests(unittest.TestCase):
    def invoke(self, *args, roles=None):
        stdout = io.StringIO()
        with (patch.object(component_selection, 'selected', return_value=roles),
              patch.object(cli, 'load', side_effect=AssertionError('guide read external configuration')),
              redirect_stdout(stdout)):
            code = cli.main(list(args))
        return code, stdout.getvalue()

    def read_guide(self, *args, roles=None):
        code, result = self.invoke('guide', '--json', *args, roles=roles)
        self.assertEqual(code, 0, result)
        return json.loads(result)

    def test_example_validates_only_the_named_resource(self):
        with patch('skyrim_autotest.model_guide.validate', wraps=scenarios.validate) as validate:
            scenario = self.read_guide('--edition', 'se', '--example', 'se-world-smoke.json')
        validate.assert_called_once_with(scenario)
        self.assertTrue(scenario['requireSaveCustody'])

    def test_public_editions_advertise_only_runnable_modes(self):
        for edition in ('se', 'vr'):
            guide = self.read_guide(roles=(edition,))
            self.assertEqual(guide['modes'], ['script', 'agent', 'assist'])
            self.assertEqual(guide['deferredModes'], [])
            self.assertEqual(guide['assist']['defaultActions'], ['inspect-scene'])
            self.assertEqual(guide['assist']['command'], 'polygon')
            self.assertEqual(guide['agentSetup']['manifest'], 'dependencies.json')
            requirement = guide['agentSetup']['devbench']
            self.assertEqual(requirement['minimumVersion'], '1.44.0')
            self.assertIs(requirement['loadSuccess']['loaded'], True)
            self.assertFalse(guide['agentSetup']['speechRequired'])
            self.assertTrue(guide['agentSetup']['dashboard']['singleton'])
            self.assertFalse(guide['agentSetup']['dashboard']['viewerRequired'])
            self.assertTrue(guide['agentSetup']['dashboard']['optional'])
            self.assertEqual(guide['agentSetup']['api']['transport'], 'MCP stdio')
            self.assertIn('api', guide['commands'])
            self.assertNotIn('installer', guide['agentSetup']['dashboard'])
            commands = set(guide['commands'])
            self.assertTrue({'act', 'finish-interactive', 'connect', 'run', 'polygon'} <= commands)
            self.assertFalse({'owner-text', 'owner-speech', 'asr-bridge'} & commands)

    def test_partial_guides_preserve_full_values_and_skip_unrequested_work(self):
        for edition in ('se', 'vr'):
            full = self.read_guide(roles=(edition,))
            for section in ('setup', 'platform', 'examples'):
                with self.subTest(edition=edition, section=section):
                    subset = self.read_guide('--section', section, roles=(edition,))
                    self.assertEqual(subset, {k: full[k] for k in subset})
                    self.assertIn('agentSetup' if section == 'setup' else section, subset)
                    for other in {'setup', 'platform', 'examples'} - {section}:
                        self.assertNotIn('agentSetup' if other == 'setup' else other, subset)
        with (patch('skyrim_autotest.model_guide._examples', side_effect=AssertionError('examples')),
              patch('skyrim_autotest.model_guide._platform', side_effect=AssertionError('platform'))):
            self.read_guide('--section', 'setup', roles=('se',))
        with patch('skyrim_autotest.installation.application', side_effect=AssertionError('discovery')):
            self.read_guide('--section', 'platform', roles=('vr',))

    def test_se_only_guide_lists_actual_interface(self):
        guide = self.read_guide(roles=('se',))
        self.assertEqual(guide['contract'], 'skyrim-autotest-guide/1')
        self.assertEqual(guide['scope'], 'installed-interface')
        self.assertEqual(guide['edition'], 'se')
        self.assertEqual(guide['installedComponents'], ['common', 'se'])
        self.assertIn('run', guide['commands'])
        self.assertNotIn('owner-text', guide['commands'])
        self.assertNotIn('prepare-vr', guide['commands'])
        self.assertNotIn('controller.perform', guide['platform']['writeOperations'])
        self.assertIn('inventory-open', guide['platform']['seGameplayActions'])
        names = {row['file'] for row in guide['examples']}
        self.assertIn('se-world-smoke.json', names)
        self.assertNotIn('startup.json', names)

    def test_vr_semi_test_guide_lists_inventory_route(self):
        guide = self.read_guide(roles=('vr', 'semi-test'))
        self.assertEqual(guide['installedComponents'], ['common', 'vr', 'semi-test'])
        self.assertIn('owner-text', guide['commands'])
        self.assertIn('prepare-vr', guide['commands'])
        self.assertIn('touch-vive-tween-inventory', guide['platform']['controllerActions'])
        names = {row['file'] for row in guide['examples']}
        self.assertIn('vr-vive-inventory-menu.scenario.json', names)
        self.assertNotIn('se-world-smoke.json', names)
        self.assertNotIn('vr-hand-probe.json', names)
        self.assertNotIn('test-extension-load-order.manifest.json', names)

    def test_export_returns_real_source_valid_scenario(self):
        value = self.read_guide('--edition', 'vr', '--example', 'vr-vive-inventory-menu.scenario.json')
        scenarios.validate(value)
        actions = {step['args']['request'].get('action') for step in value['steps']}
        self.assertIn('accept-vive-tween-inventory', actions)
        observed = {rule['path'] for step in value['steps'] for rule in step['assert']}
        self.assertIn('tweenInventory.beforeFrame', observed)

    def test_export_refuses_paths_missing_components_and_other_edition(self):
        for edition, name in (('vr', 'startup.json'), ('se', '../se-world-smoke.json'),
                              ('se', 'vr-vive-inventory-menu.scenario.json')):
            with self.subTest(edition=edition, name=name):
                code, output = self.invoke('guide', '--json', '--edition', edition, '--example', name, roles=('se',))
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(output)['result'], 'blocked')

    def test_plain_guide_and_se_init_preserve_existing_content(self):
        code, result = self.invoke('guide', roles=('se',))
        self.assertEqual(code, 0)
        self.assertIn('Skyrim Autotest', result)
        with tempfile.TemporaryDirectory() as temp:
            code, result = self.invoke('init', '--edition', 'se', '--directory', temp, roles=('se',))
            self.assertEqual(code, 0, result)
            smoke = json.loads((Path(temp) / 'se-world-smoke.json').read_bytes())
        self.assertEqual(smoke, self.read_guide('--example', 'se-world-smoke.json', roles=('se',)))


if __name__ == '__main__':
    unittest.main()
