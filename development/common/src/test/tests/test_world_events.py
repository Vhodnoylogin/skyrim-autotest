"""The live cursor and journal reader must reject the same broken event pages."""

import unittest

from skyrim_autotest.world_events import EventCursor, EventError, MainMenuEvents, load_complete, world_changes


def message(seq, event, **payload):
    return {'seq': seq, 'topic': 'lifecycle', 'data': {'event': event, **payload}}


class WorldEventTests(unittest.TestCase):
    def test_partial_batch_keeps_head_and_rejects_a_regression_above_the_cursor(self):
        stream = EventCursor(5)
        stream.advance({'headSeq': 8, 'events': [message(6, 'dataLoaded')]})
        self.assertFalse(stream.caught_up)
        with self.assertRaisesRegex(EventError, 'stream reset'):
            stream.advance({'headSeq': 7, 'events': [message(7, 'saveGame')]})
        self.assertEqual((stream.position, stream.head), (6, 8))
        stream.advance({'headSeq': 8, 'events': [message(7, 'saveGame'), message(8, 'saveGame')]})
        self.assertTrue(stream.caught_up)

    def test_malformed_tail_never_commits_a_page(self):
        for bad in (None, {}, message(3, 'saveGame'), message(True, 'saveGame'),
                    {'topic': '', 'seq': 2}, {'topic': 'menu', 'seq': 2, 'data': False}):
            with self.subTest(bad=bad):
                stream = EventCursor(0)
                with self.assertRaises(EventError):
                    stream.advance({'headSeq': 2, 'events': [message(1, 'dataLoaded'), bad]}, require_data=True)
                self.assertEqual((stream.position, stream.head), (0, None))

    def test_menu_open_is_not_evidence_of_a_fully_observed_stream(self):
        monitor = MainMenuEvents(0)
        monitor.observe({'headSeq': 3, 'events': [
            message(1, 'dataLoaded'), dict(seq=2, topic='menu', data=dict(name='Main Menu', opening=True))]})
        self.assertTrue(monitor.opened and monitor.loaded)
        self.assertFalse(monitor.stream.caught_up)
        with self.assertRaisesRegex(ValueError, 'world transition'):
            monitor.observe({'headSeq': 3, 'events': [message(3, 'preLoadGame')]})

    def test_no_substitute_for_native_load_success(self):
        pre, post = message(1, 'preLoadGame'), message(2, 'postLoadGame', loaded=True)
        self.assertFalse(load_complete([]))
        self.assertFalse(load_complete([pre]))
        self.assertTrue(load_complete([pre, post]))
        self.assertFalse(load_complete(list(world_changes([pre, dict(post, topic='plugin.lifecycle')]))))
        for changes in ([post], [post, pre], [pre, pre], [pre, post, post],
                        [message(1, 'newGame')], [pre, dict(post, data=dict(type='postLoadGame', loaded=True))]):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                load_complete(changes)
