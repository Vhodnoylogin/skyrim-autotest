import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import dashboard, launch_attempts


def outcome(index, result='blocked', stage='launch', started=False, restored=True):
    terminal = {'run': str(index), 'result': result, 'restored': restored}
    return terminal, dict(terminal, done=restored, game={'pid': 42} if started else None,
                          executionStages=[{'name': stage, 'status': result},
                                           {'name': 'cleanup', 'status': 'completed'}])


class BoardSeries(unittest.TestCase):
    def setUp(self):
        # Use the test's private Dashboard even if the host has another installation.
        self.enterContext(patch('skyrim_autotest.queue_client.current', return_value=dashboard))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name)/'board.sqlite3'
        self.scenario = Path(tmp.name)/'scenario.json'
        self.scenario.write_bytes(b'{}')
        self.enterContext(patch('skyrim_autotest.launch_attempts.time.sleep'))
        self.enterContext(patch('skyrim_autotest.native.SessionMutex'))
        for name, edition in [('first', 'vr'), ('second', 'se')]:
            dashboard.operate(self.db, 'post', id=name, requester=name, build='v1', edition=edition)

    def series(self, once, limit=3):
        return launch_attempts.run_on_board((self.db, 'first', 'first'), 'vr', self.scenario, once, limit)

    def verify_next(self):
        self.assertEqual(dashboard.require_turn(self.db, 'second', 'second', 'se')['position'], 0)
        self.assertEqual(len(dashboard.operate(self.db, 'list')['notices']), 1)

    def test_zero_start_exhaustion_releases_only_this_notice(self):
        result = self.series(Mock(side_effect=[outcome(i) for i in range(3)]))
        self.assertEqual([row['run'] for row in result['launchAttempts']], ['0', '1', '2'])
        self.assertTrue(result['launchNoticeClosed'])
        self.assertEqual(result['result'], 'blocked')
        self.verify_next()

    def test_readiness_failure_then_pass(self):
        result = self.series(Mock(side_effect=[outcome(1, 'failed', 'readiness', True),
                                                outcome(2, 'passed', 'scenario', True)]))
        self.assertEqual(result['result'], 'passed')
        self.assertEqual(len(result['launchAttempts']), 2)
        self.verify_next()

    def test_one_attempt_is_final_even_if_another_boot_would_be_allowed(self):
        once = Mock(return_value=outcome(1))
        result = self.series(once, limit=1)
        once.assert_called_once()
        self.assertEqual(result['result'], 'blocked')
        self.assertEqual(result['launchAttempts'], [once.return_value[0]])
        self.assertTrue(result['launchNoticeClosed'])
        self.verify_next()

    def test_retry_keeps_the_failed_boot_evidence_and_never_executes_a_third_time(self):
        first, state = outcome(1, 'failed', 'launch')
        first.update(devbenchStartupFailure={'boundary': 'only-prelaunch-files'},
                     gameTermination={'kind': 'forced_stop', 'exitCode': 125})
        once = Mock(side_effect=[(first, state), outcome(2, 'passed', 'scenario', True)])
        result = self.series(once)
        self.assertEqual(once.call_count, 2)
        self.assertEqual(result['result'], 'passed')
        self.assertEqual(result['launchAttempts'][0], first)
        self.assertNotIn('devbenchStartupFailure', result)
        self.verify_next()

    def test_no_replay_after_subject_or_incomplete_cleanup(self):
        for row in [outcome(1, 'failed', 'scenario'), outcome(1, restored=False)]:
            self.assertFalse(launch_attempts.retryable(row[1]))
        once = Mock(return_value=outcome(1, 'failed', 'scenario', True))
        self.series(once)
        once.assert_called_once()
        self.verify_next()

    def test_preflight_exception_still_closes_only_own_request(self):
        with self.assertRaisesRegex(ValueError, 'preflight'):
            self.series(Mock(side_effect=ValueError('preflight')))
        self.verify_next()

    def test_waiter_cannot_close_or_launch(self):
        once = Mock()
        with self.assertRaises(dashboard.LaunchQueued):
            launch_attempts.run_on_board((self.db, 'second', 'second'), 'se', self.scenario, once)
        once.assert_not_called()
        self.assertEqual(len(dashboard.operate(self.db, 'list')['notices']), 2)

    def test_changed_scenario_cannot_run_again(self):
        def attempt():
            self.scenario.write_bytes(b'changed')
            return outcome(1)
        with self.assertRaisesRegex(ValueError, 'Scenario changed'):
            self.series(attempt)
        self.verify_next()
