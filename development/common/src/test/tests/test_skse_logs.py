"""External logs are distinct from both the run evidence and rollback copies."""
from datetime import datetime
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import collection, skse_logs, skse_log_win32
from skyrim_autotest import collected_fault


def report(pid, edition='VR', suffix=''):
    stamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    name = 'crash-' + stamp.replace(' ', '-').replace(':', '-') + '.log'
    raw = (f'CRASH TIME: {stamp}\r\nSkyrim {edition} v1.4.15\r\nCrashLoggerSSE v1-25-0-0\r\n'
           'Unhandled exception "EXCEPTION_ACCESS_VIOLATION" at 0x7ff\r\n'
           f'PROCESS INFO:\r\n\tProcess ID: {pid}\r\n{suffix}').encode()
    return name, raw


class CrashReportTests(unittest.TestCase):
    def test_an_address_without_a_module_is_eligible_but_never_proves_the_pid(self):
        name, raw = report(324)
        now = time.time_ns()
        crash_owner = partial(collected_fault.crash_owner, birth_ns=now-10**9, exit_ns=now)
        self.assertTrue(crash_owner(raw, name, 'vr', 324))
        self.assertFalse(crash_owner(raw, name, 'vr', 325))
        self.assertFalse(crash_owner(raw, name, 'se', 324))
        self.assertFalse(crash_owner(raw, name, 'vr', 32))
        self.assertFalse(crash_owner(raw, 'crash-2001-01-01-01-01-01.log', 'vr', 324))
        self.assertFalse(crash_owner(raw, 'random.log', 'vr', 324))
        self.assertFalse(crash_owner(raw, 'crash-2026-13-99-55-55-55.log', 'vr', 324))
        self.assertFalse(crash_owner(raw, name, 'vr', 324, birth_ns=now+2*10**9, exit_ns=now+3*10**9))
        for changed in (raw + b'Process ID: 324\n', raw + b'Process ID: 1234\n',
                        raw + b'Process ID: unknown\n', raw + b'PROCESS INFO:\n',
                        raw.replace(b'PROCESS INFO:', b'STACK:'), raw.split(b'\n', 1)[1],
                        raw.replace(b'CRASH TIME: ', b'CRASH TIME: 0'),
                        raw.replace(b'CrashLogger', b'OtherLogger'), raw.replace(b'Unhandled', b'Other')):
            self.assertFalse(crash_owner(changed, name, 'vr', 324))


