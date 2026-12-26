"""Offline checks of the independently pinned SE photography provider."""
from copy import deepcopy
import json
from pathlib import Path
from tools.source_layout import SE_MAIN
import re
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_extension, se_photography, photography, editions
from skyrim_autotest.platform import Backend
from skyrim_autotest.platform_client import PlatformClient
from skyrim_autotest.restart_budget import digest


GAME = {'pid': 41, 'birth': 300, 'path': r'C:\Synthetic\SkyrimSE.exe'}
PLAYER = '0x00000014'
ACTOR = '0xFF001337'
CAPTURE_DESCRIPTOR = {'description': 'Synthetic capture provider'}
CAMERA = {'freeCamBackend': 'engine', 'freeCam': False, 'freeCamOwned': False,
          'stateId': 8, 'orbit': {'on': False}, 'pov': 'third'}


def policy_fixture():
    form = {'type': 'string', 'pattern': '^0x[0-9a-fA-F]{1,8}$'}
    observer = {'kind': 'devbench-inspect', 'provider': 'world_observer', 'providerVersion': 'fixture',
                'providerModule': {'basename': 'WorldObserver.dll', 'sha256': 'c' * 64},
                'responseContract': 'world-observer-v1', 'resultTypes': {'refs': 'array', 'nodes': 'array'},
                'inputs': ['refs', 'nodes'], 'inputSchema': {
                    'type': 'object', 'additionalProperties': False, 'properties': {
                        'kind': {'const': 'world_observer'}, 'action': {'enum': ['snapshot', 'capabilities']},
                        'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
                        'refs': {'type': 'array', 'items': form}, 'nodes': {'type': 'array', 'items': {
                            'type': 'object', 'additionalProperties': False, 'required': ['ref', 'name'],
                            'properties': {'ref': form, 'name': {'type': 'string'},
                                           'firstPerson': {'type': 'boolean'}}}}}}}
    return {'readbackSha256': 'a' * 64, 'devbenchSha256': 'b' * 64, 'observer': observer,
            'pose': {'bones': ['NPC Root [Root]'], 'translationTolerance': 1,
                     'rotationTolerance': .01, 'scaleTolerance': .01},
            'capture': {'basename': 'Capture.dll', 'sha256': 'd' * 64,
                        'descriptorSha256': digest(CAPTURE_DESCRIPTOR)}}


