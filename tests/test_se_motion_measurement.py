"""Offline checks for evidence of sustained horizontal player movement."""
import unittest

from skyrim_autotest.se_motion import _movement


def sample(producer_ns, x, y=0, z=0, *, moving=True):
    return {'producerNs': producer_ns, 'position': [x, y, z], 'moving': moving}


class MovementMeasurementTests(unittest.TestCase):
    def test_reports_horizontal_net_distance_and_qualified_sample_timing(self):
        result = _movement([
            sample(100_000_000, 0, 0, 100),
            sample(450_000_000, 3, 4, 150),
            sample(850_000_000, 6, 8, 200),
        ], minimum=10)

        self.assertAlmostEqual(result['distanceGameUnits'], 10)
        self.assertEqual(result['qualifiedSampleCount'], 3)
        self.assertEqual(result['sampleSpanNs'], 750_000_000)
        self.assertEqual(result['maximumGapNs'], 400_000_000)

    def test_vertical_change_and_a_single_teleport_do_not_prove_horizontal_movement(self):
        for name, positions in (
            ('vertical', [(0, 0, 0), (0, 0, 50), (0, 0, 100)]),
            ('single jump', [(0, 0, 0), (100, 0, 0), (100, 0, 0)]),
            ('subthreshold second segment', [(0, 0, 0), (100, 0, 0), (100.01, 0, 0)]),
            ('exactly at segment threshold', [(0, 0, 0), (.05, 0, 0), (100, 0, 0)]),
            ('return to origin', [(0, 0, 0), (100, 0, 0), (0, 0, 0)]),
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                _movement([sample(index * 250_000_000, *position)
                           for index, position in enumerate(positions, 1)], minimum=5)

    def test_a_sample_over_the_gap_limit_breaks_the_streak(self):
        with self.assertRaises(ValueError):
            _movement([
                sample(100_000_000, 0),
                sample(400_000_000, 5),
                sample(1_900_000_001, 10),
            ], minimum=5)

    def test_a_sample_at_the_gap_limit_is_still_eligible(self):
        result = _movement([
            sample(100_000_000, 0),
            sample(400_000_000, 5),
            sample(1_900_000_000, 10),
        ], minimum=5)

        self.assertEqual(result['maximumGapNs'], 1_500_000_000)

    def test_a_stationary_sample_breaks_the_streak(self):
        with self.assertRaises(ValueError):
            _movement([
                sample(100_000_000, 0),
                sample(350_000_000, 5),
                sample(600_000_000, 10, moving=False),
                sample(850_000_000, 15),
                sample(1_100_000_000, 20),
            ], minimum=5)

    def test_enough_moving_samples_after_a_gap_qualify_only_the_new_streak(self):
        result = _movement([
            sample(100_000_000, 0),
            sample(350_000_000, 100),
            sample(2_000_000_000, 200),
            sample(2_300_000_000, 203),
            sample(2_650_000_000, 207),
        ], minimum=7)

        self.assertAlmostEqual(result['distanceGameUnits'], 7)
        self.assertEqual(result['qualifiedSampleCount'], 3)
        self.assertEqual(result['sampleSpanNs'], 650_000_000)
        self.assertEqual(result['maximumGapNs'], 350_000_000)


if __name__ == '__main__':
    unittest.main()
