"""Native captures must not replace images from earlier play sessions."""
from pathlib import Path
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from skyrim_autotest import capture_artifact as capture, runner, scenarios


class ScreenshotTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.game = root / 'game'
        self.profile = root / 'copied'
        self.game.mkdir()
        self.profile.mkdir()
        self.configuration = {'game': str(self.game)}
        self.request = dict(kind='native', cleanup=True, outDir=str(root / 'pictures'))
        self.scenario = {'schemaVersion': 1, 'steps': [
            {'name': 'capture', 'tool': 'capture', 'args': self.request, 'observe': True},
            {'name': 'world', 'tool': 'inspect', 'args': {'kind': 'scene'},
             'assert': [{'path': 'playerLoaded', 'equals': True}]}]}
        self.session = SimpleNamespace(state={'configuration': self.configuration, 'id': 'test-run',
                                             'scenario': self.scenario}, log=Mock())

    def test_index_is_local_and_only_prepared_for_declared_native_capture(self):
        prefs = self.profile / 'SkyrimPrefs.ini'
        original = '[Display]\niScreenShotIndex=0\nbKeep=1\n'
        prefs.write_text(original)
        self.request['kind'] = 'providers'
        capture.prepare_screenshots(self.session, self.profile, runner.set_ini)
        self.assertEqual(prefs.read_text(), original)
        self.request.update(kind='auto', allowNative=True)
        capture.prepare_screenshots(self.session, self.profile, runner.set_ini)
        index = self.session.state['nativeScreenshotIndex']
        self.assertGreater(index, 8)
        self.assertEqual(prefs.read_text(), original.replace('Index=0', 'Index=' + str(index)))
        prefs.write_text('[Display]\nsScreenShotBaseName=../outside\n')
        with self.assertRaisesRegex(ValueError, 'basename'):
            capture.prepare_screenshots(self.session, self.profile, runner.set_ini)

    @unittest.skipUnless(os.name == 'nt', 'Windows sharing semantics')
    def test_implicit_native_options_are_safe_and_leave_scenario_unchanged(self):
        self.request.clear()
        self.request['kind'] = 'native'
        scenarios.validate(self.scenario, self.configuration)
        self.session.dir = self.profile.parent / 'run'
        capture.prepare_screenshots(self.session, self.profile, runner.set_ini)
        guarded = capture.guard_native(self.session, self.request)
        self.addCleanup(self.session._screenshot_locks.close)
        self.assertEqual(self.request, {'kind': 'native'})
        self.assertEqual(guarded, {'kind': 'native', 'cleanup': True,
                                   'outDir': str(self.session.dir / 'native-captures')})
        for invalid in ({'cleanup': None}, {'outDir': None}, {'outDir': ''}):
            with self.assertRaises(ValueError):
                capture.guard_native(self.session, dict(self.request, **invalid))

    def test_unsafe_capture_is_rejected_before_execution(self):
        scenarios.validate(self.scenario, self.configuration)
        self.request['cleanup'] = False
        with self.assertRaisesRegex(ValueError, 'cleanup'):
            scenarios.validate(self.scenario, self.configuration)
        self.request.update(cleanup=True, outDir=str(self.game / 'Shots'))
        with self.assertRaisesRegex(ValueError, 'external absolute'):
            scenarios.validate(self.scenario, self.configuration)
        with self.assertRaisesRegex(ValueError, 'declared'):
            capture.guard_native(self.session, self.request)

    @unittest.skipUnless(os.name == 'nt', 'Windows sharing semantics')
    def test_existing_numbered_images_cannot_be_truncated_renamed_or_deleted(self):
        (self.game / 'Screenshots').mkdir()
        files = [self.game / 'ScreenShot0.png', self.game / 'Screenshots' / 'ScreenShot42.BMP']
        for path in files:
            path.write_bytes(b'original')
        locks, count = capture.protect_sources(self.game)
        with locks:
            self.assertEqual(count, 2)
            for path in files:
                with self.assertRaises(PermissionError):
                    path.write_bytes(b'replacement')
                with self.assertRaises(PermissionError):
                    path.unlink()
                with self.assertRaises(PermissionError):
                    path.rename(path.with_suffix('.old'))
                self.assertEqual(path.read_bytes(), b'original')
            (self.game / 'ScreenShot123456.png').write_bytes(b'new')
        for path in files:
            path.unlink()
