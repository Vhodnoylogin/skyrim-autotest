"""No host access. Exercise the managed CLI against a private in-process board."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import dashboard, launch_attempts, runner


class QueueWaitTests(unittest.TestCase):
    def setUp(self):
        # Use the test's private Dashboard even if the host has another installation.
        self.enterContext(patch('skyrim_autotest.queue_client.current', return_value=dashboard))
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'private.db'
        self.now = 0.0
        self.enterContext(patch.object(dashboard, 'DEFAULT_DB', self.db))
        self.enterContext(patch.object(dashboard.time, 'monotonic', side_effect=lambda: self.now))
        self.enterContext(patch.object(dashboard.time, 'sleep', side_effect=self.advance))
        self.enterContext(patch.object(runner, 'P', SimpleNamespace(value={'game_edition': 'se'})))
        self.enterContext(redirect_stderr(StringIO()))
        self.launch = self.enterContext(patch.object(runner, 'run', side_effect=AssertionError('launch')))
        self.host = self.enterContext(patch.object(dashboard, '_busy_processes', return_value=[]))

    def advance(self, seconds):
        self.now += seconds

    def cli(self, *options):
        output = StringIO()
        with redirect_stdout(output):
            code = runner.main(['run', '--profile', 'test', '--scenario', 'test.json', '--json',
                                '--requester', 'caller', *options])
        self.assertEqual(code, 2)
        self.launch.assert_not_called()
        result = json.loads(output.getvalue())
        self.assertEqual(result['code'], 'queue_wait_expired')
        self.assertEqual(result['launchAttempts'], [])
        self.assertNotIn('restored', result)
        return result

    def test_only_waiter_withdrawn_on_cli_timeout(self):
        lead = dashboard.await_turn('vr', 'first', 'test')
        result = self.cli('--queue-timeout', '2')
        self.assertEqual(self.now, 2)
        self.host.assert_not_called()
        self.assertTrue(result['launchNoticeClosed'])
        self.assertEqual(result['queueWait']['phase'], 'queue')
        self.assertTrue(result['queueWait']['withdrawn'])
        self.assertEqual([r['id'] for r in dashboard._list(self.db)], [lead[1]])

    def test_host_cannot_reset_deadline_after_queue(self):
        lead = dashboard.await_turn('vr', 'first', 'test')

        def step(seconds):
            self.advance(seconds)
            if self.now == 1.5:
                self.assertTrue(dashboard.withdraw(lead, 'vr'))

        with patch.object(dashboard.time, 'sleep', side_effect=step):
            self.host.side_effect = [['ModOrganizer.exe (42)'], []]
            result = self.cli('--queue-timeout', '2')
        self.assertEqual(self.now, 2)
        self.assertEqual(result['queueWait']['phase'], 'host')
        self.assertTrue(result['launchNoticeClosed'])
        self.assertEqual(dashboard._list(self.db), [])

    def test_expired_as_first_ticket_becomes_ready(self):
        lead = dashboard.await_turn('vr', 'lead', 'test')

        def release(seconds):
            self.advance(seconds)
            if self.now == 1:
                dashboard.withdraw(lead, 'vr')

        with patch.object(dashboard.time, 'sleep', side_effect=release):
            result = self.cli('--queue-timeout', '1')
        self.host.assert_not_called()
        self.assertEqual(result['queueWait']['phase'], 'queue')
        self.assertEqual(dashboard._list(self.db), [])

    def test_failed_withdrawal_retains_identifiable_unclaimed_request(self):
        self.host.return_value = ['SkyrimVR.exe (123)']
        with patch.object(dashboard, 'withdraw', side_effect=sqlite3.OperationalError('busy')):
            result = self.cli('--queue-timeout', '1')
        self.assertFalse(result['launchNoticeClosed'])
        self.assertFalse(result['queueWait']['withdrawn'])
        self.assertEqual(dashboard._list(self.db)[0]['id'], result['queueWait']['id'])

    def test_default_and_extended_timeout_only_for_automatic_reservation(self):
        for args, expected in (([], 1800), (['--queue-timeout', '5400'], 5400)):
            error = dashboard.QueueWaitExpired('ticket', 'queue', expected)
            with patch.object(launch_attempts, 'await_free_host', side_effect=error) as reserve:
                result = self.cli(*args)
            self.assertEqual(reserve.call_args.kwargs['timeout'], expected)
            self.assertEqual(result['queueWait']['timeoutSeconds'], expected)

    def test_bad_budget_or_external_request_does_not_post(self):
        for options in (dict(queue_timeout=-1), dict(queue_timeout=0), dict(queue_timeout=True),
                        dict(queue_timeout=2, order='legacy'),
                        dict(queue_timeout=2, launch_notice=(self.db, 'manual', 'caller'))):
            with self.assertRaisesRegex(ValueError, '--queue-timeout'):
                runner.dispatch('test', 'example', requester='caller', **options)
        self.assertFalse(self.db.exists())
        self.launch.assert_not_called()

    def test_wrong_owner_claimed_and_already_closed_are_not_withdrawn(self):
        notice = dashboard.await_turn('se', 'caller', 'test')
        self.assertFalse(dashboard.withdraw(notice, 'vr'))
        self.assertFalse(dashboard.withdraw((*notice[:2], 'other'), 'se'))
        with dashboard.claim(notice, 'se'):
            self.assertFalse(dashboard.withdraw(notice, 'se'))
        self.assertFalse(dashboard.withdraw(notice, 'se'))  # recovery
        waiter = dashboard.operate(self.db, 'post', id='waiting', requester='next', edition='se', build='a')
        self.assertEqual(waiter['request']['status'], 'queued')
        self.assertTrue(dashboard.withdraw((self.db, 'waiting', 'next'), 'se'))
        self.assertFalse(dashboard.withdraw((self.db, 'waiting', 'next'), 'se'))
        self.assertEqual([r['status'] for r in dashboard._list(self.db)], ['recovery'])
