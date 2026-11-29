"""Exercise VR full-cycle input admission with inert files and no live endpoints."""

from importlib.resources import files
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import qualification_inputs, qualification_modules, runner, vr_process_custody
from test_qualification_inputs import example_input


class VRQualificationInputsTests(unittest.TestCase):
    def setUp(self):
        self.scenario = json.loads(files('skyrim_autotest').joinpath('examples', 'vr-full-cycle.scenario.json').read_bytes())
        self.pins = {'devbench.dll': 'a' * 64, 'skyrimworldobserver.dll': 'b' * 64,
                     'autotestexampleobserver.dll': 'c' * 64, 'autotestvrsavemapping.dll': 'd' * 64}
        self.configuration = {
            'game_edition': 'vr', 'allow_owned_save_load': True, 'vr_shutdown': 'console-qqq-grace-v1',
            'vr_process_custody': {'mode': vr_process_custody.MODE},
            'vr_save_mapping': {'devbenchSha256': self.pins['devbench.dll'],
                                'providerSha256': self.pins['autotestvrsavemapping.dll']},
            'staged_plugins': [{'destination': 'SKSE/Plugins/' + name, 'sha256': digest}
                               for name, digest in self.pins.items()],
        }
        self.extensions, self.configuration['test_extensions'] = example_input(
            'vr', self.scenario, self.pins['autotestexampleobserver.dll'])

    def test_each_vr_custody_and_shutdown_input_is_mandatory(self):
        for name in ('vr_shutdown', 'vr_process_custody', 'vr_save_mapping'):
            with self.subTest(input=name):
                configuration = {key: value for key, value in self.configuration.items() if key != name}
                with self.assertRaisesRegex(ValueError, name):
                    qualification_inputs.plan(configuration, self.scenario, {})

    def test_installed_higgs_and_vrik_are_bound_at_profile_preflight(self):
        proof = qualification_inputs.plan(self.configuration, self.scenario, self.extensions)
        self.assertEqual(proof, {'edition': 'vr', 'moduleSha256': self.pins})
        vrik = 'VRIK Player Avatar/SKSE/Plugins/VRIK.dll'
        higgs = 'Selected HIGGS/SKSE/Plugins/higgs_vr.dll'
        installed = {'dlls': {vrik: '1' * 64, higgs: '2' * 64}}
        with self.assertRaisesRegex(ValueError, 'installed preflight DLL pin for higgs_vr.dll'):
            qualification_modules.preflight_pins(self.configuration, 'vr', {}, {'dlls': {vrik: '1' * 64}})
        self.assertEqual(qualification_modules.preflight_pins(self.configuration, 'vr', {}, installed),
                         {**self.pins, 'vrik.dll': '1' * 64, 'higgs_vr.dll': '2' * 64})

    def _files(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        steam = root / 'steamvr'
        log_dir = root / 'steam-log'
        log_dir.mkdir()
        config_dir = root / 'steam-config'
        config_dir.mkdir()
        registration = root / 'openvrpaths.vrpath'
        registration.write_text(json.dumps({'runtime': [str(steam)], 'config': [str(config_dir)],
                                            'log': [str(log_dir)], 'external_drivers': None}), encoding='utf-8')
        images = {}
        for name, (relative, _) in vr_process_custody.IMAGES.items():
            file = steam / relative
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(name.encode())
            images[name] = runner.sha(file)
        (config_dir / 'steamvr.vrsettings').write_text('{}', encoding='utf-8')
        vive_profile = steam / 'drivers/htc/resources/input/vive_controller_profile.json'
        vive_profile.parent.mkdir(parents=True)
        vive_profile.write_text('{}', encoding='utf-8')
        runtime = root / 'autotest-runtime'
        driver_build = runtime / 'dependencies/driver-build'
        driver_build.mkdir(parents=True)
        driver = driver_build / 'driver_null.dll'
        driver.write_bytes(b'inert protocol adapter')
        stock = driver_build.parent / 'driver-dedb8ab.zip'
        stock.write_bytes(b'inert pinned stock driver archive')
        pin = patch.object(runner, 'DRIVER_ZIP_HASH', runner.sha(stock))
        pin.start()
        self.addCleanup(pin.stop)
        source = Path(runner.__file__).parent
        manifest = {'protocolVersion': 2, 'dllSha256': runner.sha(driver),
                    'ownProtocolSha256': runner.sha(source / 'autotest_protocol.h'),
                    'buildScriptSha256': runner.sha(source / 'build_driver.py'),
                    'sourceCatalogueSha256': runner.sha(source / 'driver_sources.json'),
                    'protocolV2Sha256': runner.sha(source / 'driver_protocol_v2.h')}
        (driver_build / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        staged = root / 'observer.dll'
        staged.write_bytes(b'inert observer')
        configuration = {'staged_plugins': [{'source': str(staged), 'destination': 'SKSE/Plugins/Observer.dll',
                                             'sha256': runner.sha(staged)}],
                         'runtime': str(runtime), 'openvr_paths': str(registration),
                         'vr_process_custody': {'mode': vr_process_custody.MODE, 'runtime': str(steam),
                                                'moduleSha256': runner.sha(vr_process_custody.__file__),
                                                'images': images}}
        room = steam / vr_process_custody.IMAGES['steamvr_room_setup.exe'][0]
        return configuration, root, registration, room, driver, staged

    def test_file_checks_read_registration_images_and_driver_without_mutating_inputs(self):
        configuration, root, _, _, driver, _ = self._files()

        def snapshot():
            return {path.relative_to(root): runner.sha(path) for path in root.rglob('*') if path.is_file()}

        before = snapshot()
        receipt = qualification_inputs.check_files(configuration, {'edition': 'vr'})
        self.assertEqual(receipt, {'edition': 'vr', 'stagedSourcesVerified': 1, 'steamVrImages': 8,
                                   'fileAdapterSha256': runner.sha(driver), 'stockDriverArchiveSha256': runner.DRIVER_ZIP_HASH})
        self.assertEqual(before, snapshot())

    def test_changed_binary_and_external_driver_fail_admission(self):
        configuration, _, registration, room, driver, staged = self._files()
        for path, message in ((staged, 'changed staged plugin'), (room, 'SteamVR runtime image changed'),
                              (driver, 'driver adapter is stale')):
            with self.subTest(file=path.name):
                original = path.read_bytes()
                path.write_bytes(b'tampered')
                try:
                    with self.assertRaisesRegex((runner.Blocked, ValueError), message):
                        qualification_inputs.check_files(configuration, {'edition': 'vr'})
                finally:
                    path.write_bytes(original)
        body = json.loads(registration.read_bytes())
        body['external_drivers'] = ['isolated-profile-needed']
        registration.write_text(json.dumps(body), encoding='utf-8')
        with self.assertRaisesRegex(runner.Blocked, 'External SteamVR drivers'):
            qualification_inputs.check_files(configuration, {'edition': 'vr'})

    def test_vr_qualification_refuses_missing_or_changed_archive_without_network(self):
        configuration, _, _, _, driver, _ = self._files()
        stock = driver.parent.parent / 'driver-dedb8ab.zip'
        stock.unlink()
        with patch.object(runner.urllib.request, 'urlopen') as network:
            with self.assertRaisesRegex(runner.Blocked, 'not prepared'):
                qualification_inputs.check_files(configuration, {'edition': 'vr'})
            self.assertFalse(stock.exists())
            stock.write_bytes(b'tampered')
            with self.assertRaisesRegex(runner.Blocked, 'driver archive hash mismatch'):
                qualification_inputs.check_files(configuration, {'edition': 'vr'})
            network.assert_not_called()

    def test_ordinary_vr_cache_only_keeps_verified_downloads(self):
        configuration, _, _, _, driver, _ = self._files()
        stock = driver.parent.parent / 'driver-dedb8ab.zip'
        original = stock.read_bytes()
        stock.unlink()
        with patch.object(runner.urllib.request, 'urlopen', return_value=io.BytesIO(b'changed')):
            with self.assertRaisesRegex(runner.Blocked, 'driver archive hash mismatch'):
                runner.stock_driver_archive(configuration['runtime'], download=True)
            self.assertFalse(stock.exists())
        with patch.object(runner.urllib.request, 'urlopen', return_value=io.BytesIO(original)):
            self.assertEqual(runner.stock_driver_archive(configuration['runtime'], download=True), original)
            self.assertEqual(stock.read_bytes(), original)
