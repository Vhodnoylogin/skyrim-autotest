"""Rollback copies are held for recovery and discarded only at the final checkpoint."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skyrim_autotest import native, rollback, runner


class RollbackTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.run = self.root / 'case'
        self.run.mkdir()
        self.copies = self.run / 'backups'
        self.session = runner.Session(self.run, {
            'id': self.run.name, 'owned': [], 'launchIntents': {}, 'snapshots': [],
            'checks': [], 'preflight': {'profile': 'fixture'}})
        self.targets = [self.root / name for name in ('ModOrganizer.ini', 'driver.vrsettings')]
        for target in self.targets:
            target.write_bytes(b'original')

    def write(self):
        for target in self.targets:
            self.session.write(target, b'staged')

    def cleanup_run(self):
        procs = [{'pid': 4, 'parent': 0, 'name': 'System'}]
        with patch.object(native, 'processes', return_value=procs), patch.object(self.session, 'collect'):
            self.session.cleanup()

    def reload_run(self):
        state = json.loads((self.run / 'state.json').read_bytes())
        self.session = runner.Session(self.run, state)

    def test_failure_still_restores_and_removes_registered_copies(self):
        self.write()
        created = self.root / 'overwrite.txt'
        self.session.write(created, b'temporary')
        self.session.state['result'] = 'failed'
        self.cleanup_run()
        self.assertTrue(self.session.state['restored'])
        self.assertEqual(self.session.state['result'], 'failed')
        self.assertFalse(created.exists())
        self.assertEqual([p.read_bytes() for p in self.targets], [b'original'] * 2)
        self.assertFalse(self.copies.exists())
        receipt = self.session.state['backupCleanup']
        self.assertEqual((receipt['phase'], receipt['files'], receipt['bytes']), ('complete', 2, 16))
        self.reload_run()
        self.session.cleanup()

    def test_incomplete_restore_keeps_every_copy(self):
        self.write()
        with patch.object(self.session, 'restore_file', side_effect=OSError('locked')):
            with self.assertRaisesRegex(RuntimeError, 'Restoration incomplete'):
                self.cleanup_run()
        self.assertFalse(self.session.state['restored'])
        self.assertNotIn('backupCleanup', self.session.state)
        self.assertEqual(len(list(self.copies.iterdir())), 2)
        self.cleanup_run()
        self.assertFalse(self.copies.exists())

    def test_recovery_after_interrupted_disposal_never_touches_originals_again(self):
        self.write()
        original = rollback._discard

        def after_first_copy(path, info):
            original(path, info)
            raise KeyboardInterrupt

        with patch.object(rollback, '_discard', after_first_copy):
            with self.assertRaises(KeyboardInterrupt):
                self.cleanup_run()
        self.reload_run()
        self.assertEqual(self.session.state['backupCleanup']['phase'], 'removing')
        self.assertFalse(self.session.state['restored'])
        self.assertEqual(len(list(self.copies.iterdir())), 1)
        self.targets[0].write_bytes(b'later user edit')
        with patch.object(runner.Session, '_cleanup', side_effect=AssertionError):
            self.session.cleanup()
        self.assertEqual(self.targets[0].read_bytes(), b'later user edit')
        self.assertFalse(self.copies.exists())
        self.assertTrue(self.session.state['restored'])

    def test_busy_copy_fails_closed_and_can_be_retried(self):
        self.write()
        with patch.object(rollback, '_discard', side_effect=PermissionError('busy')):
            with self.assertRaises(PermissionError):
                self.cleanup_run()
        self.reload_run()
        self.assertFalse(self.session.state['restored'])
        self.assertEqual(self.session.state['restoreErrors'][0]['path'], 'backup-cleanup')
        self.session.cleanup()
        self.assertFalse(self.copies.exists())
        self.assertEqual(self.session.state['restoreErrors'], [])

    def test_reregistration_and_unrelated_files_cannot_be_consumed(self):
        self.write()
        foreign = self.copies / 'readme.txt'
        foreign.write_bytes(b'foreign')
        with self.assertRaisesRegex(RuntimeError, 'Unexpected or missing'):
            self.cleanup_run()
        self.assertEqual(foreign.read_bytes(), b'foreign')
        self.assertEqual(len(list(self.copies.iterdir())), 3)
        self.session.state['snapshots'][0]['backup'] = str(foreign)
        with self.assertRaisesRegex(RuntimeError, 'checkpoint'):
            self.session.cleanup()
        self.assertEqual(foreign.read_bytes(), b'foreign')

    def test_corruption_in_last_copy_prevents_any_disposal(self):
        self.write()
        (self.copies / '1').write_bytes(b'damaged')
        with self.assertRaisesRegex(RuntimeError, 'hash mismatch'):
            rollback.finish(self.session)
        self.assertEqual((self.copies / '0').read_bytes(), b'original')
        self.assertFalse(self.session.state['restored'])

    def test_same_bytes_at_another_inode_are_not_accepted(self):
        self.write()
        path = self.copies / '1'
        path.rename(self.root / 'held')
        path.write_bytes(b'original')
        with self.assertRaisesRegex(RuntimeError, 'identity'):
            rollback.finish(self.session)
        self.assertEqual(len(list(self.copies.iterdir())), 2)

    def test_links_are_never_consumed(self):
        self.write()
        os.link(self.copies / '1', self.root / 'additional-link')
        with self.assertRaisesRegex(RuntimeError, 'private'):
            rollback.finish(self.session)
        self.assertEqual(len(list(self.copies.iterdir())), 2)

    def test_copy_interrupted_before_registration_does_not_change_original(self):
        def interrupt(inp, out, length):
            out.write(b'part')
            raise KeyboardInterrupt

        with patch.object(rollback.shutil, 'copyfileobj', interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.session.write(self.targets[0], b'change')
        self.reload_run()
        self.assertEqual(self.targets[0].read_bytes(), b'original')
        self.assertEqual(self.session.state['snapshots'], [])
        self.assertEqual((self.copies / '0').read_bytes(), b'part')
        self.cleanup_run()
        self.assertFalse(self.copies.exists())

    def test_legacy_records_without_inode_are_still_bound_to_the_recorded_hash(self):
        self.write()
        for item in self.session.state['snapshots']:
            item.pop('backupIdentity')
        self.cleanup_run()
        self.assertFalse(self.copies.exists())
        self.assertTrue(self.session.state['restored'])

    def test_passive_static_inventory_is_not_copied_or_treated_as_restorable(self):
        from skyrim_autotest import root_builder_passive as passive
        ini = self.targets[0]
        ini.write_text('[Plugins]\n', encoding='utf-8')
        self.session.snapshot(ini)
        self.session.state['configuration'] = {'mo2': str(self.root)}
        contract = {'profile': 'test', 'paths': {'mo2_ini': str(ini)},
                    'iniPreimage': {'sha256': rollback.sha(ini)},
                    'data': {'path': str(self.root / 'static'), 'files': {'Backup/large.bin': {}}}}
        with (patch.object(passive, 'cold_idle'), patch.object(passive, 'preflight', return_value=contract),
              patch.object(self.session, 'write') as write, patch.object(passive, '_off'),
              patch.object(self.session, 'snapshot', side_effect=AssertionError('static copy'))):
            passive.prepare(self.session, contract)
        write.assert_called_once()
        self.assertEqual(self.session.state['rootBuilderPassive']['snapshotPaths'], [])
        self.assertEqual(len(list(self.copies.iterdir())), 1)
        with (patch.object(passive, 'cold_idle'),
              patch.object(passive, '_unchanged', side_effect=RuntimeError('inventory drift')) as check):
            with self.assertRaisesRegex(RuntimeError, 'inventory drift'):
                passive.restore_precheck(self.session)
            check.assert_called_once_with(self.session, contract)

    def test_preexisting_file_is_not_overwritten_by_capture(self):
        self.copies.mkdir()
        foreign = self.copies / '0'
        foreign.write_bytes(b'user')
        with self.assertRaises(FileExistsError):
            self.session.write(self.targets[0], b'change')
        self.assertEqual(foreign.read_bytes(), b'user')
        self.assertEqual(self.targets[0].read_bytes(), b'original')
