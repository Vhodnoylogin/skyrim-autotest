"""Process-exit snapshot races and guardian handoff; no game is launched."""
from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import native, runner, runner_monitor


class ShutdownBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = {'pid': 42, 'birth': 102, 'path': 'game/SkyrimSE.exe'}
        self.row = {'pid': 42, 'parent': 7, 'name': 'SkyrimSE.exe'}
        self.system = {'pid': 4, 'parent': 0, 'name': 'System'}
        self.state = {'id': 'shutdown', 'owned': [{'role': 'game', 'identity': self.game}],
                      'snapshots': [], 'checks': [], 'preflight': {'profile': 'fixture'}}
        self.session = runner.Session(self.root, self.state)

    def test_exited_owned_snapshot_row_requires_fresh_complete_inventory_before_action(self):
        observations = iter([[self.system, self.row], [self.system]])
        with patch.object(native, 'processes', side_effect=lambda: next(observations)), \
             patch.object(native, 'identity', return_value=None), \
             patch.object(runner.time, 'sleep'), \
             patch.object(native, 'close') as close, patch.object(native, 'terminate') as terminate:
            self.session.guard_shutdown()
        close.assert_not_called(); terminate.assert_not_called()
        events = [json.loads(x) for x in (self.root/'steps.jsonl').read_text().splitlines()]
        self.assertEqual([e['kind'] for e in events], ['shutdown-identity-pending', 'shutdown-identity-settled'])
        self.assertNotIn('foreignGameShutdownRefused', self.state)

    def test_only_exact_identity_can_resolve_a_still_listed_process(self):
        with patch.object(native, 'processes', return_value=[self.system, self.row]), \
             patch.object(native, 'identity', side_effect=[None, self.game]), patch.object(runner.time, 'sleep'):
            self.session.guard_shutdown()
        self.assertEqual(self.state['owned'], [{'role': 'game', 'identity': self.game}])

    def test_same_pid_reuse_is_refused_after_pending_observation(self):
        foreign = dict(self.game, birth=103)
        with patch.object(native, 'processes', return_value=[self.system, self.row]), \
             patch.object(native, 'identity', side_effect=[None, foreign]), patch.object(runner.time, 'sleep'), \
             patch.object(native, 'close') as close, patch.object(native, 'terminate') as terminate:
            with self.assertRaisesRegex(RuntimeError, 'shared runtime preserved'):
                self.session.guard_shutdown()
        self.assertEqual(self.state['foreignGameShutdownRefused'][0]['identity'], foreign)
        close.assert_not_called(); terminate.assert_not_called()

    def test_unknown_foreign_pid_is_not_given_an_owned_exit_exception(self):
        with patch.object(native, 'processes', return_value=[dict(self.row, pid=999)]), \
             patch.object(native, 'identity', return_value=None), patch.object(runner.time, 'sleep') as sleep:
            with self.assertRaisesRegex(RuntimeError, 'Unexpected session'):
                self.session.guard_shutdown()
        sleep.assert_not_called()

    def test_unknown_owned_pid_stays_blocked_with_finite_observation_bound(self):
        with patch.object(native, 'processes', return_value=[self.system, self.row]) as processes, \
             patch.object(native, 'identity', return_value=None), patch.object(runner.time, 'sleep'), \
             patch.object(runner.time, 'monotonic', return_value=0):
            with self.assertRaisesRegex(RuntimeError, 'Unexpected session'):
                self.session.guard_shutdown()
        self.assertEqual(processes.call_count, 41)
        self.assertIsNone(self.state['foreignGameShutdownRefused'][0]['identity'])

    def test_incomplete_reobservation_never_proves_process_disappearance(self):
        for inventory in ([], None, {}):
            with self.subTest(inventory=inventory), \
                 patch.object(native, 'processes', side_effect=[[self.system, self.row], inventory]), \
                 patch.object(native, 'identity', return_value=None), patch.object(runner.time, 'sleep'):
                with self.assertRaisesRegex(RuntimeError, 'inventory unavailable'):
                    self.session.guard_shutdown()

    def test_foreign_process_appearing_while_owned_exit_settles_retains_barrier(self):
        stranger = {'pid': 99, 'birth': 999, 'path': 'foreign/SkyrimVR.exe'}
        with patch.object(native, 'processes', side_effect=[[self.system, self.row],
                           [self.system, {'pid': 99, 'parent': 98, 'name': 'SkyrimVR.exe'}]]), \
             patch.object(native, 'identity', side_effect=[None, stranger]), patch.object(runner.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, 'Unexpected session'):
                self.session.guard_shutdown()

    def test_vr_dispatch_without_exact_receipt_defers_cleanup_even_with_an_empty_game_inventory(self):
        self.state['owned'] = []
        self.state['vrSkseDispatch'] = {'outcome': 'unknown'}
        with patch.object(self.session, 'discover'), \
             patch.object(native, 'processes', return_value=[self.system]) as inventory, \
             patch.object(native, 'close') as close, patch.object(native, 'terminate') as terminate, \
             patch.object(self.session, 'restore_file') as restore:
            with self.assertRaisesRegex(RuntimeError, 'lacks an exact loader receipt'):
                self.session._cleanup()
        self.assertEqual(self.state['startupRecoveryUncertainty'],
                         {'outcome': 'unknown', 'restorationDeferred': True})
        for action in (inventory, close, terminate, restore):
            action.assert_not_called()

    def test_vr_dispatch_guard_accepts_unsent_or_recorded_loader_and_still_checks_inventory(self):
        loader = dict(self.game, pid=18, path='game/sksevr_loader.exe')
        self.state['owned'].append({'role': 'loader', 'identity': loader})
        for outcome in ('not-sent', 'response-observed'):
            with self.subTest(outcome=outcome), patch.object(native, 'processes', return_value=[self.system]) as inventory:
                self.state['vrSkseDispatch'] = {'outcome': outcome}
                if outcome == 'response-observed':
                    self.state['launchLineage'] = {'schemaVersion': 1, 'status': 'recorded',
                                                  'runId': self.state['id'], 'loader': loader}
                self.session.guard_shutdown()
                inventory.assert_called_once()

    def test_initial_vr_discovery_cannot_adopt_a_child_by_parent_pid(self):
        loader = {'pid': 7, 'birth': 99, 'path': 'game/sksevr_loader.exe'}
        owned = [{'role': 'loader', 'identity': loader}]
        child = dict(self.row, name='SkyrimVR.exe')
        self.state.update(owned=owned[:], configuration={'vr_process_custody': {'mode': 'test'}},
                          launchIntents={'game': {'at': time.time(), 'directory': 'game'}})
        with patch('skyrim_autotest.vr_process_custody.discover', return_value=[self.system, child]), \
             patch('skyrim_autotest.vr_process_custody.active_owned', return_value=owned), \
             patch.object(native, 'identity') as identity:
            self.session.discover()
        self.assertEqual(self.state['owned'], owned)
        identity.assert_not_called()

    def guardian_fixture(self, current):
        initial = {'id': 'handoff', 'runner': {'pid': 1}, 'done': False,
                   'phase': 'stop-and-restore', 'deadline': time.time()+100}
        current.setdefault('id',initial['id']);current.setdefault('runner',dict(initial['runner']))
        recovered = Mock(); recovered.state = current
        recovered.cleanup.side_effect = lambda: current.update(restored=True)
        return initial, recovered

    def guardian_game_loss(self, *, cleans_up=False, phase_seconds=90,
                           heartbeat_age=0, owner_alive=True, extend_phase=False):
        directory = Path(tempfile.mkdtemp(dir=self.root))
        clock = 0.
        start = 1000.
        owner = {'pid': 99, 'birth': 201, 'path': 'python.exe'}
        state = {**self.state, 'runner': owner, 'game': self.game, 'done': False,
                 'phase': 'interactive-session', 'deadline': start + phase_seconds}
        recovered = Mock()
        recovered.state = state
        recovered.cleanup.side_effect = lambda: state.update(restored=True)
        sleeps = []

        def sleep(seconds):
            nonlocal clock
            sleeps.append(seconds)
            clock += seconds
            if cleans_up:
                state.update(done=True, result='passed', restored=True)
            if extend_phase:
                state['deadline'] = start + 90

        with patch.object(runner, 'read_json', return_value=state), \
             patch.object(runner_monitor, 'observed_at', return_value=(start - heartbeat_age, None)), \
             patch.object(native, 'alive', side_effect=lambda identity: owner_alive and identity == owner), \
             patch.object(native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner.time, 'time', side_effect=lambda: start + clock), \
             patch.object(runner.time, 'monotonic', side_effect=lambda: clock), \
             patch.object(runner.time, 'sleep', side_effect=sleep), \
             patch.object(runner, 'Session', return_value=recovered), \
             patch.object(native, 'terminate') as terminate:
            runner.guardian(directory)
        rows = [json.loads(line) for line in (directory / 'guardian-decisions.jsonl').read_text().splitlines()]
        return [row for row in rows if row['kind'] == 'recovery-decision'], sleeps, terminate, recovered

    def test_healthy_owner_can_finish_cleanup_after_external_game_loss(self):
        decisions, sleeps, terminate, recovered = self.guardian_game_loss(cleans_up=True)
        self.assertEqual([row['action'] for row in decisions], ['await-owner-exit-cleanup'])
        self.assertEqual(decisions[0]['reasons'], ['owned-game-unavailable'])
        self.assertEqual(decisions[0]['reason'], 'Owned game process became unavailable')
        self.assertEqual(sleeps, [2])
        terminate.assert_not_called()
        recovered.cleanup.assert_not_called()

    def test_repeated_game_loss_does_not_extend_owner_cleanup_grace(self):
        decisions, sleeps, terminate, recovered = self.guardian_game_loss()
        self.assertEqual(sleeps, [2, 2, 2])
        self.assertEqual([row['action'] for row in decisions],
                         ['await-owner-exit-cleanup'] * 3 + ['terminate-expired-owner'])
        terminate.assert_called_once_with(recovered.state['runner'])
        recovered.cleanup.assert_called_once()

    def test_original_phase_deadline_caps_grace_even_if_owner_extends_phase(self):
        decisions, sleeps, terminate, recovered = self.guardian_game_loss(phase_seconds=3, extend_phase=True)
        self.assertEqual(sleeps, [2, 1])
        self.assertEqual(decisions[-1]['action'], 'terminate-expired-owner')
        terminate.assert_called_once_with(recovered.state['runner'])
        recovered.cleanup.assert_called_once()

    def test_stale_heartbeat_or_dead_owner_still_allows_immediate_recovery(self):
        for owner_alive, heartbeat_age, expected in (
                (True, 36, 'terminate-expired-owner'), (False, 0, 'claim-recovery-mutex')):
            with self.subTest(owner_alive=owner_alive):
                decisions, sleeps, terminate, recovered = self.guardian_game_loss(
                    owner_alive=owner_alive, heartbeat_age=heartbeat_age)
                self.assertEqual([row['action'] for row in decisions], [expected])
                self.assertEqual(sleeps, [])
                self.assertEqual(terminate.call_count, int(owner_alive))
                recovered.cleanup.assert_called_once()

    def test_guardian_rechecks_completed_state_after_claiming_mutex(self):
        initial, recovered = self.guardian_fixture({'done': True, 'result': 'passed'})
        with patch.object(runner, 'read_json', return_value=initial), \
             patch.object(runner_monitor, 'observed_at', return_value=(time.time(), None)), \
             patch.object(native, 'alive', return_value=False), \
             patch.object(native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner, 'Session', return_value=recovered):
            runner.guardian(self.root)
        recovered.cleanup.assert_not_called(); recovered.report.assert_not_called()
        self.assertEqual(recovered.state['result'], 'passed')

    def test_guardian_preserves_original_cleanup_failure_and_records_separate_recovery_trigger(self):
        original = 'cleanup: owned game identity unavailable'
        initial, recovered = self.guardian_fixture({'done': False, 'result': 'failed',
                                                  'reason': original, 'phase': 'stop-and-restore'})
        with patch.object(runner, 'read_json', return_value=initial), \
             patch.object(runner_monitor, 'observed_at', return_value=(time.time(), None)), \
             patch.object(native, 'alive', return_value=False), \
             patch.object(native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner, 'Session', return_value=recovered):
            runner.guardian(self.root)
        self.assertEqual(recovered.state['guardianRecovery']['prior']['reason'], original)
        self.assertTrue(recovered.state['reason'].startswith(original+'; '))
        self.assertEqual(recovered.state['result'], 'failed')
        self.assertTrue(recovered.state['done']); recovered.report.assert_called_once()


if __name__ == '__main__': unittest.main()
