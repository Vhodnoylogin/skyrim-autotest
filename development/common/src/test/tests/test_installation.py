"""Installed-path discovery. Fixtures only, with no launch or queue mutations."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import component_selection, connection, installation, installed_plugins


class InstalledTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.mo = self.root / 'portable'
        self.mo.mkdir()
        self.f = self.mo / 'data/mods/Р СћР ВµРЎРѓРЎвЂљ 1/SKSE/SkyrimAutotest'
        self.f.mkdir(parents=True)
        self.mods = self.f.parents[2]
        self.values = dict(game_edition='se', mods=str(self.mods), profiles=str(self.mo / 'data/profiles'))
        self.folder = self.f.parents[1].name
        self.marker = self.f / component_selection.FILENAME
        self.marker.write_text(json.dumps(dict(contract=component_selection.SCHEMA, roles=['se'],
                                               componentManifestSha256='0'*64)))
        (self.f/'dependencies.json').write_text(json.dumps(dict(required=[dict(id='skyrim-se', observedVersion='1.7.104.0')])))
        (self.mo/'ModOrganizer.ini').write_text(
            f'[General]\ngamePath={self.root.as_posix()}\nselected_profile=@ByteArray(Other)\n'
            '[Settings]\nbase_directory=%BASE_DIR%/data\n', encoding='utf8')
        # Empty files stand in for the manager, the Bridge and the provider.
        for f in [self.mo/'ModOrganizer.exe', self.mo/'plugins/mo2aibridge/__init__.py',
                  self.mods/'Host/SKSE/Plugins/devbench.dll']:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.touch()
        self.patch(component_selection, '__file__', str(self.f/'skyrim_autotest/component_selection.py'))
        self.patch(connection, '_documents', lambda: self.root)
        self.patch(installation, 'game_version', lambda _: '1.7.104.0')
        self.patch(connection.profile_inputs, 'launch_files', lambda *a: None)

    def patch(self, obj, name, new):
        override = patch.object(obj, name, new)
        override.start()
        self.addCleanup(override.stop)

    def profile(self, name, enabled=True):
        f = Path(self.values['profiles'])/name/'modlist.txt'
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('+Host\n' + ('+' if enabled else '-') + self.folder + '\n',encoding='utf-8-sig')

    def test_unique_enabled_profile_and_physical_winner(self):
        self.profile('Other', False)
        self.profile('Р РЋРЎвЂљР ВµР Р…Р Т‘')
        before = {i:i.read_bytes() for i in self.mo.rglob('*') if i.is_file()}
        self.assertEqual(installation.locate(self.f), self.mo)
        report = connection.describe('se', self.f)
        self.assertEqual(report['status'], 'discovered', report)
        self.assertFalse(report['launchChecked'])
        self.assertEqual(report['enabledProfiles'], ['Р РЋРЎвЂљР ВµР Р…Р Т‘'])
        self.assertEqual(report['profile'], 'Р РЋРЎвЂљР ВµР Р…Р Т‘')
        self.assertEqual(report['plugins'], [])
        config, name, _ = connection.discover(self.mo, 'se', None, None, folder=self.f)
        self.assertEqual(name, report['profile'])
        self.assertEqual(config['required_mods'], [self.folder, 'Host'])
        pin, = config['vfs_pins']
        self.assertEqual(Path(pin['real']), self.marker)
        self.assertEqual(pin['sha256'], sha256(self.marker.read_bytes()).hexdigest())
        self.assertEqual(before, {i:i.read_bytes() for i in self.mo.rglob('*') if i.is_file()})

    def test_native_environment_defers_manager_detection(self):
        self.profile('Other')
        (self.mo/'plugins/mo2aibridge/__init__.py').unlink()
        (self.mo/'plugins/mo2aibridge-native.dll').touch()
        (self.mo/'plugins/rootbuilder').mkdir()
        config = self.mo / 'overwrite/SKSE/Plugins/devbench/config.json'
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text('must not be read by the native client')
        cfg, _, prepared = connection.discover(self.mo, 'se', None, None, folder=self.f)
        self.assertIsNone(prepared)
        self.assertEqual(cfg['required_mods'], [self.folder])
        self.assertEqual(cfg['bridge_environment'], 'mo2-environment/1')
        self.assertNotIn('root_builder_passive', cfg)

    def test_no_guess_between_profiles(self):
        for n in ('Profile1','Profile2'):
            self.profile(n)
        self.assertIsNone(connection.describe('se', self.f)['profile'])
        self.assertEqual(connection.describe('se', self.f, profile='Profile1')['status'], 'discovered')
        self.profile('Skyrim Autotest SE')
        self.assertEqual(connection.describe('se', self.f)['profile'], 'Skyrim Autotest SE')
        self.profile('Other')
        self.assertEqual(connection.describe('se', self.f)['profile'], 'Other')

    def test_disabled_foreign_edition_and_duplicate_are_refused(self):
        self.profile('Other', False)
        self.assertEqual(connection.describe('se', self.f)['status'], 'blocked')
        with self.assertRaisesRegex(ValueError, 'Enable'):
            connection.discover(self.mo, 'se', 'Other', None, folder=self.f)
        self.profile('Other')
        self.assertEqual(connection.describe('vr', self.f)['status'], 'blocked')
        path = self.mods/'Second/SKSE/SkyrimAutotest'/self.marker.name
        path.parent.mkdir(parents=True)
        path.write_bytes(self.marker.read_bytes())
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            installed_plugins.discover(self.values, [self.folder,'Second'], application=self.f)
        self.assertNotIn('vfs_pins', self.values)

    def test_flat_versions_report_limits_without_blocking_discovery(self):
        self.profile('Other')
        for version in ('1.5.97.0', '1.6.640.0', '1.6.1170.0', '1.6.1179.0', '1.7.99.0', '1.7.104.0'):
            with self.subTest(version=version), patch.object(installation, 'game_version', return_value=version):
                result = connection.describe('se', self.f)
                self.assertEqual(result['status'], 'discovered', result)
                self.assertFalse(result['launchChecked'])
                tested = version == '1.7.104.0'
                self.assertEqual(result['versionMatches'], tested)
                self.assertEqual('runtimeWarning' in result, not tested)
                self.assertEqual('se.camera' in result['unavailableFeatures'], not tested)
                self.assertNotIn('world.references', result['unavailableFeatures'])
        for value in ('1.4.15.0', '1.6', 'bad', ''):
            with patch.object(installation, 'game_version', return_value=value):
                self.assertEqual(connection.describe('se', self.f)['status'], 'blocked')

    def test_unknown_runtime_or_mismatched_mod_root(self):
        self.profile('Other')
        self.patch(installation, 'game_version', lambda _: None)
        result = connection.describe('se', self.f)
        self.assertFalse(result['versionMatches'])
        self.assertEqual(result['status'], 'blocked')
        with self.assertRaisesRegex(ValueError, 'does not belong'):
            installation.profiles(dict(self.values,mods=str(self.root)), 'Other', self.f)

    def test_native_and_legacy_bridge_layouts(self):
        self.profile('Other')
        bridge = self.mo/'plugins/mo2aibridge'
        native = bridge.parent/'mo2aibridge-native.dll'
        (bridge/'__init__.py').unlink()
        native.touch()
        self.assertEqual(connection.describe('se', self.f)['status'], 'discovered')
        for edition in ('se', 'vr'):
            cfg = dict(mo2=str(self.mo), mods=str(self.mods), game_edition=edition,
                       bridge_token=str(bridge/'mo2aibridge-token-8930.txt'))
            with patch.object(installation, 'active_mods', side_effect=ValueError('profile check')):
                with self.assertRaisesRegex(ValueError, 'profile check'):
                    connection._bind(cfg, 'Other', self.f)
                with self.assertRaisesRegex(ValueError, 'Bridge'):
                    connection._bind(dict(cfg, bridge_token=str(self.root/'token')), 'Other', self.f)
        bridge.rmdir()
        self.assertIn('Bridge', connection.describe('se', self.f)['reason'])
        bridge.mkdir()
        native.unlink()
        native.mkdir()
        self.assertIn('Bridge', connection.describe('se', self.f)['reason'])
        (bridge/'__init__.py').touch()
        self.assertEqual(connection.describe('se', self.f)['status'], 'discovered')

    def test_separate_native_runtime_and_alternate_port(self):
        self.profile('Other')
        bridge = self.mo / 'plugins/mo2aibridge'
        (bridge / '__init__.py').unlink()
        (bridge.parent / 'mo2aibridge-native.dll').touch()
        marker = bridge / 'runtime-layout.json'
        marker.write_text(json.dumps({'schema':'mo2-bridge/runtime/1', 'directory':'runtime/MO2ApIBridge'}))
        root = self.mo / 'runtime/MO2ApIBridge'
        for port, suffix in ((None, ''), (8930, ''), (8932, '-8932')):
            with patch.object(connection.profile_inputs, 'launch_files', side_effect=AssertionError):
                cfg, *_ = connection.discover(self.mo, 'se', 'Other', port, folder=self.f)
            self.assertEqual(Path(cfg['bridge_token']), root / ('mo2aibridge-token' + suffix + '.txt'))
        self.assertFalse(root.exists())
        marker.write_text(json.dumps({'schema':'mo2-bridge/runtime/1', 'directory':'../another'}))
        with self.assertRaisesRegex(ValueError, 'runtime layout'):
            connection.discover(self.mo, 'se', 'Other', None, folder=self.f)

    def test_missing_bridge_and_wrong_provider_are_actionable(self):
        self.profile('Other')
        (self.mo/'plugins/mo2aibridge/__init__.py').unlink()
        self.assertIn('Bridge', connection.describe('se', self.f)['reason'])
        (self.mo/'plugins/mo2aibridge/__init__.py').touch()
        (self.mods/'Host/SKSE/Plugins/devbench.dll').unlink()
        self.assertIn('DevBench', connection.describe('se', self.f)['reason'])
