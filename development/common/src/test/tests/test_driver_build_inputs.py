import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from skyrim_autotest import runner, vr_driver
from skyrim_autotest.build_driver import compilation_sources


class BundledDriver(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runtime = root / 'runtime'
        self.package = root / 'SKSE/SkyrimAutotest/skyrim_autotest'
        self.driver = self.package / vr_driver.DIRECTORY
        self.payload = {name: name.encode() for name in [vr_driver.DLL, *vr_driver.RESOURCES]}
        for filename, data in self.payload.items():
            path = self.driver / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for name in vr_driver.INPUTS:
            (self.package / name).write_bytes((vr_driver.PACKAGE / name).read_bytes())
        self.enterContext(patch.object(vr_driver, 'PACKAGE', self.package))
        self.enterContext(patch.object(vr_driver.installation, 'application', return_value=self.package.parent))
        self.enterContext(patch.dict(vr_driver.BUILD, dllSha256=runner.sha(self.driver / vr_driver.DLL)))
        self.enterContext(patch.dict(vr_driver.RESOURCES,
                                     {name: runner.sha(self.driver / name) for name in vr_driver.RESOURCES}))
        self.enterContext(patch.object(runner, 'ROOT', self.runtime))
        self.enterContext(patch.object(runner, 'stock_driver_archive', side_effect=AssertionError('external archive')))
        self.enterContext(patch.object(runner.urllib.request, 'urlopen', side_effect=AssertionError('network')))

    def test_clean_runtime_has_all_inputs_without_build_download_or_cache(self):
        self.assertEqual(vr_driver.payload(), self.payload)
        status = runner.file_driver_status(self.runtime)
        self.assertTrue(status['ready'])
        self.assertEqual(status['source'], 'bundled')
        self.assertEqual(status['protocolVersion'], 2)
        self.assertFalse(status['stockArchiveRequired'])
        self.assertEqual(runner.qualification_driver_inputs(self.runtime),
                         dict(bundledDriverSha256=status['bundleSha256'], fileAdapterSha256=status['dllSha256']))
        self.assertFalse(self.runtime.exists())

    def test_missing_or_modified_member_fails_before_setup_including_protocol_and_settings(self):
        for path in [*(self.package / name for name in vr_driver.INPUTS), *(self.driver / k for k in self.payload)]:
            original = path.read_bytes()
            for data in [None, b'', original + b'!', bytes([original[0] ^ 1]) + original[1:]]:
                with self.subTest(name=path.name, size=None if data is None else len(data)):
                    if data is None:
                        path.unlink()
                    else:
                        path.write_bytes(data)
                    status = runner.file_driver_status(self.runtime)
                    self.assertFalse(status['ready'])
                    self.assertIn('Reinstall', status['reason'])
                    self.assertNotIn('build-driver', status['reason'])
                    session = Mock(state={'driverBackend': 'file'})
                    with self.assertRaises(runner.Blocked):
                        runner.Session.setup(session)
                    self.assertFalse(session.method_calls)
            path.write_bytes(original)

    def test_deleting_the_entire_bundle_cannot_enable_a_cache_or_request_a_ticket(self):
        cache = self.runtime / 'dependencies/driver-build'
        cache.mkdir(parents=True)
        (cache / 'driver_null.dll').write_bytes(self.payload[vr_driver.DLL])
        (cache / 'manifest.json').write_text(json.dumps(vr_driver.BUILD))
        self.driver.rename(self.package / 'not-installed')
        dashboard = Mock()
        with patch.object(runner.P, 'value', {'game_edition': 'vr', 'runtime': str(self.runtime)}):
            with self.assertRaisesRegex(runner.Blocked, 'Reinstall'):
                runner._dispatch(dashboard, 'profiles', 'scenario', None, 'test', 1, 1800, {})
        self.assertFalse(dashboard.method_calls)

    def test_material_rechecked_at_staging_and_archive_cannot_override_it(self):
        manifest = runner.verified_driver_build(self.runtime)
        session = Mock(state={})
        with self.assertRaises(runner.Blocked):
            runner._stage_driver(session, self.runtime, manifest, b'stock')
        with self.assertRaises(runner.Blocked):
            runner._stage_driver(session, self.runtime, dict(manifest, dllSha256='other'), None)
        (self.driver / vr_driver.DLL).write_bytes(b'changed after admission')
        with self.assertRaises(runner.Blocked):
            runner._stage_driver(session, self.runtime, manifest, None)
        self.assertFalse(session.method_calls)

    def test_qualification_rejects_mixed_incomplete_or_forged_inputs(self):
        archive = runner.DRIVER_ZIP_HASH
        state = dict(driverBackend='file', driverManifest=vr_driver.manifest(),
                     qualificationBundledDriverSha256=vr_driver.bundle_sha256())
        self.assertEqual(vr_driver.qualification_proof(state, archive),
                         runner.qualification_driver_inputs(self.runtime))
        for change in [dict(driverBackend='hardware'), dict(driverManifest={}),
                       dict(driverManifest=dict(vr_driver.manifest(), protocolVersion=1)),
                       dict(qualificationBundledDriverSha256='bad'), dict(qualificationDriverArchiveSha256=archive)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                vr_driver.qualification_proof(dict(state, **change), archive)


class CompilationInputs(unittest.TestCase):
    def test_missing_adapter_fails_before_any_setup_mutation(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(runner,'ROOT',Path(tmp)):
            session=Mock();session.state={'driverBackend':'file'}
            with self.assertRaises(FileNotFoundError):runner.Session.setup(session)
            session.phase.assert_not_called();session.snapshot.assert_not_called()
            session.write.assert_not_called();session.bridge_profile.assert_not_called()
            session.save.assert_not_called()

    def test_stale_extra_translation_unit_never_enters_compiler_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in ('one.cpp','two.cpp','stale.cpp'): (root/name).write_text('int fixture;')
            self.assertEqual([p.name for p in compilation_sources(root,{'files':{'two.cpp':'b','one.cpp':'a'}})],
                             ['one.cpp','two.cpp'])

    def test_missing_declared_source_and_path_escape_fail(self):
        with tempfile.TemporaryDirectory() as tmp:
            for files in ({'missing.cpp':'a'},{'../else.cpp':'a'},{'sub\\else.cpp':'a'},{}):
                with self.subTest(files=files),self.assertRaises(ValueError):
                    compilation_sources(Path(tmp),{'files':files})