@unittest.skipUnless(os.name == 'nt', 'Windows SKSE log ownership')
class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.root = self.home / 'SKSE'
        self.root.mkdir()
        self.old = self.root / 'Prior.log'
        self.old.write_bytes(b'old')
        self.directory = self.home / 'run'
        self.directory.mkdir()
        self.vrpaths = self.home / 'vrpaths.json'
        self.vrpaths.write_text(json.dumps({'log': [str(self.home / 'steam')]}))
        self.session = SimpleNamespace(dir=self.directory, save=lambda: None, log=lambda *a, **k: None)
        self.session.state = self.state = dict(id='run', preflight={'vrpaths': str(self.vrpaths)},
            configuration=dict(skse_logs=str(self.root), game_edition='vr', game=str(self.home)))
        self.enterContext(patch('skyrim_autotest.config.P', SimpleNamespace(
            skse_logs=self.root, mo2=self.home / 'mo2', overwrite=self.home / 'overwrite',
            value=self.state['configuration'])))

    def begin(self, edition='vr', pid=124):
        self.state['configuration']['game_edition'] = edition
        # NTFS creation times can precede the precise wall-clock reading within
        # one timer tick. Model an actual startup interval in the fixture.
        birth = time.time_ns() - 1_000_000_000
        with patch.object(time, 'time_ns', return_value=birth - 1_000_000_000):
            skse_logs.start(self.session)
        self.assertIn('skseLogBaseline', self.state)
        game = dict(pid=pid, birth=birth // 100 + skse_logs._EPOCH,
                    path=str(self.home / ('SkyrimVR.exe' if edition == 'vr' else 'SkyrimSE.exe')))
        self.state.update(game=game, owned=[dict(role='game', identity=game)],
                          launchIntents={'game': dict(at=birth / 1e9 - .1)},
                          launchLineage=dict(runId='run', status='admitted',
                              certificate=dict(noRestartOrReplay=True, finalNative=dict(game=game),
                                               proof=dict(game=game.copy()))))
        return game

    def write_report(self, pid=124, edition='VR'):
        name, raw = report(pid, edition)
        path = self.root / name
        path.write_bytes(raw)
        return path

    def collect(self, code=1):
        game = self.state['game']
        self.state['gameProcessObservations'] = [dict(
            schemaVersion=1, status='exited', identityVerified=True, handleRetained=True,
            exitCodeAvailable=True, exitCode=code, exitCodeHex=f'0x{code:08X}',
            expectedIdentity=game, identity=game, exactExitFiletime=time.time_ns()//100 + skse_logs._EPOCH)]
        self.assertTrue(collection.collect(self.session))
        self.manifest = self.directory / 'evidence/manifest.json'
        self.seal()

    def seal(self):
        self.state['restoringFiles'] = True
        self.state['restoreErrors'] = []
        self.state['finalCollectionCheckpoint'] = dict(
            collectionComplete=True, collectionErrors=[],
            manifestSha256=hashlib.sha256(self.manifest.read_bytes()).hexdigest())

    def finish(self):
        skse_logs.finish(self.session)
        return self.state['skseLogCleanup']

    def test_cleanup_removes_verified_vr_report_only_and_keeps_disputed_files(self):
        self.begin()
        self.old.write_bytes(b'game touched this pre-existing log')
        ordinary = self.root / 'new-unrelated.log'
        ordinary.write_bytes(b'concurrent')
        path = self.write_report()
        self.collect()
        data = path.read_bytes()
        result = self.finish()
        self.assertEqual([row['name'] for row in result['removed']], [path.name], result)
        self.assertEqual(result['existing'], 1)
        self.assertEqual([row['name'] for row in result['preserved']], [ordinary.name])
        self.assertFalse(path.exists())
        self.assertEqual((self.manifest.parent / path.name).read_bytes(), data)
        self.assertTrue(ordinary.is_file())
        self.assertTrue(self.old.is_file())
        path.write_bytes(data)
        self.finish()
        self.assertTrue(path.exists())

    def test_se_report_and_an_empty_new_directory(self):
        self.old.unlink()
        self.root.rmdir()
        self.begin('se')
        self.root.mkdir()
        path = self.write_report(edition='SSE')
        self.collect()
        result = self.finish()
        self.assertEqual(len(result['removed']), 1, result)
        self.assertFalse(path.exists())

    def test_preexisting_crash_log_replaced_under_same_name_survives(self):
        path = self.write_report()
        self.begin()
        path.unlink()
        path.write_bytes(report(124)[1])
        self.collect()
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_first_install_root_replaced_after_collection_keeps_even_the_same_file(self):
        self.old.unlink()
        self.root.rmdir()
        self.begin()
        self.root.mkdir()
        path = self.write_report()
        self.collect()
        original = self.root.rename(self.home / 'first')
        self.root.mkdir()
        (original / path.name).rename(path)
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_renamed_preexisting_identity_survives(self):
        self.begin()
        name, data = report(124)
        path = self.old.rename(self.root / name)
        path.write_bytes(data)
        self.collect()
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_foreign_pid_survives_even_if_named_like_a_crash(self):
        self.begin()
        path = self.write_report(125)
        self.collect()
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_ordinary_clean_exit_does_not_authorize_a_closed_crash_lookalike(self):
        self.begin()
        path = self.write_report()
        self.collect(code=0)
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_closed_report_after_a_real_child_exits_with_code_one(self):
        from skyrim_autotest import native, process_exit
        self.begin()
        script = ("import sys, pathlib\n"
                  "name = sys.stdin.buffer.readline().decode().strip()\n"
                  "pathlib.Path(sys.argv[1], name).write_bytes(sys.stdin.buffer.read())\n"
                  "sys.exit(1)\n")
        with subprocess.Popen([sys.executable, '-I', '-B', '-c', script, str(self.root)],
                              stdin=subprocess.PIPE) as process:
            game = native.identity(process.pid)
            self.state['configuration']['game'] = str(Path(game['path']).parent)
            self.state.update(game=game, owned=[dict(role='game', identity=game)])
            certificate = self.state['launchLineage']['certificate']
            certificate['proof']['game'] = certificate['finalNative']['game'] = game
            with process_exit.capture(game) as tracker:
                name, raw = report(process.pid)
                process.communicate(name.encode() + b'\n' + raw, timeout=10)
                self.assertEqual(process.returncode, 1)
                observation = tracker.snapshot()
                observation['exactExitFiletime'] = tracker.exact_exit_filetime()
        self.collect()
        self.state['gameProcessObservations'] = [observation]
        with patch.object(skse_logs, 'target', return_value={'executable': Path(game['path']).name}):
            result = self.finish()
        self.assertEqual([row['pid'] for row in result['removed']], [process.pid], result)
        self.assertFalse(result['removed'][0]['writerObserved'])
        self.assertFalse((self.root / name).exists())
        self.assertEqual((self.manifest.parent / name).read_bytes(), raw)

    def test_locked_source_survives_and_is_reported(self):
        self.begin()
        path = self.write_report()
        self.collect()
        with path.open('rb'):
            self.assertEqual(self.finish()['status'], 'partial')
        self.assertTrue(path.exists())

    def test_after_checkpoint_guard_matrix(self):
        game = self.begin()
        path = self.write_report()
        self.collect()
        before = json.dumps(self.state)
        manifest = self.manifest.read_bytes()
        raw = path.read_bytes()
        copy = self.manifest.parent / path.name
        for case in ('baseline', 'owner', 'lifetime', 'birth', 'admission', 'unverified', 'collection',
                     'restoration', 'phase', 'manifest', 'copy', 'prefix', 'source', 'traversal', 'duplicate', 'digest'):
            with self.subTest(case=case):
                self.state = self.session.state = json.loads(before)
                entry = next(r for r in json.loads(manifest) if r['name'] == path.name)
                obs = self.state['gameProcessObservations'][0]
                if case == 'baseline':
                    self.state['skseLogBaseline']['existing'].clear()
                elif case == 'owner':
                    self.state['owned'].clear()
                elif case == 'lifetime':
                    obs['exactExitFiletime'] = game['birth']
                elif case == 'birth':
                    obs['identity']['birth'] -= 1
                elif case == 'admission':
                    self.state['launchLineage']['runId'] = 'other'
                elif case == 'unverified':
                    obs['handleRetained'] = False
                elif case == 'collection':
                    self.state['collectionComplete'] = False
                elif case == 'restoration':
                    self.state['restoreErrors'] = ['unfinished']
                elif case == 'phase':
                    del self.state['restoringFiles']
                elif case == 'manifest':
                    self.manifest.write_bytes(manifest + b'\n')
                elif case == 'copy':
                    copy.write_bytes(b'x' * len(raw))
                else:
                    if case == 'prefix':
                        entry['snapshot']['tailOutsideSnapshot'] = True
                    if case == 'source':
                        entry['source'] = str(self.home / path.name)
                    if case == 'traversal':
                        entry['name'] = '../' + path.name
                    if case == 'digest':
                        copy.write_bytes(raw.replace(b'7ff', b'7aa'))
                        entry['sha256'] = entry['snapshot']['prefixSha256'] = hashlib.sha256(copy.read_bytes()).hexdigest()
                    self.manifest.write_text(json.dumps([entry] * (2 if case == 'duplicate' else 1)))
                    self.seal()
                self.assertFalse(self.finish()['removed'])
                self.assertEqual(path.read_bytes(), raw)
                self.manifest.write_bytes(manifest)
                copy.write_bytes(raw)

    def test_an_earlier_game_log_is_sealed_without_becoming_fresh_for_the_next_game(self):
        game = self.begin()
        path = self.root / 'first.log'
        path.write_bytes(b'last bytes written by the first game')
        with patch('skyrim_autotest.native.alive', return_value=True), \
                patch.object(skse_log_win32, 'game_writer', return_value=True):
            skse_logs.observe(self.session)
        self.state['gameRestartHistory'] = [dict(beforeGame=game)]
        self.state['launchIntents']['game']['at'] = time.time() + 5
        self.collect(code=0)
        entry, = json.loads(self.manifest.read_bytes())
        self.assertFalse(entry['fresh'])
        self.assertTrue(entry['earlierGame'])
        self.assertEqual((self.manifest.parent / path.name).read_bytes(), path.read_bytes())
        self.assertEqual(len(self.finish()['removed']), 1)
        self.assertFalse(path.exists())

    def test_empty_log_requires_a_writer_and_never_inherits_another_files_witness(self):
        self.begin()
        owned = self.root / 'empty.log'
        unowned = self.root / 'foreign.log'
        owned.touch()
        with patch('skyrim_autotest.native.alive', return_value=True), \
                patch.object(skse_log_win32, 'game_writer', return_value=True):
            skse_logs.observe(self.session)
        unowned.touch()
        self.collect(code=0)
        self.assertEqual([row['name'] for row in self.finish()['removed']], [owned.name])
        self.assertTrue(unowned.is_file())

    def test_a_freshly_replaced_directory_is_never_a_cleanup_target(self):
        self.begin()
        self.root.rename(self.home / 'original')
        self.root.mkdir()
        path = self.write_report()
        self.collect()
        result = self.finish()
        self.assertEqual(result['status'], 'skipped')
        self.assertTrue(path.exists())

    def test_junction_to_the_same_original_directory_blocks_removal(self):
        import _winapi
        self.begin()
        path = self.write_report()
        self.collect()
        original = self.root.rename(self.home / 'relocated')
        _winapi.CreateJunction(str(original), str(self.root))
        try:
            self.assertTrue(self.root.is_junction())
            self.assertTrue(os.path.samefile(path, original / path.name))
            result = self.finish()
            self.assertEqual(result['status'], 'skipped')
            self.assertFalse(result['removed'])
            self.assertTrue((original / path.name).is_file())
        finally:
            self.root.rmdir()

    def test_only_top_level_logs_in_the_checkpoint_are_candidates(self):
        self.begin()
        child = self.root / 'CrashLogger'
        child.mkdir()
        name, raw = report(124)
        untouched = [child / name, self.root / 'dump.dmp', self.root / 'messages.txt',
                     self.root / (name + '.bak')]
        for path in untouched:
            path.write_bytes(raw)
        self.collect()
        late = self.write_report()
        result = self.finish()
        self.assertFalse(result['removed'])
        for path in [late, *untouched]:
            self.assertTrue(path.exists())

    def test_failed_last_check_leaves_the_exclusively_opened_source_intact(self):
        def refuse(stream):
            self.assertEqual(stream.read(), b'old')
            with self.assertRaises(PermissionError):
                self.old.rename(self.root / 'replacement.log')
            raise ValueError('changed')

        with self.assertRaisesRegex(ValueError, 'changed'):
            skse_log_win32.remove_verified(self.old, refuse)
        self.assertEqual(self.old.read_bytes(), b'old')

    def test_same_name_and_bytes_but_different_file_after_collection(self):
        self.begin()
        path = self.write_report()
        self.collect()
        prior = path.rename(self.root / 'moved.log')
        path.write_bytes(prior.read_bytes())
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_modified_source_is_preserved(self):
        self.begin()
        path = self.write_report()
        self.collect()
        path.write_bytes(path.read_bytes() + b'unobserved tail')
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_missing_baseline_never_recreated_on_recovery(self):
        self.begin()
        path = self.write_report()
        self.collect()
        self.state.pop('skseLogBaseline')
        skse_logs.finish(self.session)
        self.assertNotIn('skseLogCleanup', self.state)
        self.assertTrue(path.exists())

    def test_link_added_after_collection_is_not_removed(self):
        self.begin()
        path = self.write_report()
        self.collect()
        try:
            os.link(path, self.home / 'other.log')
        except PermissionError as error:
            self.skipTest(str(error))
        self.assertFalse(self.finish()['removed'])
        self.assertTrue(path.is_file())

    def test_real_file_users_distinguish_read_access_from_write_and_foreign_pid(self):
        script = ("import sys\nfrom pathlib import Path\n"
                  "root = Path(sys.argv[1])\n"
                  "with (root / 'writer.log').open('xb') as w, (root / 'Prior.log').open('rb') as r:\n"
                  " w.write(b'fresh'); w.flush(); print('ready', flush=True); sys.stdin.readline()\n")
        with subprocess.Popen([sys.executable, '-I', '-B', '-c', script, str(self.root)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                self.assertEqual(process.stdout.readline().strip(), b'ready')
                path = self.root / 'writer.log'
                self.assertTrue(skse_log_win32.game_writer(path, path.lstat(), process.pid))
                self.assertFalse(skse_log_win32.game_writer(path, path.lstat(), process.pid + 1))
                self.assertFalse(skse_log_win32.game_writer(self.old, self.old.lstat(), process.pid))
            finally:
                process.communicate(b'\n', timeout=10)
