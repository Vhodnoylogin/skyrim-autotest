"""Verify mapped image evidence without starting or interacting with Skyrim."""

from contextlib import contextmanager
from copy import deepcopy
import hashlib
import io
import time
import unittest
from unittest.mock import patch

from skyrim_autotest import mapped_images


GAME = {'pid': 3941, 'birth': 1900010, 'path': r'D:\Games\SkyrimVR.exe'}
DLL = 'devbench.dll'
LOADER_PATH = r'D:\Games\Data\SKSE\Plugins\DevBench.dll'
NT_PATH = r'\Device\HarddiskVolume6\MO2\overwrite\SKSE\Plugins\DevBench.dll'
PHYSICAL_PATH = r'\\?\D:\MO2\overwrite\SKSE\Plugins\DevBench.dll'
IMAGE = b'Controlled bytes from the file named by the mapping'
PIN = hashlib.sha256(IMAGE).hexdigest()


class MappedBackend:
    def __init__(self):
        self.game = dict(GAME)
        self.image = IMAGE
        self.module = {'name': 'DevBench.dll', 'path': LOADER_PATH, 'base': 4096, 'size': 4096}
        self.mapping_observations = 0
        self.inventory_observations = 0
        self.file_observations = 0
        self.process_open = False
        self.opened_paths = []
        self.nt_path = NT_PATH
        self.final_nt_path = NT_PATH

    @contextmanager
    def process(self, game):
        assert game == GAME
        self.process_open = True
        try:
            yield game['pid']
        finally:
            self.process_open = False

    def identity(self, process):
        assert self.process_open and process == self.game['pid']
        return dict(self.game)

    def inventory(self, process):
        self.identity(process)
        self.inventory_observations += 1
        return [dict(self.module)]

    def mapping(self, process, base):
        self.identity(process)
        self.mapping_observations += 1
        return {'base': base, 'ntPath': self.nt_path}

    @contextmanager
    def open_image(self, path):
        assert self.process_open and path == self.nt_path
        self.opened_paths.append(path)
        with io.BytesIO(self.image) as handle:
            yield handle

    def file_info(self, handle):
        assert self.process_open and not handle.closed
        self.file_observations += 1
        return {'ntPath': self.final_nt_path, 'physicalPath': PHYSICAL_PATH,
                'volumeSerial': '3', 'fileId': '000000000000000a', 'size': len(self.image),
                'createdTime': '120', 'lastWriteTime': '231'}

    def read(self, handle, count):
        return handle.read(count)


