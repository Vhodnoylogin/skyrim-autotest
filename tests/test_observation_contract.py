"""Cross-check the frozen held interpreter against ordinary and archived results."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from skyrim_autotest import scenarios, semantic_companion as held


def plan(rule):
    return {
        'schemaVersion': 1, 'interface': held.INTERFACE, 'subjectOrderSha256': 'a' * 64,
        'scenario': {'schemaVersion': 1, 'steps': [
            {'name': 'read', 'tool': 'inspect', 'args': {'kind': 'state'}, 'assert': [rule]}]},
        'originalTesting': {'start': {'name': 'read', 'kind': 'check'},
                            'checks': [{'name': 'read', 'role': 'subject'}]},
        'bounds': {'maximumSeconds': 10, 'maximumCommands': 2}, 'provenance': {},
    }


class ObservationContract(unittest.TestCase):
    def test_reject_unsupported_empty_array_before_exchange(self):
        for typename in ('bogus[]', 'object[]', 'integer[][]', [], None):
            spec = plan({'type': typename})
            with self.subTest(typename=typename):
                with self.assertRaises(ValueError):
                    scenarios.validate(spec['scenario'])
                with self.assertRaises(ValueError):
                    held.run_plan(spec, lambda _: self.fail('dispatched invalid plan'), lambda _: None)

    def test_schema_is_an_integer_in_both_envelopes(self):
        for nested in (True, False):
            for value in (1.0, True):
                spec = plan({'type': 'boolean'})
                (spec['scenario'] if nested else spec)['schemaVersion'] = value
                with self.subTest(nested=nested, value=value), self.assertRaises(ValueError):
                    held.validate_spec(spec)

    def test_readings_include_unavailable_and_observed_mismatch(self):
        cases = [(False, {'min': 1}, 'evidence_unavailable'), (10**400, {'max': 1}, 'evidence_unavailable'),
                 ([], {'path': 'bad', 'equals': None}, 'evidence_unavailable'),
                 (0, {'min': 1}, 'assertion_failed'), ([], {'type': 'boolean[]'}, None),
                 ([{'x': False}], {'contains': {'x': 0}}, 'assertion_failed')]
        for value, rule, expected in cases:
            with self.subTest(rule=rule):
                failure = scenarios.first_unsatisfied(value, [rule])
                self.assertEqual(failure and failure[0], expected)
                row, = held.assertion_results(value, [rule])
                self.assertEqual(row['available'], expected != 'evidence_unavailable')
                self.assertEqual(row['passed'], expected is None)

    def test_rendered_script_needs_only_standard_library(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'companion.py')
            path.write_text(held.render(plan({'type': 'integer[]'})), encoding='utf-8')
            code = ("import runpy; ns=runpy.run_path('companion.py'); "
                    "print(ns['run'](lambda _: [], lambda _: None)['outcome'])")
            reply = subprocess.run([sys.executable, '-I', '-S', '-c', code], cwd=folder,
                                   check=True, capture_output=True, text=True, timeout=10)
            self.assertEqual(reply.stdout.strip(), 'passed')
