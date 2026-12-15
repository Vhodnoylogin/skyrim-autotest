from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import dashboard, dashboard_reset


class DashboardResetTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.board = Path(directory) / 'launch board.sqlite3'
        self.stdout = self.enterContext(redirect_stdout(io.StringIO()))
        self.stderr = self.enterContext(redirect_stderr(io.StringIO()))
        self.mutex_held = False
        self.enterContext(patch.object(dashboard, 'exclusive_session', self.session_lock))

    @contextmanager
    def session_lock(self):
        self.assertFalse(self.mutex_held)
        self.mutex_held = True
        try:
            yield
        finally:
            self.mutex_held = False

    def post(self, id, edition='se'):
        return dashboard.operate(self.board, 'post', id=id, requester='operator', build='candidate',
                                 edition=edition)['request']

    def reset(self):
        return dashboard_reset.main(['--db', str(self.board), '--confirm'])

    def test_closes_both_editions_and_preserves_history(self):
        self.assertEqual(self.post('already-closed')['status'], 'ready')
        dashboard.operate(self.board, 'close', id='already-closed', requester='operator')
        self.assertEqual(self.post('se-case')['status'], 'ready')
        self.assertEqual(self.post('vr-case', 'vr')['status'], 'queued')

        connect = sqlite3.connect

        def connect_under_mutex(*args, **kwargs):
            self.assertTrue(self.mutex_held)
            self.assertTrue(args[0].endswith('?mode=rw'))
            self.assertTrue(kwargs['uri'])
            return connect(*args, **kwargs)

        with patch.object(dashboard_reset.sqlite3, 'connect', connect_under_mutex):
            self.assertEqual(self.reset(), 0)
        self.assertEqual(json.loads(self.stdout.getvalue()), {
            'schemaVersion': 1, 'closedRequestIds': ['se-case', 'vr-case'],
        })
        self.assertEqual(dashboard.operate(self.board, 'list')['notices'], [])
        self.assertEqual(self.post('already-closed')['status'], 'closed')
        self.assertEqual(self.post('se-case')['status'], 'closed')
        self.assertEqual(self.post('vr-case', 'vr')['status'], 'closed')
        self.assertEqual(dashboard_reset.reset(self.board)['closedRequestIds'], [])
        self.assertEqual(self.post('next-case', 'vr')['status'], 'ready')

    def test_explicit_database_and_confirmation_are_required(self):
        original = self.post('protected')
        for args in (['--db', str(self.board)], ['--confirm']):
            with self.subTest(args=args), self.assertRaises(SystemExit) as caught:
                dashboard_reset.main(args)
            self.assertEqual(caught.exception.code, 2)
        self.assertEqual(dashboard.operate(self.board, 'list')['notices'], [original])

    def test_missing_database_is_not_created(self):
        self.assertEqual(self.reset(), 2)
        self.assertFalse(self.board.exists())

    def test_does_not_touch_unrelated_or_unsupported_databases(self):
        for app_id, version in ((0, 1), (dashboard.APPLICATION_ID, dashboard.SCHEMA_VERSION + 1)):
            with self.subTest(app_id=app_id, version=version):
                with closing(sqlite3.connect(self.board)) as connection, connection:
                    connection.execute('CREATE TABLE IF NOT EXISTS notices(id TEXT, closed INTEGER, sequence INTEGER)')
                    connection.execute('DELETE FROM notices')
                    connection.execute("INSERT INTO notices VALUES ('keep', 0, 1)")
                    connection.execute(f'PRAGMA application_id = {app_id}')
                    connection.execute(f'PRAGMA user_version = {version}')
                before = self.board.read_bytes()
                self.assertEqual(self.reset(), 2)
                self.assertEqual(self.board.read_bytes(), before)

    def test_failed_update_rolls_back_all_changes(self):
        self.post('se-case')
        self.post('vr-case', 'vr')
        with closing(sqlite3.connect(self.board)) as connection, connection:
            connection.execute("""
                CREATE TRIGGER fail_test_close BEFORE UPDATE ON notices
                WHEN OLD.id = 'vr-case'
                BEGIN SELECT RAISE(FAIL, 'fixture write failure'); END
            """)
        self.assertEqual(self.reset(), 2)
        self.assertIn('fixture write failure', self.stderr.getvalue())
        notices = dashboard.operate(self.board, 'list')['notices']
        self.assertEqual([entry['id'] for entry in notices], ['se-case', 'vr-case'])

    def test_busy_session_keeps_requests(self):
        original = self.post('protected')

        with patch.object(dashboard, 'exclusive_session',
                          side_effect=ValueError('An Autotest run or recovery owns the session')):
            self.assertEqual(self.reset(), 2)
        self.assertIn('owns the session', self.stderr.getvalue())
        self.assertEqual(dashboard.operate(self.board, 'list')['notices'], [original])


if __name__ == '__main__':
    unittest.main()
