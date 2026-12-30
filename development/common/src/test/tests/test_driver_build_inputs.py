import hashlib
import io
import json
import tempfile
from pathlib import Path
import unittest
import zipfile
from unittest.mock import Mock, patch
from skyrim_autotest import build_driver, runner, vr_driver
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
        self.enterContext(patch.object(vr_driver, 'stock_archive', side_effect=AssertionError('external archive')))
        self.enterContext(patch.object(vr_driver.urllib.request, 'urlopen', side_effect=AssertionError('network')))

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
        archive = vr_driver.ARCHIVE_SHA256
        state = dict(driverBackend='file', driverManifest=vr_driver.manifest(),
                     qualificationBundledDriverSha256=vr_driver.bundle_sha256())
        self.assertEqual(vr_driver.qualification_proof(state),
                         runner.qualification_driver_inputs(self.runtime))
        for change in [dict(driverBackend='hardware'), dict(driverManifest={}),
                       dict(driverManifest=dict(vr_driver.manifest(), protocolVersion=1)),
                       dict(qualificationBundledDriverSha256='bad'), dict(qualificationDriverArchiveSha256=archive)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                vr_driver.qualification_proof(dict(state, **change))

class ExternalDriverInputs(unittest.TestCase):
    def setUp(self):
        self.runtime = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(vr_driver, 'bundled', return_value=False))
        self.stock = b'stock driver'
        self.adapter = b'separately built adapter'
        self.settings = {name: name.encode() for name in vr_driver.RESOURCES}
        self.manifest = {'dllSha256': hashlib.sha256(self.adapter).hexdigest()}
        self.enterContext(patch.object(vr_driver, 'STOCK_DLL_SHA256', hashlib.sha256(self.stock).hexdigest()))
        self.enterContext(patch.dict(vr_driver.RESOURCES,
                                     {k: hashlib.sha256(v).hexdigest() for k, v in self.settings.items()}))

    def archive(self, files):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as z:
            for name, payload in files.items():
                z.writestr('null/' + name, payload)
        return data.getvalue()

    def test_failed_selection_never_writes_the_intermediate_driver(self):
        files = {vr_driver.DLL: self.stock, **self.settings}
        payload = self.archive(files)
        session = Mock(state={})
        with patch.object(vr_driver, 'external_payload', return_value=(self.manifest, self.adapter)):
            for name in files:
                for changed in ({k: v for k, v in files.items() if k != name}, {**files, name: b'tampered'}):
                    with self.subTest(name=name), self.assertRaises(runner.Blocked):
                        runner._stage_driver(session, self.runtime, self.manifest, self.archive(changed))
            with self.assertRaisesRegex(runner.Blocked, 'changed'):
                runner._stage_driver(session, self.runtime, dict(self.manifest, dllSha256='stale'), payload)
        self.assertFalse(session.method_calls)
        self.assertEqual(session.state, {})

    def test_cache_fill_never_replaces_a_file_created_during_transfer(self):
        cache = self.runtime / vr_driver.ARCHIVE
        cache.parent.mkdir()
        original = b'verified'
        def fetch(url, timeout):
            self.assertEqual(url, vr_driver.ARCHIVE_URL)
            cache.write_bytes(b'competing bytes')
            return io.BytesIO(original)
        with (patch.object(vr_driver, 'ARCHIVE_SHA256', hashlib.sha256(original).hexdigest()),
              patch('urllib.request.urlopen', side_effect=fetch),
              self.assertRaisesRegex(runner.Blocked, 'archive hash mismatch')):
            vr_driver.stock_archive(self.runtime, download=True)
        self.assertEqual(cache.read_bytes(), b'competing bytes')
        self.assertEqual(list(cache.parent.iterdir()), [cache])


