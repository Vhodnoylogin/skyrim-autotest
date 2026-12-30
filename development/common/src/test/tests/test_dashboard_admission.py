from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import dashboard as board, native
from skyrim_autotest.dashboard import admission_status


def test_dashboard_admission():
    for count, expected in enumerate(('ready', 'queued', 'queued')):
        observed = admission_status(count)
        assert type(observed) is str and observed == expected


def load_tests(loader, tests, pattern):
    tests.addTest(unittest.FunctionTestCase(test_dashboard_admission))
    return tests


class Reservations(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.db = Path(folder) / 'queue with spaces.sqlite3'
        self.enterContext(patch.object(board, 'exclusive_session', nullcontext))
        self.enterContext(patch.object(board.queue_handoff, 'running', return_value=None))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(redirect_stderr(io.StringIO()))

    def post(self, label='First', edition='se'):
        return board.operate(self.db, 'post', id=label, requester=label, edition=edition, build='offline')['request']

    def rows(self):
        return board.operate(self.db, 'list')['notices']

    def test_viewer_does_not_create_or_change_database(self):
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.db.exists())
        first = self.post()
        before = self.db.read_bytes()
        self.assertEqual(self.rows(), [first])
        self.assertEqual(before, self.db.read_bytes())

    def test_one_viewer_per_board_and_read_only_status(self):
        args = ['--db', str(self.db)]
        # A live Bridge wakes the viewer via a Win32 event instead of time.sleep.
        # Control both sides of that boundary, including nested "list" requests.
        downloads = [{'pid': 41, 'state': 'busy', 'active': 1, 'seq': 3}]
        self.enterContext(patch.object(board.mo2_downloads, 'current', return_value=downloads))

        def second(observed, timeout):
            self.assertEqual(observed, downloads)
            self.assertEqual(timeout, 1)
            self.assertEqual(board.main([*args, 'list', '--json']), 0)
            report = json.loads(self.output.getvalue().splitlines()[-1])
            self.assertEqual(report['database'], str(self.db.resolve()))
            self.assertTrue(report['viewerOpen'])
            self.assertEqual(report['mo2Downloads'], downloads)
            self.assertEqual(board.main([*args, 'watch']), 0)
            self.assertIn('already open', self.output.getvalue())
            raise KeyboardInterrupt
        with patch.object(board.mo2_downloads, 'wait', side_effect=second):
            self.assertEqual(board.main([*args, 'watch']), 0)
        self.assertEqual(board.main([*args, 'list', '--json']), 0)
        self.assertFalse(json.loads(self.output.getvalue().splitlines()[-1])['viewerOpen'])
        self.assertFalse(self.db.exists())

    def test_viewer_reports_a_new_idle_generation_without_consulting_real_mo2(self):
        busy = [{'pid': 41, 'state': 'busy', 'active': 2, 'seq': 10}]
        idle = [{'pid': 41, 'state': 'idle', 'active': 0, 'seq': 11}]
        with (patch.object(board.mo2_downloads, 'current', side_effect=[busy, idle]),
              patch.object(board.mo2_downloads, 'wait', side_effect=[None, KeyboardInterrupt]) as wait):
            self.assertEqual(board.main(['--db', str(self.db), 'watch']), 0)
        self.assertEqual([c.args for c in wait.call_args_list], [(busy, 1), (idle, 1)])
        text = self.output.getvalue()
        self.assertLess(text.index('downloads busy active=2'), text.index('downloads idle'))
        self.assertFalse(self.db.exists())

    def test_live_owner_then_recovery_preserves_fifo_across_editions(self):
        self.post()
        self.post('Second', 'vr')
        notice = self.db, 'First', 'First'
        with board.claim(notice, 'se'):
            self.assertEqual([r['status'] for r in self.rows()], ['running', 'queued'])
            board.require_turn(*notice, 'se')
            with self.assertRaises(ValueError):
                with board.claim(notice, 'se'):
                    self.fail('double ownership')
            with self.assertRaises(board.LaunchQueued):
                board.require_turn(self.db, 'Second', 'Second', 'vr')
        board.withdraw(notice, 'se')
        self.assertEqual([r['status'] for r in self.rows()], ['recovery', 'queued'])
        with self.assertRaisesRegex(ValueError, 'recovery'):
            board.require_turn(*notice, 'se')
        with self.assertRaisesRegex(ValueError, 'restored'):
            board.operate(self.db, 'close', id='First', requester='First')
        with patch.object(board, '_busy_processes', return_value=[]):
            board.operate(self.db, 'close', id='First', requester='First', restored=True)
        self.assertEqual(board.require_turn(self.db, 'Second', 'Second', 'vr')['position'], 0)

    def test_hidden_pid_cannot_cause_false_recovery_or_close_a_live_claim(self):
        self.post()
        with board.claim((self.db, 'First', 'First'), 'se'), patch.object(native, 'alive', return_value=False):
            self.assertEqual(self.rows()[0]['status'], 'running')
            with patch.object(board.os, 'getpid', return_value=-1), self.assertRaisesRegex(ValueError, 'active'):
                board.operate(self.db, 'close', id='First', requester='First', restored=True)

    def test_private_process_namespace_cannot_claim_a_shared_stand(self):
        with patch.object(native, 'processes', return_value=[{'pid': 2222, 'name': 'python.exe'}]), \
                self.assertRaisesRegex(ValueError, 'host terminal'):
            board._busy_processes()

    @unittest.skipUnless(os.name == 'nt', 'Windows session ownership')
    def test_external_holder_waits_for_cleanup_and_a_positive_answer(self):
        def commands():
            self.assertEqual(self.rows()[0]['status'], 'held')
            self.assertEqual(self.post('Second', 'vr')['position'], 1)
            yield 'yes\n'
            yield 'restored\n'
            self.assertEqual(self.rows()[0]['status'], 'held')
            yield 'restored\n'
        with patch.object(board, '_busy_processes', side_effect=[[], [], [], ['ModOrganizer.exe'], []]), \
                patch.object(board.sys, 'stdin', commands()):
            self.assertEqual(board.main(['--db', str(self.db), 'hold', '--edition', 'se', '--requester',
                                         'External', '--build', 'offline']), 0)
        self.assertIn('Still active', self.errors.getvalue())
        self.assertEqual([json.loads(r)['request']['status'] for r in self.output.getvalue().splitlines()],
                         ['held', 'closed'])
        self.assertEqual(self.rows()[0]['requester'], 'Second')

    @unittest.skipUnless(os.name == 'nt', 'Windows session ownership')
    def test_existing_game_never_grants_a_turn_and_eof_never_frees_one(self):
        with patch.object(board, '_busy_processes', return_value=['SkyrimVR.exe']):
            with self.assertRaisesRegex(ValueError, 'busy'):
                board.hold(self.db, 'se', 'External', 'offline', 0)
            self.assertEqual(self.rows(), [])
        with patch.object(board, '_busy_processes', return_value=[]), patch.object(board.sys, 'stdin', io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'Lost controller'):
                board.hold(self.db, 'vr', 'External', 'offline', 0)
            self.assertEqual(self.rows()[0]['status'], 'recovery')
