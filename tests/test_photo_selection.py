import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from skyrim_autotest import photo_selection as quality
from skyrim_autotest.photo_index import png


def frame(wide=False, background='plain', subject='good'):
    pixels, mask = bytearray(), bytearray()
    for y in range(60):
        for x in range(96):
            inside = 7 <= y <= 52 and abs(x - 48) <= (17 if wide else 11)
            light = 90 + (x % 4) * 12 + (y % 2) * 18
            if subject == 'flat':
                light = 45
            if subject == 'clipped':
                light = 1 if x < 48 else 254
            bg = {'plain': 190, 'busy': 40 + 160*(x % 2), 'shade': 75}[background]
            pixels.extend([light if inside else bg]*3)
            mask.extend([255 if inside else 0]*3)
    return png(96, 60, pixels), png(96, 60, mask)


class Comparison(unittest.TestCase):
    def test_morph_growth_is_not_moving_background(self):
        result = quality.assess(frame(), frame(True))
        self.assertEqual((result['drift'], result['reasons']), (0, []))

    def test_bad_either_side(self):
        for subject, reason in [('clipped', 'clipping'), ('flat', 'low-detail')]:
            for pair in ((frame(), frame(True, subject=subject)), (frame(subject=subject), frame(True))):
                self.assertIn(reason, quality.assess(*pair)['reasons'])

    def test_clutter_and_drift(self):
        self.assertIn('busy-backdrop', quality.assess(frame(False, 'busy'), frame(True, 'busy'))['reasons'])
        self.assertIn('moving-backdrop', quality.assess(frame(), frame(True, 'shade'))['reasons'])

    def test_empty_mask_and_reused_photo(self):
        with self.assertRaises(ValueError):
            quality.assess(frame(), frame())
        with self.assertRaises(ValueError):
            quality.assess(frame(), (frame(True)[0], png(96, 60, bytes(96*60*3))))
        self.assertIsNone(quality.select_pair([])['selected'])

    def test_must_bind_archive_and_approved_masks(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp).resolve()/'runs'/'case'
            media = run/'photography-artifacts'/'photography'/'original'
            media.mkdir(parents=True)
            masks = run.parent.parent/'review-masks'
            masks.mkdir()
            shots = []
            for i, (data, mask) in enumerate((frame(), frame(True))):
                key = sha256(data).hexdigest()
                path = media/f'{i}.png'
                path.write_bytes(data)
                (masks/(key+'.png')).write_bytes(mask)
                shots.append(dict(photoId=str(i), artifact={'sha256': key, 'file': str(path.relative_to(run))}))
            proof = dict(status='verified', terminalRunResult='passed', photographs=shots, runId='case')
            with patch.object(quality.photo_archive, 'verify', return_value=proof):
                result = quality.select_pair([(run, 'test')])
                self.assertIsNotNone(result['selected'], result['unavailable'])
                path.write_bytes(frame()[0])
                self.assertIsNone(quality.select_pair([(run, 'test')])['selected'])
                proof['status'] = 'unverified'
                self.assertIsNone(quality.select_pair([(run, 'test')])['selected'])

    def test_pick_whole_pair_with_stable_ties(self):
        def sample(path, group):
            return dict(run='run', group=group, score=100 if group=='no' else 1,
                        reasons=['moving-backdrop'] if group=='no' else [])
        with patch.object(quality, 'review_pair', side_effect=sample):
            chosen = quality.select_pair([('.', g) for g in ('z', 'no', 'a')])
            self.assertEqual(chosen['selected']['group'], 'a')
            self.assertTrue(chosen['requiresVisualReview'])
