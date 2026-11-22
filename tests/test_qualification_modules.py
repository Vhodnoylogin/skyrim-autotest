import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_extension, native14_live, qualification_modules


class ModuleQualificationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.module_directory = self.directory / 'images'
        self.module_directory.mkdir()
        self.path = self.directory / 'qualification-modules.json'
        self.files = {}

    def session(self, edition):
        common = ['devbench.dll', 'skyrimworldobserver.dll', 'autotestexampleobserver.dll']
        se = ['autotestselookobserver.dll', 'autotestselocomotionobserver.dll']
        vr = ['autotestvrsavemapping.dll', 'vrik.dll', 'higgs_vr.dll']
        self.hashes = {}
        for name in common + (se if edition == 'se' else vr):
            file = self.module_directory / name
            data = ('synthetic ' + name).encode('ascii')
            file.write_bytes(data)
            image = str(file) if os.name == 'nt' else str(Path(r'C:\DummyImages') / name)
            self.files[image] = file
            self.hashes[name] = hashlib.sha256(data).hexdigest()
        installed = vr[1:] if edition == 'vr' else []
        configuration = {'game_edition': edition, 'staged_plugins': [
            {'destination': 'SKSE/Plugins/' + name, 'sha256': digest}
            for name, digest in self.hashes.items() if name not in installed]}
        preflight = {'dlls': {f'{name}/SKSE/Plugins/{name}': self.hashes[name] for name in installed}}
        if edition == 'se':
            configuration.update(se_look={'devbenchSha256': self.hashes['devbench.dll'],
                                          'observerSha256': self.hashes[se[0]]},
                                 se_motion={'devbenchSha256': self.hashes['devbench.dll'],
                                            'locomotionSha256': self.hashes[se[1]]})
        else:
            configuration['vr_save_mapping'] = {'devbenchSha256': self.hashes['devbench.dll'],
                                                'providerSha256': self.hashes[vr[0]]}
        game = {'pid': 153, 'birth': 1340060001234,
                'path': r'C:\Dummy\Skyrim' + edition.upper() + '.exe'}
        self.owned = {'runId': 'qualification-run-1', 'game': game, 'worldGeneration': 1, 'port': 3000}
        self.state = {'id': self.owned['runId'], 'game': game, 'configuration': configuration,
                      'preflight': preflight, 'ownedWorldGeneration': 1,
                      'initialWorldTransition': {'completed': True, 'afterGame': game, 'worldGeneration': 1},
                      'testExtensionPlan': {'steps:10': {'export': {'providerModule': {
                          'basename': 'AutotestExampleObserver.dll',
                          'sha256': self.hashes['autotestexampleobserver.dll']}}}}}
        return SimpleNamespace(dir=self.directory, state=self.state, save=Mock())

    def capture(self, session, *, inventory=None, owned=None):
        edition = session.state['configuration']['game_edition']
        inventory = list(self.files) if inventory is None else inventory
        owned = {'return_value': self.owned} if owned is None else {'side_effect': owned}
        with (patch.object(qualification_modules, 'owned_world', **owned),
              patch.object(inspect_extension.native, 'modules', return_value=inventory) as modules,
              patch.object(inspect_extension, '_hash_image', side_effect=self.hash_image)):
            proof = qualification_modules.capture(session, edition)
        self.assertTrue(all(call.args == (session.state['game'],) for call in modules.call_args_list))
        return proof

    def hash_image(self, path, deadline):
        return native14_live._hash_image(path if os.name == 'nt' else self.files[path], deadline)

    def rewrite(self, change):
        evidence = json.loads(self.path.read_bytes())
        change(evidence)
        data = json.dumps(evidence).encode()
        self.path.write_bytes(data)
        self.state['qualificationModules']['sha256'] = hashlib.sha256(data).hexdigest()

    def test_se_capture_uses_actual_image_and_verifies_after_game_and_files_are_gone(self):
        session = self.session('se')
        proof = self.capture(session)
        self.assertEqual(proof['modules'], self.hashes)
        self.assertEqual(proof['game'], session.state['game'])
        session.save.assert_called_once()
        self.assertEqual(proof['sha256'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        for file in self.files.values():
            file.unlink()
        session.state['ownedWorldGeneration'] = 2  # A later owned load is expected.
        with patch.object(inspect_extension.native, 'modules', side_effect=AssertionError('no live reads')):
            self.assertEqual(qualification_modules.verify(self.directory, self.state, 'se'), proof)
        with self.assertRaisesRegex(ValueError, 'already recorded'):
            self.capture(session)

    def test_vr_preflight_unique_base_pin_and_staged_override(self):
        session = self.session('vr')
        session.state['preflight']['dlls']['other/SKSE/Plugins/VRIK.dll'] = 'a' * 64
        with self.assertRaisesRegex(ValueError, 'one installed preflight DLL pin for vrik.dll'):
            self.capture(session)
        session.state['configuration']['staged_plugins'].append(
            {'destination': r'SKSE\Plugins\VRIK.dll', 'sha256': self.hashes['vrik.dll']})
        proof = self.capture(session)
        self.assertEqual(proof['modules'], self.hashes)
        self.assertEqual(qualification_modules.verify(self.directory, session.state, 'vr'), proof)

    def test_conflicting_before_module_reads(self):
        session = self.session('se')
        session.state['configuration']['se_motion']['devbenchSha256'] = 'f' * 64
        with (patch.object(inspect_extension.native, 'modules', side_effect=AssertionError('no module reads')),
              self.assertRaisesRegex(ValueError, 'Conflicting qualification module SHA-256 pins: devbench.dll')):
            qualification_modules.capture(session, 'se')
        self.assertFalse(self.path.exists())
        self.assertNotIn('qualificationModules', self.state)

    def test_ambiguous_or_unexpected_enumerated_images_fail_without_receipt(self):
        session = self.session('se')
        image = next(iter(self.files))
        with self.assertRaisesRegex(ValueError, 'missing or ambiguous: devbench.dll'):
            self.capture(session, inventory=list(self.files) + [image])
        self.files[image].write_bytes(b'different disk bytes')
        with self.assertRaisesRegex(ValueError, 'disk image differs from its pin: devbench.dll'):
            self.capture(session)
        self.assertFalse(self.path.exists())
        session.save.assert_not_called()

    def test_world_changes_during_capture_fail_without_receipt(self):
        session = self.session('vr')
        after = {**self.owned, 'worldGeneration': 2}
        with self.assertRaisesRegex(ValueError, 'game or world changed during'):
            self.capture(session, owned=[self.owned, after])
        self.assertFalse(self.path.exists())

    def test_archive_rejects_changed_bytes_and_wrong_run_binding(self):
        session = self.session('se')
        self.capture(session)
        self.path.write_bytes(self.path.read_bytes() + b' ')
        with self.assertRaisesRegex(ValueError, 'SHA-256 differs'):
            qualification_modules.verify(self.directory, self.state, 'se')
        self.rewrite(lambda evidence: evidence.update(runId='another-run'))
        with self.assertRaisesRegex(ValueError, 'wrong schema, run, game or world identity'):
            qualification_modules.verify(self.directory, self.state, 'se')

    def test_archive_rejects_re_pinned_incomplete_or_invalid_image_evidence(self):
        session = self.session('vr')
        self.capture(session)
        original = json.loads(self.path.read_bytes())
        self.rewrite(lambda evidence: evidence['modules'].pop('higgs_vr.dll'))
        with self.assertRaisesRegex(ValueError, 'lacks the exact required module set'):
            qualification_modules.verify(self.directory, self.state, 'vr')
        original['modules']['higgs_vr.dll']['path'] = r'C:\Somewhere\unrelated.dll'
        self.rewrite(lambda evidence: evidence.update(original))
        with self.assertRaisesRegex(ValueError, 'invalid image evidence for higgs_vr.dll'):
            qualification_modules.verify(self.directory, self.state, 'vr')

    def test_archive_rejects_re_pinned_post_load_generation(self):
        session = self.session('se')
        self.capture(session)
        self.state['ownedWorldGeneration'] = 2
        self.rewrite(lambda evidence: evidence.update(worldGeneration=2))
        with self.assertRaisesRegex(ValueError, 'wrong schema, run, game or world identity'):
            qualification_modules.verify(self.directory, self.state, 'se')


if __name__ == '__main__':
    unittest.main()
