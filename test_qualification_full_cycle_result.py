import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from qualification_full_cycle_result import review_archive, verified


class FullCycleArchiveReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path.cwd() / 'offline verifier paths'
        self.executor = self.root / 'frozen executor'
        self.run_id = '20261122-140005-5152da'
        self.run_directory = self.root / 'archive' / self.run_id
        self.plan = {'configuration': {'game_edition': 'se'}, 'executor': str(self.executor)}
        names = ['executor-build', 'run-lifecycle', 'owned-launch', 'playable-world', 'loaded-modules',
                 'declared-gameplay', 'owned-and-original-saves', 'shutdown-and-restoration',
                 'inventory-movie-admission']
        self.valid = {'schemaVersion': 1, 'edition': 'se', 'runId': self.run_id,
                      'qualification': 'verified', 'scenarioSha256': 'f' * 64,
                      'checks': [{'name': name, 'status': 'verified', 'evidence': {'sources': 2}} for name in names]}

    def review(self, output, returncode=0):
        stdout = output if isinstance(output, str) else json.dumps(output)
        child = subprocess.CompletedProcess([], returncode, stdout=stdout)
        with patch('qualification_full_cycle_result.subprocess.run', return_value=child) as command:
            return review_archive(self.plan, self.run_directory, self.run_id), command

    def test_uses_frozen_executor_command_and_accepts_bound_verified_output(self):
        result, command = self.review(self.valid)
        self.assertEqual(result, self.valid)
        command.assert_called_once_with(
            [sys.executable, '-E', '-s', '-B', '-X', 'utf8', str(self.executor / 'run.py'),
             'qualify-run', '--edition', 'se', '--run-directory', str(self.run_directory)],
            cwd=self.executor, encoding='utf-8', stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=60, check=False)
        self.plan['configuration']['game_edition'] = 'vr'
        vr_proof = dict(self.valid['checks'][-1], name='vr-physical-gameplay')
        result, command = self.review(dict(self.valid, edition='vr', checks=self.valid['checks'][:-1] + [vr_proof]))
        self.assertEqual(result['qualification'], 'verified')
        self.assertEqual(command.call_args.args[0][9], 'vr')

    def test_rejects_wrong_or_ambiguous_successful_output(self):
        unverified = [{'name': 'archive-proof', 'status': 'unverified', 'reason': 'missing evidence'}]
        cases = [dict(self.valid, edition='vr'), dict(self.valid, runId='20261122-140005-ababab'),
                 dict(self.valid, schemaVersion=True), dict(self.valid, checks=[]),
                 dict(self.valid, checks=self.valid['checks'] * 2), dict(self.valid, checks=unverified),
                 dict(self.valid, checks=self.valid['checks'][:-1]),
                 dict(self.valid, checks=self.valid['checks'] + [{'name': 'unexpected', 'status': 'verified'}]),
                 dict(self.valid, scenarioSha256='invalid'), dict(self.valid, qualification='not-qualified'),
                 'not JSON', '{"schemaVersion":1,' + json.dumps(self.valid)[1:]]
        for case in cases:
            with self.subTest(case=case):
                result, _ = self.review(case)
                self.assertEqual(result['qualification'], 'not-qualified')
                self.assertIn('reason', result)
                self.assertEqual(result['checks'], [])

    def test_release_predicate_requires_exact_packet_identity_and_edition_proofs(self):
        self.assertTrue(verified(self.valid, 'se', self.run_id, 'f' * 64))
        self.assertFalse(verified(self.valid, 'se', self.run_id, 'e' * 64))
        self.assertFalse(verified(self.valid, 'se', '20261122-140005-ababab', 'f' * 64))
        self.assertFalse(verified(dict(self.valid, edition='vr'), 'vr', self.run_id, 'f' * 64))

    def test_preserves_native_rejection_and_archive_intake_errors(self):
        cases = [dict(self.valid, qualification='not-qualified', checks=[
            {'name': 'playable-world', 'status': 'unverified', 'reason': 'no observed world'}]),
            {'schemaVersion': 1, 'edition': 'se', 'qualification': 'not-qualified', 'checks': [
                {'name': 'archive', 'status': 'unverified', 'reason': 'missing state file'}]}]
        for case in cases:
            with self.subTest(case=case):
                result, _ = self.review(case, returncode=2)
                self.assertEqual(result['qualification'], 'not-qualified')
                self.assertEqual(result['checks'], case['checks'])

    def test_refuses_positive_text_with_nonzero_exit(self):
        for code in (2, 7):
            with self.subTest(code=code):
                result, _ = self.review(self.valid, returncode=code)
                self.assertEqual(result['qualification'], 'not-qualified')
                self.assertIn('exit', result['reason'])

    def test_process_errors_never_supply_a_pass(self):
        for error in (OSError(), subprocess.TimeoutExpired([], 60), UnicodeError()):
            with self.subTest(error=error):
                with patch('qualification_full_cycle_result.subprocess.run', side_effect=error):
                    result = review_archive(self.plan, self.run_directory, self.run_id)
                self.assertEqual(result['qualification'], 'not-qualified')
                self.assertIn('reason', result)

    def test_does_not_start_subprocess_on_invalid_inputs(self):
        with patch('qualification_full_cycle_result.subprocess.run') as command:
            for path, run_id in ((Path('relative'), self.run_id), (self.run_directory, 'not-a-run')):
                with self.subTest(path=path, run_id=run_id):
                    self.assertEqual(review_archive(self.plan, path, run_id)['qualification'], 'not-qualified')
            command.assert_not_called()


if __name__ == '__main__':
    unittest.main()
