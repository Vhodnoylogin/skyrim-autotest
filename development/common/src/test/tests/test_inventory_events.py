import unittest

from skyrim_autotest.inventory_events import ENVELOPE, VALIDATED, observe


GAME = {'pid': 86, 'birth': 630, 'path': 'SkyrimSE.exe'}
SAMPLES = {'firstLine': 3, 'lastLine': 10}
OPEN = {'seq': 51, 'frame': 300, 'topic': 'menu', 'data': {'name': 'InventoryMenu', 'opening': True}}
ACTION = 'inventory-open'


def guard(line, cursor, *, generation=2):
    return line, {'kind': VALIDATED, 'cursor': cursor, 'game': GAME, 'generation': generation}


def envelope(line, start, head, events):
    return line, {'kind': ENVELOPE, 'cursorRequested': start, 'game': GAME,
                  'envelope': {'headSeq': head, 'events': events}}


class InventoryEventTests(unittest.TestCase):
    def test_lagging_since_response_is_reconciled_before_using_head(self):
        rows = [guard(2, 50), envelope(8, 50, 51, []), envelope(11, 50, 51, [OPEN]), guard(12, 51)]
        proof = observe(rows, SAMPLES, 13, ACTION, expected_world=(GAME, 2))
        self.assertEqual(proof['menuTransitions'], [{'sequence': 51, 'opening': True}])
        self.assertEqual((proof['beforeGuardLine'], proof['afterGuardLine']), (2, 12))
        self.assertFalse(proof['continuousPauseProven'])

    def test_missing_event_gap_reset_missing_tail_or_wrong_world_is_unavailable(self):
        for rows, reason in (
            ([guard(2, 50), envelope(11, 50, 50, []), guard(12, 50)], 'expected-menu-event-unobserved'),
            ([guard(2, 50), envelope(11, 50, 52, [{**OPEN, 'seq': 52}]), guard(12, 52)], 'event-stream-gap'),
            ([guard(2, 50), envelope(11, 50, 51, []), guard(12, 50)], 'unreconciled-world-guard'),
            ([guard(2, 50), envelope(11, 50, 49, []), guard(12, 50)], 'event-stream-reset'),
            ([guard(2, 50), envelope(9, 50, 51, [OPEN]), guard(12, 51, generation=3)], 'unreconciled-world-guard'),
            ([guard(2, 50), envelope(9, 50, 51, [OPEN])], 'missing-bracketing-world-guards'),
        ):
            with self.subTest(reason=reason):
                proof = observe(rows, SAMPLES, 13, ACTION, expected_world=(GAME, 2))
                self.assertEqual((proof['status'], proof['reason']), ('unavailable', reason))

    def test_positive_event_never_establishes_continuous_pause_or_hides_world_change(self):
        loaded = {'seq': 52, 'frame': 300, 'topic': 'lifecycle', 'data': {'event': 'postLoadGame'}}
        rows = [guard(2, 50), envelope(11, 50, 52, [OPEN, loaded]), guard(12, 52)]
        with self.assertRaisesRegex(ValueError, 'world transition'):
            observe(rows, SAMPLES, 13, ACTION, expected_world=(GAME, 2))
