"""Offline regression controls for the typed provider refusal projection."""

import json
from pathlib import Path
import tempfile
import unittest

from skyrim_autotest.run_review import summarize


CODE = 'missing-bone-palette'
SCOPE = {'section': 'steps', 'index': 4, 'receiptId': 'ab' * 16, 'requestAttempt': 2}
REFUSAL = {'schemaVersion': 1, 'reasonCode': CODE}
PRIVATE = 'private-argument-and-diagnostic-should-stay-in-ledger'


def papyrus(reply=None):
    if reply is None:
        reply = {'status': 'refused', 'providerRefusal': REFUSAL, 'reason': f'Details: {PRIVATE}'}
    return {'kind': 'tool', 'tool': 'papyrus',
            'args': {'action': 'call', 'script': 'DiagnosticWitness', 'function': 'Read', 'args': [PRIVATE]},
            'result': {'called': True, 'returnedType': 'string',
                       'returned': reply if isinstance(reply, str) else json.dumps(reply)}}


def inspect():
    return {'kind': 'tool', 'tool': 'inspect', 'args': {'kind': 'world_observer', 'action': 'snapshot'},
            'result': {'ok': False, 'status': 'refused', 'provider': 'world_observer',
                       'providerRefusal': REFUSAL, 'detail': PRIVATE}}


class ProviderRefusalReportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ledger = Path(folder.name) / 'steps.jsonl'

    def write(self, *rows):
        with self.ledger.open('w', encoding='utf-8') as stream:
            for row in rows:
                stream.write((row if isinstance(row, str) else json.dumps(row)) + '\n')

    def test_versioned_papyrus_and_inspect_refusals_link_original_rows(self):
        direct = {**papyrus(), 'scenarioStep': SCOPE}
        observed = inspect()
        self.write({'kind': 'phase', 'name': 'subject'}, direct,
                   {'kind': 'phase', 'name': 'collect'}, observed)
        review = summarize({}, self.ledger)
        self.assertEqual(review['execution']['providerRefusals'], [
            {'phase': 'subject', 'line': 2, 'tool': 'papyrus', 'script': 'DiagnosticWitness',
             'function': 'Read', 'reasonCode': CODE, 'scenarioStep': SCOPE},
            {'phase': 'collect', 'line': 4, 'tool': 'inspect', 'provider': 'world_observer',
             'reasonCode': CODE},
        ])
        self.assertNotIn(PRIVATE, json.dumps(review))

    def test_invalid_scope_is_omitted_from_observed_event(self):
        for field, value in [('section', 'private/path'), ('index', True),
                             ('receiptId', 'receipt.json'), ('requestAttempt', -1)]:
            with self.subTest(field=field):
                self.write({**papyrus(), 'scenarioStep': {**SCOPE, field: value}})
                self.assertEqual(summarize({}, self.ledger)['execution']['providerRefusals'], [
                    {'phase': None, 'line': 1, 'tool': 'papyrus', 'script': 'DiagnosticWitness',
                     'function': 'Read', 'reasonCode': CODE},
                ])

    def test_legacy_safe_reason_does_not_mask_invalid_explicit_envelope(self):
        legacy = {'schemaVersion': 1, 'status': 'refused', 'reason': 'thread-mismatch'}
        invalid = (None, [], {**REFUSAL, 'schemaVersion': True}, {**REFUSAL, 'schemaVersion': 99},
                   {**REFUSAL, 'reasonCode': 'reason with private prose'},
                   {**REFUSAL, 'reasonCode': True}, {**REFUSAL, 'extra': PRIVATE})
        for envelope in invalid:
            with self.subTest(envelope=envelope):
                self.write(papyrus({**legacy, 'providerRefusal': envelope}), papyrus(legacy))
                execution = summarize({}, self.ledger)['execution']
                self.assertEqual(execution['providerRefusals'], [])
                self.assertEqual(execution['nativePapyrusRefusals'], [
                    {'phase': None, 'script': 'DiagnosticWitness', 'function': 'Read',
                     'reasonCode': 'thread-mismatch', 'count': 1},
                ])

    def test_refusal_requires_consistent_call_route_and_result(self):
        call = papyrus()
        snap = inspect()
        changed = [
            {**call, 'kind': 'tool-error'},
            {**call, 'tool': 'console'},
            {**call, 'args': {**call['args'], 'action': 'describe'}},
            {**call, 'result': {**call['result'], 'ok': False}},
            {**call, 'result': {**call['result'], 'called': 1}},
            {**call, 'result': {**call['result'], 'error': 'transport failure'}},
            {**snap, 'args': {**snap['args'], 'kind': 'other_provider'}},
            {**snap, 'args': {**snap['args'], 'action': 'describe'}},
            {**snap, 'result': {**snap['result'], 'ok': True}},
            {**snap, 'result': {**snap['result'], 'ok': 0}},
            {**snap, 'result': {**snap['result'], 'status': 'unavailable'}},
            papyrus({'status': 'refused', 'data': {'providerRefusal': REFUSAL}}),
        ]
        for row in changed:
            with self.subTest(row=row):
                self.write(row)
                self.assertEqual(summarize({}, self.ledger)['execution']['providerRefusals'], [])

    def test_duplicate_and_nonstandard_json_cannot_establish_a_refusal(self):
        refusal = json.dumps(REFUSAL)
        raw = '{"status":"refused","providerRefusal":' + refusal + '}'
        ambiguous_outer = json.dumps(papyrus()).replace('"tool": "papyrus"',
                                                        '"tool": "inspect", "tool": "papyrus"')
        for row in (ambiguous_outer,
                    papyrus(raw.replace('"status":"refused"', '"status":"ready","status":"refused"')),
                    papyrus(raw.replace('"status":"refused"', r'"status":"ready","\u0073tatus":"refused"')),
                    papyrus(raw.replace('"schemaVersion": 1', '"schemaVersion": 2,"schemaVersion": 1')),
                    papyrus(raw[:-1] + ',"details":{"private":NaN}}'),
                    papyrus(raw[:-1] + ',"details":{"name":1,"name":2}}'),
                    papyrus(raw[:-1])):
            with self.subTest(row=row):
                self.write(row)
                execution = summarize({}, self.ledger)['execution']
                self.assertEqual(execution['providerRefusals'], [])
                self.assertEqual(execution['nativePapyrusRefusals'], [])

    def test_provider_refusals_leave_outcomes_and_recovery_evidence_unchanged(self):
        game = {'pid': 47, 'birth': 123, 'path': 'SkyrimVR.exe'}
        exit_observation = {'schemaVersion': 1, 'status': 'exited', 'handleRetained': True,
                            'exitCodeAvailable': True, 'identityVerified': True, 'identity': game,
                            'expectedIdentity': game, 'exitCode': 0, 'exitCodeHex': '0x00000000',
                            'stage': 'owned-processes-ended'}
        state = {'id': 'run', 'game': game, 'result': 'passed', 'scenarioResult': 'passed',
                 'restored': True, 'collectionComplete': True,
                 'gameProcessObservations': [exit_observation]}
        self.write({'kind': 'phase', 'name': 'subject'})
        before = summarize(state, self.ledger)
        self.write({'kind': 'phase', 'name': 'subject'}, papyrus(), inspect())
        after = summarize(state, self.ledger)
        self.assertEqual(len(after['execution']['providerRefusals']), 2)
        for key in ('outcomes', 'result', 'scenarioResult', 'restored', 'collectionComplete', 'nativeExit'):
            self.assertEqual(after[key], before[key], key)
