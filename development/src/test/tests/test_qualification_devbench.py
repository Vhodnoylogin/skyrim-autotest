import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from skyrim_autotest import qualification_devbench
from skyrim_autotest.api_contract import MINIMUM_DEVBENCH


def sample(edition):
    game = {'pid': 531, 'birth': 134000000000000000, 'path': r'D:\Skyrim\SkyrimSE.exe'}
    if edition == 'vr':
        game['path'] = r'D:\Skyrim\SkyrimVR.exe'
    startup = {'launch': {'at': 1}, 'observedAt': [2, 3], 'healthSamples': [{'frame': 11}, {'frame': 12}]}
    scenario = {'name': 'scenario', 'status': 'running', 'startedAt': 7}
    state = {'id': '20261130-022500-abcdef', 'game': game, 'port': 8765, 'devbenchStartup': startup,
             'devbenchVersion': '1.39.0', 'executionStages': [{**scenario, 'status': 'completed', 'finishedAt': 9}]}
    native = {'plugin': 'devbench', 'version': '1.39.0', 'pid': 531, 'port': 8765,
              'exe': game['path'].split('\\')[-1], 'vr': edition == 'vr'}
    rows = [
        {'kind': 'devbench-startup-admitted', 'evidence': startup},
        {'kind': 'phase', 'name': 'wait-task-queue'},
        {'kind': 'tool-error', 'tool': 'inspect', 'args': {'kind': 'state'}},
        {'kind': 'tool', 'tool': 'inspect', 'args': {'kind': 'state'}, 'result': native, 'port': 8765},
        {'kind': 'devbench-release-admitted', 'version': '1.39.0', 'minimumVersion': MINIMUM_DEVBENCH},
        {'kind': 'task-queue-ready', 'state': native},
        {'kind': 'phase', 'name': 'gameplay-world-ready'},
        {'kind': 'tool', 'tool': 'inspect', 'args': {'kind': 'state'}, 'result': {'other': 'probe'}},
        {'kind': 'execution-stage', 'runId': state['id'], 'stage': scenario},
    ]
    return copy.deepcopy(state), [copy.deepcopy(row) for row in rows]


class QualificationDevBenchTests(unittest.TestCase):
    def verify(self, state, rows, edition):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / 'steps.jsonl'
            raw = b''.join((json.dumps(row) + '\n').encode('utf-8') for row in rows)
            path.write_bytes(raw)
            result = qualification_devbench.verify(directory, state, edition)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(result['journalSha256'], hashlib.sha256(raw).hexdigest())
            return result

    def test_original_queue_observation_is_verified_for_both_editions(self):
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition):
                state, rows = sample(edition)
                proof = self.verify(state, rows, edition)
                self.assertEqual(proof['version'], '1.39.0')
                self.assertEqual(proof['sourceLines']['inspect-state'], 4)
                self.assertEqual(proof['sourceLines']['scenario-start'], 9)

    def test_duplicate_missing_late_or_scoped_ready_receipts_are_refused(self):
        mutations = (
            ('missing', lambda rows: rows.pop(3)),
            ('duplicate', lambda rows: rows.insert(5, copy.deepcopy(rows[4]))),
            ('late', lambda rows: rows.append(rows.pop(5))),
            ('scoped', lambda rows: rows[4].update(scenarioStep={'index': 0})),
            ('wrong-phase', lambda rows: rows[1].update(name='different-phase')),
        )
        for name, alter in mutations:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'DevBench release'):
                state, rows = sample('se')
                alter(rows)
                self.verify(state, rows, 'se')

    def test_archive_does_not_accept_substituted_provider_or_release(self):
        for field, replacement, diagnostic in (
            ('version', '1.38.99', 'or later'),
            ('port', 8766, 'owned game endpoint'),
            ('pid', 532, 'owned game endpoint'),
            ('vr', False, 'owned game endpoint'),
        ):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, diagnostic):
                state, rows = sample('vr')
                rows[3]['result'][field] = replacement
                rows[5]['state'][field] = replacement
                if field == 'version':
                    rows[4]['version'] = state['devbenchVersion'] = replacement
                self.verify(state, rows, 'vr')
