"""An observation may never take focus from the user or outlive its process."""
import unittest
from unittest.mock import MagicMock, patch

from skyrim_autotest import native


class FocusTests(unittest.TestCase):
    def setUp(self):
        self.game = {'pid': 42, 'birth': 123, 'path': 'owned.exe'}
        self.ui = self.enterContext(patch.object(native, 'U', MagicMock()))
        self.alive = self.enterContext(patch.object(native, 'alive', return_value=True))

        def owner(hwnd, out):
            out._obj.value = 42 if hwnd == 100 else 99
            return 20 if hwnd == 100 else 900

        self.ui.GetWindowThreadProcessId.side_effect = owner
        self.ui.IsWindowVisible.return_value = True
        self.ui.GetForegroundWindow.return_value = 200
        self.ui.EnumWindows.side_effect = lambda callback, _: callback(100, 0)

    def tearDown(self):
        self.ui.ShowWindowAsync.assert_not_called()
        self.ui.SetForegroundWindow.assert_not_called()
        self.ui.AttachThreadInput.assert_not_called()

    def test_foreign_foreground_by_default(self):
        observed = native.focus_owned(self.game)
        self.assertFalse(observed['focused'])
        self.assertFalse(observed['requested'])
        self.assertEqual(observed['foreground']['pid'], 99)
        self.ui.GetForegroundWindow.assert_called_once()

    def test_focused_visible_game(self):
        self.ui.GetForegroundWindow.return_value = 100
        self.assertTrue(native.focus_owned(self.game, activate=False)['focused'])

    def test_hidden_window_is_not_foreground_evidence(self):
        self.ui.IsWindowVisible.return_value = False
        self.ui.GetForegroundWindow.return_value = 100
        self.assertFalse(native.focus_owned(self.game)['focused'])

    def test_identity_change_invalidates_observation(self):
        self.alive.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'identity changed'):
            native.focus_owned(self.game)

    def test_reused_window_is_rejected(self):
        self.ui.IsWindowVisible.side_effect = [True, False]
        with self.assertRaisesRegex(RuntimeError, 'identity changed'):
            native.focus_owned(self.game)

    def test_request_for_activation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'activation'):
            native.focus_owned(self.game, activate=True)
