import copy
from pathlib import Path
import tempfile
import unittest

import polygon


class ExitEvidenceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.run = Path(scratch.name) / '20261124-130054-ca5e52'
        self.run.mkdir()
        game = {'pid': 43976, 'birth': 134399880703470769, 'path': r'D:\Game\SkyrimSE.exe'}
        self.sample = {'schemaVersion': 1, 'identityVerified': True, 'status': 'exited',
                       'identity': game, 'expectedIdentity': game, 'handleRetained': True,
                       'exitCodeAvailable': True, 'exitCode': 3221225477, 'exitCodeHex': '0xC0000005',
                       'stage': 'owned-processes-ended', 'observedAtUtc': '2026-11-24T10:16:17.339Z'}
        self.state = {'id': self.run.name, 'game': game, 'owned': [{'role': 'game', 'identity': game}],
                      'done': True, 'restored': True, 'gameTermination': None}

    def summary(self, *, reason='', outcome='failed', change_result=None, pin_result=True):
        self.state.setdefault('gameProcessObservations', [self.sample])
        result = copy.deepcopy({key: self.state[key] for key in
                               ('id', 'restored', 'gameProcessObservations', 'gameTermination')})
        if 'forcedGameStop' in self.state:
            result['forcedGameStop'] = self.state['forcedGameStop']
        if change_result:
            change_result(result)
        polygon.write(self.run / 'state.json', self.state)
        polygon.write(self.run / 'result.json', result)
        pins = {self.run / 'state.json'}
        if pin_result:
            pins.add(self.run / 'result.json')
        return polygon.Polygon.execution_summary({'id': 'order'}, self.run, outcome, reason, pins)

    def test_nonzero_process_exit_is_independent_of_assertion_and_collection(self):
        value = self.summary(reason='All action checks completed; owned game shutdown was abnormal_exit (0xC0000005)')
        self.assertEqual(value['terminationCause'], 'unexpected_process_exit')
        self.assertEqual(value['processExit']['status'], 'abnormal_exit')
        self.assertEqual(value['processExit']['exitCodeHex'], '0xC0000005')
        self.assertTrue(value['restored'])

        asserted = self.summary(reason='Assertion failed: subject')
        self.assertEqual(asserted['terminationCause'], 'assertion_stop')
        self.assertEqual(asserted['processExit'], value['processExit'])
        self.state['collectionComplete'] = False
        incomplete = self.summary()
        self.assertEqual(incomplete['terminationCause'], 'evidence_collection_failure')
        self.assertEqual(incomplete['processExit'], value['processExit'])

    def test_zero_exit_with_and_without_verified_owned_close(self):
        self.sample.update(exitCode=0, exitCodeHex='0x00000000')
        observed = self.summary(outcome='passed')
        self.assertEqual(observed['processExit']['status'], 'exit_observed')
        self.assertEqual(observed['terminationCause'], 'unknown')

        self.state['gameTermination'] = {
            'kind': 'normal_close', 'game': self.state['game'], 'exitCode': 0, 'exitCodeHex': '0x00000000',
            'exitCodeAvailable': True, 'identityVerified': True, 'ownQuitRequest': True, 'forcedGameStop': False,
            'observationStage': self.sample['stage'], 'observedAtUtc': self.sample['observedAtUtc']}
        closed = self.summary(outcome='passed')
        self.assertEqual(closed['processExit']['status'], 'normal_close')
        self.assertEqual(closed['terminationCause'], 'normal_close')
        interrupted = self.summary(reason='Game lost foreground while testing')
        self.assertEqual(interrupted['terminationCause'], 'operational_interruption')
        self.assertEqual(interrupted['processExit'], closed['processExit'])
        mismatch = self.summary(change_result=lambda row: row['gameTermination'].update(ownQuitRequest=False))
        self.assertEqual(mismatch['processExit']['status'], 'exit_observed')
        self.state['gameTermination'].pop('ownQuitRequest')
        self.assertEqual(self.summary()['processExit']['status'], 'exit_observed')
        self.state['game']['path'] = r'D:\Game\SkyrimVR.exe'
        self.assertEqual(self.summary()['processExit']['status'], 'normal_close')

    def test_reject_foreign_conflicting_and_unpinned_originals(self):
        for controls in (
            {'pin_result': False},
            {'change_result': lambda row: row.update(id='another-run')},
            {'change_result': lambda row: row['gameProcessObservations'][0].update(handleRetained=1)},
        ):
            with self.subTest(controls=controls):
                observed = self.summary(**controls)['processExit']
                self.assertEqual(observed['status'], 'exit_unverified')
                self.assertNotIn('exitCode', observed)

        foreign = {**self.state['game'], 'birth': self.state['game']['birth'] - 1}
        self.state['gameProcessObservations'] = [{**self.sample, 'identity': foreign, 'expectedIdentity': foreign}]
        self.assertEqual(self.summary()['processExit']['status'], 'exit_unverified')

        self.state['gameProcessObservations'] = [self.sample, {**self.sample, 'exitCode': 0, 'exitCodeHex': '0x00000000'}]
        self.assertEqual(self.summary()['processExit']['reason'], 'Conflicting retained exit codes')

    def test_later_unavailable_read_preserves_exit_and_forced_stop(self):
        self.state['gameProcessObservations'] = [self.sample, {**self.sample, 'status': 'unavailable', 'handleRetained': False}]
        self.state['forcedGameStop'] = True
        value = self.summary()
        self.assertEqual(value['processExit']['status'], 'forced_stop')
        self.assertEqual(value['terminationCause'], 'forced_process_stop')
        self.assertEqual(value['processExit']['exitCode'], 3221225477)


if __name__ == '__main__':
    unittest.main()
