"""Trusted VR exit codes affect the run while preserving the scenario."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import game_shutdown, launch_attempts, qualification_run, runner
from skyrim_autotest.run_review import summarize


FIXTURE = json.loads((Path(__file__).parent / 'fixtures/vr13b-exit-observations.json').read_bytes())
ABNORMAL = 0xC0000005


class VrTerminationTests(unittest.TestCase):
    def setUp(self):
        self.session = runner.Session.__new__(runner.Session)
        self.session.save = Mock()
        self.session.log = Mock()
        self.identity = deepcopy(FIXTURE['game'])
        self.zero = next(deepcopy(row) for row in FIXTURE['gameProcessObservations'] if row['status'] == 'exited')
        self.nonzero = {**self.zero, 'exitCode': ABNORMAL, 'exitCodeHex': '0xC0000005', 'stage': 'cleanup-finally'}
        self.unavailable = deepcopy(FIXTURE['gameProcessObservations'][-1])
        self.checks = [{'name': 'Fitted capsule callbacks', 'result': 'passed'}]
        self.session.state = self.state()

    def state(self, **overrides):
        return {'id': 'vr-termination-fixture', 'configuration': {'game_edition': 'vr'},
                'preflight': {'profile': 'fixture'}, 'game': self.identity,
                'owned': [{'role': 'game', 'identity': self.identity}],
                'result': 'passed', 'checks': deepcopy(self.checks), **overrides}

    def cleanup(self, observations, finish=None):
        def observe(session, stage):
            if stage == 'cleanup-finally':
                session.state['gameProcessObservations'] = deepcopy(observations)

        def complete(session):
            session.state.update(restored=True, collectionComplete=True)
            if finish is not None:
                finish(session.state)

        with patch.object(runner.Session, 'observe_game_exit', observe), \
             patch.object(runner.Session, '_cleanup', complete), \
             patch.object(runner.Session, 'close_game_exit_tracker') as close:
            self.session.cleanup()
            close.assert_called_once_with(self.session)

    def test_final_nonzero_fails_a_successful_scenario_and_keeps_checks(self):
        self.cleanup([self.nonzero, self.unavailable])
        state = self.session.state
        self.assertEqual(state['result'], 'failed')
        self.assertEqual(state['scenarioResult'], 'passed')
        self.assertIsNone(state['scenarioReason'])
        self.assertEqual(state['checks'], self.checks)
        self.assertEqual(state['gameTermination']['kind'], 'abnormal_exit')
        self.assertEqual(state['gameTermination']['exitCode'], ABNORMAL)
        self.assertTrue(state['restored'])
        self.assertTrue(state['collectionComplete'])
        self.assertIn('0xC0000005', state['reason'])
        self.assertNotIn('crash', state['reason'])
        with TemporaryDirectory() as temp:
            self.session.dir = Path(temp)
            self.session.report()
            result = json.loads((self.session.dir / 'result.json').read_bytes())
            self.assertEqual(result['scenarioResult'], 'passed')
            self.assertEqual(result['result'], 'failed')
            self.assertEqual(result['checks'], self.checks)
            self.assertIn('Scenario result: **passed**', (self.session.dir / 'report.md').read_text())
            self.assertTrue((self.session.dir / 'run-review.json').is_file())

    def controlled_quit(self):
        self.session.state['configuration']['vr_shutdown'] = 'console-qqq-grace-v1'
        record = {'game': self.identity, 'command': 'qqq', 'status': 'observed-gone',
                  'requestAttempted': True, 'observedGone': True,
                  'requestAcknowledgement': {'command': 'qqq', 'queued': True},
                  'startedMonotonic': 10, 'deadlineMonotonic': 20, 'waitFinishedMonotonic': 14}
        self.session.state['gracefulGameExit'] = record
        return record

    def test_menu_policy_cannot_pass_on_an_unconfirmed_window_fallback(self):
        state = self.session.state
        state['configuration']['vr_shutdown'] = 'main-menu-v1'
        self.cleanup([{**self.zero, 'stage': 'owned-processes-ended'}])
        self.assertEqual(state['result'], 'failed')
        self.assertEqual(state['scenarioResult'], 'passed')
        self.assertIn('main-menu exit was not confirmed', state['reason'])
        self.assertNotIn('gameTermination', state)

    def test_controlled_zero_exit_reaches_the_archive_gate_through_cleanup_and_report(self):
        self.controlled_quit()
        verified = {**self.zero, 'stage': 'graceful-game-exit-observed'}
        self.cleanup([verified, self.unavailable])
        state = self.session.state
        self.assertEqual(state['result'], 'passed')
        self.assertEqual(state['checks'], self.checks)
        self.assertEqual(state['gameTermination']['kind'], 'normal_close')
        with TemporaryDirectory() as temp:
            self.session.dir = Path(temp)
            evidence = self.session.dir / 'evidence'
            evidence.mkdir()
            files = [('sksevr.log', 'skse-log'), ('vrserver.txt', 'steamvr-log')]
            for name, kind in files:
                (evidence / name).write_text(kind, encoding='utf-8')
            manifest = evidence / 'manifest.json'
            manifest.write_text(json.dumps([
                {'name': name, 'kind': kind, 'sha256': qualification_run._sha((evidence / name).read_bytes()),
                 'bytes': (evidence / name).stat().st_size}
                for name, kind in files
            ]), encoding='utf-8')
            state['finalCollectionCheckpoint'] = {
                'manifestSha256': qualification_run._sha(manifest.read_bytes()), 'collectionComplete': True}
            self.session.report()
            result = json.loads((self.session.dir / 'result.json').read_bytes())
            self.assertEqual(result['outcomes']['game']['status'], 'normal_close')
            self.assertEqual(qualification_run._shutdown(self.session.dir, state, result, 'vr')['exitCode'], 0)
            result['gameTermination']['exitCode'] = False
            with self.assertRaisesRegex(ValueError, 'acknowledged controlled exit'):
                qualification_run._shutdown(self.session.dir, state, result, 'vr')

    def test_unconfirmed_zero_exit_cannot_back_a_normal_close(self):
        verified = {**self.zero, 'stage': 'graceful-game-exit-observed'}
        for name, record_overrides, state_overrides, rows in (
            ('unacknowledged', {'requestAcknowledgement': None}, {}, [verified]),
            ('foreign-request', {'game': {**self.identity, 'birth': self.identity['birth'] + 1}}, {}, [verified]),
            ('expired-grace', {'waitFinishedMonotonic': 20.1}, {}, [verified]),
            ('exit-observed-after-grace', {}, {}, [{**verified, 'stage': 'owned-processes-ended'}]),
            ('already-exited', {}, {}, [{**verified, 'stage': 'before-cleanup'}, verified]),
            ('forced', {}, {'forcedGameStop': True}, [verified]),
            ('unretained', {}, {}, [{**verified, 'handleRetained': False}]),
            ('conflicting-codes', {}, {}, [verified, self.nonzero]),
        ):
            with self.subTest(case=name), TemporaryDirectory() as temp:
                self.session.state = self.state(**state_overrides)
                self.controlled_quit().update(record_overrides)
                self.cleanup(rows)
                state = self.session.state
                self.assertNotIn('gameTermination', state)
                report = summarize(state, Path(temp) / 'steps.jsonl')
                self.assertNotEqual(report['outcomes']['game']['status'], 'normal_close')

    def test_an_earlier_failure_and_collection_reason_are_preserved(self):
        self.session.state.update(result='failed', reason='Subject assertion failed')
        self.cleanup([self.nonzero], finish=lambda state: state.update(
            reason='Subject assertion failed. Evidence collection incomplete.', collectionComplete=False))
        self.assertEqual(self.session.state['scenarioResult'], 'failed')
        self.assertEqual(self.session.state['scenarioReason'], 'Subject assertion failed')
        self.assertIn('Evidence collection incomplete', self.session.state['reason'])
        self.assertIn('0xC0000005', self.session.state['reason'])

    def test_zero_missing_foreign_unretained_and_conflicting_codes_stay_legacy(self):
        foreign = {**self.identity, 'birth': self.identity['birth'] + 1}
        for rows in ([self.zero], [], [self.unavailable], [self.nonzero, self.zero],
                     [{**self.nonzero, 'identity': foreign, 'expectedIdentity': foreign}],
                     [{**self.nonzero, 'handleRetained': False}]):
            with self.subTest(rows=rows):
                self.session.state = self.state()
                self.cleanup(rows)
                self.assertEqual(self.session.state['result'], 'passed')
                self.assertNotIn('scenarioResult', self.session.state)
                self.assertNotIn('gameTermination', self.session.state)

    def test_vr_policy_requires_owned_vr_game(self):
        self.session.state = self.state(owned=[])
        self.cleanup([self.nonzero])
        self.assertEqual(self.session.state['result'], 'passed')
        self.assertNotIn('scenarioResult', self.session.state)
        se_state = self.state(configuration={'game_edition': 'se'}, gameProcessObservations=[self.nonzero])
        self.assertIsNone(game_shutdown.vr_exit(se_state))

    def test_known_tool_forced_stop_preserves_its_label_and_recovery_is_idempotent(self):
        self.session.state.update(forcedGameStop=True)
        self.cleanup([self.nonzero])
        self.cleanup([self.nonzero])
        self.assertEqual(self.session.state['scenarioResult'], 'passed')
        self.assertEqual(self.session.state['gameTermination']['kind'], 'forced_stop')
        self.assertEqual(self.session.state['reason'].count('0xC0000005'), 1)

    def timed_out(self, code=125):
        self.session.state = state = self.state(
            result='blocked', checks=[], forcedGameStop=True, driverBackend='file',
            reason='No fresh runtime', scenario={'requireSaveCustody': True},
            saveCustody={'status': 'unchanged'},
            heartbeatHealth={'healthy': True, 'stopped': True}, windowsFault={'status': 'no-match'},
            launchLineage={'status': 'admitted', 'runId': 'vr-termination-fixture',
                           'certificate': {'finalNative': {'game': self.identity}, 'noRestartOrReplay': True}},
            devbenchStartupFailure={'boundary': 'only-prelaunch-files', 'polls': 140,
                'counts': {'candidateReads': 280, 'predatesLaunch': 280, 'missing': 0, 'futureTimestamp': 0,
                           'coherentFiles': 0, 'healthRequests': 0, 'boundSamples': 0}},
            executionStages=[{'name': 'initialization', 'status': 'completed'},
                             {'name': 'setup', 'status': 'completed'},
                             {'name': 'launch', 'status': 'blocked', 'lastPhase': 'wait-devbench'},
                             {'name': 'cleanup', 'status': 'running'}])
        before = dict(FIXTURE['gameProcessObservations'][0], stage='before-cleanup')
        after = dict(self.zero, exitCode=code, exitCodeHex=f'0x{code:08X}', stage='owned-processes-ended')
        self.cleanup([before, after, dict(after, stage='cleanup-finally')])
        # Production records backup disposal after the cleanup transaction.
        state['backupCleanup'] = {'phase': 'complete'}
        state['executionStages'][-1]['status'] = 'completed'
        state['done'] = True
        return state

    def test_forced_boot_timeout_is_a_failed_attempt_without_a_subject_result(self):
        state = self.timed_out()
        self.assertEqual(state['result'], 'failed')
        self.assertNotIn('scenarioResult', state)
        self.assertNotIn('scenarioReason', state)
        self.assertEqual(state['gameTermination']['kind'], 'forced_stop')
        self.assertEqual(state['gameTermination']['exitCode'], 125)
        self.assertTrue(launch_attempts.retryable(state))
        state['devbenchStartupFailure']['counts'].update(predatesLaunch=70, missing=210)
        state['devbenchStartupFailure']['boundary'] = 'no-coherent-runtime'
        self.assertTrue(launch_attempts.retryable(state))

    def test_virtual_boot_only_keeps_first_receipt_and_reenters_once(self):
        state = self.timed_out()
        self.assertTrue(launch_attempts.retryable(state, vr_boot_only=True))
        with TemporaryDirectory() as root, patch.object(launch_attempts.time, 'sleep'):
            scenario = Path(root) / 'scenario.json'
            scenario.write_text('{}')
            next_boot = Mock(side_effect=[({'run': 'first', 'result': 'blocked'}, state),
                                         ({'run': 'second', 'result': 'blocked'}, state)])
            reclaim = Mock()
            history = launch_attempts.repeat(scenario, next_boot, 2, vr_boot_only=True, before_retry=reclaim)
            self.assertEqual([row['run'] for row in history], ['first', 'second'])
            reclaim.assert_called_once_with()
            with self.assertRaises(ValueError):
                launch_attempts.repeat(scenario, next_boot, 3, vr_boot_only=True)
            self.assertEqual(next_boot.call_count, 2)
        for field in ('done', 'restored', 'forcedGameStop', 'collectionComplete'):
            self.assertFalse(launch_attempts.retryable({**state, field: False}, vr_boot_only=True))
        normal = dict(state, forcedGameStop=False, gameTermination={'kind': 'normal_close'})
        self.assertTrue(launch_attempts.retryable(normal))
        self.assertFalse(launch_attempts.retryable(normal, vr_boot_only=True))

    def test_no_retry_on_untrusted_exit_or_after_any_subject_or_api_activity(self):
        state = self.timed_out()
        for change in (
            {'driverBackend': 'hardware'}, {'port': 123}, {'devbenchStartup': {}},
            {'scenarioResult': 'blocked'}, {'activeScenarioStep': 1}, {'checks': self.checks},
            {'guardianRecovery': {'trigger': 'expired'}}, {'windowsFault': {'status': 'matched'}},
            {'heartbeatHealth': {'healthy': False}}, {'backupCleanup': {'phase': 'verified'}},
            {'saveCustody': {'status': 'changed'}}, {'collectionComplete': False}, {'restored': False},
            {'forcedGameStop': False}, {'gameProcessObservations': []}, {'launchLineage': {}},
            {'gameTermination': {}}, {'devbenchStartupFailure': {}},
        ):
            with self.subTest(key=next(iter(change))):
                self.assertFalse(launch_attempts.retryable({**state, **change}))
                self.assertFalse(launch_attempts.retryable({**state, **change}, vr_boot_only=True))
        for key, number in [('predatesLaunch', 279), ('futureTimestamp', 1), ('coherentFiles', 1),
                            ('healthRequests', 1), ('boundSamples', 1)]:
            changed = deepcopy(state)
            changed['devbenchStartupFailure']['counts'][key] = number
            self.assertFalse(launch_attempts.retryable(changed), key)
        for code in (1, ABNORMAL):
            self.assertFalse(launch_attempts.retryable(self.timed_out(code)))

    def test_opted_in_cleanup_uses_shared_grace_before_any_window_close(self):
        self.session.state['configuration']['vr_shutdown'] = 'console-qqq-grace-v1'
        self.session.state['port'] = 17777
        self.session.phase = Mock()
        self.session.discover = Mock()
        self.session.guard_shutdown = Mock(side_effect=[None, None, RuntimeError('after grace')])
        with patch('skyrim_autotest.photography.cleanup'), \
             patch.object(runner.native, 'alive', return_value=True), \
             patch.object(game_shutdown, 'request_and_wait') as grace, \
             patch.object(runner.native, 'close') as window:
            with self.assertRaisesRegex(RuntimeError, 'after grace'):
                self.session._cleanup()
        grace.assert_called_once_with(self.session)
        window.assert_not_called()

    def test_exact_game_without_devbench_never_requests_console_quit(self):
        self.session.state['configuration']['vr_shutdown'] = 'console-qqq-grace-v1'
        self.session.state.pop('port', None)
        self.session.phase = Mock()
        self.session.discover = Mock()
        self.session.guard_shutdown = Mock(side_effect=[None, None, RuntimeError('before native close')])
        with patch('skyrim_autotest.photography.cleanup'), \
             patch.object(runner.native, 'alive', return_value=True), \
             patch.object(game_shutdown, 'request_and_wait') as grace:
            with self.assertRaisesRegex(RuntimeError, 'before native close'):
                self.session._cleanup()
        grace.assert_not_called()
        self.session.log.assert_called_with('devbench-quit-unavailable', reason='Startup had no admitted DevBench endpoint')

    def test_console_quit_is_durable_and_recovery_cannot_resend_it(self):
        self.session.guard_shutdown = Mock()
        self.session.observe_game_exit = Mock()
        saved = []
        self.session.save.side_effect = lambda: saved.append(deepcopy(self.session.state['gracefulGameExit']))

        def dispatch(*args, **kwargs):
            self.assertTrue(saved[-1]['requestAttempted'])
            return {'command': 'qqq', 'queued': True}

        self.session.tool = Mock(side_effect=dispatch)
        with patch.object(game_shutdown.native, 'identity', return_value=self.identity), \
             patch.object(game_shutdown.native, 'alive', return_value=True), \
             patch.object(game_shutdown, 'time') as clock:
            clock.monotonic.side_effect = [10, 11, 13, 20, 20, 24, 24]
            self.assertFalse(game_shutdown.request_and_wait(self.session))
            self.assertFalse(game_shutdown.request_and_wait(self.session))
        clock.sleep.assert_called_once_with(.2)
        self.session.tool.assert_called_once_with('console', {'action': 'exec', 'command': 'qqq'},
                                                 timeout=4, deadline=20)
        self.assertEqual(self.session.state['gracefulGameExit']['status'], 'grace-expired')
