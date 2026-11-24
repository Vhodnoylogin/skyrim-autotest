"""Regression checks for independent subject, executor and game exit evidence."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import game_shutdown, run_outcomes, runner, scenarios
from skyrim_autotest.run_review import graceful_exit_summary, summarize


class OutcomesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.game = {'pid': 12, 'birth': 400, 'path': 'SkyrimSE.exe'}
        self.session = SimpleNamespace(dir=self.directory, save=Mock(), log=Mock(), phase=Mock(),
                                       state={'id': 'fixture-run', 'game': self.game, 'checks': []})

    def read(self):
        return summarize(self.session.state, self.directory / 'steps.jsonl')

    def exit(self, code, stage):
        return {'schemaVersion': 1, 'identity': self.game, 'expectedIdentity': self.game, 'identityVerified': True,
                'handleRetained': True, 'status': 'exited', 'exitCodeAvailable': True, 'exitCode': code,
                'exitCodeHex': f'0x{code:08X}', 'stage': stage}

    def exercise_step(self, response, *, poll=False):
        self.session.tool = Mock(return_value=response)
        run_outcomes.start(self.session, 'scenario')
        step = {'name': 'Observed count', 'tool': 'inspect', 'assert': [{'path': 'count', 'equals': 1}],
                'timeout': 1, 'poll': poll}
        with self.assertRaises((AssertionError, TimeoutError)) as failure:
            scenarios.execute(self.session, {'steps': [step]})
        run_outcomes.fail(self.session, failure.exception, 'failed')
        return self.read()

    def test_actual_mismatch_and_missing_field_have_different_subject_verdicts(self):
        report = self.exercise_step({'count': 0})
        self.assertEqual(report['outcomes']['subject'], {'status': 'failed', 'verdict': 'failed'})
        self.assertEqual(report['failedAssertions'], ['Observed count'])
        self.session.state = {'id': 'fresh-fixture-run', 'game': self.game, 'checks': []}
        report = self.exercise_step({})
        self.assertEqual(report['outcomes']['subject'], {'status': 'failed', 'verdict': 'inconclusive'})
        self.assertEqual(report['failedAssertions'], [])
        self.assertEqual(report['outcomes']['stages'][0]['failure']['kind'], 'evidence_unavailable')
        self.assertEqual(report['outcomes']['stages'][0]['failure']['assertionPath'], 'count')

    def test_typed_poll_mismatch_at_deadline_is_an_assertion_outcome(self):
        with (patch.object(scenarios.time, 'monotonic', side_effect=[0, .1, .2, .3, 1.1]),
              patch.object(scenarios.time, 'sleep')):
            report = self.exercise_step({'count': 0}, poll=True)
        self.assertEqual(report['failedAssertions'], ['Observed count'])
        self.assertEqual(report['outcomes']['stages'][0]['failure']['kind'], 'assertion_timeout')

    def test_pre_subject_registry_refusal_and_normal_exit_stay_independent(self):
        run_outcomes.start(self.session, 'qualification')
        run_outcomes.fail(self.session, runner.HTTPResponseError(404, 'api/tool/npc_persistence', 'provider unavailable'), 'failed')
        run_outcomes.start(self.session, 'cleanup')
        run_outcomes.complete(self.session)
        terminal = self.exit(0, 'owned-processes-ended')
        self.session.state.update(result='failed', gameProcessObservations=[terminal], restored=True,
                                  gameTermination={'kind': 'normal_close', 'game': self.game, 'identityVerified': True, 'exitCode': 0})
        report = self.read()
        self.assertEqual(report['outcomes']['subject'], {'status': 'not_started', 'verdict': None})
        self.assertEqual(report['outcomes']['game']['status'], 'normal_close')
        self.assertEqual(report['outcomes']['restoration'], 'restored')
        self.assertEqual(report['outcomes']['stages'][0]['failure']['httpStatus'], 404)
        self.assertIn('provider unavailable', self.session.state['executionStages'][0]['failure']['reason'])
        self.assertNotIn('provider unavailable', str(report))

    def test_completed_subject_survives_collection_error_and_independent_exit_fault(self):
        run_outcomes.start(self.session, 'scenario')
        run_outcomes.start(self.session, 'evidence')
        run_outcomes.fail(self.session, RuntimeError('Receipt missing'), 'failed')
        run_outcomes.start(self.session, 'cleanup')
        run_outcomes.complete(self.session)
        early = self.exit(0xC0000005, 'graceful-game-exit-observed')
        late = self.exit(0xC0000005, 'cleanup-finally')
        state = self.session.state
        state.update(result='failed', restored=True, collectionComplete=False, gameProcessObservations=[early, late])
        outcome = self.read()['outcomes']
        self.assertEqual(outcome['subject'], {'status': 'completed', 'verdict': 'passed'})
        self.assertEqual(outcome['game']['firstObservedStage'], early['stage'])
        self.assertEqual(outcome['game']['lastObservedStage'], late['stage'])
        self.assertEqual(outcome['game']['status'], 'abnormal_exit')
        self.assertEqual(outcome['game']['faultEvidence'], [])
        self.assertEqual(outcome['collection'], 'incomplete')
        self.assertEqual(outcome['restoration'], 'restored')
        state['windowsFault'] = {'status': 'matched', 'eventId': 1000, 'recordId': 31, 'exceptionHex': '0xC0000005'}
        self.assertEqual(self.read()['outcomes']['game']['faultEvidence'], ['windows_application_error'])

    def test_se_exit_classification_preserves_a_retained_code_across_unavailable_observations(self):
        exact = self.exit(0, 'owned-processes-ended')
        unavailable = dict(exact, status='unavailable', handleRetained=False, exitCodeAvailable=False,
                           exitCode=None, exitCodeHex=None, stage='cleanup-finally')
        state = self.session.state
        state.update(gameProcessObservations=[exact, unavailable],
                     gracefulGameExit={'game': self.game, 'requestAttempted': True, 'command': 'menu-main-quit',
                                       'desktopQuit': {'game': self.game, 'requestAttempted': True}})
        state['gameTermination'] = game_shutdown.classify_exit(self.session)
        self.assertEqual(state['gameTermination']['kind'], 'normal_close')
        self.assertEqual(state['gameTermination']['observationStage'], 'owned-processes-ended')
        self.assertEqual(self.read()['outcomes']['game']['status'], 'normal_close')

    def test_se_exit_classification_rejects_invalid_or_contradictory_codes(self):
        exact = self.exit(0, 'owned-processes-ended')
        state = self.session.state
        state['gracefulGameExit'] = {'game': self.game, 'requestAttempted': True, 'command': 'qqq'}
        for rows in ([dict(exact, handleRetained=False)], [dict(exact, exitCodeHex='0x00000005')],
                     [self.exit(0xC0000005, 'before-cleanup'), exact]):
            with self.subTest(rows=rows):
                state['gameProcessObservations'] = rows
                state['gameTermination'] = game_shutdown.classify_exit(self.session)
                self.assertEqual(state['gameTermination']['kind'], 'unknown')
                self.assertFalse(state['gameTermination']['exitCodeAvailable'])
                self.assertEqual(self.read()['outcomes']['game']['status'], 'exit_unverified')

    def test_se_cleanup_guard_refusal_keeps_a_separate_terminal_game_code(self):
        state = self.session.state
        state.update(configuration={'game_edition': 'se'}, result='passed')
        session = runner.Session.__new__(runner.Session)
        session.state = state
        session.save = self.session.save
        session.log = self.session.log
        run_outcomes.start(session, 'scenario')
        run_outcomes.start(session, 'cleanup')

        def observe(owner, stage):
            if stage == 'cleanup-finally':
                owner.state['gameProcessObservations'] = [self.exit(0xC0000005, stage)]

        with (patch.object(runner.Session, 'observe_game_exit', autospec=True, side_effect=observe),
              patch.object(runner.Session, '_cleanup', side_effect=RuntimeError('Foreign game blocks restoration'))):
            with self.assertRaisesRegex(RuntimeError, 'Foreign game blocks restoration') as error:
                session.cleanup()
        run_outcomes.fail(session, error.exception, 'failed')
        self.assertEqual(state['gameTermination']['kind'], 'abnormal_exit')
        self.assertEqual(state['gameTermination']['exitCodeHex'], '0xC0000005')
        self.assertEqual(state['executionStages'][-1]['failure']['reason'], 'Foreign game blocks restoration')
        self.assertEqual(state['result'], 'failed')
        outcome = self.read()['outcomes']
        self.assertEqual(outcome['subject']['verdict'], 'passed')
        self.assertEqual(outcome['game']['status'], 'abnormal_exit')
        self.assertEqual(outcome['restoration'], 'failed')

    def test_interrupted_scenario_and_failed_recovery_have_separate_outcomes(self):
        run_outcomes.start(self.session, 'scenario')
        run_outcomes.interrupt(self.session, 'Guardian took ownership')
        run_outcomes.start(self.session, 'recovery')
        run_outcomes.fail(self.session, RuntimeError('Steam has a foreign owner'), 'failed')
        outcome = self.read()['outcomes']
        self.assertEqual(outcome['subject'], {'status': 'interrupted', 'verdict': 'inconclusive'})
        self.assertEqual(outcome['restoration'], 'failed')
        self.assertEqual([row['status'] for row in outcome['stages']], ['interrupted', 'failed'])

    def test_se_menu_quit_wait_uses_its_actual_grace_limit(self):
        record = {'game': self.game, 'command': 'menu-main-quit', 'requestAttempted': True,
                  'startedMonotonic': 100, 'deadlineMonotonic': 145, 'waitFinishedMonotonic': 105,
                  'observedGone': True}
        state = {'game': self.game, 'gracefulGameExit': record}
        self.assertEqual(graceful_exit_summary(state)['waitObservation'], {
            'elapsedSeconds': 5, 'graceSeconds': 45, 'processGoneByDeadline': True})
        record['command'] = 'qqq'
        self.assertIsNone(graceful_exit_summary(state)['waitObservation'])
        record.update(command='menu-main-quit', startedMonotonic=4095.359, deadlineMonotonic=4140.359,
                      waitFinishedMonotonic=4100.203, graceSeconds=45)
        archived = graceful_exit_summary(state)['waitObservation']
        self.assertEqual(archived['graceSeconds'], 45)
        self.assertAlmostEqual(archived['elapsedSeconds'], 4.844)
