"""Warm restart integration with one synthetic MO2 boot and actual admission logic."""
import copy
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import game_restart, launch_lineage, native, restart_budget, runner

if __package__:
    from . import test_launch_lineage as fixture
else:
    import test_launch_lineage as fixture


class _RestartBindingFixture:
    run_id = 'owned-run'
    profiles_location = 'D:/MO2/profiles'

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.runtime = self.directory / 'runtime.json'
        token = self.directory / 'bridge-token'
        token.write_text('test-token', encoding='ascii')
        self.wall, self.monotonic = 1000., 100.
        self.saved, self.calls = [], []
        self.mode = 'success'
        self.old_unclosed = False
        self.retain_new_loader_handle = False
        self.next_stage_frames = iter((0, 26, 27))
        self.vr = self.edition == 'vr'
        self.bridge_game = 'SkyrimVR' if self.vr else 'SkyrimSE'
        self.game_directory = 'D:/' + self.bridge_game
        self.game_exe = self.bridge_game + '.exe'
        self.loader_exe = 'sksevr_loader.exe' if self.vr else 'skse64_loader.exe'
        self.menu_event = 'dataLoaded'
        self.replacement_parent_override = None
        self.manager = copy.deepcopy(fixture.MANAGER)
        self.old_game = dict(fixture.GAME, path=self.game_directory + '/' + self.game_exe)
        self.old_loader = dict(fixture.LOADER, path=self.game_directory + '/' + self.loader_exe)
        self.new_loader = dict(self.old_loader, pid=21, birth=self.old_loader['birth'] + 200_000_000)
        self.new_game = dict(self.old_game, pid=31, birth=self.new_loader['birth'] + 100)
        self.boot = fixture.BOOT
        self.old_key, self.new_key = self.boot + ':p1', self.boot + ':p2'
        self.bridge = {
            'session': {'serverBootId': self.boot, 'instanceId': 'exact-instance',
                        'mo2Pid': self.manager['pid'], 'profilesPath': self.profiles_location,
                        'bridgeVersion': '2.3.7', 'protocolVersion': 1,
                        'capabilities': {'launchOperationEvidence': True, 'expectedTargets': [
                            'expectedServerBootId', 'expectedInstance', 'expectedProfile']}},
            'ping': {'ok': True, 'profile': 'Autotest-owned', 'game': self.bridge_game,
                     'modsPath': 'D:/MO2/mods'},
        }
        self.identities = {row['pid']: row for row in (self.manager, self.old_game, self.old_loader)}
        self.inventory_game, self.inventory_loader = self.old_game, self.old_loader
        self.state = {
            'id': self.run_id, 'configuration': {'game_edition': self.edition, 'mo2_exe': self.manager['path'],
                'game': self.game_directory, 'profiles': self.profiles_location, 'mods': 'D:/MO2/mods',
                'bridge_port': 18982, 'bridge_token': str(token), 'allow_owned_save_load': True,
                'devbench_runtime_files': [str(self.runtime)]},
            'testProfileName': 'Autotest-owned', 'owned': [{'role': 'mo2', 'identity': self.manager}],
            'launchIntents': {'game': {'at': 999.9, 'directory': self.game_directory}},
            'phase': 'start-skse', 'deadline': 1180., 'snapshots': [], 'restored': False,
        }
        self.state[self.edition + 'SkseDispatch'] = {'at': 999.9, 'outcome': 'response-observed'}
        if self.vr:
            self.state['configuration']['vr_process_custody'] = {'mode': 'fixture'}
        self.session = SimpleNamespace(
            dir=self.directory, state=self.state, lock=threading.RLock(), heartbeat_thread_id=None,
            save=self.save, log=Mock(), collect=Mock(return_value=True), phase=self.phase,
            tool=self.tool, observe_game_exit=Mock(), close_game_exit_tracker=Mock(), restore_file=Mock(),
        )
        self.session.discover = lambda: runner.Session.discover(self.session)
        self.session.own = lambda pid, role: runner.Session.own(self.session, pid, role)
        self.session.guard_shutdown = lambda: runner.Session.guard_shutdown(self.session)
        self.backend = SimpleNamespace(s=self.session, end=220., remaining=self.remaining,
                                       pause=self.advance, call=self.tool)
        self.transport = Mock(side_effect=self.request)
        self.close = Mock()
        self.terminate = Mock()
        self.patch(game_restart.time, 'time', lambda: self.wall)
        self.patch(game_restart.time, 'monotonic', lambda: self.monotonic)
        self.patch(game_restart.time, 'sleep', self.advance)
        self.patch(native, 'identity', lambda pid: copy.deepcopy(self.identities.get(pid)))
        self.patch(native, 'alive', self.alive)
        self.patch(native, 'processes', self.inventory)
        self.patch(native, 'close', self.close)
        self.patch(native, 'terminate', self.terminate)
        self.patch(runner.transport, 'request', self.transport)
        self.patch('skyrim_autotest.vr_process_custody', 'discover', lambda *_: self.inventory())

        launch_lineage.record(self.session, self.receipt(self.old_key, self.old_loader),
                              self.bridge, self.manager, native=native)
        self.identities.pop(self.old_loader['pid'])
        self.inventory_loader = None
        self.state['phase'] = 'wait-devbench'
        self.assertEqual(launch_lineage.observe(self.session, 'test-token', 110., request=self.transport,
                                                native=native), self.old_game)
        self.initial_lineage = copy.deepcopy(self.state['launchLineage'])
        self.advance(20.)
        self.state.update(phase='scenario', deadline=self.wall + 150., port=18700)
        scenario = {'steps': [{'name': 'Restart and load', 'tool': 'platform',
            'args': {'operation': 'input.perform', 'request': {'action': 'restart_game'}}}]}
        self.state.update(scenario=scenario, ownedGameRestartBudget=restart_budget.plan(scenario),
                          activeScenarioStep=restart_budget.step_identity('steps', 0, scenario['steps'][0]))
        self.calls.clear()
        self.saved.clear()

    def patch(self, owner, name, replacement):
        if isinstance(owner, str):
            patcher = patch(f'{owner}.{name}', new=replacement)
        else:
            patcher = patch.object(owner, name, new=replacement)
        patcher.start()
        self.addCleanup(patcher.stop)

    def save(self):
        self.saved.append(copy.deepcopy(self.state))

    def phase(self, name, seconds=120):
        self.state.update(phase=name, deadline=self.wall + seconds)
        self.save()

    def advance(self, seconds):
        self.wall += seconds
        self.monotonic += seconds

    def remaining(self):
        span = self.backend.end - self.monotonic
        if span <= 0:
            raise TimeoutError('Synthetic backend deadline exceeded')
        return span

    def inventory(self):
        rows = [launch_lineage.SENTINEL, {'pid': self.manager['pid'], 'parent': 1, 'name': 'ModOrganizer.exe'}]
        if self.inventory_loader is not None:
            rows.append({'pid': self.inventory_loader['pid'], 'parent': self.manager['pid'],
                         'name': self.loader_exe})
        if self.inventory_game is not None:
            parent = self.old_loader if self.inventory_game == self.old_game else self.new_loader
            parent_pid = parent['pid']
            if self.inventory_game == self.new_game and self.replacement_parent_override is not None:
                parent_pid = self.replacement_parent_override
            rows.append({'pid': self.inventory_game['pid'], 'parent': parent_pid, 'name': self.game_exe})
        return copy.deepcopy(rows)

    def alive(self, identity):
        return bool(identity and self.identities.get(identity['pid']) == identity
                    and any(row['pid'] == identity['pid'] for row in self.inventory()))

    def receipt(self, key, loader):
        return {'key': key, 'pid': loader['pid'], 'serverBootId': self.boot, 'started': True,
                'applied': True, 'processHandleOwned': True,
                'process': fixture.process(loader, role='loader', alive=True, evidence='startApplicationHandle')}

    def row(self, key, loader, game, game_alive):
        return {'key': key, 'what': 'SKSE', 'pid': loader['pid'], 'alive': False, 'exit': 0,
                'process': fixture.process(loader, role='loader', alive=False, exit_time=game['birth'] + 100,
                                           exit_code=0, evidence='startApplicationHandle'),
                'gameAlive': game_alive, 'gameChildren': [fixture.process(game, role='game', alive=game_alive,
                    exit_time=None if game_alive else game['birth'] + 700,
                    exit_code=None if game_alive else 0, parentPid=loader['pid'], evidence='parentChain')]}

    def request(self, port, route, body=None, *, token=None, timeout=12):
        self.calls.append((route, body))
        self.assertGreater(timeout, 0)
        if route == 'api/health':
            self.assertIsNone(token)
            self.assertEqual(port, 18701)
            self.assertEqual(self.state['game'], self.new_game)
            self.assertEqual(self.state['gameRestartTransition']['launchLineage']['status'], 'admitted')
            self.assertIn({'role': 'game', 'identity': self.new_game}, self.state['owned'])
            return {'ok': True, 'pid': self.new_game['pid'], 'port': port, 'exe': self.game_exe, 'vr': self.vr,
                    'frame': next(self.next_stage_frames)}
        if route == 'api/events?since=0' and not self.vr:
            self.assertIsNone(token)
            self.assertEqual(port, 18701)
            self.assertEqual(self.state['game'], self.new_game)
            self.assertEqual(self.state['gameRestartTransition']['launchLineage']['status'], 'admitted')
            return {'headSeq': 2, 'events': [
                {'seq': 1, 'topic': 'lifecycle', 'data': {'event': self.menu_event}},
                {'seq': 2, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': True}},
            ]}
        self.assertEqual(token, 'test-token')
        self.assertEqual(port, 18982)
        if route in ('session', 'ping'):
            return copy.deepcopy(self.bridge[route])
        if route == 'procs':
            old = self.row(self.old_key, self.old_loader, self.old_game,
                           self.inventory_game == self.old_game or self.old_unclosed)
            rows = [old]
            if self.inventory_game == self.new_game and (self.mode != 'readback-at-cleanup' or
                                                        self.state['phase'] == 'stop-and-restore'):
                replacement = self.row(self.new_key, self.new_loader, self.new_game, True)
                replacement.update(self.operation)
                if self.mode == 'late-child':
                    replacement['process']['exitTime'] = self.new_game['birth'] - 1
                rows.append(replacement)
            return {'serverBootId': self.boot, 'running': 0, 'procs': rows}
        if route == 'operations?id=' + self.boot + '%3A' + 'a' * 32:
            return {'route': '/run', 'id': self.operation['operationRecordId'], 'serverBootId': self.boot,
                    'callerRunId': self.operation['callerRunId'], 'operationId': self.operation['operationId'],
                    'terminal': True, 'state': 'succeeded', 'httpStatus': 200,
                    'result': self.launch_reply, 'launch': dict(self.row(self.new_key, self.new_loader, self.new_game, True), **self.operation)}
        if route == 'run':
            self.assertEqual(self.saved[-1]['gameRestartTransition']['skseDispatch']['outcome'], 'unknown')
            self.assertEqual(self.saved[-1]['gameRestartTransition']['skseDispatch']['ordinal'], 1)
            self.assertIsNone(self.inventory_game)
            self.assertIsNone(self.inventory_loader)
            self.operation = {field: body[field] for field in ('callerRunId', 'operationId')}
            self.operation['operationRecordId'] = self.boot + ':' + 'a' * 32
            if self.mode == 'lost':
                raise TimeoutError('Lost registered SKSE reply')
            self.advance(1.)
            self.runtime.write_text('{"port":18701}', encoding='ascii')
            os.utime(self.runtime, (self.wall - .5, self.wall - .5))
            self.inventory_game = self.new_game
            self.identities[self.new_game['pid']] = self.new_game
            if self.retain_new_loader_handle:
                self.identities[self.new_loader['pid']] = self.new_loader
            key = self.old_key if self.mode == 'reused-key' else self.new_key
            self.launch_reply = dict(self.receipt(key, self.new_loader), binary='SKSE', op='run', **self.operation)
            if self.mode in ('lost-after-start', 'readback-at-cleanup'):
                raise TimeoutError('Confirmed replacement launch reply lost in transport')
            return self.launch_reply
        raise AssertionError(route)

    def tool(self, name, args, **kwargs):
        self.calls.append((name, args))
        if (name, args) == ('console', {'action': 'exec', 'command': 'qqq'}):
            self.inventory_game = None
            return {}
        if (name, args) == ('inspect', {'kind': 'state'}):
            self.assertTrue(self.vr, 'Ordinary DevBench tasks cannot be required at the SE Main Menu')
            self.assertEqual(self.state['game'], self.new_game)
            self.assertEqual(self.state['port'], 18701)
            return {}
        raise AssertionError(name)

    def launches(self):
        return [body for route, body in self.calls if route == 'run']

    def test_lost_reply_reconciles_only_the_current_replacement(self):
        self.mode = 'lost-after-start'
        game_restart.start(self.backend)
        self.assertEqual(len(self.launches()), 1)
        transition = self.state['gameRestartTransition']
        self.assertEqual(transition['skseDispatch']['outcome'], 'operation-readback')
        self.assertEqual(transition['launchLineage']['previousLaunchKey'], self.old_key)
        self.assertEqual(transition['launchLineage']['key'], self.new_key)
        self.assertEqual(self.state['launchLineage']['key'], self.old_key)

    def test_cleanup_can_reconcile_an_abandoned_replacement_without_resuming_gameplay(self):
        self.mode = 'readback-at-cleanup'
        with self.assertRaisesRegex(TimeoutError, 'lost in transport'):
            game_restart.start(self.backend)
        self.state.pop('activeScenarioStep')
        with patch.object(native, 'close', side_effect=RuntimeError('Native close boundary')) as close:
            with self.assertRaisesRegex(RuntimeError, 'Native close boundary'):
                runner.Session._cleanup(self.session)
        close.assert_called_once_with(self.new_game)
        self.assertEqual(len(self.launches()), 1)
        self.assertNotIn('api/health', [route for route, _ in self.calls])
        transition = self.state['gameRestartTransition']
        self.assertEqual(transition['stage'], 'launching')
        self.assertEqual(self.state['launchReadbackRecovery']['outcome'], 'live-process-bound')

    def test_restart_admits_exact_new_game_before_contacting_devbench(self):
        # The Bridge still owns the signaled loader object. Its exact identity
        # can remain queryable while Toolhelp lists only the game.
        self.retain_new_loader_handle = True
        game_restart.start(self.backend)
        self.assertEqual(self.state['launchLineage'], self.initial_lineage)
        transition = self.state['gameRestartTransition']
        self.assertEqual(transition['stage'], 'loading')
        self.assertEqual(transition['afterGame'], self.new_game)
        self.assertEqual(transition['launchLineage']['key'], self.new_key)
        self.assertEqual(transition['launchLineage']['certificate']['proof']['game'], self.new_game)
        self.assertEqual(transition['devbenchStartup']['healthSamples'][1]['frame'], 26)
        self.assertEqual(native.identity(self.old_game['pid']), self.old_game)
        self.assertFalse(native.alive(self.old_game))
        self.assertEqual(self.state['gameRestartHistory'][-1]['launchLineage'], transition['launchLineage'])
        self.assertFalse(transition['completed'])
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual({k: self.launches()[0][k] for k in
                          ('expectedServerBootId', 'expectedInstance', 'expectedProfile')},
                         {'expectedServerBootId': self.boot, 'expectedInstance': 'exact-instance',
                          'expectedProfile': 'Autotest-owned'})
        self.assertEqual([route for route, _ in self.calls].count('console'), 1)
        self.close.assert_not_called()
        self.terminate.assert_not_called()

    def test_changed_bridge_boot_is_refused_before_game_exit(self):
        self.bridge['session']['serverBootId'] = 'new-boot'
        with self.assertRaises((ValueError, RuntimeError)):
            game_restart.start(self.backend)
        self.assertEqual(self.state['game'], self.old_game)
        self.assertNotIn('console', (route for route, _ in self.calls))
        self.assertEqual(self.launches(), [])
        self.close.assert_not_called()
        self.terminate.assert_not_called()

    def test_changed_bridge_during_evidence_collection_is_refused_before_game_exit(self):
        def changed_profile(**kwargs):
            self.bridge['ping']['profile'] = 'foreign-profile'
            return True
        self.session.collect.side_effect = changed_profile
        with self.assertRaises((ValueError, RuntimeError)):
            game_restart.start(self.backend)
        self.session.collect.assert_called_once_with(segment='before-restart-1')
        self.assertEqual(self.state['game'], self.old_game)
        self.assertNotIn('console', (route for route, _ in self.calls))
        self.assertEqual(self.launches(), [])

    def test_callback_profile_change_is_refused_before_replacement_dispatch(self):
        def callback():
            self.bridge['ping']['profile'] = 'foreign-profile'
        with self.assertRaises((ValueError, RuntimeError)):
            game_restart.start(self.backend, before_launch=callback)
        self.assertEqual([route for route, _ in self.calls].count('console'), 1)
        self.assertEqual(self.launches(), [])
        self.assertIsNone(self.inventory_game)

    def test_old_retained_game_unclosed_blocks_replacement_even_with_empty_native_inventory(self):
        self.old_unclosed = True
        with self.assertRaises((ValueError, RuntimeError, TimeoutError)):
            game_restart.start(self.backend)
        self.assertEqual([route for route, _ in self.calls].count('console'), 1)
        self.assertEqual(self.launches(), [])
        self.assertIsNone(self.inventory_game)

    def test_lost_replacement_reply_defers_cleanup_and_cannot_be_replayed(self):
        self.mode = 'lost'
        with self.assertRaises((TimeoutError, RuntimeError)):
            game_restart.start(self.backend)
        transition = self.state['gameRestartTransition']
        self.assertEqual(transition['skseDispatch']['outcome'], 'unknown')
        self.assertEqual(transition['skseDispatch']['ordinal'], 1)
        self.assertIsNone(self.inventory_game)
        with patch('skyrim_autotest.photography.cleanup') as photography:
            with self.assertRaises(RuntimeError):
                runner.Session._cleanup(self.session)
        self.assertFalse(self.state['restored'])
        photography.assert_not_called()
        self.session.restore_file.assert_not_called()
        self.close.assert_not_called()
        self.terminate.assert_not_called()
        with self.assertRaises((ValueError, RuntimeError)):
            game_restart.start(self.backend)
        self.assertEqual(len(self.launches()), 1)
        self.assertNotIn('api/health', (route for route, _ in self.calls))
        self.inventory_game = self.new_game
        self.identities[self.new_game['pid']] = self.new_game
        self.session.discover()
        self.assertNotIn({'role': 'game', 'identity': self.new_game}, self.state['owned'])

    def test_child_born_after_loader_exit_is_refused_before_health_and_cleanup_preserves_it(self):
        self.mode = 'late-child'
        with self.assertRaisesRegex(launch_lineage.Refused, 'outside the retained loader lifetime'):
            game_restart.start(self.backend)
        record = self.state['gameRestartTransition']['launchLineage']
        self.assertEqual(record['status'], 'recorded')
        self.assertNotIn('game', self.state)
        self.assertNotIn({'role': 'game', 'identity': self.new_game}, self.state['owned'])
        self.assertNotIn('api/health', (route for route, _ in self.calls))
        with self.assertRaisesRegex(RuntimeError, 'lacks an exact live or closed child proof'):
            runner.Session._cleanup(self.session)
        self.assertTrue(self.state['startupRecoveryUncertainty']['processBindingPending'])
        self.close.assert_not_called()
        self.terminate.assert_not_called()
        self.session.restore_file.assert_not_called()

    def test_prior_slot_receipt_cannot_admit_a_replacement_or_release_recovery(self):
        self.mode = 'reused-key'
        with self.assertRaises(launch_lineage.Refused):
            game_restart.start(self.backend)
        self.assertEqual(len(self.launches()), 1)
        self.assertEqual(self.state['launchLineage'], self.initial_lineage)
        self.assertNotIn('launchLineage', self.state['gameRestartTransition'])
        self.assertNotIn('api/health', (route for route, _ in self.calls))
        with self.assertRaises(RuntimeError):
            runner.Session._cleanup(self.session)
        self.assertEqual(self.state['startupRecoveryUncertainty']['restartOrdinal'], 1)
        self.assertFalse(self.state['restored'])
        self.close.assert_not_called()
        self.terminate.assert_not_called()
        self.session.restore_file.assert_not_called()


class VRRestartBindingTests(_RestartBindingFixture, unittest.TestCase):
    edition = 'vr'

    def test_unavailable_vfs_capability_cannot_stop_the_current_game(self):
        relative = 'SKSE/Plugins/DevBench.dll'
        overwrite = 'D:/MO2/overwrite'
        pin = 'f' * 64
        self.state['configuration'].update(overwrite=overwrite,
            staged_plugins=[{'destination': relative, 'sha256': pin}])
        self.state['stagedPlugins'] = [{'destination': overwrite + '/' + relative, 'sha256': pin}]
        with self.assertRaisesRegex(ValueError, 'does not advertise VFS batch verification'):
            game_restart.start(self.backend)
        self.assertEqual(self.state['game'], self.old_game)
        self.assertTrue(self.alive(self.old_game))
        self.assertNotIn('gameRestartTransition', self.state)
        self.assertNotIn('console', (route for route, _ in self.calls))
        self.assertEqual(self.launches(), [])


class SERestartBindingTests(_RestartBindingFixture, unittest.TestCase):
    edition = 'se'

    def test_native_se_main_menu_precedes_the_gamesave_load_without_an_ordinary_task(self):
        game_restart.start(self.backend)
        routes = [route for route, _ in self.calls]
        self.assertLess(routes.index('api/health'), routes.index('api/events?since=0'))
        self.assertNotIn('inspect', routes)
        self.assertEqual(self.state['seStartupAdmission']['game'], self.new_game)
        self.assertEqual(self.state['seStartupAdmission']['cursor'], 2)
        self.assertEqual(self.state['gameRestartTransition']['stage'], 'loading')
        self.assertFalse(self.state['gameRestartTransition']['completed'])
        self.assertFalse(self.state.get('gameplayBootstrap', {}).get('completed', False))

    def test_se_provider_without_launch_capability_cannot_quit_or_dispatch(self):
        self.bridge['session']['capabilities'].pop('launchOperationEvidence')
        with self.assertRaises((ValueError, RuntimeError)):
            game_restart.start(self.backend)
        self.assertEqual(self.state['game'], self.old_game)
        self.assertNotIn('console', (route for route, _ in self.calls))
        self.assertEqual(self.launches(), [])

    def test_se_world_event_before_main_menu_is_not_load_authority(self):
        self.menu_event = 'preLoadGame'
        with self.assertRaisesRegex(runner.Blocked, 'Unexpected world transition'):
            game_restart.start(self.backend)
        self.assertEqual(self.state['game'], self.new_game)
        self.assertNotIn('seStartupAdmission', self.state)
        self.assertFalse(self.state['gameRestartTransition']['completed'])
        self.assertNotIn('inspect', (route for route, _ in self.calls))

    def test_se_replacement_native_parent_must_agree_with_retained_proof(self):
        self.replacement_parent_override = self.manager['pid']
        with self.assertRaises(launch_lineage.Refused):
            game_restart.start(self.backend)
        self.assertEqual(len(self.launches()), 1)
        self.assertNotIn('game', self.state)
        self.assertNotIn('api/health', (route for route, _ in self.calls))
        self.assertNotIn({'role': 'game', 'identity': self.new_game}, self.state['owned'])


if __name__ == '__main__':
    unittest.main()
