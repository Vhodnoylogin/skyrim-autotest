from contextlib import contextmanager
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import editions, hardware, scenarios, vr_pickup, vr_pickup_binding


FIXTURE = '0xFF0009AF'
BASE = '0x0006F993'
BINDING = {'key': 32, 'role': 'right', 'device': 'vivePrimary', 'event': 'Activate',
           'mapping': {'key': 32, 'modifier': 0, 'linked': False}, 'primaryRole': 'right'}


def snapshot(sequence, *, handle=123, absent=False):
    def row(ref, base, handle):
        return {'status': 'available', 'identity': {'form': ref, 'runtimeHandle': handle, 'loadGeneration': 2},
                'baseForm': base, 'cellForm': '0x00032AE7', 'loaded3D': True, 'deleted': False, 'disabled': False}

    item = row(FIXTURE, BASE, handle)
    picked = {'targetStatus': 'available', 'target': item['identity']}
    if absent:
        item = {'form': FIXTURE, 'status': 'unavailable', 'reason': 'Reference not resolved'}
        picked = {'targetStatus': 'none', 'target': None}
    fields = {'phase': 'skse_main_thread_task', 'space': 'world', 'units': 'skyrim_engine_units'}
    return {'ok': True, 'sessionId': 'observer-A', 'loadGeneration': 2, 'sampleId': sequence,
            'producerMonotonicNs': 1000 + sequence, **fields,
            'refs': [row('0x00000014', '0x00000007', 221), item],
            'vrPicking': {'status': 'available', 'devices': {'right': picked}, **fields}}


