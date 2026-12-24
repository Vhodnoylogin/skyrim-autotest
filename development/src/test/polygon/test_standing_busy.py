import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import types
import unittest
from unittest.mock import patch

import polygon


class Busy(RuntimeError):
    pass


class Blocked(RuntimeError):
    pass


class StandingBusyTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.queue = polygon.Polygon(self.root)
        self.runtime = self.root / 'executor-runtime'
        self.folder = self.queue.evidence_dir('subject-order')
        self.order = {'id': 'subject-order', 'profile': 'Exact profile', 'sourceChat': 'test-origin',
                      'resolvedConfig': {'runtime': str(self.runtime), 'game_edition': 'se'},
                      'scenarioData': {}, 'inputs': []}
        self.request = json.dumps(self.order)
        with self.queue.connect() as con:
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES(?,?,?,?,?,?,?)",
                        (self.order['id'], 'automatic', 'subject', 'test-origin', 'running', 10, self.request))
            self.queue.event(con, self.order['id'], 'queued')
            self.queue.event(con, self.order['id'], 'running', 'standing authorization')
            self.claim = self.queue.standing_claim(con, self.order['id'])
        self.row = self.queue.get(self.order['id'])
        self.runner = types.SimpleNamespace(native=types.SimpleNamespace(Busy=Busy), Blocked=Blocked)

    def attempt(self):
        now = time.time() - 1
        with self.queue.connect() as con:
            con.execute('INSERT INTO attempts VALUES(?,?)', (self.order['id'], now))
        return now

    def receipt(self, started, stage='preflight', code='foreign_session', exception=Blocked, **changes):
        receipt_id = 'a' * 32
        path = self.runtime / 'admission-receipts' / (receipt_id + '.json')
        if not (self.folder / 'scenario.json').exists():
            polygon.write(self.folder / 'scenario.json', {})
        failure = {'code': code, 'reason': 'fixture', 'exceptionType': exception.__name__}
        result = {'schemaVersion': 1, 'requestId': receipt_id, 'orderId': self.order['id'], 'command': 'run',
                  'edition': 'se', 'stage': stage, 'failure': failure, 'startedAt': started + 0.1,
                  'finishedAt': started + 0.2, 'scenarioSha256': polygon.digest(self.folder / 'scenario.json'),
                  'profileSha256': hashlib.sha256(self.order['profile'].encode('utf-8')).hexdigest(),
                  'runRegistered': False, 'gameLaunchDispatched': False, 'subjectStarted': False, **changes}
        polygon.write(path, result)
        error = exception('fixture refusal')
        error.admission_code = code
        error.admission = {'requestId': receipt_id, 'receipt': str(path), 'stage': stage, 'failure': failure}
        return path, error

    def record(self, error, started):
        return self.queue.record_standing_busy(error, self.runner, self.order, self.order['resolvedConfig'],
                                               self.folder, self.claim, started)

    def test_exact_prelaunch_busy_waits_without_a_second_attempt_or_new_order(self):
        def child(args, **_):
            self.assertEqual(args[-2:], ['--standing-claim', str(self.claim)])
            started = self.attempt()
            _, error = self.receipt(started, 'session_lock', 'session_busy', Busy)
            self.assertTrue(self.record(error, started))
            return types.SimpleNamespace(returncode=polygon.STANDING_BUSY_EXIT)

        with patch.object(self.queue, 'check_launch_authorization'), patch.object(self.queue, 'runtime_pins', return_value=[]), \
                patch.object(polygon.subprocess, 'run', side_effect=child):
            result = self.queue.execute_claimed(self.row, standing=True)
        self.assertEqual(result, {'id': self.order['id'], 'status': 'waiting_for_bench', 'reason': 'session_busy'})
        current = self.queue.get(self.order['id'])
        self.assertEqual((current['status'], current['request'], current['submitted']), ('queued', self.request, 10))
        self.assertIsNone(current['packet'])
        with self.queue.connect() as con:
            self.assertFalse(con.execute('SELECT id FROM attempts').fetchone())
            events = con.execute('SELECT status FROM events WHERE id=? ORDER BY seq', (self.order['id'],)).fetchall()
            self.assertEqual([event[0] for event in events], ['queued', 'running', 'standing_wait'])

    def test_unproven_or_wrong_stage_busy_cannot_generate_a_wait_witness(self):
        started = self.attempt()
        for changes in ({'gameLaunchDispatched': True}, {'runRegistered': True}, {'subjectStarted': None},
                        {'scenarioSha256': '0' * 64}, {'startedAt': started - 1}):
            with self.subTest(changes=changes):
                _, error = self.receipt(started, **changes)
                self.assertFalse(self.record(error, started))
        _, error = self.receipt(started, stage='command_endpoint')
        self.assertFalse(self.record(error, started))
        _, error = self.receipt(started, code='missing_loader')
        self.assertFalse(self.record(error, started))
        _, error = self.receipt(started)
        error.run_directory = 'uncertain registered run'
        self.assertFalse(self.record(error, started))
        self.assertFalse((self.folder / f'standing-busy-{self.claim}.json').exists())

    def test_receipt_change_or_existing_run_keeps_the_existing_claim(self):
        started = self.attempt()
        receipt, error = self.receipt(started)
        self.assertTrue(self.record(error, started))
        with patch.object(self.queue, 'matching_runs', return_value=[('registered', {})]):
            self.assertIsNone(self.queue.defer_standing_busy(self.row, self.claim, self.order, self.folder))
        receipt.write_bytes(receipt.read_bytes() + b' ')
        self.assertIsNone(self.queue.defer_standing_busy(self.row, self.claim, self.order, self.folder))
        self.assertEqual(self.queue.get(self.order['id'])['status'], 'running')
        with self.queue.connect() as con:
            self.assertEqual(con.execute('SELECT started FROM attempts').fetchone()[0], started)

    def test_internal_child_requires_the_current_exact_standing_sequence(self):
        for sequence in (None, self.claim - 1):
            with self.subTest(sequence=sequence), self.assertRaisesRegex(ValueError, 'exact standing dispatch claim'):
                self.queue.child_execute(self.order['id'], standing_claim=sequence)
        with self.queue.connect() as con:
            self.assertFalse(con.execute('SELECT id FROM attempts').fetchone())

    def test_child_writes_exact_native_refusal_for_parent(self):
        polygon.write(self.folder / 'config.json', self.order['resolvedConfig'])
        polygon.write(self.folder / 'scenario.json', self.order['scenarioData'])
        polygon.write(self.folder / 'executor-pins.json', [])

        def run(*_, **__):
            with self.queue.connect() as con:
                started = con.execute('SELECT started FROM attempts WHERE id=?', (self.order['id'],)).fetchone()[0]
            # Native receipt same-clock bounds include an instant receipt after admission begins.
            now = time.time()
            _, error = self.receipt(started, startedAt=now, finishedAt=now)
            raise error

        package = types.ModuleType('skyrim_autotest')
        package.runner = self.runner
        config = types.ModuleType('skyrim_autotest.config')
        config.load = polygon.read
        self.runner.run = run
        self.runner.configure = lambda _: None
        with patch.dict(sys.modules, {'skyrim_autotest': package, 'skyrim_autotest.config': config}), \
                patch.object(self.queue, 'executor'), patch.object(self.queue, 'check_launch_authorization'), \
                patch.object(self.queue, 'source_profile', return_value=self.order['profile']):
            self.assertEqual(self.queue.child_execute(self.order['id'], standing_claim=self.claim), polygon.STANDING_BUSY_EXIT)
        self.assertEqual(polygon.read(self.folder / f'standing-busy-{self.claim}.json')['code'], 'foreign_session')


if __name__ == '__main__':
    unittest.main()
