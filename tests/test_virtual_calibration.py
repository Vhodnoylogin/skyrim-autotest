import hashlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from skyrim_autotest import virtual_calibration as calibration


class CalibrationTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = root / 'original'
        self.source.mkdir()
        self.copy = root / 'Autotest-abc'
        self.copy.mkdir()
        self.prefs = self.copy / 'SkyrimPrefs.ini'
        self.original = b'[Display]\niSize W=1920\n[vr]\nbComfortSwim=1\n'
        self.prefs.write_bytes(self.original)
        self.donor = self.source / 'SkyrimPrefs.ini'
        self.config = {'game_edition': 'vr', 'profiles': str(root)}
        self.pin('[VR]\nbOneTimeCalibrationCompleted=1\nfCharacterHeightOffset=4.0000\nbUnrelated=1')
        self.session = SimpleNamespace(state=dict(id='abc', driverBackend='file', inputBackend='driver',
                                                  testProfile=str(self.copy)), log=Mock(), save=Mock())

    def pin(self, text):
        self.donor.write_bytes(text.encode())
        self.config['vr_virtual_calibration'] = dict(source=str(self.donor),
                                                    sha256=hashlib.sha256(self.donor.read_bytes()).hexdigest())

    def apply(self):
        calibration.apply(self.session, self.config, self.source, self.copy)

    def test_copies_only_calibration(self):
        before = self.donor.read_bytes()
        self.apply()
        result = self.prefs.read_text()
        self.assertIn('iSize W=1920', result)
        self.assertIn('bComfortSwim=1', result)
        self.assertIn('bOneTimeCalibrationCompleted=1', result)
        self.assertIn('fCharacterHeightOffset=4.0000', result)
        self.assertNotIn('bUnrelated', result)
        self.assertEqual(before, self.donor.read_bytes())
        self.assertEqual(self.session.state['virtualCalibration']['preparedSha256'],
                         hashlib.sha256(self.prefs.read_bytes()).hexdigest())
        with self.assertRaises(ValueError):
            self.apply()

    def test_rejects_missing_changed_or_ambiguous_donor(self):
        self.donor.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.apply()
        for text in ('[VR]\nbOneTimeCalibrationCompleted=0\nfCharacterHeightOffset=4',
                     '[VR]\nbOneTimeCalibrationCompleted=1\nfCharacterHeightOffset=nan',
                     '[VR]\nbOneTimeCalibrationCompleted=1\nfCharacterHeightOffset=4\n[vr]',
                     '[VR]\nbOneTimeCalibrationCompleted=1\nfCharacterHeightOffset=4\nfCharacterHeightOffset=5'):
            self.pin(text)
            with self.assertRaises(ValueError):
                self.apply()
        self.assertEqual(self.prefs.read_bytes(), self.original)

    def test_no_hardware_or_borrowed_profile(self):
        for key, value in [('game_edition','se'), ('vr_hardware',{}), ('reuse_test_profile',True)]:
            with self.assertRaises(ValueError):
                calibration.read({**self.config, key:value})
        for key, value in [('driverBackend','hardware'), ('inputBackend','devbench'), ('borrowedMO2',True)]:
            with self.subTest(key=key), unittest.mock.patch.dict(self.session.state, {key:value}):
                with self.assertRaises(ValueError):
                    self.apply()
        with self.assertRaises(ValueError):
            calibration.apply(self.session, self.config, self.copy, self.copy)
        self.assertEqual(self.prefs.read_bytes(), self.original)