class SEPhotographyTests(unittest.TestCase):
    def setUp(self):
        self.policy = policy_fixture()
        self.session = SimpleNamespace(state={'id': 'fixture', 'game': GAME, 'ownedWorldGeneration': 1, 'port': 9001},
                                       log=Mock(), save=Mock(), tool=Mock(side_effect=self.reply))
        self.advertise_world_observer = True
        self.capture_descriptor = CAPTURE_DESCRIPTOR
        self.sequence = 0
        self.stale_nonce = None
        self.deadline = time.monotonic() + 15
        self.guard = patch.object(PlatformClient, 'guard_world', return_value=[]).start()
        self.pin = patch.object(inspect_extension, '_module', side_effect=lambda b, game, pin: dict(pin)).start()
        self.discover = patch('skyrim_autotest.transport.request', return_value={'tools': [
            {'name': 'capture', 'inputSchema': {'properties': {'requireProviderEvent': {'type': 'boolean'}}}}]}).start()
        self.addCleanup(patch.stopall)

    def reply(self, tool, args, **_):
        if tool == 'camera' and args == {'action': 'get'}:
            return dict(CAMERA)
        if tool == 'capture' and args == {'kind': 'extensions'}:
            return {'extensions': [{'kind': 'synthetic', 'descriptor': self.capture_descriptor}]}
        if tool != 'inspect':
            raise AssertionError(f'Unexpected operation {tool} {args}')
        camera_export = se_photography.export(self.policy['readbackSha256'])
        if args['kind'] == 'extensions':
            exports = [camera_export, self.policy['observer']] if self.advertise_world_observer else [camera_export]
            return {'extensions': [{'kind': export['provider'], 'descriptor': {
                'readOnly': True, 'inputSchema': export['inputSchema']}} for export in exports]}
        if args['kind'] == 'world_observer' and args['action'] == 'capabilities':
            return {'schemaVersion': 1, 'observerVersion': 'fixture', 'ok': True, 'readOnly': True,
                    'sessionId': 'fake-observer', 'phase': 'skse_main_thread_task',
                    'domains': {'references': True, 'nodes': True}}
        reply = {'schemaVersion': 2, 'contract': 'owned-snapshot-v2', 'provider': camera_export['provider'],
                 'providerVersion': '1.0.0', 'lifecycleEpoch': 1, 'readOnly': True, 'ok': True,
                 'process': {'pid': GAME['pid'], 'createdFileTime100ns': GAME['birth'], 'identityAvailable': True}}
        if args['action'] == 'capabilities':
            return dict(reply, actions=['snapshot'])
        self.sequence += 1
        return dict(reply, available=True, protocol='photography-readback/2', edition='se',
                    runtimeVersion='1.7.104.0', phase='skse_main_thread_task',
                    projectionSource='primary-flat-ni-camera-world-to-cam', atomicRenderSnapshot=False,
                    freezeTime=False, ui={'paused': False, 'blockingMenu': False, 'menusVisible': True},
                    actor={'reference': args.get('actor', PLAYER), 'runtimeHandle': 12},
                    camera={'worldToCam': [1.0] * 16, 'eyeFrustums': []},
                    sample={'lifecycleEpoch': 1, 'sequence': self.sequence, 'producerMonotonicNs': self.sequence,
                            'clock': 'steady', 'phase': 'skse_main_thread_task',
                            'requestNonce': self.stale_nonce or args['requestNonce']})

    def test_native_descriptor_matches_the_executor_export(self):
        source = SE_MAIN / 'native/photography/SEPhotographyObserver.cpp'
        text, = re.findall(r'R"json\((.*?)\)json"', source.read_text(encoding='utf-8'), re.DOTALL)
        schema = json.loads(text)['inputSchema']
        regional = se_photography.export(self.policy['readbackSha256'], regional=True)
        self.assertEqual(schema, regional['inputSchema'])
        inspect_extension.validate_export(regional)
        legacy = se_photography.export(self.policy['readbackSha256'])
        del schema['properties']['region']
        self.assertEqual(schema, legacy['inputSchema'])
        inspect_extension.validate_export(legacy)
        se_photography.configuration(self.policy)

    def test_admission_and_correlated_actor_read(self):
        se_photography.qualify(self.session, self.policy, 'synthetic', self.deadline)
        record = self.session.state['sePhotographyAdmission']
        self.assertEqual(record['captureProvider'], 'synthetic')
        self.assertEqual(record['initialSample']['sequence'], 1)
        read = se_photography.read(Backend(self.session, self.deadline), self.policy, ACTOR)
        self.assertEqual(read['actor']['reference'], ACTOR)
        self.assertEqual(read['sample']['sequence'], 2)
        self.stale_nonce = read['sample']['requestNonce']
        with self.assertRaisesRegex(ValueError, 'requestNonce'):
            se_photography.read(Backend(self.session, self.deadline), self.policy, ACTOR)

    def test_absent_or_changed_dependency_refuses_without_freecam_or_capture(self):
        self.advertise_world_observer = False
        with self.assertRaisesRegex(ValueError, 'registration'):
            se_photography.qualify(self.session, self.policy, 'synthetic', self.deadline)
        self.advertise_world_observer = True
        self.capture_descriptor = {'description': 'Different provider'}
        with self.assertRaisesRegex(ValueError, 'different descriptor'):
            se_photography.qualify(self.session, self.policy, 'synthetic', self.deadline)
        self.assertNotIn('sePhotographyAdmission', self.session.state)
        self.assertNotIn(('camera', {'action': 'freecam'}), [call.args for call in self.session.tool.call_args_list])
        captures = [call.args[1] for call in self.session.tool.call_args_list if call.args[0] == 'capture']
        self.assertEqual(captures, [{'kind': 'extensions'}])

    def test_unpatched_host_refuses_strict_photo_but_allows_framing(self):
        self.discover.return_value = {'tools': [{'name': 'capture', 'inputSchema': {'properties': {}}}]}
        with self.assertRaisesRegex(ValueError, 'strict provider-event completion'):
            se_photography.qualify(self.session, self.policy, 'synthetic', self.deadline)
        se_photography.qualify(self.session, self.policy, None, self.deadline)
        self.assertIsNone(self.session.state['sePhotographyAdmission']['captureProvider'])

    def test_open_shaders_requires_active_screenshot_hooks_and_sdr_before_capture(self):
        screenshot = {'shortName': 'Screenshot', 'loaded': True, 'version': '1-4-1'}
        hdr = {'shortName': 'HDRDisplay', 'loaded': True, 'version': '1-6-0'}
        upscaling = {'shortName': 'Upscaling', 'loaded': False, 'version': ''}
        settings = {'enableHDR': False, 'hdrAutoDetected': True}
        backend = SimpleNamespace(call=Mock(side_effect=[[screenshot, hdr, upscaling], settings]))
        self.assertEqual(se_photography._open_shaders_sdr(backend)['HDRDisplay'], '1-6-0')
        backend.call.side_effect = [[screenshot, {**hdr, 'loaded': False}]]
        with self.assertRaisesRegex(ValueError, 'loaded HDRDisplay'):
            se_photography._open_shaders_sdr(backend)
        backend.call.side_effect = [[screenshot, hdr, {**upscaling, 'loaded': True}]]
        with self.assertRaisesRegex(ValueError, 'disabled Upscaling'):
            se_photography._open_shaders_sdr(backend)
        backend.call.side_effect = [[screenshot, hdr], {**settings, 'enableHDR': True}]
        with self.assertRaisesRegex(ValueError, 'requires SDR'):
            se_photography._open_shaders_sdr(backend)

    def test_owned_camera_cannot_be_restored_through_a_different_world(self):
        se_photography.qualify(self.session, self.policy, None, self.deadline)
        context = self.session.state['sePhotographyAdmission']['context']
        backend = Backend(self.session, self.deadline)
        se_photography.validate_owned_camera(backend, self.policy, context)
        self.session.state['ownedWorldGeneration'] += 1
        with self.assertRaisesRegex(ValueError, 'exact owned world'):
            se_photography.validate_owned_camera(backend, self.policy, context)

    def test_configured_se_path_keeps_legacy_raw_route_and_unpinned_capture_closed(self):
        photo = {'captureProvider': 'synthetic', 'maximumPhotos': 2, 'distanceGameUnits': 500,
                 'seReadback': deepcopy(self.policy)}
        configuration = {'game_edition': 'se', 'photography': photo}
        step = {'tool': 'platform', 'args': {'operation': 'object.perform',
                                           'request': {'action': 'capture_fixture_photo', 'photoId': 'baseline'}}}
        photography.configuration(photo, 'se')
        editions.validate_scenario(configuration, {'steps': [step]}, 'none', 'devbench')
        port = {'tool': 'photography_readback'}
        with self.assertRaisesRegex(ValueError, 'requires VR'):
            editions.validate_scenario(configuration, {'steps': [port]}, 'none', 'devbench')
        del photo['seReadback']['capture']
        del photo['captureProvider']
        photography.configuration(photo, 'se')
        frame = {'tool': 'platform', 'args': {'operation': 'object.perform',
                                            'request': {'action': 'frame_fixture_actor'}}}
        editions.validate_scenario(configuration, {'steps': [frame]}, 'none', 'devbench')
        with self.assertRaisesRegex(ValueError, 'pinned original capture provider'):
            editions.validate_scenario(configuration, {'steps': [step]}, 'none', 'devbench')

    def test_original_capture_receipt_binds_checkpoint_and_exact_file(self):
        info = {'width': 1920, 'height': 1080}
        receipt = {'kind': 'screenshot', 'checkpointId': 'photo-01', 'requestId': 'photo-01#0#12',
                   'bytes': 100, **info}
        se_photography.validate_capture_receipt(receipt, 'photo-01', 100, info)
        for changes in ({'requestId': 'foreign#0#12'}, {'bytes': True}, {'height': 720}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, 'capture receipt'):
                se_photography.validate_capture_receipt({**receipt, **changes}, 'photo-01', 100, info)
