"""Local return gesture and original-world admission checks."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import owner_return as r, owner_scene

UP = (False,) * 3
DOWN = (True,) * 3


class ReturnTests(unittest.TestCase):
    def test_requires_fresh_complete_press_hold_and_release(self):
        for events in (
            [(0, DOWN), (.4, DOWN), (.8, DOWN), (.9, UP)],
            [(0, UP), (.1, DOWN), (.2, UP)],
            [(0, UP), (.1, DOWN), (1, DOWN), (1.1, UP)],
            [(0, UP), (.1, DOWN), (.4, DOWN), (.5, UP), (.8, DOWN), (.9, UP)],
            [(0, UP)] + [(x / 10, DOWN) for x in range(1, 55)] + [(5.5, UP)],
        ):
            g = r.ReturnGesture()
            self.assertFalse(any(g._released(*event) for event in events))
        g = r.ReturnGesture()
        self.assertEqual([g._released(k / 4, v) for k, v in enumerate([UP, DOWN, DOWN, DOWN, DOWN, UP])],
                         [False] * 5 + [True])

    def test_invalid_hotkey(self):
        for value in (None, 'f10', True, 1):
            with self.assertRaises(ValueError):
                owner_scene.policy({'returnHotkey': value})

    def attempt(self, *, scope='se-player', changed=False, cell=55, focus=True, held=False, uncertain=False):
        world = dict(runId='run', game={'pid': 8}, port=8920, worldGeneration=1)
        hand = dict(world, edition='se' if scope == 'se-player' else 'vr', cell=55,
                    actionId='handoff', automationInputPaused=True, controlScope=scope)
        session = SimpleNamespace(state={'ownerSceneHandoff': hand}, save=Mock(), log=Mock())
        meta = dict(mutationsPaused=uncertain)
        g = r.ReturnGesture()
        neutral = Mock(return_value=(scope, {}))
        if held:
            neutral.side_effect = ValueError('not neutral')
        with (patch.object(g, '_released', return_value=True), patch.object(r, '_keys', return_value=UP),
              patch.object(r, '_focused', side_effect=[True, focus]),
              patch.object(r, 'owned_world', side_effect=[world, dict(world, worldGeneration=1 + changed)]),
              patch.object(owner_scene, '_scene', return_value=({}, cell)),
              patch.object(owner_scene, '_neutral_input', neutral),
              patch.object(r, '_sequence', return_value=99)):
            g.poll(session, None, meta, r.time.monotonic() + 20)
        self.assertEqual(session.save.called, 'ownerReturn' in meta)
        return meta.get('ownerReturn')

    def test_fail_closed_and_virtual_controls(self):
        for options in [dict(changed=True), dict(cell=44), dict(focus=False), dict(held=True),
                        dict(uncertain=True), dict(scope=owner_scene.HARDWARE_SCOPE)]:
            with self.subTest(**options):
                self.assertIsNone(self.attempt(**options))
        for scope in ('se-player', 'vr-virtual-input-neutral'):
            self.assertEqual(self.attempt(scope=scope)['throughSequence'], 99)
