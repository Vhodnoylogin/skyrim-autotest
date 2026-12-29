import sys
import unittest

from skyrim_autotest import game_restart, game_shutdown, menu_shutdown, numeric


class NumericTests(unittest.TestCase):
    def test_exact_numeric_domain_without_coercion(self):
        for item in (0, 1.5, -2, sys.float_info.max, -sys.float_info.max, 10**308):
            self.assertTrue(numeric.finite(item))
        for item in (True, False, '1', None, float('nan'), float('inf'), -float('inf'),
                     10**400, -(10**400), int(sys.float_info.max) + 1):
            with self.subTest(value=item):
                self.assertFalse(numeric.finite(item))
                self.assertFalse(numeric.positive_within(item, 30))
                self.assertFalse(numeric.bounded_window(0, item, 30))
                self.assertFalse(numeric.bounded_window(item, 2, 30))

    def test_grace_rejects_invalid_input_before_sending_any_command(self):
        for module, limit in ((game_shutdown, 30), (menu_shutdown, 60)):
            for seconds in (False, True, '1', 0, -1, limit + 0.1, 10**512, float('nan')):
                with self.subTest(module=module.__name__, seconds=seconds), self.assertRaises(ValueError):
                    module.request_and_wait(None, seconds)
            self.assertTrue(numeric.positive_within(limit, limit))
            self.assertTrue(numeric.bounded_window(10.5, 10.5 + limit, limit))
            self.assertFalse(numeric.bounded_window(10, 10, limit))
            self.assertFalse(numeric.bounded_window(10, 11 + limit, limit))

    def test_recovery_cannot_use_invalid_or_expired_restart_window(self):
        game = {'pid': 42}
        window = dict(completed=False, stage='loading', beforeGame=game, startedAt=1, expiresAt=181)
        state = dict(gameRestartTransition=window, configuration=dict(allow_owned_save_load=True),
                     owned=[dict(role='game', identity=game)])
        self.assertTrue(game_restart.expected_restart(state, 1))
        for now in (0, 181, True, '1', 10**450):
            self.assertFalse(game_restart.expected_restart(state, now))
        for end in (182, 1, 10**450):
            window['expiresAt'] = end
            self.assertFalse(game_restart.expected_restart(state, 1))
        state['gameRestartTransition'] = None
        self.assertFalse(game_restart.expected_restart(state, 1))
