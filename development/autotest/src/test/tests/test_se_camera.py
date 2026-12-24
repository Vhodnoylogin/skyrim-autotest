import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import config, inspect_extension, se_camera


GAME = {'pid': 83, 'birth': 9987, 'path': 'SkyrimSE.exe'}
WORLD = {'game': GAME, 'worldGeneration': 1}
CELL = 0x00032AE7
PIN = 'd' * 64


def camera_sample(yaw=.4, pitch=-.6):
    sy, cy, sp, cp = math.sin(yaw), math.cos(yaw), math.sin(pitch), math.cos(pitch)
    return {**se_camera.CAPABILITIES,
            'player': {'formId': '0x00000014', 'baseFormId': '0x00000007', 'runtimeHandle': 17,
                       'cellFormId': '0x00032AE7', 'position': [3., 4., 5.]},
            'camera': {'pov': 'first', 'stateId': 0, 'origin': [3., 4., 120.],
                       'forward': [sy * cp, cy * cp, sp], 'right': [cy, -sy, 0.],
                       'up': [-sy * sp, -cy * sp, cp]}}


class CameraProjectionTests(unittest.TestCase):
    def test_projected_direction_at_yaw_wrap_does_not_require_a_target(self):
        for yaw in (math.pi - .003, -math.pi + .003):
            with self.subTest(yaw=yaw):
                raw = camera_sample(yaw)
                view = se_camera.projected_view(raw, CELL)
                self.assertAlmostEqual(view['yaw'], yaw)
                self.assertAlmostEqual(view['pitch'], -.6)
                self.assertEqual(view['playerHandle'], 17)
                self.assertNotIn('target', raw)

    def test_invalid_projection_or_identity_never_supplies_motion(self):
        for section, key, value in (
            ('player', 'formId', '0x00000015'),
            ('player', 'cellFormId', '0x00032AE8'),
            ('camera', 'pov', 'third'),
            ('camera', 'stateId', False),
            ('camera', 'forward', [0., 0., 0.]),
            ('camera', 'right', [math.nan, 1., 0.]),
        ):
            with self.subTest(section=section, key=key):
                raw = camera_sample()
                raw[section][key] = value
                with self.assertRaises(ValueError):
                    se_camera.projected_view(raw, CELL)
        with self.assertRaisesRegex(ValueError, 'vertical'):
            se_camera.projected_view(camera_sample(pitch=math.pi / 2), CELL)


class CameraAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.api = se_camera.export(PIN)
        self.backend = Mock()
        self.backend.s.state = {'ownedWorldGeneration': 1}
        self.backend.remaining.return_value = 2
        self.sequence = 1
        self.epoch = 3
        self.echo_nonce = True
        self.registry = {'extensions': [{'kind': se_camera.PROVIDER,
                                        'descriptor': {'readOnly': True, 'inputSchema': self.api['inputSchema']}}]}
        self.backend.call.side_effect = self.call
        self.module = self.enterContext(patch.object(inspect_extension, '_module', return_value={'sha256': PIN}))

    def call(self, tool, payload):
        self.assertEqual(tool, 'inspect')
        if payload.get('kind') == 'extensions':
            return self.registry
        self.assertEqual(payload.get('kind'), se_camera.PROVIDER)
        self.assertNotIn('targetFormId', payload)
        result = {**camera_sample(), 'schemaVersion': 2, 'contract': 'owned-snapshot-v2', 'provider': se_camera.PROVIDER,
                  'providerVersion': '1.0.0', 'ok': True, 'readOnly': True, 'available': True,
                  'lifecycleEpoch': self.epoch, 'process': {'identityAvailable': True, 'pid': GAME['pid'],
                                                            'createdFileTime100ns': GAME['birth']}}
        if payload['action'] == 'capabilities':
            return {**result, 'actions': ['snapshot']}
        return {**result, 'sample': {'phase': 'skse_main_thread_task', 'sequence': self.sequence,
                                     'producerMonotonicNs': 420 + self.sequence, 'clock': 'native-steady',
                                     'lifecycleEpoch': self.epoch,
                                     'requestNonce': payload['requestNonce'] if self.echo_nonce else '0' * 32}}

    def test_valid_observation_persists_fresh_cursor_and_refuses_replay(self):
        observer = se_camera.Observer(self.backend, WORLD, CELL, PIN)
        view = observer.read()
        self.assertEqual(view['projectionSample']['sequence'], 1)
        saved = self.backend.s.state['testExtensionReadCursors'][se_camera.PROVIDER]
        self.assertEqual(saved['game'], GAME)
        with self.assertRaisesRegex(ValueError, 'replay'):
            observer.read()
        self.assertEqual(self.backend.s.state['testExtensionReadCursors'][se_camera.PROVIDER], saved)
        self.sequence += 1
        self.assertEqual(observer.read()['projectionSample']['sequence'], 2)

    def test_wrong_nonce_epoch_or_module_refuses_camera_observation(self):
        observer = se_camera.Observer(self.backend, WORLD, CELL, PIN)
        self.echo_nonce = False
        with self.assertRaisesRegex(ValueError, 'requestNonce'):
            observer.read()
        self.echo_nonce = True
        self.epoch += 1
        with self.assertRaisesRegex(ValueError, 'lifecycle epoch'):
            observer.read()
        self.module.return_value = {'sha256': 'e' * 64}
        with self.assertRaisesRegex(ValueError, 'module changed'):
            observer.read()
        self.assertNotIn('testExtensionReadCursors', self.backend.s.state)


class CameraConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def prepare(self, route='main-menu-v1'):
        return {**{key: str(self.root / key) for key in config.REQUIRED - {'openvr_paths'}},
                'schemaVersion': 1, 'game_edition': 'se', 'se_shutdown': route,
                'se_look': {'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64}}

    def test_menu_route_requires_the_exact_staged_camera_pin(self):
        candidate = self.prepare()
        with self.assertRaisesRegex(ValueError, 'pinned staged camera observer'):
            config.configure(candidate)
        candidate['se_look']['cameraObserverSha256'] = PIN
        stage = {'destination': 'SKSE/Plugins/' + se_camera.MODULE,
                 'source': str(self.root / se_camera.MODULE), 'sha256': 'c' * 64}
        candidate['staged_plugins'] = [stage]
        with self.assertRaisesRegex(ValueError, 'pinned staged camera observer'):
            config.configure(candidate)
        stage['sha256'] = PIN
        self.assertEqual(config.configure(candidate)['se_look']['cameraObserverSha256'], PIN)

    def test_window_close_and_unpinned_legacy_menu_keep_their_original_configuration(self):
        candidate = self.prepare('window-close-v1')
        self.assertEqual(config.configure(candidate)['se_shutdown'], 'window-close-v1')
        candidate['se_shutdown'] = 'main-menu-v1'
        del candidate['se_look']
        self.assertEqual(config.configure(candidate)['se_shutdown'], 'main-menu-v1')
