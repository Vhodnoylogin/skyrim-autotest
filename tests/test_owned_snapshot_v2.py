"""Exercise owned DevBench snapshot admission with a synthetic provider."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_extension


GAME = {'pid': 41, 'birth': 300, 'path': r'C:\Synthetic\SkyrimSE.exe'}
IMAGE = {'path': r'C:\Synthetic\ExampleState.dll', 'sha256': 'a' * 64, 'bytes': 1234}
V2 = 'owned-snapshot-v2'
NONCE_PATTERN = r'^[0-9a-f]{32}$'


def export_for(contract=V2):
    provider = 'example_state'
    props = {'kind': {'const': provider},
             'action': {'enum': ['snapshot', 'capabilities']},
             'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000}}
    if contract == V2:
        props['requestNonce'] = {'type': 'string', 'pattern': NONCE_PATTERN}
    return {'kind': 'devbench-inspect', 'provider': provider, 'providerVersion': '1.0.0',
            'providerModule': {'basename': 'ExampleState.dll', 'sha256': IMAGE['sha256']},
            'inputSchema': {'type': 'object', 'additionalProperties': False,
                            'required': ['kind', 'action'], 'properties': props},
            'inputs': [], 'responseContract': contract,
            'resultTypes': {'subject.playerLoaded': 'boolean'}}


class OwnedSnapshotV2Tests(unittest.TestCase):
    def setUp(self):
        self.export = export_for()
        self.state = {}
        self.backend = SimpleNamespace(s=SimpleNamespace(state=self.state), call=Mock(), remaining=lambda: 4.0)
        module = patch.object(inspect_extension, '_module', return_value=IMAGE)
        module.start()
        self.addCleanup(module.stop)

    def envelope(self):
        reply = {'ok': True, 'schemaVersion': 1, 'provider': self.export['provider'],
                 'providerVersion': self.export['providerVersion'], 'readOnly': True, 'lifecycleEpoch': 2,
                 'process': {'identityAvailable': True, 'pid': GAME['pid'],
                             'createdFileTime100ns': GAME['birth']}}
        if self.export['responseContract'] == V2:
            reply.update(schemaVersion=2, contract=V2)
        return reply

    def admit(self, capabilities=None):
        inspect_extension.validate_export(self.export)
        inspect_extension.validate_request(self.export, {}, 'se', 5)
        self.backend.call.side_effect = None
        self.backend.call.return_value = (
            dict(self.envelope(), actions=['snapshot']) if capabilities is None else capabilities)
        registry = {'extensions': [{'kind': self.export['provider'], 'descriptor': {
            'readOnly': True, 'inputSchema': deepcopy(self.export['inputSchema'])}}]}
        result = inspect_extension.admit(self.backend, self.export, GAME, registry, [{}])
        self.backend.call.assert_called_with('inspect', {'kind': self.export['provider'], 'action': 'capabilities'})
        return result

    def reply(self, sequence=1, **correlation):
        return dict(self.envelope(), available=True, subject={'playerLoaded': True},
                    sample={'sequence': sequence, 'lifecycleEpoch': 2, 'phase': 'skse_main_thread_task',
                            'producerMonotonicNs': 1000 + sequence, 'clock': 'steady nanoseconds', **correlation})

    def observe(self, admission, on_wire, world_generation=1):
        self.backend.call.side_effect = lambda name, wire: on_wire(wire)
        raw, cursor = inspect_extension.snapshot(self.backend, self.export, {}, GAME, world_generation, admission)
        self.state.setdefault('testExtensionReadCursors', {})[self.export['provider']] = cursor
        return raw

    def test_valid_first_sample_echoes_the_exact_executor_nonce(self):
        def reply(wire):
            self.assertRegex(wire['requestNonce'], NONCE_PATTERN)
            return self.reply(requestNonce=wire['requestNonce'])

        raw = self.observe(self.admit(), reply)
        self.assertTrue(raw['subject']['playerLoaded'])
        self.assertEqual(self.state['testExtensionReadCursors']['example_state']['sequence'], 1)

    def test_first_sample_without_current_nonce_is_rejected(self):
        admission = self.admit()
        for failure in ('missing', 'replayed'):
            with self.subTest(failure=failure):
                def reply(wire):
                    if failure == 'missing':
                        return self.reply()
                    old_nonce = ('1' if wire['requestNonce'][0] == '0' else '0') + wire['requestNonce'][1:]
                    return self.reply(requestNonce=old_nonce)

                with self.assertRaisesRegex(ValueError, '(?i)nonce'):
                    self.observe(admission, reply)
                self.assertNotIn('testExtensionReadCursors', self.state)

    def test_each_snapshot_challenges_the_producer_with_a_new_nonce(self):
        admission = self.admit()
        first = self.observe(admission, lambda wire: self.reply(requestNonce=wire['requestNonce']))
        first_nonce = first['sample']['requestNonce']

        def replay(wire):
            self.assertRegex(wire['requestNonce'], NONCE_PATTERN)
            self.assertNotEqual(wire['requestNonce'], first_nonce)
            return self.reply(sequence=2, requestNonce=first_nonce)

        with self.assertRaisesRegex(ValueError, '(?i)nonce'):
            self.observe(admission, replay)
        rejected_nonce = self.backend.call.call_args.args[1]['requestNonce']
        self.assertEqual(self.state['testExtensionReadCursors']['example_state']['sequence'], 1)

        def current(wire):
            self.assertNotIn(wire['requestNonce'], (first_nonce, rejected_nonce))
            return self.reply(sequence=2, requestNonce=wire['requestNonce'])

        self.observe(admission, current)
        self.assertEqual(self.state['testExtensionReadCursors']['example_state']['sequence'], 2)

    def test_request_nonce_cannot_appear_in_the_scenario_allowlist(self):
        self.export['inputs'] = ['requestNonce']
        with self.assertRaises(ValueError):
            inspect_extension.validate_export(self.export)
        self.export['inputs'] = []
        with self.assertRaises(ValueError):
            inspect_extension.validate_request(self.export, {'requestNonce': 'a' * 32}, 'se', 5)

    def test_nonce_schema_is_required_but_capabilities_can_omit_it(self):
        schema = self.export['inputSchema']
        nonce = schema['properties'].pop('requestNonce')
        with self.assertRaises(ValueError):
            inspect_extension.validate_export(self.export)
        schema['properties']['requestNonce'] = nonce
        schema['required'].append('requestNonce')
        with self.assertRaises(ValueError):
            inspect_extension.validate_export(self.export)

    def test_descriptor_cannot_restrict_executor_generated_nonces(self):
        self.export['inputSchema']['properties']['requestNonce']['const'] = '0' * 32
        with self.assertRaisesRegex(ValueError, 'requestNonce'):
            inspect_extension.validate_export(self.export)

    def test_v2_capabilities_require_the_explicit_contract(self):
        wrong = dict(self.envelope(), actions=['snapshot'], contract='owned-snapshot-v1')
        with self.assertRaises(ValueError):
            self.admit(wrong)

    def test_correct_nonce_does_not_override_the_pinned_process_identity(self):
        def wrong_process(wire):
            response = self.reply(requestNonce=wire['requestNonce'])
            response['process']['createdFileTime100ns'] += 1
            return response

        with self.assertRaises(ValueError):
            self.observe(self.admit(), wrong_process)
        self.assertNotIn('testExtensionReadCursors', self.state)

    def test_owned_save_load_requires_new_epoch_and_keeps_sequence(self):
        admission = self.admit()
        self.observe(admission, lambda wire: self.reply(requestNonce=wire['requestNonce']))
        with self.assertRaisesRegex(ValueError, 'replay|transition'):
            self.observe(admission, lambda wire: self.reply(sequence=2, requestNonce=wire['requestNonce']),
                         world_generation=2)
        admission = self.admit(dict(self.envelope(), actions=['snapshot'], lifecycleEpoch=3))

        def after_load(wire, sequence):
            response = self.reply(sequence=sequence, requestNonce=wire['requestNonce'])
            response['lifecycleEpoch'] = response['sample']['lifecycleEpoch'] = 3
            return response

        with self.assertRaisesRegex(ValueError, 'replay|transition'):
            self.observe(admission, lambda wire: after_load(wire, sequence=1), world_generation=2)
        self.observe(admission, lambda wire: after_load(wire, sequence=2), world_generation=2)
        self.assertEqual(self.state['testExtensionReadCursors']['example_state']['epoch'], 3)

    def test_v1_remains_compatible_without_challenge(self):
        self.export = export_for('owned-snapshot-v1')

        def reply(wire):
            self.assertNotIn('requestNonce', wire)
            return self.reply()

        raw = self.observe(self.admit(), reply)
        self.assertEqual(raw['schemaVersion'], 1)
        self.assertNotIn('requestNonce', raw['sample'])
