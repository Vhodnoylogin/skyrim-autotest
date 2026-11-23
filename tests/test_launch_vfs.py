"""Check asset pins against the same frozen plan used at dispatch."""

import unittest

from skyrim_autotest import launch_vfs, provider_plan


class LaunchVfsPlanTests(unittest.TestCase):
    def setUp(self):
        self.configuration = {
            'overwrite': r'D:\MO2\overwrite',
            'staged_plugins': [{'destination': 'SKSE/Plugins/Example.dll', 'sha256': 'a' * 64},
                               {'destination': 'DataExample.esp', 'sha256': 'b' * 64}],
            'vfs_pins': [
                {'path': 'dataexample.esp', 'sha256': 'b' * 64, 'real': 'd:/mo2/overwrite/DataExample.esp'},
                {'path': r'Meshes\Body.nif', 'sha256': 'c' * 64, 'real': r'D:\MO2\Mods\Body\Meshes\Body.nif'},
            ],
        }

    def test_merge_retains_the_staged_write_requirements(self):
        entries = launch_vfs.configured_plan(self.configuration)
        self.assertEqual([entry['path'] for entry in entries],
                         ['SKSE/Plugins/Example.dll', 'DataExample.esp', 'Meshes/Body.nif'])
        written = [{'destination': entries[0]['real'], 'sha256': entries[0]['sha256']}]
        state = {'configuration': self.configuration, 'stagedPlugins': written}
        with self.assertRaisesRegex(ValueError, 'staged file write receipt: DataExample.esp'):
            launch_vfs.plan(state)
        written.append({'destination': entries[1]['real'], 'sha256': entries[1]['sha256']})
        self.assertEqual(launch_vfs.plan(state), entries)

    def test_merge_refuses_mismatched_staged_asset_origin_or_content(self):
        for field, value in {'sha256': 'd' * 64, 'real': r'D:\MO2\Mods\Extra\DataExample.esp'}.items():
            with self.subTest(field=field):
                pin = {**self.configuration['vfs_pins'][0], field: value}
                configuration = {**self.configuration, 'vfs_pins': [pin]}
                with self.assertRaisesRegex(ValueError, 'conflicts with the staged file: DataExample.esp'):
                    launch_vfs.configured_plan(configuration)

    def test_invalid_paths_aliases_and_combined_quota_are_refused(self):
        pin = self.configuration['vfs_pins'][1]
        for pins, reason in (
                ([{**pin, 'path': '../Outside.nif'}], 'Data-relative path'),
                ([pin, {**pin, 'path': 'meshes/body.nif'}], 'Duplicate'),
                ([{**pin, 'path': f'Meshes/{index}.nif'} for index in range(128)], '1..128'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                launch_vfs.configured_plan({**self.configuration, 'vfs_pins': pins})

    def test_installed_dll_pin_conflicts_with_a_required_provider(self):
        configuration = {'game_edition': 'se', 'vfs_pins': [
            {'path': 'SKSE/Plugins/Provider.dll', 'real': r'D:\MO2\mods\Example\Provider.dll', 'sha256': 'a' * 64},
        ], 'inspect_dependencies': {'example': {'modules': {'provider.dll': 'b' * 64}}}}
        scenario = {'steps': [{'tool': 'inspect', 'args': {'kind': 'example'}}]}
        with self.assertRaisesRegex(ValueError, 'Conflicting DLL SHA-256 pins for provider.dll: VFS pin'):
            provider_plan.validate(configuration, scenario, {})