class MappedImagesTests(unittest.TestCase):
    def setUp(self):
        self.backend = MappedBackend()

    def collect(self):
        return mapped_images.collect(GAME, {DLL: PIN}, time.monotonic() + 2, backend=self.backend)

    def test_virtual_loader_path_is_recorded_and_never_opened(self):
        image = self.collect()[DLL]
        self.assertEqual(self.backend.opened_paths, [NT_PATH])
        self.assertEqual(image, {'path': LOADER_PATH, 'basis': mapped_images.BASIS, 'sha256': PIN,
                                 'backing': {'ntPath': NT_PATH, 'physicalPath': PHYSICAL_PATH,
                                             'volumeSerial': '3', 'fileId': '000000000000000a',
                                             'size': str(len(IMAGE)), 'createdTime': '120', 'lastWriteTime': '231'},
                                 'mapping': {'base': '4096', 'size': '4096'}})
        self.assertEqual(self.backend.inventory_observations, 2)
        self.assertEqual(self.backend.mapping_observations, 2)
        self.assertEqual(self.backend.file_observations, 2)
        self.assertFalse(self.backend.process_open)

    def test_guessed_same_basename_does_not_replace_the_mapped_file(self):
        self.backend.final_nt_path = NT_PATH.replace('overwrite', 'mods\\decoy')
        with self.assertRaisesRegex(ValueError, 'differs from the mapped image path'):
            self.collect()
        self.assertEqual(self.backend.opened_paths, [NT_PATH])

    def test_same_valid_path_with_wrong_bytes_is_not_proof(self):
        self.backend.image = b'0' * len(IMAGE)
        with self.assertRaisesRegex(ValueError, 'SHA-256 differs'):
            self.collect()
        self.assertFalse(self.backend.process_open)

    def test_nonlocal_or_manipulated_paths_are_not_opened(self):
        paths = (r'\Device\Mup\server\share\DevBench.dll', r'\Device\HarddiskVolume6\mod\..\DevBench.dll',
                 r'\Device\HarddiskVolume6\mod:redirect\DevBench.dll', r'\Device\HarddiskVolume6\mod\Other.dll')
        for path in paths:
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'Local mapped image'):
                self.backend.nt_path = path
                self.collect()
        self.assertEqual(self.backend.opened_paths, [])

    def test_duplicate_target_images_refuse_before_opening_files(self):
        duplicate = {**self.backend.module, 'base': 8192}
        with patch.object(self.backend, 'inventory', return_value=[self.backend.module, duplicate]), \
             self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
            self.collect()
        self.assertEqual(self.backend.opened_paths, [])

    def test_optional_loader_path_and_absence_are_checked_on_the_verification_inventory(self):
        deadline = time.monotonic() + 2
        result = mapped_images.observe(GAME, {DLL: PIN}, deadline, loader_paths={DLL: LOADER_PATH},
                                       absent_modules=['bodyslots.dll'], backend=self.backend)
        self.assertEqual(result['inventory'], [LOADER_PATH])
        self.assertEqual(result['images'][DLL]['path'], LOADER_PATH)
        self.backend.opened_paths.clear()
        with self.assertRaisesRegex(ValueError, 'actual loaded path differs'):
            mapped_images.observe(GAME, {DLL: PIN}, deadline, loader_paths={DLL: PHYSICAL_PATH}, backend=self.backend)
        forbidden = {'name': 'BodySlots.dll', 'path': r'D:\MO2\BodySlots.dll', 'base': 8192, 'size': 4096}
        with patch.object(self.backend, 'inventory', return_value=[self.backend.module, forbidden]), \
             self.assertRaisesRegex(ValueError, 'explicitly absent module is loaded'):
            mapped_images.observe(GAME, {DLL: PIN}, deadline, absent_modules=['bodyslots.dll'], backend=self.backend)
        self.assertEqual(self.backend.opened_paths, [])

    def test_retained_file_identity_and_mapping_must_remain_stable(self):
        info = self.backend.file_info
        mapping = self.backend.mapping
        for alter in ('file', 'mapping', 'inventory'):
            with self.subTest(alter=alter):
                self.backend.file_observations = self.backend.mapping_observations = 0
                def drift_file(handle):
                    record = info(handle)
                    if alter == 'file' and self.backend.file_observations == 2:
                        record['fileId'] = '000000000000000b'
                    return record
                def drift_mapping(process, base):
                    record = mapping(process, base)
                    if alter == 'mapping' and self.backend.mapping_observations == 2:
                        record['ntPath'] = NT_PATH.replace('overwrite', 'mods')
                    return record
                self.backend.inventory_observations = 0
                inventory = self.backend.inventory
                def drift_inventory(process):
                    rows = inventory(process)
                    if alter == 'inventory' and self.backend.inventory_observations == 2:
                        rows[0]['base'] = 8192
                    return rows
                with (patch.object(self.backend, 'file_info', side_effect=drift_file),
                      patch.object(self.backend, 'mapping', side_effect=drift_mapping),
                      patch.object(self.backend, 'inventory', side_effect=drift_inventory),
                      self.assertRaisesRegex(ValueError, 'changed during backing|backing file identity changed')):
                    self.collect()

    def test_process_birth_and_original_deadline_are_checked_after_open(self):
        read = self.backend.read
        def replace_process(handle, count):
            self.backend.game['birth'] += 1
            return read(handle, count)
        with patch.object(self.backend, 'read', side_effect=replace_process), \
             self.assertRaisesRegex(ValueError, 'Owned process identity changed'):
            self.collect()
        with self.assertRaises(TimeoutError):
            mapped_images.collect(GAME, {DLL: PIN}, time.monotonic() - 1, backend=self.backend)

    def test_archive_validator_rejects_malformed_mapped_evidence(self):
        image = self.collect()[DLL]
        mapped_images.require_image(DLL, PIN, image)
        cases = (
            ('ntPath', r'\Device\Mup\server\DevBench.dll'),
            ('physicalPath', r'\\server\share\DevBench.dll'),
            ('fileId', '0000000000000000'),
            ('volumeSerial', '01'),
            ('size', str(mapped_images.IMAGE_LIMIT + 1)),
        )
        for key, invalid in cases:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'Invalid mapped module image'):
                edited = deepcopy(image)
                edited['backing'][key] = invalid
                mapped_images.require_image(DLL, PIN, edited)
