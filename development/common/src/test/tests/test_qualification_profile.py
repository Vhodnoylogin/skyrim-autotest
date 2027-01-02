"""Offline qualification checks a real named profile's exact source inputs."""

import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from copy import deepcopy
import unittest
from unittest.mock import patch

from skyrim_autotest import profile_inputs, qualification_inputs, run_inputs, runner, vr_save_mapping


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

    def test_native_approval_uses_declared_hashes_and_never_reads_the_instance(self):
        cfg = dict(self.configuration, bridge_environment='mo2-environment/1', overwrite=str(self.source.parent/'out'))
        with self.assertRaisesRegex(ValueError, 'bridge_source_order'):
            qualification_inputs.check_profile(cfg, 'Source', {})
        cfg['bridge_source_order'] = {k:'b'*64 for k in ('plugins.txt','modlist.txt','loadorder.txt')}
        with patch.object(profile_inputs, 'launch_files', side_effect=AssertionError('local preflight')):
            approval = qualification_inputs.check_profile(cfg, 'Source', {})
        self.assertEqual(approval['scope'], 'approved-inputs-only')
        self.assertFalse(approval['launchChecked'])
        self.assertEqual(approval['sourceHashes'], cfg['bridge_source_order'])
        self.assertEqual(approval['moduleSha256']['devbench.dll'], 'a'*64)

    def test_profile_receipt_uses_physical_source_and_projected_files_without_execution(self):
        before = {file.name: file.read_bytes() for file in self.source.iterdir()}
        original_ini = self.ini.read_bytes()
        with (patch.object(runner.native, 'processes', side_effect=AssertionError('process query')),
              patch.object(runner.transport, 'request', side_effect=AssertionError('Bridge request')),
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

    def test_approved_profile_receipt_rechecks_real_sources_and_installed_vr_provider(self):
        configuration = {**self.configuration, 'game_edition': 'vr'}
        configuration['staged_plugins'] = [{'destination': 'SKSE/Plugins/' + name, 'sha256': 'a' * 64} for name in (
            'DevBench.dll', 'SkyrimWorldObserver.dll', 'AutotestExampleObserver.dll', vr_save_mapping.MODULE)]
        mods = Path(configuration['mods'])
        plugins = mods / 'Fixture' / 'SKSE' / 'Plugins'
        plugins.mkdir(parents=True)
        for name in ('VRIK.dll', 'higgs_vr.dll'):
            (plugins / name).write_bytes(name.encode())
        info = {'profile': self.source.name,
                'profileHashes': {p.name: runner.sha(p) for p in self.source.iterdir()},
                'dlls': profile_inputs.installed_dlls(mods, ['Fixture'], fingerprint=runner.sha)}
        proof = qualification_inputs.profile_inputs_from_preflight(configuration, 'vr', {}, info)
        field = run_inputs.PROFILE_FIELD
        pin = qualification_inputs.profile_input_sha256(proof)
        state = {'configuration': configuration, 'preflight': info, 'qualificationProfileInputs': proof,
                 'dispatchInputs': {field: pin}}
        self.assertEqual(qualification_inputs.verify_live_profile(state), pin)
        replacement = plugins / 'VRIK.dll'
        replacement.write_bytes(b'changed VRIK')
        with self.assertRaisesRegex(run_inputs.InputMismatch, field):
            qualification_inputs.verify_live_profile(state)
        replacement.write_bytes(b'VRIK.dll')
        (self.source / 'plugins.txt').write_bytes(b'*Other.esp\r\n')
        with self.assertRaisesRegex(ValueError, 'plugins.txt'):
            qualification_inputs.verify_live_profile(state)

    def test_archive_profile_pin_requires_original_profile_copy_and_dispatch_receipt(self):
        result = qualification_inputs.check_profile(self.configuration, self.source.name, {})
        preflight = {'profile': self.source.name, 'profileHashes': result['sourceHashes']}
        profile = qualification_inputs.profile_inputs_from_preflight(self.configuration, 'se', {}, preflight)
        field = run_inputs.PROFILE_FIELD
        pin = qualification_inputs.profile_input_sha256(result)
        self.assertEqual(pin, qualification_inputs.profile_input_sha256(profile))
        copied = str(self.source.parent / 'Autotest-Fake')
        state = {'configuration': self.configuration, 'preflight': preflight, 'gameEdition': 'se',
                 'scenario': {}, 'scenarioHash': 'b' * 64, 'executorHashes': {},
                 'qualificationProfileInputs': profile, 'testProfile': copied,
                 'profileOrderInputs': {'sourceProfile': str(self.source), 'files': result['sourceHashes'],
                                       'verifiedCopyBeforePreparation': copied},
                 'preparedInputsAtDispatch': {field: pin}}
        core = run_inputs.fingerprints(self.configuration, {}, state['scenarioHash'], state['executorHashes'])
        observed = {**core, field: pin}
        state['dispatchInputs'] = run_inputs.recorded(observed, observed)
        raw = deepcopy(state)
        self.assertEqual(run_inputs.verify_record(state, raw), state['dispatchInputs'])
        raw['preparedInputsAtDispatch'] = {}
        with self.assertRaisesRegex(ValueError, 'pre-SKSE recheck'):
            run_inputs.verify_record(state, raw)


if __name__ == '__main__':
    unittest.main()
