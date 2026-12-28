"""Offline failure diagnostics cannot establish readiness or change a verdict."""
from pathlib import Path
import tempfile
import time
import unittest

from skyrim_autotest.collection import snapshot_log
from skyrim_autotest.run_review import process_startup_summary
from skyrim_autotest.startup_diagnostics import describe, log_markers


_DEV = rb'D:\Game\Data\SKSE\Plugins\\devbench.dll'
_VR = rb'D:\Game\Data\SKSE\Plugins\\skyrimvrtools.dll'
_HEAD = (b'checking plugin ' + _DEV + b'\r\nplugin ' + _DEV +
         b' (00000001 devbench 012B0000) loaded correctly (handle 5)\r\n')
_PENDING = _HEAD + b'checking plugin ' + _VR + b'\r\n'
_LOADED = b'[03:39:12.464] [I] devbench 1.43.0 loaded\r\n'


class StartupMarkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = []
        self.launch = time.time() - 5
        self.state = {'id': 'test', 'configuration': {'game_edition': 'vr'},
                      'launchIntents': {'game': {'at': self.launch}},
                      'game': {'birth': int((self.launch + 1 + 11644473600) * 10_000_000)},
                      'devbenchStartupFailure': {'polls': 140, 'boundary': 'only-prelaunch-files'}}

    def log(self, name, raw):
        path = self.root / (name + '.source')
        path.write_bytes(raw)
        snap = snapshot_log(path, self.root / name)
        row = dict(name=name, kind='skse-log', fresh=True, mtime=path.stat().st_mtime,
                   bytes=len(raw), sha256=snap['prefixSha256'], snapshot=snap)
        self.manifest.append(row)
        path.unlink()
        return row

    def read(self):
        return log_markers(self.root, self.manifest, self.state)

    def test_check_boundary_is_not_a_blame_or_an_admission(self):
        self.log('sksevr.log', _PENDING)
        self.log('DevBench.log', _LOADED)
        self.log('sksevr_steam_loader.log', b'HookMain: thread = 54008 retaddr = 00007FF69D68AEE9\r\n')
        markers = self.read()
        self.assertEqual(markers, {
            'loaderThreadId': 54008,
            'skse': {'dispatchZeroSeen': False, 'devbenchLoadedSeen': True,
                     'unpairedCheck': 'skyrimvrtools.dll'},
            'devbench': {'loadedSeen': True, 'serverSeen': False}})
        failure = self.state['devbenchStartupFailure']
        failure['logs'] = markers
        summary = process_startup_summary(self.state)
        self.assertEqual(summary['devbenchFailedPolls'], 140)
        self.assertEqual(summary['startupLogs'], markers)
        self.assertFalse(summary['gameplayReady'])
        self.assertIsNone(summary['devbenchFrames'])
        self.assertIn('unmatched check', ' '.join(describe(failure)))
        self.assertNotIn('port', self.state)

    def test_completed_load_and_server_cannot_certify_frames(self):
        self.log('sksevr.log', _PENDING + b'plugin ' + _VR +
                 b' (00000001 SkyrimVRTools 00000023) loaded correctly (handle 8)\r\n'
                 b'dispatch message (0) to plugin listeners\r\n')
        self.log('devbench.log', _LOADED +
                 b'[03:39:12.525] [I] devbench: server on 127.0.0.1:8921 - listening (mcp + rest)\r\n')
        markers = self.read()
        self.assertNotIn('unpairedCheck', markers['skse'])
        self.assertTrue(markers['skse']['dispatchZeroSeen'])
        self.assertTrue(markers['devbench']['serverSeen'])
        self.assertNotIn('devbenchStartup', self.state)

    def test_incompatible_and_unfinished_or_unsafe_lines(self):
        self.log('sksevr.log', _PENDING + b"couldn't load plugin " + _VR + b' (Error 2)\r\n'
                 b'checking plugin C:\\path\\<bad>.dll\r\nchecking plugin ' + _VR)
        self.assertNotIn('unpairedCheck', self.read()['skse'])

    def test_old_future_changed_ambiguous_and_unverified_logs_do_not_count(self):
        row = self.log('sksevr.log', _PENDING)
        for change in (dict(mtime=self.launch + .1), dict(mtime=time.time() + 120),
                       dict(snapshot={}), dict(fresh=False), dict(kind='bridge-log'),
                       dict(snapshot=dict(row['snapshot'], tailOutsideSnapshot=True)),
                       dict(name='../sksevr.log')):
            with self.subTest(change=change):
                self.manifest = [dict(row, **change)]
                self.assertEqual(self.read(), {})
        self.manifest = [row, row]
        self.assertEqual(self.read(), {})
        self.manifest = [row]
        (self.root / row['name']).write_bytes(_PENDING.replace(b'vrtools', b'changed'))
        self.assertEqual(self.read(), {})
