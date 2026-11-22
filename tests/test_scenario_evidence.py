import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import runner, scenarios
from skyrim_autotest.restart_budget import digest, step_identity


class ScenarioEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.session = self.make_session('first')
        self.step = {
            'name': 'Read player evidence',
            'tool': 'inspect',
            'args': {'kind': 'scene'},
            'assert': [{'path': 'value', 'type': 'integer'}],
        }

    def make_session(self, name):
        directory = self.root / name
        directory.mkdir()
        return runner.Session(directory, {'id': 'evidence-run', 'game': {'pid': 42}, 'port': 1909, 'checks': []})

    def execute(self, *responses):
        traffic = [row for response in responses for row in ({'pid': 42}, response)]
        with patch.object(runner, 'request', side_effect=traffic), patch.object(runner.native, 'alive', return_value=True):
            scenarios.execute(self.session, {'schemaVersion': 1, 'steps': [self.step]})

    def receipts(self):
        return [runner.read_json(path) for path in self.session.dir.glob('scenario-step-*.receipt.json')]

    def journal(self, session):
        return [json.loads(line) for line in (session.dir / 'steps.jsonl').read_text(encoding='utf-8').splitlines()]

    def test_success_receipt_binds_original_response_and_entire_step(self):
        reply = {'value': 4, 'cell': 'Тест'}
        self.execute(reply)

        legacy = self.session.dir / 'step-000.json'
        self.assertEqual(runner.read_json(legacy), reply)
        self.assertEqual(list(self.session.dir.glob('step-*.json')), [legacy])
        receipt, = self.receipts()
        self.assertEqual(receipt['contract'], 'scenario-step-receipt/1')
        self.assertEqual(receipt['runId'], 'evidence-run')
        self.assertEqual(receipt['step'], step_identity('steps', 0, self.step))
        self.assertEqual(receipt['stepSha256'], digest(self.step))
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(receipt['requestAttempts'], 1)
        self.assertEqual(receipt['response'], {'file': legacy.name, 'sha256': runner.sha(legacy)})

    def test_mobility_followups_execute_only_after_success_with_post_step_identity(self):
        from skyrim_autotest import mobility_probe

        scenario = {'schemaVersion': 1, 'kind': 'vr-mobility-probe', 'cell': 'RealmLorkhan',
                    'postSteps': [self.step]}
        scenarios.validate(scenario)
        with self.assertRaisesRegex(ValueError, 'Each step needs'):
            scenarios.validate(dict(scenario, postSteps=[{}]))
        with (patch.object(mobility_probe, 'execute', side_effect=AssertionError('Physical check failed')),
              patch.object(runner, 'request') as request):
            with self.assertRaisesRegex(AssertionError, 'Physical check failed'):
                scenarios.execute(self.session, scenario)
            request.assert_not_called()
        self.assertFalse(self.receipts())

        with (patch.object(mobility_probe, 'execute') as probe,
              patch.object(runner, 'request', side_effect=[{'pid': 42}, {'value': 4}]),
              patch.object(runner.native, 'alive', return_value=True)):
            scenarios.execute(self.session, scenario)
        probe.assert_called_once_with(self.session, scenario)
        receipt, = self.receipts()
        self.assertEqual(receipt['step'], step_identity('postSteps', 0, self.step))
        self.assertEqual(receipt['status'], 'passed')
        self.assertFalse(self.session.state['postStepsActive'])

    def test_failed_assertion_retains_a_raw_reply_without_legacy_success_artifact(self):
        self.step['assert'] = [{'path': 'value', 'equals': 5}]
        failing_reply = {'value': 4, 'cell': 'Тест'}
        with self.assertRaisesRegex(AssertionError, 'Assertion failed: Read player evidence'):
            self.execute(failing_reply)

        self.assertFalse((self.session.dir / 'step-000.json').exists())
        receipt, = self.receipts()
        self.assertEqual(receipt['status'], 'failed')
        self.assertEqual(receipt['requestAttempts'], 1)
        self.assertEqual(receipt['lastReply']['result'], failing_reply)
        self.assertEqual(receipt['lastReply']['requestAttempt'], 1)
        self.assertEqual(receipt['failure'], {
            'kind': 'assertion_failed',
            'assertionPath': 'value',
            'diagnostic': 'Returned-state assertion failed',
            'exceptionType': 'AssertionError',
            'reason': 'Assertion failed: Read player evidence',
        })

    def test_reentering_same_slot_preserves_original_response_and_receipt(self):
        self.execute({'value': 1})
        first, = self.receipts()
        original = self.session.dir / first['response']['file']
        original_bytes = original.read_bytes()
        self.execute({'value': 2})

        first_after, later = sorted(self.receipts(), key=lambda row: row['startedMonotonicNs'])
        self.assertEqual(first, first_after)
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertNotEqual(later['receiptId'], first['receiptId'])
        self.assertEqual(later['stepSha256'], first['stepSha256'])
        alternate = self.session.dir / later['response']['file']
        self.assertNotEqual(alternate, original)
        self.assertEqual(runner.read_json(alternate), {'value': 2})
        self.assertEqual(later['response']['sha256'], runner.sha(alternate))

    def test_poll_attempt_context_is_session_local_and_cleared_after_step(self):
        self.step['poll'] = True
        self.step['assert'] = [{'path': 'value', 'equals': 2}]
        other = self.make_session('other')
        replies = iter([{'value': 1}, {'value': 2}])

        def transport(port, route, args=None, **options):
            if route == 'api/health':
                return {'pid': 42}
            other.log('parallel-session')
            return next(replies)

        with (patch.object(runner, 'request', side_effect=transport),
              patch.object(runner.native, 'alive', return_value=True),
              patch.object(scenarios.time, 'sleep')):
            scenarios.execute(self.session, {'schemaVersion': 1, 'steps': [self.step]})
        self.session.log('after-step')

        receipt, = self.receipts()
        self.assertEqual(receipt['requestAttempts'], 2)
        rows = self.journal(self.session)
        contexts = [row['scenarioStep'] for row in rows if row['kind'] == 'tool']
        self.assertEqual(contexts, [
            {'receiptId': receipt['receiptId'], 'section': 'steps', 'index': 0, 'requestAttempt': attempt}
            for attempt in (1, 2)
        ])
        self.assertNotIn('scenarioStep', rows[-1])
        self.assertTrue(all('scenarioStep' not in row for row in self.journal(other)))
