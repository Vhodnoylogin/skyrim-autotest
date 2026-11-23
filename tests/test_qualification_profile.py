"""Offline qualification checks a real named profile's exact source inputs."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skyrim_autotest import profile_inputs, qualification_inputs, runner


class ProfileQualificationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        game, mo2 = root / 'game', root / 'manager'
        self.source, self.original = mo2 / 'profiles' / 'Source', mo2 / 'profiles' / 'Original'
        for folder in (game, self.source, self.original, mo2 / 'mods' / 'Fixture'):
            folder.mkdir(parents=True, exist_ok=True)
        (game / 'SkyrimSE.exe').write_bytes(b'inert')
        loader = game / 'skse64_loader.exe'
        loader.write_bytes(b'inert')
        manager = mo2 / 'ModOrganizer.exe'
        manager.write_bytes(b'inert')
        self.ini = mo2 / 'ModOrganizer.ini'
        self.ini.write_text('[General]\nselected_profile=@ByteArray(Original)\n[customExecutables]\n'
                            '1\\title=SKSE\n1\\binary=' + str(loader) + '\n1\\workingdirectory=' + str(game) + '\n',
                            encoding='utf-8')
        (self.source / 'modlist.txt').write_bytes(b'+Other\r\n+Fixture\r\n')
        (self.source / 'plugins.txt').write_bytes(b'*Other.esp\r\n*Fixture.esp\r\n')
        (self.source / 'loadorder.txt').write_bytes(b'Skyrim.esm\r\nOther.esp\r\nFixture.esp\r\n')
        self.configuration = {'game_edition': 'se', 'mo2': str(mo2), 'mo2_ini': str(self.ini),
            'mo2_exe': str(manager), 'game': str(game), 'profiles': str(self.source.parent),
            'mods': str(mo2 / 'mods'), 'required_mods': ['Fixture'], 'copied_profile_mods': {
                'enabledMods': ['Fixture'], 'enabledPlugins': ['Skyrim.esm', 'Fixture.esp'], 'reason': 'Test.'},
            'staged_plugins': [{'destination': 'SKSE/Plugins/' + name, 'sha256': 'a' * 64} for name in (
                'DevBench.dll', 'SkyrimWorldObserver.dll', 'AutotestExampleObserver.dll',
                'AutotestSELookObserver.dll', 'AutotestSELocomotionObserver.dll')]}

    def test_profile_receipt_uses_physical_source_and_projected_files_without_execution(self):
        before = {file.name: file.read_bytes() for file in self.source.iterdir()}
        original_ini = self.ini.read_bytes()
        with (patch.object(runner.native, 'processes', side_effect=AssertionError('process query')),
              patch.object(runner, 'request', side_effect=AssertionError('Bridge request')),
              patch.object(runner, 'recover', side_effect=AssertionError('recovery'))):
            result = qualification_inputs.check_profile(self.configuration, self.source.name, {})
        self.assertEqual(result['scope'], 'profile-files-only')
        self.assertEqual(result['originalSelectedProfile'], self.original.name)
        self.assertEqual(result['sourceProfileSelection'], {'basis': 'ModOrganizer.ini',
                         'requestedProfile': self.source.name, 'persistedProfile': self.original.name,
                         'status': 'persisted-selection-differs'})
        self.assertEqual(result['enabledMods'], ['Fixture'])
        self.assertEqual(result['copiedProfile']['enabledPlugins'], ['Skyrim.esm', 'Fixture.esp'])
        self.assertEqual(result['sourceHashes'], {name: hashlib.sha256(data).hexdigest() for name, data in before.items()})
        self.assertEqual(result['copiedProfile']['projectedHashes']['plugins.txt'],
                         hashlib.sha256(b'*Fixture.esp\r\n').hexdigest())
        self.assertEqual({file.name: file.read_bytes() for file in self.source.iterdir()}, before)
        self.assertEqual(self.ini.read_bytes(), original_ini)

    def test_named_source_matches_persisted_selection(self):
        selected_ini = self.ini.read_bytes().replace(b'ByteArray(Original)', b'ByteArray(Source)')
        self.ini.write_bytes(selected_ini)
        result = qualification_inputs.check_profile(self.configuration, self.source.name, {})
        self.assertEqual(result['sourceProfileSelection'], {'basis': 'ModOrganizer.ini',
                         'requestedProfile': self.source.name, 'persistedProfile': self.source.name,
                         'status': 'matches-persisted-selection'})
        self.assertEqual(self.ini.read_bytes(), selected_ini)

    def test_disabled_plugin_refuses_even_when_named_in_load_order(self):
        plugins = self.source / 'plugins.txt'
        plugins.write_bytes(b'Fixture.esp\r\n')
        with self.assertRaisesRegex(ValueError, 'missing or disabled in plugins.txt'):
            qualification_inputs.check_profile(self.configuration, self.source.name, {})

    def test_missing_original_profile_refuses_before_test_setup(self):
        self.ini.write_text(self.ini.read_text(encoding='utf-8').replace('ByteArray(Original)', 'ByteArray(Unknown)'),
                            encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'original selected profile'):
            qualification_inputs.check_profile(self.configuration, self.source.name, {})

    def test_unexpected_windows_profile_path_refuses_on_all_platforms(self):
        for name in ('', '..', r'Other\Source', r'C:Source', 'Source.', 'Source '):
            with self.subTest(name=name), self.assertRaisesRegex(runner.Blocked, 'Invalid profile'):
                profile_inputs.launch_files(self.configuration, name, {'edition': 'se'})


if __name__ == '__main__':
    unittest.main()
