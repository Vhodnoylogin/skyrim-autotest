"""Offline controls for the optional solver log reader."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


class PhysicsLogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / 'main/physics_log_evidence.py'
        spec = importlib.util.spec_from_file_location('physics_log_evidence', path)
        cls.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.api)

    def test_update_is_label_only(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            line = 'Name - Female - Thing.update() Finger - Diff: 1 -2 0.5 - Collision: yes - CheckCount: 2'
            (base / 'log').write_text('header\n' + line + '\n' + line.replace('0.5', 'nan'))
            result = self.api.collect(base, 'cbpc', 'log')
            self.assertEqual(len(result['rows']), 1)
            self.assertEqual(result['rows'][0]['line'], 2)
            self.assertTrue(result['rows'][0]['collisionReported'])
            self.assertIsNone(result['actorFormId'])
            self.assertFalse(result['absenceProven'])
            self.assertEqual(result['contactPairStatus'], 'unavailable')
            self.assertEqual(self.api.collect(base, 'cbpc', 'missing')['status'], 'unavailable')

    def test_sent_message_identifies_actor_only_on_that_line(self):
        line = 'Sending cbpc event for node:NPC L Finger12 [LF12] actor:14'
        self.assertEqual(self.api.observation(line, 'cbpc'),
                         dict(kind='event-sent', node='NPC L Finger12 [LF12]', actorFormId=20))
        for invalid in ('00', '-1', '0x0', 'ffffffffff', 'not-a-form'):
            self.assertIsNone(self.api.observation(line[:-2] + invalid, 'cbpc'))

    def sample(self, run, kind):
        provider = 'autotest_' + kind
        module = 'cbp.dll' if kind == 'cbpc' else 'hdtsmp64.dll'
        deps = [{'basename': module, 'sha256': '1' * 64}]
        export = dict(provider=provider, providerVersion='1.0.0', requiredModules=deps,
                      providerModule=dict(sha256='2' * 64))
        raw = json.dumps(dict(exports=dict(sample=export))).encode()
        pin = hashlib.sha256(raw).hexdigest()
        directory = run / 'test-extensions'
        directory.mkdir(exist_ok=True)
        (directory / (pin + '.json')).write_bytes(raw)
        pins = {module: {'sha256': '1' * 64}}
        obs = dict(provider=provider, providerVersion='1.0.0', contract='owned-snapshot-v2', ok=True,
                   process=dict(pid=11, identityAvailable=True, createdFileTime100ns=99),
                   lifecycleEpoch=1, available=True, producerFrame=60, actor=dict(form=20, runtimeHandle=5),
                   sample=dict(lifecycleEpoch=1, sequence=8, producerMonotonicNs=400))
        proof = dict(manifestSha256=pin, game=dict(pid=11, birth=99), runId=run.name, gameEdition='se',
                     provider=dict(identifier=provider, version='1.0.0', module=dict(sha256='2' * 64)),
                     requiredModuleImages=dict(before=pins, after=pins.copy()), worldGeneration=3)
        return dict(extension=dict(extension='autotest.' + kind), result=obs, evidence=proof)

    def test_deduplication_never_crosses_windows_or_unbound_senders(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            row = self.sample(run, 'cbpc')
            event = dict(senderForm=20, observedNs=250, sequence=1)
            row['result']['cbpc'] = cbpc = dict(windowStartNs=100, windowEndNs=300, dropped=0,
                                                events=[event], status='observed')
            (run / 'step-001.json').write_text(json.dumps(row))
            row['result']['sample']['sequence'] += 1
            (run / 'step-002.json').write_text(json.dumps(row))
            cbpc['windowStartNs'] = 210
            event['observedNs'] = 290
            (run / 'step-003.json').write_text(json.dumps(row))
            reads = list(self.api.samples(run, 'se'))
            self.assertEqual([len(r['events']) for r in reads], [1, 0, 1])
            event['senderForm'] = 21
            (run / 'step-004.json').write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError, 'Unbound'):
                list(self.api.samples(run, 'se'))

    def test_contact_identity_and_dependency_checks(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            row = self.sample(run, 'fsmp')
            point = dict(a=dict(actor=20, runtimeHandle=5), b=None)
            row['result']['fsmp'] = dict(status='observed', contacts=[point], contactStatus='partial')
            path = run / 'step-001.json'
            path.write_text(json.dumps(row))
            self.assertEqual(next(self.api.samples(run, 'se'))['contacts'], [point])
            with self.assertRaisesRegex(ValueError, 'identity'):
                list(self.api.samples(run, 'vr'))
            point['a']['runtimeHandle'] += 1
            path.write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError, 'Unbound'):
                list(self.api.samples(run, 'se'))
            row['evidence']['requiredModuleImages']['after']['hdtsmp64.dll'] = {'sha256': '3' * 64}
            path.write_text(json.dumps(row))
            with self.assertRaisesRegex(ValueError, 'solver image'):
                list(self.api.samples(run, 'se'))

    def test_inline_and_recorded_interactive_reads_require_their_own_receipt(self):
        with tempfile.TemporaryDirectory() as folder:
            run = Path(folder)
            step = self.sample(run, 'fsmp')
            step['result']['fsmp'] = dict(status='observed', contacts=[], contactStatus='no_matching_points')
            proof = step['evidence']
            proof['step'] = dict(section='steps', index=2)
            (run / 'step-002.json').write_text(json.dumps(step))
            proof['sourceStep'] = proof.pop('step')
            command = proof['interactiveCommandId'] = 'a' * 32
            step['result']['sample']['sequence'] = 9
            proof['provider']['sample'] = {'sequence': 9}
            returned = dict(kind='interactive-extension-returned', evidence=proof, extension=step['extension'])
            receipt = dict(kind='interactive-action-result', commandId=command, result=step)
            def review():
                (run / 'steps.jsonl').write_text(json.dumps(returned) + '\n' + json.dumps(receipt) + '\n')
                return list(self.api.samples(run, 'se'))
            self.assertEqual(review()[1]['interactiveCommandId'], command)
            step['result']['actor']['runtimeHandle'] += 1
            with self.assertRaisesRegex(ValueError, 'source or actor'):
                review()
            step['result']['actor']['runtimeHandle'] -= 1
            path = run / 'interactive-results' / (command + '.json')
            path.parent.mkdir()
            data = json.dumps(step).encode()
            path.write_bytes(data)
            receipt['result'] = dict(outcome='result-recorded', evidence=dict(
                bytes=len(data), format='json', path=str(path), sha256=hashlib.sha256(data).hexdigest()))
            self.assertEqual(review()[1]['sourceStep'], 2)
            path.write_bytes(data + b' ')
            with self.assertRaisesRegex(ValueError, 'digest'):
                review()
            receipt['commandId'] = 'b' * 32
            with self.assertRaisesRegex(ValueError, 'Missing'):
                review()

    def test_constraint_is_not_a_contact(self):
        row = self.api.observation('[00:00:01] [I] OK: constraint between object L <-> R', 'fsmp')
        self.assertEqual(row['kind'], 'constraint-created')
        self.assertNotIn('collisionReported', row)
        self.assertIsNone(self.api.observation('invalid', 'fsmp'))
