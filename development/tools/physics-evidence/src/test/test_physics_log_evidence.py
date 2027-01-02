"""Offline controls for the optional solver log reader."""
import hashlib
import importlib.util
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

    def test_copied_logs_without_runner_state(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            log = base / 'CBPC-Collision.log'
            body = b'Sending cbpc event for node:Test actor:14'
            log.write_bytes(body)
            result = self.api.inspect(base)
            self.assertEqual(result['cbpc']['sha256'], hashlib.sha256(body).hexdigest())
            self.assertEqual(result['cbpc']['status'], 'partial')
            self.assertEqual(result['cbpc']['rows'][0]['actorFormId'], 20)
            self.assertEqual(result['fsmp']['reason'], 'missing-log')
            self.assertEqual(list(base.iterdir()), [log])
            self.assertEqual(log.read_bytes(), body)

    def test_constraint_is_not_a_contact(self):
        row = self.api.observation('[00:00:01] [I] OK: constraint between object L <-> R', 'fsmp')
        self.assertEqual(row['kind'], 'constraint-created')
        self.assertNotIn('collisionReported', row)
        self.assertIsNone(self.api.observation('invalid', 'fsmp'))
