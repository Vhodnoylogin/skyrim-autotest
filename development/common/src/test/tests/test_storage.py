"""Exercise the actual commit operation, including concurrent receipt publishers."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from skyrim_autotest import storage


class PublicationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / 'ответ.json'

    def test_simultaneous_create_has_one_winner_and_no_partial_output(self):
        count = 8
        ready = threading.Barrier(count, timeout=15)

        def publish(number):
            payload = bytes([number]) * 65537
            ready.wait()
            try:
                storage.atomic_write(self.path, payload)
                return payload
            except FileExistsError:
                return None

        with ThreadPoolExecutor(max_workers=count) as threads:
            results = list(threads.map(publish, range(count)))
        self.assertEqual(results.count(None), count - 1)
        self.assertEqual(self.path.read_bytes(), next(filter(None, results)))
        self.assertEqual(list(self.root.iterdir()), [self.path])

    @unittest.skipUnless(os.name == 'nt', 'Windows NTFS without hard-link permission')
    def test_windows_does_not_require_hard_links_or_replace_existing_file(self):
        with patch.object(os, 'link', side_effect=PermissionError('no hard links')):
            storage.atomic_write(self.path, 'Вход\n')
            with self.assertRaises(FileExistsError):
                storage.atomic_write(self.path, 'Дубль')
        self.assertEqual(self.path.read_bytes(), 'Вход\r\n'.encode())
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_unflushed_artifact_is_not_published_or_replaced(self):
        with patch.object(os, 'fsync', side_effect=OSError('disk fault')):
            with self.assertRaises(OSError):
                storage.atomic_write(self.path, b'incomplete')
            self.assertEqual(list(self.root.iterdir()), [])
            self.path.write_bytes(b'original')
            with self.assertRaises(OSError):
                storage.atomic_json(self.path, {'updated': True})
        self.assertEqual(self.path.read_bytes(), b'original')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_only_explicit_replace_retries_a_guardian_lock(self):
        replace = os.replace
        calls = []

        def held_once(source, target):
            calls.append(source)
            if len(calls) == 1:
                raise PermissionError('shared snapshot lock')
            replace(source, target)

        self.path.write_bytes(b'original')
        with patch.object(os, 'replace', side_effect=held_once), patch.object(storage.time, 'sleep') as wait:
            storage.atomic_json(self.path, {'step': 7})
            wait.assert_called_once_with(.05)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(self.path.read_bytes(), b'{\r\n  "step": 7\r\n}' if os.name == 'nt' else b'{\n  "step": 7\n}')
        self.assertEqual(list(self.root.iterdir()), [self.path])
