"""Qualification validation against original-format receipts and tool journal rows."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
import unittest

from skyrim_autotest import qualification_steps, runner
from skyrim_autotest.restart_budget import step_identity
from skyrim_autotest.scenario_evidence import StepReceipt


RUN = 'offline-qualification'
SCENARIO_SHA = 'a' * 64
PLATFORM = {'name': 'Verify the world', 'tool': 'platform', 'args': {'operation': 'state.read'},
            'assert': [{'path': 'world.ready', 'equals': True}]}
EXTENSION = {'name': 'Read the independent provider', 'tool': 'test-extension',
             'args': {'extension': 'example.owned-snapshot', 'version': '1.0.0',
                      'operation': 'player', 'request': {}},
             'assert': [{'path': 'result.player.loaded3D', 'equals': True}]}
READY = {'world': {'ready': True}}


class EvidenceSession:
    log = runner.Session.log

    def __init__(self, directory):
        self.dir = directory
        self.state = {'id': RUN}
        self.lock = RLock()


class QualificationStepTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.session = EvidenceSession(self.directory)

    def platform(self, index=0, section='steps', step=PLATFORM, attempts=(READY,), *, duplicate_row=False):
        receipt = StepReceipt(self.session, step_identity(section, index, step), step)
        with receipt:
            self.session.log('phase', name='scenario: ' + step['name'])
            for attempt, result in enumerate(attempts, start=1):
                receipt.attempt = attempt
                self.session.log('tool', tool='platform', args=step['args'], result=result)
                receipt.received(result)
            if duplicate_row:
                self.session.log('tool', tool='platform', args=step['args'], result=attempts[-1])
            receipt.complete(attempts[-1], asserted=True)
        return self.directory / (receipt.name + '.receipt.json')

    def extension(self, index=0, section='steps', *, nonce='b' * 32, raw_changes=None):
        receipt = StepReceipt(self.session, step_identity(section, index, EXTENSION), EXTENSION)
        identity = {'extension': 'example.owned-snapshot', 'version': '1.0.0',
                    'operation': 'player', 'abiVersion': 1}
        provider = 'autotest_example_player'
        evidence = {'runId': RUN, 'scenarioSha256': SCENARIO_SHA, 'manifestSha256': 'c' * 64,
                    'step': receipt.identity, 'provider': {'identifier': provider}}
        native = {'ok': True, 'available': True, 'sample': {'requestNonce': nonce},
                  'player': {'loaded3D': True}, 'units': 'skyrim_engine_units'}
        with receipt:
            self.session.log('phase', name='scenario: ' + EXTENSION['name'])
            receipt.attempt = 1
            self.session.log('test-extension-intent', extension=identity, evidence=evidence)
            self.session.log('tool', tool='inspect',
                             args={'kind': provider, 'action': 'snapshot', 'requestNonce': nonce, 'timeoutMs': 3000},
                             result=native)
            self.session.log('test-extension-returned', extension=identity, evidence=evidence)
            reply = {'result': dict(native, **(raw_changes or {})), 'extension': identity, 'evidence': evidence}
            receipt.received(reply)
            receipt.complete(reply, asserted=True)
        return self.directory / (receipt.name + '.receipt.json')

    def verify(self, steps=(PLATFORM,), *, vr=False, scenario_sha256=SCENARIO_SHA):
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke',
                    'postSteps' if vr else 'steps': list(steps)}
        if vr:
            scenario['kind'] = 'vr-mobility-probe'
        return qualification_steps.verify(self.directory, scenario, RUN, scenario_sha256=scenario_sha256)

    def test_pass_and_hash_exact_ordered_receipts_and_journal(self):
        first, second = self.platform(), self.extension(1)
        self.session.log('restored', files=3)
        proof = self.verify((PLATFORM, EXTENSION))
        self.assertEqual((proof['section'], proof['count']), ('steps', 2))
        self.assertEqual(proof['journal']['sha256'], runner.sha(self.directory / 'steps.jsonl'))
        for index, path in enumerate((first, second)):
            row = proof['steps'][index]
            self.assertEqual(row['receipt'], {'file': path.name, 'sha256': runner.sha(path)})
            self.assertEqual(row['response']['sha256'], runner.sha(self.directory / f'step-{index:03d}.json'))
            self.assertEqual(row['assertionCount'], 1)
        self.assertLess(proof['steps'][1]['journal']['providerLine'], proof['steps'][1]['journal']['returnedLine'])
        json.dumps(proof, allow_nan=False)

    def test_vr_accepts_only_post_steps_and_can_use_the_original_fallback_filename(self):
        runner.atomic_json(self.directory / 'step-000.json', {'retained': 'historical filename'})
        receipt = self.platform(section='postSteps')
        proof = self.verify(vr=True)
        self.assertEqual(proof['section'], 'postSteps')
        self.assertEqual(proof['steps'][0]['response']['file'],
                         receipt.name.removesuffix('.receipt.json') + '.response.json')
        with self.assertRaisesRegex(ValueError, 'unexpected qualification receipt slot'):
            self.verify()

    def test_vr_rejects_no_declarative_work(self):
        with self.assertRaisesRegex(ValueError, 'needs declarative'):
            self.verify((), vr=True)

    def test_duplicate_or_failed_step_receipt_is_refused(self):
        path = self.platform()
        original = runner.read_json(path)
        for changes in ({'status': 'started'}, {'status': 'failed'}, {'status': 'interrupted'},
                        {'requestAttempts': 2}, {'requestAttempts': True}, {'runId': 'other-process'},
                        {'stepSha256': '1' * 64}, {'finishedMonotonicNs': 0}):
            with self.subTest(changes=changes):
                runner.atomic_json(path, dict(original, **changes))
                with self.assertRaises(ValueError):
                    self.verify()
        runner.atomic_json(path, original)
        self.platform()
        with self.assertRaisesRegex(ValueError, 'Duplicate or unexpected qualification receipt'):
            self.verify()

    def test_foreign_response_name_or_stale_byte_hash_is_refused(self):
        path = self.platform()
        original = runner.read_json(path)
        for name in ('../step-000.json', 'step-001.json', 'C:\\outside.json'):
            with self.subTest(name=name):
                invalid = dict(original, response=dict(original['response'], file=name))
                runner.atomic_json(path, invalid)
                with self.assertRaisesRegex(ValueError, 'own flat response'):
                    self.verify()
        runner.atomic_json(path, original)
        raw_path = self.directory / original['response']['file']
        runner.atomic_json(raw_path, {'world': {'ready': False}})
        with self.assertRaisesRegex(ValueError, 'byte hash differs'):
            self.verify()
        original['response']['sha256'] = runner.sha(raw_path)
        runner.atomic_json(path, original)
        with self.assertRaisesRegex(ValueError, 'assertion_failed'):
            self.verify()

    def test_passing_artifact_with_new_hash_must_match_original_outer_tool_row(self):
        receipt = self.platform()
        edited = runner.read_json(receipt)
        response = self.directory / edited['response']['file']
        runner.atomic_json(response, dict(READY, forged=True))
        edited['response']['sha256'] = runner.sha(response)
        runner.atomic_json(receipt, edited)
        with self.assertRaisesRegex(ValueError, 'journal tool response does not match'):
            self.verify()

    def test_duplicate_outer_response_is_not_counted_twice(self):
        self.platform(duplicate_row=True)
        with self.assertRaisesRegex(ValueError, 'Duplicate.*journal response'):
            self.verify()

    def test_journal_cannot_reference_a_foreign_receipt_identity(self):
        self.platform()
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        rows[-1]['scenarioStep']['receiptId'] = 'e' * 32
        journal.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'unknown receipt'):
            self.verify()

    def test_extension_native_payload_and_root_scenario_hash_are_both_required(self):
        self.extension(raw_changes={'units': 'incorrect'})
        with self.assertRaisesRegex(ValueError, 'does not bind.*run and scenario'):
            self.verify((EXTENSION,), scenario_sha256='d' * 64)
        with self.assertRaisesRegex(ValueError, 'extension journal does not match'):
            self.verify((EXTENSION,))

    def test_extension_nonce_cannot_be_reused_across_two_receipts(self):
        self.extension()
        self.extension(1)
        with self.assertRaisesRegex(ValueError, 'reuses a nonce'):
            self.verify((EXTENSION, EXTENSION))

    def test_polling_attempts_must_be_ordered_and_reach_assertions_once(self):
        step = dict(deepcopy(PLATFORM), poll=True)
        self.platform(step=step, attempts=({'world': {'ready': False}}, READY))
        self.assertEqual(self.verify((step,))['steps'][0]['requestAttempts'], 2)
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        rows[1]['result'] = READY
        journal.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'declared attempt outcome'):
            self.verify((step,))

    def test_missing_receipt_or_partial_journal_cannot_pass(self):
        receipt = self.platform()
        journal = self.directory / 'steps.jsonl'
        with journal.open('ab') as stream:
            stream.write(b'{"kind":"partial"')
        with self.assertRaisesRegex(ValueError, 'partial final line'):
            self.verify()
        receipt.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing qualification step'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
