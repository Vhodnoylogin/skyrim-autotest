import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import fixture_anchor, menu_crosshair, qualification_run, se_standard_shutdown as shutdown


GAME = {'pid': 41, 'birth': 1000321, 'path': r'C:\owned\SkyrimSE.exe'}
WORLD = {'game': GAME, 'worldGeneration': 2, 'runId': '20261204-010203-abcdef', 'port': 8920}
MASTER = '0x0402A1B9'
INCARNATION = {'runtimeHandle': 1048576, 'sessionId': 'observer', 'loadGeneration': 2}
ADMISSION = {'session': 'camera', 'epoch': 3}


def view(sequence):
    return {'pov': 'first', 'stateId': 0, 'yaw': 1.5707963267948966, 'pitch': 0,
            'playerHandle': INCARNATION['runtimeHandle'], 'playerPosition': fixture_anchor.POSITION,
            'projectionSample': dict(ADMISSION, game=GAME, worldGeneration=2, sequence=sequence,
                                     clock=sequence * 300_000_000, clockId='steady_clock')}


class StandardSeShutdownTests(unittest.TestCase):
    def test_existing_scenarios_do_not_select_the_stock_menu_route(self):
        for edition, timed in [('se', False), ('se', True), ('vr', True)]:
            state = {'configuration': {'game_edition': edition, 'se_shutdown': 'main-menu-v1'},
                     'scenario': qualification_run.packaged_scenario(edition, timed=timed)}
            self.assertFalse(shutdown.selected(state))

    def test_attempted_anchor_dispatch_is_never_replayed_after_lost_ack(self):
        session = Mock()
        session.state = {**WORLD, 'id': WORLD['runId'], 'ownedWorldGeneration': 2,
                         'qualificationProfileInputs': {'verified': True}, 'dispatchInputs': {'verified': True},
                         'ownedLoadTransition': {'ordinal': 1}, 'activeScenarioStep': {'index': 30}}
        backend = SimpleNamespace(s=session, end=100)
        marker = dict(INCARNATION, runtimeHandle=1100941)
        with (patch.object(shutdown, 'selected', return_value=True),
              patch.object(shutdown, '_admit', return_value=({'preparationId': 'basis'}, MASTER,
                            INCARNATION, marker, Mock(admission=ADMISSION), view(1))),
              patch.object(shutdown, '_guard'),
              patch.object(shutdown, '_incarnations', return_value=(INCARNATION, marker)),
              patch.object(shutdown, '_native_call', side_effect=TimeoutError('lost native completion')) as invoke):
            with self.assertRaisesRegex(TimeoutError, 'lost native completion'):
                shutdown.prepare(backend)
            with self.assertRaisesRegex(ValueError, 'never replays'):
                shutdown.prepare(backend)
        receipt = session.state[shutdown.KEY]
        self.assertTrue(receipt['dispatchAttempted'])
        self.assertFalse(receipt['dispatchReturned'])
        self.assertEqual(receipt['status'], 'uncertain')
        invoke.assert_called_once()

    def test_interactive_anchor_needs_original_world_and_completed_movement(self):
        marker = dict(INCARNATION, runtimeHandle=1100941)
        config = dict(game_edition='se', se_shutdown=shutdown.POLICY, se_new_game_ui=True,
                      se_fixture_anchor=fixture_anchor.RECIPE, interactive_session={'seMoveHold': True})
        target = dict(fixture_anchor.TARGET, reference=MASTER, position=fixture_anchor.TARGET_POSITION, incarnation=marker)
        anchor = dict(recipe=fixture_anchor.RECIPE, status='prepared', runId=WORLD['runId'], game=GAME,
                      worldGeneration=2, position=fixture_anchor.POSITION, headingDegrees=fixture_anchor.HEADING,
                      offsetGameUnits=fixture_anchor.OFFSET, steps=dict(MoveTo='returned', SetAngle='returned'),
                      playerIncarnation=INCARNATION, target=target)
        state = dict(configuration=config, fixtureAnchor=anchor, interactiveSession=dict(ready=False, reason='owner-finished'),
                     initialWorldTransition=dict(completed=True, afterGame=GAME, worldGeneration=2),
                     seMotionAttempts={'a': dict(status='completed')})
        backend = Mock()
        backend.s.state = state
        backend.resolve.return_value = MASTER
        handle = INCARNATION['runtimeHandle']
        with patch.object(shutdown, '_incarnations', return_value=(INCARNATION, marker)):
            self.assertEqual(shutdown.interactive_marker(backend, WORLD, handle), MASTER)
            with self.assertRaisesRegex(ValueError, 'original player'):
                shutdown.interactive_marker(backend, WORLD, handle + 1)
            for override in [dict(ownedLoadTransition={'ordinal': 1}), dict(ownerSceneHandoff=True),
                             dict(interactiveSession={'ready': True}), dict(seMotionAttempts={}),
                             dict(seMotionAttempts={'a': dict(status='uncertain')})]:
                with self.subTest(override=override), patch.dict(state, override):
                    self.assertIsNone(shutdown.interactive_marker(backend, WORLD, handle))

    def test_interactive_exit_verifies_camera_before_and_after_one_move(self):
        start = dict(view(1), position=[0, 0, 0], playerPosition=[-2610, 1536, 6976])
        for changed in (False, True):
            release = Mock(world=WORLD, receipt={})
            current = dict(start, playerHandle=1) if changed else start
            release._view.side_effect = [current, view(2)]
            release.mutate.return_value = dict(called=True, returnedType='none', returned=None)
            with (self.subTest(changed=changed), patch.object(fixture_anchor, '_qualify'),
                  patch.object(menu_crosshair, '_require_neutral_keyboard'),
                  patch.object(shutdown, 'interactive_marker', return_value=MASTER)):
                if changed:
                    with self.assertRaisesRegex(ValueError, 'changed'):
                        menu_crosshair.NativeRelease._return_from_hold(release, start)
                    release.mutate.assert_not_called()
                else:
                    self.assertTrue(menu_crosshair.NativeRelease._return_from_hold(release, start))
                    release.mutate.assert_called_once()
                    self.assertEqual(release.mutate.call_args.args[2]['function'], 'MoveTo')
                    self.assertEqual(release.receipt['interactiveReturn']['marker'], MASTER)

    def cache(self):
        anchor = {'world': WORLD, 'playerIncarnation': INCARNATION, 'completedMonotonic': 3,
                  'cameraAdmission': ADMISSION, 'samples': [view(1)]}
        receipt = {'released': True, 'route': 'native-projected-camera-axis', 'world': WORLD,
                   'cellId': int(fixture_anchor.CELL, 16), 'cameraAdmission': ADMISSION,
                   'samples': [{'value': shutdown._EMPTY, 'beforeCamera': view(i), 'afterCamera': view(i+1),
                                'observedMonotonic': 4.0 + i} for i in (2, 4, 6)]}
        return {'crosshairRelease': receipt, 'deadlineMonotonic': 20}, anchor

    def test_third_null_requires_an_independent_original_camera_sample(self):
        record, anchor = self.cache()
        self.assertEqual(len(shutdown._cache_samples(record, anchor)), 3)
        samples = record['crosshairRelease']['samples']
        samples[2]['beforeCamera'] = copy.deepcopy(samples[1]['beforeCamera'])
        with self.assertRaisesRegex(ValueError, 'replay'):
            shutdown._cache_samples(record, anchor)

    def test_nonempty_final_crosshair_prevents_menu_return(self):
        record, anchor = self.cache()
        record['crosshairRelease']['samples'][-1]['value'] = {
            'called': True, 'returnedType': 'objectreference', 'returned': {'formId': '0xFF000888'}}
        with self.assertRaisesRegex(ValueError, 'three empty'):
            shutdown._cache_samples(record, anchor)

    def test_fresh_menu_events_require_exact_world_and_contiguous_source_cursor(self):
        record = {'cursorBeforeMainMenu': 42, 'mainMenuCursor': 44, 'mainMenuOpenedObserved': True}
        event = {'kind': 'se-standard-exit-lifecycle', 'world': WORLD, 'cursorBefore': 42, 'headSeq': 44,
                 'events': [{'seq': 43, 'topic': 'menu', 'data': {'name': 'Loading Menu', 'opening': False}},
                            {'seq': 44, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': True}}]}
        self.assertEqual(shutdown._menu_lifecycle([(8, event)], record, WORLD, 5, 10), [8])
        for key in ('world', 'cursorBefore', 'headSeq', 'events'):
            with self.subTest(key=key):
                corrupt = copy.deepcopy(event)
                other = {'world': {**WORLD, 'worldGeneration': 3}, 'cursorBefore': 41,
                         'headSeq': 45, 'events': [event['events'][1]]}
                corrupt[key] = other[key]
                with self.assertRaisesRegex(ValueError, 'ownership|gap|newly observed'):
                    shutdown._menu_lifecycle([(8, corrupt)], record, WORLD, 5, 10)


if __name__ == '__main__':
    unittest.main()
