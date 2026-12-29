import math
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import editions, se_gameplay, se_look


TARGET = '0xFF000811'
REQUEST = {'domain': 'se-gameplay', 'action': 'look-at-fixture',
           'referenceTag': 'dagger', 'actionId': 'aim-dagger', 'maxPulses': 24}
PINS = {'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64}


def direction(yaw, pitch):
    return [math.sin(yaw) * math.cos(pitch), math.cos(yaw) * math.cos(pitch), math.sin(pitch)]


class SyntheticAim:
    """Pure camera geometry with invertible input signs and independent target readback."""

    def __init__(self, yaw=0., pitch=0., target_yaw=.72, target_pitch=.19, *, pick_radius=.007):
        self.world = {'runId': 'test', 'worldGeneration': 3}
        self.yaw, self.pitch = yaw, pitch
        self.center = [80 * axis for axis in direction(target_yaw, target_pitch)]
        self.pick_radius = pick_radius
        self.calls = 0

    def verify_module(self):
        pass

    def read(self):
        yaw, pitch = self.yaw, self.pitch
        camera = {'origin': [0, 0, 0], 'forward': direction(yaw, pitch),
                  'right': [math.cos(yaw), -math.sin(yaw), 0.],
                  'up': [-math.sin(yaw) * math.sin(pitch), -math.cos(yaw) * math.sin(pitch), math.cos(pitch)]}
        error = se_look._angles(self.center, camera)
        hit = math.hypot(*error) < self.pick_radius
        return {'camera': camera, 'target': {'center': self.center, 'formId': TARGET, 'runtimeHandle': 191},
                'crosshair': {'status': 'available' if hit else 'none',
                              'formId': TARGET if hit else '0x00000000', 'runtimeHandle': 191 if hit else 0}}

    def pulse(self, counts, previous, record):
        self.calls += 1
        self.yaw += -.0028 * counts[0]
        self.pitch += .0024 * counts[1]
        sample = self.read()
        observed = se_look._angles(sample['camera']['forward'], previous['camera'])
        record['pulses'].append({'request': counts.copy(), 'status': 'observed'})
        return sample, observed


class LookTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.s.state = {'activeSemanticCommandId': 'recorded-step',
                                'seGameplayFixtures': {'dagger': {'kind': 'pickup'}}}
        self.enterContext(patch.object(se_gameplay, '_entry', return_value={'reference': TARGET}))

    def run_aim(self, aim, request=REQUEST):
        aim.b = self.backend
        with patch.object(se_look, 'Aim', return_value=aim):
            return se_look.perform(self.backend, request)

    def test_calibrates_inverted_axis_and_converges_in_bounded_increments(self):
        aim = SyntheticAim()
        result = self.run_aim(aim)
        self.assertEqual(result['aim'], {'selected': True, 'reference': TARGET})
        self.assertEqual(result['status'], 'completed')
        self.assertEqual([row['request'] for row in result['pulses'][:2]], [[12, 0], [0, 12]])
        self.assertGreater(result['gainRadiansPerCount'][1], 0)
        self.assertLess(result['gainRadiansPerCount'][0], 0)
        self.assertTrue(all(abs(counts) <= 64 for row in result['pulses'] for counts in row['request']))
        self.assertLess(aim.calls, REQUEST['maxPulses'])

    def test_behind_target_never_receives_vertical_steering_before_turn(self):
        aim = SyntheticAim(target_yaw=math.radians(165), target_pitch=.1)
        result = self.run_aim(aim, {**REQUEST, 'maxPulses': 32})
        self.assertEqual(result['pulses'][2]['request'][1], 0)
        self.assertTrue(result['aim']['selected'])

    def test_verified_existing_crosshair_skips_calibration_and_preserves_no_input(self):
        aim = SyntheticAim(target_yaw=0, target_pitch=0)
        result = self.run_aim(aim)
        self.assertEqual(result['pulses'], [])
        self.assertEqual(aim.calls, 0)

    def test_combat_steers_existing_off_center_crosshair_while_pickup_keeps_legacy_aim(self):
        for kind in ('pickup', 'combat'):
            with self.subTest(kind=kind):
                self.backend.s.state['seGameplayFixtures']['dagger']['kind'] = kind
                self.backend.s.state.pop('seLookAttempts', None)
                aim = SyntheticAim(pitch=math.radians(9.4), target_yaw=0, target_pitch=math.radians(-36.3),
                                   pick_radius=1.)
                initial = aim.read()
                self.assertTrue(se_look._selected(initial))
                self.assertFalse(se_look._combat_centered(initial))
                result = self.run_aim(aim)
                self.assertTrue(se_look._selected(result['selected']))
                if kind == 'combat':
                    self.assertEqual(result['evidenceVersion'], 2)
                    self.assertTrue(se_look._combat_centered(result['selected']))
                    self.assertGreater(aim.calls, 0)
                    self.assertLessEqual(aim.calls, REQUEST['maxPulses'])
                else:
                    self.assertEqual(result['evidenceVersion'], 1)
                    self.assertEqual(aim.calls, 0)

    def test_same_camera_cone_and_exact_target_are_rechecked_at_dispatch(self):
        for pitch, centered in ((7.9, True), (8.1, False)):
            with self.subTest(pitch=pitch):
                synthetic = SyntheticAim(pitch=math.radians(pitch), target_yaw=0, target_pitch=0, pick_radius=1.)
                sample = {**synthetic.read(), 'nonce': 'sample'}
                self.assertTrue(se_look._selected(sample))
                self.assertEqual(se_look._combat_centered(sample), centered)
                observed = Mock()
                observed.read.return_value = sample
                self.backend.s.log.reset_mock()
                with patch.object(se_look, 'Aim', return_value=observed):
                    if centered:
                        self.assertIs(se_look.require_selection(self.backend, {'kind': 'combat'}), sample)
                        self.backend.s.log.assert_called_once_with(
                            'se-look-activation-target', target=sample['target'], crosshair=sample['crosshair'],
                            nonce='sample', evidenceVersion=2)
                    else:
                        with self.assertRaisesRegex(ValueError, 'centered target cone'):
                            se_look.require_selection(self.backend, {'kind': 'combat'})
                        self.backend.s.log.assert_not_called()
                        self.assertIs(se_look.require_selection(self.backend, {'kind': 'pickup'}), sample)
                        self.backend.s.log.assert_called_once_with(
                            'se-look-activation-target', target=sample['target'], crosshair=sample['crosshair'],
                            nonce='sample')

    def test_combat_refuses_drift_on_the_second_centered_sample(self):
        centered = SyntheticAim(target_yaw=0, target_pitch=0).read()
        drifted = SyntheticAim(pitch=.2, target_yaw=0, target_pitch=0, pick_radius=1.).read()
        aim = Mock()
        aim.read.return_value = drifted
        sample, accepted = se_look._exact_selected(aim, centered, centered=True)
        self.assertIs(sample, drifted)
        self.assertFalse(accepted)

    def test_matching_form_with_reused_handle_is_refused(self):
        native = SyntheticAim(target_yaw=0, target_pitch=0).read()
        native['crosshair']['runtimeHandle'] = 192
        with self.assertRaisesRegex(ValueError, 'different runtime handle'):
            se_look._selected(native)

    def test_uncertain_pulse_stops_and_cannot_begin_another_action(self):
        aim = SyntheticAim()

        def missing_ack(counts, before, record):
            record['pulses'].append({'status': 'intent'})
            raise TimeoutError('acknowledgement lost')

        aim.pulse = Mock(side_effect=missing_ack)
        with self.assertRaises(TimeoutError):
            self.run_aim(aim)
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            self.run_aim(aim, {**REQUEST, 'actionId': 'different-aim'})
        aim.pulse.assert_called_once()
        self.assertEqual(self.backend.s.state['seLookAttempts']['aim-dagger']['status'], 'uncertain')

    def test_no_genuine_rotation_cannot_supply_an_axis_gain(self):
        for delta in ((0, 0), (.001, .04), (.9, 0)):
            with self.subTest(delta=delta), self.assertRaisesRegex(ValueError, 'axis'):
                se_look._calibrate(delta, 0)


class AimPlanningTests(unittest.TestCase):
    def test_stock_ui_pointer_movement_cannot_substitute_for_camera_input(self):
        from skyrim_autotest import api_contract
        with self.assertRaisesRegex(ValueError, '1.44.0 lacks se_look_input'):
            se_look.policy({**PINS, 'devbenchSha256': api_contract.STOCK_DEVBENCH_SHA256})

    def test_platform_aim_requires_pinned_observer_and_same_target_edition(self):
        scenario = {'steps': [{'tool': 'platform', 'args': {'operation': 'input.perform', 'request': REQUEST}}]}
        se_gameplay.validate('input.perform', REQUEST)
        editions.validate_scenario({'game_edition': 'se', 'se_look': PINS}, scenario, 'none', 'devbench')
        with self.assertRaisesRegex(ValueError, 'exact DevBench'):
            editions.validate_scenario({'game_edition': 'se'}, scenario, 'none', 'devbench')
        with self.assertRaisesRegex(ValueError, 'standard Skyrim SE'):
            editions.validate_scenario({'game_edition': 'vr', 'se_look': PINS}, scenario, 'file', 'driver')

    def test_native_pickup_pins_aim_provider_even_without_a_steering_step(self):
        req = {'domain': 'se-gameplay', 'action': 'pickup', 'referenceTag': 'dagger', 'nativeAim': True}
        se_gameplay.validate('input.perform', req)
        scenario = {'steps': [{'tool': 'platform', 'args': {'operation': 'input.perform', 'request': req}}]}
        self.assertTrue(se_look.planned(scenario, {'game_edition': 'se', 'se_look': PINS}))


class NativeObservationTests(unittest.TestCase):
    def test_reads_only_matching_target_incarnation_and_orthonormal_basis(self):
        world = {'game': {'pid': 11, 'birth': 88}, 'worldGeneration': 3, 'runId': 'test', 'port': 8080}
        aim = se_look.Aim.__new__(se_look.Aim)
        aim.world = world
        aim.row = {'reference': TARGET, 'base': '0x0001397E', 'incarnation': {'runtimeHandle': 191}}
        aim.export = se_look._export(PINS['observerSha256'])
        aim.admission = {'observer': {}}
        aim.initial = None
        aim.session = SimpleNamespace(state={}, save=Mock())
        aim.b = Mock()
        base = SyntheticAim(target_yaw=0, target_pitch=0).read()
        raw = {'protocol': se_look.PROTOCOL, 'edition': 'se', 'runtimeVersion': '1.7.104.0',
               'units': 'skyrim_engine_units', **base,
               'player': {'formId': '0x00000014', 'baseFormId': '0x00000007', 'cellFormId': '0x00032AE7',
                          'runtimeHandle': 42}, 'sample': {'requestNonce': 'c' * 32}}
        raw['target'].update(baseFormId='0x0001397E', cellFormId='0x00032AE7', radius=7.)
        cursor = {'sequence': 2, 'epoch': 1, 'clock': 10}
        with patch.object(se_look.inspect_extension, 'snapshot', return_value=(raw, cursor)):
            self.assertTrue(se_look._selected(aim.read()))
            raw['camera']['up'] = [1., 0., 0.]
            with self.assertRaisesRegex(ValueError, 'camera basis'):
                aim.read()