class VRPickupTests(unittest.TestCase):
    def read(self, raw, previous=None):
        with patch('skyrim_autotest.platform_client.owned_world', return_value={'worldGeneration': 1}):
            backend = Mock()
            backend.call.return_value = raw
            return vr_pickup.read_sample(backend, FIXTURE, BASE, previous)

    def test_selection_requires_current_exact_handle_not_only_form(self):
        before = self.read(snapshot(1))
        raw = snapshot(2)
        raw['vrPicking']['devices']['right']['target'] = dict(raw['refs'][1]['identity'], runtimeHandle=456)
        self.assertFalse(vr_pickup.exact_selection(self.read(raw, before), FIXTURE, 'right'))
        selected = self.read(snapshot(2), before)
        self.assertTrue(vr_pickup.exact_selection(selected, FIXTURE, 'right'))
        self.assertFalse(vr_pickup.exact_selection(selected, FIXTURE, 'left'))

    def test_sample_refuses_stale_player_or_reused_reference(self):
        before = self.read(snapshot(1))
        player = snapshot(2)
        player['refs'][0]['identity']['runtimeHandle'] = 222
        with self.assertRaisesRegex(ValueError, 'different owned world or player'):
            self.read(player, before)
        with self.assertRaisesRegex(ValueError, 'sample is stale'):
            self.read(snapshot(1), before)
        with self.assertRaisesRegex(ValueError, 'changed incarnation'):
            self.read(snapshot(2, handle=456), before)

    def test_absence_retains_preinput_identity_and_rejects_provider_errors(self):
        before = self.read(snapshot(1))
        absent = self.read(snapshot(2, absent=True), before)
        self.assertFalse(absent['itemInWorld'])
        self.assertEqual(absent['itemHandle'], before['itemHandle'])
        self.assertTrue(self.read(snapshot(3), absent)['itemInWorld'])
        raw = snapshot(3, absent=True)
        raw['refs'][1]['reason'] = 'Malformed transformation'
        with self.assertRaisesRegex(ValueError, 'absence is unverified'):
            self.read(raw, before)

    def test_binding_identity_does_not_compare_noisy_rig_distances(self):
        first = dict(BINDING, primaryDistances={'right': 1.55, 'left': 41.5})
        second = dict(BINDING, primaryDistances={'right': 1.56, 'left': 42.3})
        self.assertEqual(vr_pickup.binding_identity(first), vr_pickup.binding_identity(second))
        self.assertNotEqual(vr_pickup.binding_identity(first), vr_pickup.binding_identity(dict(second, key=2)))

    def test_input_bus_requires_an_ordered_complete_pair_for_the_matching_mapping(self):
        base = {'kind': 'input', 'eventType': 'button', 'userEvent': 'Activate', 'idCode': 32, 'device': 'vivePrimary'}
        down, up = dict(base, state='down', seq=1, tMs=20), dict(base, state='up', seq=3, tMs=90)
        events = [down, dict(base, state='held', seq=2, tMs=56), up]
        self.assertTrue(vr_pickup.input_edges({'activityEvents': events}, BINDING)['complete'])
        for invalid in ([down, dict(up, device='viveSecondary')], [up, down], [down, down, up], [down]):
            with self.subTest(invalid=invalid):
                self.assertFalse(vr_pickup.input_edges({'activityEvents': invalid}, BINDING)['complete'])

    def test_press_uses_fenced_driver_lease_and_always_releases_before_diagnostics(self):
        neutral = hardware.neutral()
        pressed = deepcopy(neutral)
        pressed['right']['controller'].update(pressed=1 << 32, touched=1 << 32)
        calls = []

        @contextmanager
        def scope():
            try:
                yield
            finally:
                calls.append('release')

        controller = Mock(scope=scope)
        controller.publish.return_value = {'initialPublication': {'expiresTickMs': 5400}}
        session = Mock()

        def samples(tool, request, **limits):
            calls.append('observe')
            self.assertEqual((tool, request), ('input', {'device': 'vrTrackedSet', 'action': 'observe'}))
            self.assertIn('deadline', limits)
            frame = deepcopy(pressed if calls == ['observe'] else neutral)
            for hand in ('left', 'right'):
                frame[hand]['valid'] = True
            return {'frame': frame}

        session.tool.side_effect = samples
        with patch.object(hardware, 'tick_ms', return_value=5000), patch.object(vr_pickup.time, 'sleep'):
            result = vr_pickup.tap(session, controller, pressed, 'right')
            self.assertEqual(calls, ['observe', 'release', 'observe'])
            self.assertTrue(result['physicalPressObserved'] and result['physicalReleaseObserved'])
            session.tool.side_effect = TimeoutError('OpenVR read missed the press')
            with self.assertRaises(TimeoutError):
                vr_pickup.tap(session, controller, pressed, 'right')
            self.assertEqual(calls[-1], 'release')
        controller.publish.assert_called_with(pressed, .45)

    def test_neutral_release_requires_native_axes_on_both_hands(self):
        expected = hardware.neutral()
        observed = deepcopy(expected)
        for hand in ('left', 'right'):
            observed[hand]['valid'] = True
        self.assertTrue(vr_pickup.input_matches(observed, expected, 'right'))
        for hand, axis, value in (('right', 0, [0.3, 0]), ('left', 1, [0.2, 0]),
                                  ('left', 0, [float('nan'), 0]), ('right', 4, [])):
            with self.subTest(hand=hand, axis=axis, value=value):
                altered = deepcopy(observed)
                altered[hand]['controller']['axes'][axis] = value
                self.assertFalse(vr_pickup.input_matches(altered, expected, 'right'))
        observed['right']['controller']['axes'][0] = [.02, 0]
        self.assertTrue(vr_pickup.input_matches(observed, expected, 'right'))

    def test_direct_qualification_needs_the_bound_map_and_disables_overlapping_jump(self):
        scenario = {'schemaVersion': 1, 'kind': 'vr-mobility-probe', 'cell': 'RealmLorkhan',
                    'pickupBindingMode': 'direct-vive-primary', 'controllerJumpRequired': False}
        scenarios.validate(scenario)
        with self.assertRaisesRegex(ValueError, 'diagnostic jump'):
            scenarios.validate(dict(scenario, controllerJumpRequired=True))
        config = {'game_edition': 'vr'}
        with self.assertRaisesRegex(ValueError, 'staged controlmapvr'):
            editions.validate_scenario(config, scenario, 'file', 'driver')
        config['staged_plugins'] = [{'destination': vr_pickup_binding.DESTINATION, 'sha256': vr_pickup_binding.SHA256,
                                     'source': 'inert/verified/controlmapvr.txt'}]
        editions.validate_scenario(config, scenario, 'file', 'driver')
        stock = {key: value for key, value in scenario.items() if key != 'pickupBindingMode'}
        with self.assertRaisesRegex(ValueError, 'requires explicit pickupBindingMode'):
            editions.validate_scenario(config, stock, 'file', 'driver')
