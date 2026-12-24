"""Read-only save custody controls using disposable synthetic directories."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import save_custody


class SaveCustodyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ordinary = self.root / 'ordinary'
        self.ordinary.mkdir()
        self.profile = self.root / 'owner-profile' / 'saves'
        self.paths = {'ordinary-saves': self.ordinary, 'owner-profile': self.profile}

    def snapshot(self):
        return save_custody.snapshot(self.paths, deadline=time.monotonic() + 7)

    def test_reports_hashes_and_relative_names_without_file_contents(self):
        contents = b'Private save data stays on the disk'
        archive = self.ordinary / 'archives'
        archive.mkdir()
        save = archive / 'A.sav'
        save.write_bytes(contents)
        (archive / 'A.skse').write_bytes(b'arbitrary skse bytes')
        snapshot = self.snapshot()
        rows = snapshot['roots']
        self.assertEqual(rows['owner-profile']['state'], 'absent')
        self.assertEqual(rows['ordinary-saves']['state'], 'directory')
        self.assertEqual(rows['ordinary-saves']['directories'], ['archives'])
        manifest = rows['ordinary-saves']['files']
        self.assertEqual(list(manifest), ['archives/A.sav', 'archives/A.skse'])
        self.assertEqual(manifest['archives/A.sav']['bytes'], len(contents))
        self.assertEqual(manifest['archives/A.sav']['sha256'], sha256(contents).hexdigest())
        self.assertEqual(manifest['archives/A.sav']['modifiedNs'], save.stat().st_mtime_ns)
        self.assertNotIn(contents.decode(), json.dumps(snapshot))
        self.assertEqual(save.read_bytes(), contents)
        self.assertTrue(save_custody.compare(snapshot, self.snapshot())['identical'])

    def test_diff_distinguishes_absence_empty_directories_and_all_file_changes(self):
        (self.ordinary / 'removed.ess').write_bytes(b'1')
        (self.ordinary / 'changed.skse').write_bytes(b'2')
        (self.ordinary / 'untouched').write_bytes(b'3')
        gone = self.ordinary / 'gone'
        gone.mkdir()
        before = self.snapshot()
        self.profile.mkdir(parents=True)
        (self.ordinary / 'removed.ess').unlink()
        (self.ordinary / 'added.ess').write_bytes(b'4')
        (self.ordinary / 'changed.skse').write_bytes(b'5')
        gone.rmdir()
        (self.ordinary / 'empty').mkdir()
        diff = save_custody.compare(before, self.snapshot())
        self.assertFalse(diff['identical'])
        self.assertEqual(diff['roots']['ordinary-saves'], {
            'identical': False, 'beforeState': 'directory', 'afterState': 'directory', 'samePath': True,
            'added': ['added.ess'], 'removed': ['removed.ess'], 'changed': ['changed.skse'],
            'addedDirectories': ['empty'], 'removedDirectories': ['gone'],
        })
        missing_before = diff['roots']['owner-profile']
        self.assertFalse(missing_before['identical'])
        self.assertEqual((missing_before['beforeState'], missing_before['afterState']), ('absent', 'directory'))
        self.assertEqual(missing_before['added'], [])

    def test_timestamp_only_change_is_reported(self):
        file = self.ordinary / 'same.ess'
        file.write_bytes(b'unchanged')
        before = self.snapshot()
        info = file.stat()
        os.utime(file, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
        diff = save_custody.compare(before, self.snapshot())
        self.assertEqual(diff['roots']['ordinary-saves']['changed'], ['same.ess'])

    def test_abort_a_snapshot_when_a_previously_hashed_file_changes(self):
        file = self.ordinary / 'first.ess'
        file.write_bytes(b'old')
        self.profile.mkdir(parents=True)
        trigger = self.profile / 'second.ess'
        trigger.write_bytes(b'trigger')
        read = save_custody._open_regular
        signature = save_custody._signature

        @contextmanager
        def read_and_change(path):
            with read(path) as stream:
                yield stream
            if path == trigger:
                file.write_bytes(b'new')

        def coarse_signature(info):
            value = signature(info)
            return value[:-2] + (0, 0) if value is not None else None

        with (patch.object(save_custody, '_open_regular', read_and_change),
              patch.object(save_custody, '_signature', coarse_signature),
              self.assertRaisesRegex(ValueError, 'changed during snapshot')):
            self.snapshot()

    def test_blocks_relative_and_non_directory_roots(self):
        now = time.monotonic()
        file = self.ordinary / 'save.ess'
        file.write_bytes(b'save')
        with self.assertRaisesRegex(ValueError, 'absolute paths'):
            save_custody.snapshot({'invalid': Path('relative')}, deadline=now + 2)
        with self.assertRaisesRegex(ValueError, 'not a directory'):
            save_custody.snapshot({'invalid': file}, deadline=now + 2)

    def test_blocks_linked_root_ancestor(self):
        link = self.root / 'link'
        try:
            link.symlink_to(self.ordinary, target_is_directory=True)
        except OSError as error:
            self.skipTest('Directory symlink creation unavailable: ' + str(error))
        with self.assertRaisesRegex(ValueError, 'link or reparse point'):
            save_custody.snapshot({'invalid': link / 'missing'}, deadline=time.monotonic() + 2)

    def test_blocks_link_in_the_tree(self):
        source = self.root / 'outside.ess'
        source.write_bytes(b'outside')
        link = self.ordinary / 'linked.ess'
        try:
            link.symlink_to(source)
        except OSError as error:
            self.skipTest('File symlink creation unavailable: ' + str(error))
        with self.assertRaisesRegex(ValueError, 'link or reparse point'):
            self.snapshot()

    def test_blocks_reparse_attributes_on_root_ancestors_and_files(self):
        source = self.ordinary / 'saved.ess'
        source.write_bytes(b'sample')
        lstat = Path.lstat
        for marked in (self.root, source):
            def mark_reparse(path):
                info = lstat(path)
                if path == marked:
                    return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400)
                return info

            with (self.subTest(marked=marked), patch.object(Path, 'lstat', mark_reparse),
                  self.assertRaisesRegex(ValueError, 'link or reparse point')):
                self.snapshot()

    def test_checks_deadline_and_size_before_hashing(self):
        (self.ordinary / 'save.ess').write_bytes(b'large')
        with self.assertRaisesRegex(TimeoutError, 'deadline expired'):
            save_custody.snapshot(self.paths, deadline=time.monotonic())
        with (patch.object(save_custody, 'MAX_FILE_BYTES', 1),
              patch.object(save_custody, '_open_regular', side_effect=AssertionError('must not open')),
              self.assertRaisesRegex(ValueError, 'file size limit')):
            self.snapshot()
        with (patch.object(save_custody, 'MAX_ENTRIES', 0),
              self.assertRaisesRegex(ValueError, 'entry limit')):
            self.snapshot()

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing control')
    def test_refuses_a_file_with_an_open_writer(self):
        file = self.ordinary / 'writing.ess'
        file.write_bytes(b'save')
        with file.open('r+b'), self.assertRaises(OSError):
            self.snapshot()
        self.assertEqual(self.snapshot()['roots']['ordinary-saves']['files']['writing.ess']['bytes'], 4)

    def test_comparison_stays_bound_to_explicit_root_identity(self):
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'same root labels'):
            save_custody.compare(before, save_custody.snapshot(
                {'other': self.ordinary}, deadline=time.monotonic() + 2))
        another = self.root / 'different-ordinary'
        another.mkdir()
        diff = save_custody.compare(before, save_custody.snapshot(
            dict(self.paths, **{'ordinary-saves': another}), deadline=time.monotonic() + 2))
        self.assertFalse(diff['roots']['ordinary-saves']['samePath'])
        self.assertFalse(diff['identical'])


if __name__ == '__main__':
    unittest.main()
