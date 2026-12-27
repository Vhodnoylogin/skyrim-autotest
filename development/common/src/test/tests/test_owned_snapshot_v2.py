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

    def admit(self, capabilities=None, *, request_initial=False):
        inspect_extension.validate_export(self.export)
        inspect_extension.validate_request(self.export, {}, 'se', 5)
        self.backend.call.side_effect = None
        self.backend.call.return_value = (
            dict(self.envelope(), actions=['snapshot']) if capabilities is None else capabilities)
        registry = {'extensions': [{'kind': self.export['provider'], 'descriptor': {
            'readOnly': True, 'inputSchema': deepcopy(self.export['inputSchema'])}}]}
        result = inspect_extension.admit(self.backend, self.export, GAME, registry, [{}])
        wire = {'kind': self.export['provider'], 'action': 'capabilities'}
        if request_initial:
            wire['timeoutMs'] = 1500
        self.backend.call.assert_called_with('inspect', wire)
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

    def vr_origin(self, provider='autotest_example_player'):
        self.export['provider'] = provider
        self.export['inputSchema']['properties']['kind']['const'] = provider
        cell = '0x0601A5C6'
        self.state.update(gameEdition='vr', testProfile='synthetic-owned', ownedWorldGeneration=5,
                          initialWorldTransition={
                              'mode': 'new-game', 'completed': True, 'beforeGame': GAME, 'afterGame': GAME,
                              'worldGeneration': 5, 'cursorBefore': 10, 'cursor': 11,
                              'events': [{'seq': 11, 'topic': 'scene.cellLoaded',
                                          'data': {'cell': 'RealmLorkhan', 'formID': int(cell, 16)}}],
                              'scene': {'cell': {'formId': cell, 'editorId': 'RealmLorkhan'}, 'playerLoaded': True},
                              'menus': {'openMenus': ['HUD Menu'], 'menuObservationContract': 'official-menu-blockedBy',
                                        'messageBoxOpen': False},
                          })
        return {'basis': 'loaded_player3d_attached_cell_no_startup_menu', 'cellFormId': int(cell, 16)}

    def test_external_observer_cold_start_requires_the_matching_owned_game(self):
        seed = self.vr_origin()
        self.export['provider'] = 'external_probe'
        self.export['inputSchema']['properties']['kind']['const'] = 'external_probe'
        capabilities = dict(self.envelope(), actions=['snapshot'], lifecycleEpoch=1, nativeStartupWitness=seed)
        for edition, mode in [('vr','new-game'), ('se','cell')]:
            self.state['gameEdition'] = edition
            self.state['initialWorldTransition']['mode'] = mode
            self.assertEqual(self.admit(capabilities)['nativeStartupWitness'], seed)
            for invalid in [dict(capabilities, lifecycleEpoch=2), dict(capabilities, initialWorld=seed),
                            dict(capabilities, nativeStartupWitness=dict(seed,cellFormId=1))]:
                with self.assertRaisesRegex(ValueError, 'startup cell'):
                    self.admit(invalid)
        self.state['ownedLoadTransition'] = {'completed': True}
        with self.assertRaisesRegex(ValueError, 'startup cell'):
            self.admit(capabilities)

    def test_no_event_is_distinct_from_an_event_for_another_cell(self):
        seed = self.vr_origin('external_probe')
        capabilities = dict(self.envelope(), actions=['snapshot'], lifecycleEpoch=1, nativeStartupWitness=seed)
        transition = self.state['initialWorldTransition']
        transition['events'][0]['data']['cell'] = 'VRPlayroom01'
        with self.assertRaisesRegex(ValueError, 'no matching scene.cellLoaded'):
            self.admit(capabilities)
        transition['events'][0] = {'seq': 11, 'topic': 'menu', 'data': {}}
        with self.assertRaisesRegex(ValueError, 'missing scene.cellLoaded for RealmLorkhan'):
            self.admit(capabilities)

    def test_vr_initial_capability_and_sample_bind_native_and_executor_independently(self):
        initial = self.vr_origin()
        capabilities = dict(self.envelope(), actions=['snapshot'], lifecycleEpoch=1, initialWorld=initial)
        admitted = self.admit(capabilities, request_initial=True)
        self.assertEqual(admitted['initialWorld'], initial)
        def reply(wire, *, with_seed=True):
            value = self.reply(requestNonce=wire['requestNonce'])
            value['lifecycleEpoch'] = value['sample']['lifecycleEpoch'] = 1
            if with_seed:
                value['initialWorld'] = initial
            return value
        with self.assertRaisesRegex(ValueError, 'initial world source'):
            self.observe(admitted, lambda wire: reply(wire, with_seed=False), world_generation=5)
        result = self.observe(admitted, reply, world_generation=5)
        self.assertEqual(result['initialWorld'], initial)
        cursor = self.state['testExtensionReadCursors'][self.export['provider']]
        self.assertEqual((cursor['worldGeneration'], cursor['epoch']), (5, 1))

    def test_native_initial_seed_rejects_wrong_cell_epoch_and_later_load(self):
        initial = self.vr_origin('autotest_example_timing')
        capabilities = dict(self.envelope(), actions=['snapshot'], lifecycleEpoch=1, initialWorld=initial)
        for change in ({'initialWorld': {**initial, 'cellFormId': 5}}, {'lifecycleEpoch': 2}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'owned first gameplay world'):
                self.admit({**capabilities, **change})
        self.state['ownedLoadTransition'] = {'completed': True}
        with self.assertRaisesRegex(ValueError, 'cannot establish a loaded save'):
            self.admit(capabilities)
        self.assertNotIn('timeoutMs', self.backend.call.call_args.args[1])

    def test_vr_initial_opt_in_requires_same_game_load_free_readiness(self):
        initial = self.vr_origin()
        source = self.state['initialWorldTransition']
        cases = (
            {'beforeGame': dict(GAME, birth=999)},
            {'mode': 'fixture'},
            {'events': [*source['events'], {'seq': 12, 'topic': 'lifecycle', 'data': {'event': 'preLoadGame'}}],
             'cursor': 12},
            {'menus': {'messageBoxOpen': True}},
            {'events': []},
        )
        for change in cases:
            with self.subTest(change=change):
                self.state['initialWorldTransition'] = {**source, **change}
                self.admit()
                with self.assertRaisesRegex(ValueError, 'owned first gameplay world'):
                    self.admit(dict(self.envelope(), lifecycleEpoch=1, actions=['snapshot'], initialWorld=initial))

    def test_vr_probe_can_retain_only_the_original_native_seed(self):
        initial = self.vr_origin()
        self.state['ownedWorldGeneration'] = 6
        source = self.state['initialWorldTransition']
        transition = {
            **source, 'worldGeneration': 6, 'mode': 'cell', 'cursorBefore': 11, 'cursor': 12,
            'fromWorld': {'transitionKey': 'initialWorldTransition', 'worldGeneration': 5, 'cursor': 11},
            'cellRequest': {'cell': 'QASmoke', 'cursorBefore': 11},
            'events': [{'seq': 12, 'topic': 'scene.cellLoaded', 'data': {'cell': 'QASmoke', 'formID': 0x32AE7}}],
            'scene': {'cell': {'editorId': 'QASmoke', 'formId': '0x00032AE7'}, 'playerLoaded': True},
        }
        self.state['probeFixtureTransition'] = transition
        wire = dict(self.envelope(), lifecycleEpoch=1, actions=['snapshot'], initialWorld=initial)
        self.assertEqual(self.admit(wire)['initialWorld'], initial)
        transition['fromWorld'] = dict(transition['fromWorld'], worldGeneration=4)
        with self.assertRaisesRegex(ValueError, 'owned first gameplay world'):
            self.admit(wire)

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