class AdapterInputs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.root / 'cache'
        self.stage = self.root / 'stage'
        self.cache.mkdir()
        self.stage.mkdir()
        self.read = self.enterContext(patch.object(build_driver.urllib.request, 'urlopen',
                                                   side_effect=AssertionError('unexpected download')))
        self.content = b'original'
        self.hexdigest = hashlib.sha256(self.content).hexdigest()

    def copy(self, offline=True):
        build_driver._materialize(self.cache, self.stage, 'test.cpp', self.hexdigest, 'local', offline)

    def test_offline_staging_reads_once_and_separates_cache_from_transforms(self):
        self.assertRaises(FileNotFoundError, self.copy)
        path = self.cache / 'test.cpp'
        path.write_bytes(self.content)
        self.copy()
        path.write_bytes(b'tampered')
        self.assertEqual((self.stage / 'test.cpp').read_bytes(), self.content)
        self.assertRaisesRegex(runner.Blocked, 'SHA-256', self.copy, False)
        self.assertEqual(path.read_bytes(), b'tampered')
        self.read.assert_not_called()

    def test_verify_before_publishing_or_caching(self):
        self.read.side_effect = [io.BytesIO(b'changed'), io.BytesIO(self.content)]
        with self.assertRaisesRegex(RuntimeError, 'hash/size mismatch'):
            self.copy(False)
        self.assertEqual([], list(self.cache.iterdir()))
        self.assertEqual([], list(self.stage.iterdir()))
        self.copy(False)
        for directory in self.stage, self.cache:
            self.assertEqual((directory / 'test.cpp').read_bytes(), self.content)

    def test_external_recipe_binds_sdk_origin_headers_and_all_translation_units(self):
        _, cat = vr_driver.source_inputs()
        external = self.root / vr_driver.EXTERNAL
        external.mkdir(parents=True)
        dll = external / 'driver_null.dll'
        dll.write_bytes(self.content)
        valid = dict(vr_driver.BUILD, source=vr_driver.SOURCE + '.git', sdkHeader=vr_driver.SDK_HEADER,
                     dllSha256=self.hexdigest, sourceFileHashes=cat['files'],
                     compilationSources=vr_driver.translation_units(cat))
        path = external / 'manifest.json'
        path.write_text(json.dumps(valid))
        self.assertEqual(vr_driver.external_payload(self.root), (valid, self.content))
        for k in valid:
            with self.subTest(k=k), self.assertRaises(runner.Blocked):
                path.write_text(json.dumps(dict(valid, **{k: None})))
                vr_driver.external_payload(self.root)
        for change in ('"distribution":"bundled",', '"compiler":null,"compiler":null,'):
            path.write_text('{' + change + json.dumps(valid)[1:])
            with self.assertRaises(runner.Blocked):
                vr_driver.external_payload(self.root)
        self.read.assert_not_called()

    def test_untrusted_name_cannot_escape_external_tree(self):
        for name in ('../input', 'sub/../input', 'C:/input', 'test.txt:stream'):
            with self.subTest(name=name), self.assertRaisesRegex(runner.Blocked, 'Invalid VR driver member'):
                vr_driver.read_pinned(self.cache, name, self.hexdigest)

    def test_native_harness_rejects_foreign_stage_and_changed_header_before_compiling(self):
        from test_driver_lease import exercise, headers
        stage = self.root / vr_driver.EXTERNAL / 'stage-test'
        stage.mkdir(parents=True)
        receipt = dict(buildDirectory=str(self.root / 'other' / stage.name))
        with (patch.object(vr_driver, 'external_payload', return_value=(receipt, b'adapter')),
              patch.object(build_driver, '_compiler') as compiler,
              patch.dict(vr_driver.BUILD, sdkHeaderSha256=self.hexdigest)):
            with self.assertRaisesRegex(ValueError, 'original driver build'):
                exercise(self.root)
            receipt['buildDirectory'] = str(stage)
            (stage / 'openvr_driver.h').write_bytes(self.content)
            for name in ('autotest_protocol.h', 'driver_protocol_v2.h'):
                (stage / name).write_bytes((vr_driver.PACKAGE / name).read_bytes())
            self.assertEqual(set(headers(self.root)), {p.name for p in stage.iterdir()})
            (stage / 'driver_protocol_v2.h').write_bytes(b'changed')
            with self.assertRaisesRegex(runner.Blocked, 'SHA-256 mismatch'):
                exercise(self.root)
            compiler.assert_not_called()

    def test_installed_driver_never_calls_a_compiler(self):
        with patch.object(vr_driver, 'bundled', return_value=True), patch.object(build_driver, '_compiler') as cc:
            with self.assertRaisesRegex(RuntimeError, 'already contains'):
                build_driver.build(self.root)
            cc.assert_not_called()
        self.read.assert_not_called()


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
