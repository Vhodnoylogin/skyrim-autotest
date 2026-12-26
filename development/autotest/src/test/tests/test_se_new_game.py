"""Explicit platform-owned SE initialization without changing subject fixtures."""
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import bootstrap, config, editions, runner
from skyrim_autotest.initial_world import InitialWorld, completed_transition
import tests.test_initial_world as fixtures


class SENewGameTests(unittest.TestCase):
    def test_policy_is_explicit_boolean_se_only_and_does_not_replace_pinned_save(self):
        value = config.template('se')
        for key in config.REQUIRED - {'openvr_paths'}: value[key] = 'C:/Fixture/'+key
        for selected in (1, 'true', None):
            with self.subTest(selected=selected), self.assertRaises(config.ConfigurationError):
                config.configure(dict(value, se_new_game_ui=selected))
        with self.assertRaises(config.ConfigurationError):
            config.configure(dict(value, game_edition='vr', openvr_paths='C:/VR', se_new_game_ui=True))
        before = config.P.snapshot(); self.addCleanup(lambda: setattr(config.P, 'value', before))
        self.assertTrue(config.configure(dict(value, se_new_game_ui=True))['se_new_game_ui'])
        editions.validate_scenario(dict(value, se_new_game_ui=True), {'cell': 'QASmoke'}, 'none', 'devbench')
        new_game = {'startMode': 'new-game'}
        editions.validate_initial_world(new_game)
        editions.validate_scenario(dict(value, se_new_game_ui=True), new_game, 'none', 'devbench')
        with self.assertRaisesRegex(ValueError, 'fixture anchor'):
            editions.validate_scenario(dict(value, se_new_game_ui=True, se_fixture_anchor='qasmoke-west-navmesh-v1'),
                                       new_game, 'none', 'devbench')
        for scenario in ({}, {'cell': 'QASmoke', 'fixture': {'saveStem': 'pinned'}}):
            with self.assertRaises(ValueError):
                editions.validate_scenario(dict(value, se_new_game_ui=True), scenario, 'none', 'devbench')
        for scenario in (new_game, dict(new_game, cell='QASmoke')):
            with self.assertRaises(ValueError):
                editions.validate_scenario(value, scenario, 'none', 'devbench')

    def test_platform_policy_runs_real_new_game_path_before_original_cell(self):
        session = fixtures.Session()
        session.state['configuration'] = {'game_edition': 'se', 'se_new_game_ui': True}
        scenario = {'cell': 'QASmoke'}
        with patch.object(bootstrap, 'prepare_startup_screen'), \
             patch.object(bootstrap, 'start_new_game') as start, \
             patch.object(bootstrap, 'wait_gameplay_ready', return_value=(fixtures.SCENE, fixtures.MENUS)), \
             patch.object(bootstrap.startup_world, 'guard_fixture_modal', return_value=False), \
             patch.object(bootstrap.startup_world, 'wait_test_cell', return_value=fixtures.SCENE), \
             patch('skyrim_autotest.initial_world.InitialWorld') as initial:
            initial.return_value.read.return_value = ['newGame']
            bootstrap.prepare_gameplay(session, scenario)
        start.assert_called_once_with(session, 'QASmoke')
        session.wait_task_queue.assert_called_once_with()
        self.assertEqual(initial.call_args.args[1], 'new-game')
        self.assertEqual(scenario, {'cell': 'QASmoke'})
        self.assertEqual(session.state['gameplayBootstrap']['startupSelection'], 'platform')
        self.assertEqual(session.state['gameplayBootstrap']['startMode'], 'new-game')
        self.assertFalse(any(c.args[0] in ('game', 'console') for c in session.tool.call_args_list))

    def test_se_requires_native_new_game_even_if_menu_and_world_are_present(self):
        for native_new_game in (False, True):
            with self.subTest(native_new_game=native_new_game):
                session = fixtures.Session()
                session.state['configuration'] = {'game_edition': 'se', 'se_new_game_ui': True}
                events = [dict(seq=11, topic='menu', data=dict(name='Main Menu', opening=False)),
                          dict(seq=12, topic='menu', data=dict(name='Loading Menu', opening=True))]
                if native_new_game: events.append(fixtures.event(13, 'newGame'))
                events.append(dict(seq=13+int(native_new_game), topic='scene.cellLoaded', data=dict(cell='QASmoke')))
                session.state['newGameStarted'] = dict(events=events, saveLoaded=False,
                    consoleBootstrap=False, initialScene=fixtures.SCENE)
                initial = InitialWorld(session, 'new-game')
                with patch.object(runner.transport, 'request', return_value=dict(headSeq=events[-1]['seq'], events=events)):
                    if native_new_game:
                        initial.complete(fixtures.SCENE, fixtures.MENUS)
                        self.assertTrue(initial.record['completed'])
                    else:
                        with self.assertRaisesRegex(ValueError, 'actual unique native newGame'):
                            initial.complete(fixtures.SCENE, fixtures.MENUS)
                        self.assertFalse(initial.record['completed'])

    def test_cellless_se_new_game_retains_the_observed_world_and_requires_native_lifecycle(self):
        scenario = {'startMode': 'new-game'}
        scene = {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan', 'formId': '0x01000800'}}
        for native_new_game in (False, True):
            with self.subTest(native_new_game=native_new_game):
                session = fixtures.Session()
                session.state.update(configuration={'game_edition': 'se', 'se_new_game_ui': True},
                                     gameEdition='se', scenario=scenario,
                                     game=dict(session.state['game'], path='SkyrimSE.exe'))
                events = [dict(seq=11, topic='menu', data=dict(name='Main Menu', opening=False)),
                          dict(seq=12, topic='menu', data=dict(name='Loading Menu', opening=True))]
                if native_new_game:
                    events.append(fixtures.event(13, 'newGame'))
                events.append(dict(seq=events[-1]['seq'] + 1, topic='scene.cellLoaded',
                                   data={'cell': scene['cell']['editorId']}))

                def start(session, cell):
                    self.assertIsNone(cell)
                    session.state['newGameStarted'] = dict(events=events, saveLoaded=False,
                                                           consoleBootstrap=False, initialScene=scene)

                with patch.object(bootstrap, 'start_new_game', side_effect=start), \
                     patch.object(bootstrap, 'wait_gameplay_ready', return_value=(scene, fixtures.MENUS)) as ready, \
                     patch.object(bootstrap.startup_world, 'guard_fixture_modal', return_value=False), \
                     patch.object(bootstrap.startup_world, 'wait_test_cell') as transfer, \
                     patch.object(runner.transport, 'request', side_effect=[dict(headSeq=events[-1]['seq'], events=events),
                                                                 dict(headSeq=events[-1]['seq'], events=[])]):
                    if native_new_game:
                        bootstrap.prepare_gameplay(session, scenario)
                        _, observed = completed_transition(session.state)
                        self.assertEqual(observed['scene'], scene)
                        self.assertIsNone(session.state['gameplayBootstrap']['cell'])
                        self.assertEqual([call.args[1:3] for call in ready.call_args_list],
                                         [(None, True), (None, False)])
                    else:
                        with self.assertRaisesRegex(AssertionError, 'actual native newGame lifecycle'):
                            bootstrap.prepare_gameplay(session, scenario)
                        with self.assertRaisesRegex(ValueError, 'unavailable or invalidated'):
                            completed_transition(session.state)
                transfer.assert_not_called()
                self.assertFalse(any(call.args[0] in ('game', 'console') for call in session.tool.call_args_list))


if __name__ == '__main__': unittest.main()
