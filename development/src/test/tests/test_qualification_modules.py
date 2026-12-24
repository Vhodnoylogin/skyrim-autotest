from contextlib import contextmanager, nullcontext
import hashlib
import json
import ntpath
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import mapped_image_win32, mapped_images, qualification_modules


class MappedFileTransport:
    """Give the real collector independent synthetic loader paths and file handles."""

    def __init__(self, files, paths=None):
        self.files = files
        self.paths = list(files) if paths is None else paths

    def process(self, game):
        return nullcontext(game.copy())

    def identity(self, process):
        return process.copy()

    def inventory(self, process):
        return [{'name': ntpath.basename(path), 'path': path, 'base': slot * 65536, 'size': 65536}
                for slot, path in enumerate(self.paths, 1)]

    def mapping(self, process, base):
        path = self.paths[base // 65536 - 1]
        return {'base': base, 'ntPath': self.nt_path(path)}

    def nt_path(self, path):
        return '\\Device\\HarddiskVolume1\\Mapped\\' + self.files[path].parent.name + '\\' + ntpath.basename(path)

    @contextmanager
    def open_image(self, nt_path):
        loader_path = next(path for path in self.paths if self.nt_path(path) == nt_path)
        with self.files[loader_path].open('rb') as stream:
            yield stream, nt_path

    def file_info(self, handle):
        stream, nt_path = handle
        info = os.fstat(stream.fileno())
        return {'ntPath': nt_path, 'physicalPath': 'C:' + nt_path.removeprefix('\\Device\\HarddiskVolume1'),
                'volumeSerial': '1', 'fileId': '0000000000000001', 'size': info.st_size,
                'createdTime': '3', 'lastWriteTime': str(info.st_mtime_ns)}

    def read(self, handle, size):
        return handle[0].read(size)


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
            image = 'C:\\DummyImages\\' + name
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
        transport = MappedFileTransport(self.files, inventory)
        owned = {'return_value': self.owned} if owned is None else {'side_effect': owned}
        with (patch.object(qualification_modules, 'owned_world', **owned),
              patch.object(mapped_image_win32, 'Win32Backend', return_value=transport) as construct):
            proof = qualification_modules.capture(session, edition)
        construct.assert_called_once_with()
        return proof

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
        image = proof['images']['devbench.dll']
        self.assertEqual(image['basis'], mapped_images.BASIS)
        self.assertNotEqual(image['path'], image['backing']['physicalPath'])
        session.save.assert_called_once()
        self.assertEqual(proof['sha256'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        for file in self.files.values():
            file.unlink()
        session.state['ownedWorldGeneration'] = 2  # A later owned load is expected.
        with patch.object(mapped_images, 'collect', side_effect=AssertionError('no live reads')):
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
        with (patch.object(mapped_images, 'collect', side_effect=AssertionError('no module reads')),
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
        with self.assertRaisesRegex(ValueError, 'SHA-256 differs from its pin: devbench.dll'):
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

    def test_v1_archive_retains_historical_images_and_v2_refuses_them(self):
        session = self.session('se')
        current = self.capture(session)
        images = {name: {'path': image['path'], 'sha256': image['sha256'],
                         'basis': 'unique loaded module path and stable disk image',
                         'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'}}
                  for name, image in current['images'].items()}
        self.rewrite(lambda evidence: evidence.update(modules=images))
        with self.assertRaisesRegex(ValueError, 'invalid image evidence'):
            qualification_modules.verify(self.directory, self.state, 'se')

        self.rewrite(lambda evidence: evidence.update(schemaVersion=1))
        del self.state['qualificationModuleEvidenceVersion']
        retained = qualification_modules.verify(self.directory, self.state, 'se')
        self.assertEqual(retained['images'], images)
        self.assertEqual(retained['modules'], current['modules'])

        source = Path(qualification_modules.__file__).read_bytes()
        directory = self.directory / 'executor-source'
        directory.mkdir()
        (directory / 'qualification_modules.py').write_bytes(source)
        self.state['executorHashes'] = {'qualification_modules.py': hashlib.sha256(source).hexdigest()}
        with self.assertRaisesRegex(ValueError, 'evidence version differs from its producer'):
            qualification_modules.verify(self.directory, self.state, 'se')


if __name__ == '__main__':
    unittest.main()
