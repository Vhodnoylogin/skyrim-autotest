"""Exercise SE camera and player custody across a modeled owned save load."""

from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from skyrim_autotest import owned_saves, photography, qualification_modules, runner, se_photography
from skyrim_autotest.platform import Backend
from test_photo_archive import GAME, Model, SCENE, SESSION, _scenario
from test_save_archive import CELL, RUN
from test_se_photography import policy_fixture


MENUS = {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}
STEM = 'Autotest_fixture_checkpoint'
LOAD = {'action': 'load_game', 'saveTag': 'checkpoint', 'scope': 'owned-disposable-profile'}


class LoadModel(Model):
    def __init__(self, root, policy, directory):
        super().__init__(root, policy, False)
        self.directory = directory
        self.load_generation = 6
        self.camera_epoch = 1
        self.stall_camera_epoch = False
        self.drop_ack = False
        self.normal_state = 13
        self.calls = []

    def call(self, port, route, args=None, **kwargs):
        self.calls.append((route, deepcopy(args)))
        if route == 'api/tool/menu' and args['action'] == 'list':
            return deepcopy(MENUS)
        if route == 'api/tool/papyrus' and args['function'] == 'GetINIString':
            return {'returned': str(self.directory)}
        if route == 'api/tool/game' and args['action'] == 'load':
            if args['name'] != STEM or Path(args['dir']) != self.directory:
                raise AssertionError('Wrong modeled save pair')
            self.load_generation += 1
            if not self.stall_camera_epoch:
                self.camera_epoch += 2
            self.projection['actor']['runtimeHandle'] = 43
            self.normal_state = 11
            self.camera.update(freeCam=False, freeCamOwned=False, pov='first', stateId=11)
            for topic, payload in (
                    ('lifecycle', {'event': 'preLoadGame'}),
                    ('lifecycle', {'event': 'postLoadGame', 'success': True}),
                    ('world_observer.lifecycle', {'schemaVersion': 1, 'sessionId': SESSION, 'loading': False,
                                                  'loadGeneration': self.load_generation, 'loadSucceeded': True,
                                                  'producerMonotonicNs': 1101})):
                self.events.append({'seq': len(self.events) + 1, 'topic': topic, 'data': payload})
            if self.drop_ack:
                return {'queued': False}
            return {'queued': True, 'action': 'load', 'name': STEM}
        result = super().call(port, route, args, **kwargs)
        if route == 'api/tool/camera' and args['action'] == 'freecam' and args['on'] is False:
            self.camera['stateId'] = self.normal_state
        return result

    def observer(self, args):
        raw = super().observer(args)
        if args.get('action') != 'capabilities':
            raw['loadGeneration'] = self.load_generation
            for row in [*raw['refs'], *raw['nodes']]:
                row['identity'].update(loadGeneration=self.load_generation,
                                       runtimeHandle=self.projection['actor']['runtimeHandle'])
            if not args.get('refs'):
                raw['refs'] = []
        return raw

    def camera_snapshot(self, args):
        raw = super().camera_snapshot(args)
        raw['lifecycleEpoch'] = self.camera_epoch
        if 'sample' in raw:
            raw['sample']['lifecycleEpoch'] = self.camera_epoch
        return raw

    def changed_camera_calls(self):
        return [(route, args) for route, args in self.calls
                if route == 'api/tool/camera' and args['action'] in ('freecam', 'drive')]

    def load_calls(self):
        return [args for route, args in self.calls if route == 'api/tool/game' and args['action'] == 'load']

    def photo_calls(self):
        return [args for route, args in self.calls if route == 'api/tool/capture' and 'checkpointId' in args]


class SEPhotoWorldLoadTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        policy = self.policy = policy_fixture()
        profile = root / ('Autotest-' + RUN)
        directory = profile / 'saves'
        directory.mkdir(parents=True)
        (directory / (STEM + '.ess')).write_bytes(b'TESV_SAVEGAMEtest')
        (directory / (STEM + '.skse')).write_bytes(b'SKSEtest')
        self.model = LoadModel(root, policy, directory)
        self.state = {'id': RUN, 'game': deepcopy(GAME), 'port': 12222, 'gameEdition': 'se',
                      'testProfile': str(profile), 'testProfileName': profile.name, 'ownedSaveDirectory': str(directory),
                      'configuration': {'game_edition': 'se', 'allow_owned_save_load': True, 'profiles': str(root),
                                        'photography': {'captureProvider': 'synthetic', 'distanceGameUnits': 1000,
                                                        'maximumPhotos': 2, 'seReadback': policy}},
                      'preflight': {'profile': 'Original'}, 'gameplayBootstrap': {'completed': True},
                      'ownedWorldGeneration': 1, 'syntheticFixture': True}
        self.state['initialWorldTransition'] = {
            'mode': 'cell', 'completed': True, 'beforeGame': GAME, 'afterGame': GAME, 'worldGeneration': 1,
            'cursorBefore': 0, 'cursor': len(self.model.events), 'events': deepcopy(self.model.events),
            'scene': SCENE, 'menus': MENUS}
        self.state['ownedSaves'] = {'checkpoint': {
            'stem': STEM, 'completed': True, 'ownedByAttempt': True, 'cell': CELL,
            'files': owned_saves.pair(directory, STEM)}}
        with patch.object(runner, 'configure'):
            self.session = runner.Session(root, self.state)
        stack.enter_context(patch.object(runner.transport, 'request', side_effect=self.model.call))
        stack.enter_context(patch.object(runner.native, 'alive', return_value=True))
        stack.enter_context(patch.object(Backend, 'pause'))
        stack.enter_context(patch('skyrim_autotest.load_modal.prepare', return_value={}))
        stack.enter_context(patch('skyrim_autotest.bootstrap.wait_gameplay_ready', return_value=(SCENE, MENUS)))
        stack.enter_context(patch('skyrim_autotest.inspect_extension._module', side_effect=self.module))
        se_photography.qualify(self.session, policy, 'synthetic', time.monotonic() + 10)
        requests = [step['args']['request'] for step in _scenario(False)['steps']]
        self.frame, self.photo, _, _, self.restore = requests

    @staticmethod
    def module(backend, game, pin):
        return {'path': 'C:/Synthetic/Data/SKSE/Plugins/' + pin['basename'], 'sha256': pin['sha256'],
                'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
                'basis': qualification_modules._LEGACY_BASIS}

    def backend(self):
        return Backend(self.session, time.monotonic() + 8)

    def do(self, request):
        return self.session.tool('platform', {'operation': 'object.perform', 'request': request})

    def next_group(self):
        return {**self.frame, 'framing': {**self.frame['framing'], 'comparisonGroup': 'after-load'}}

    def advance_world(self, action='load_game'):
        return owned_saves.perform(self.backend(), {**LOAD, 'action': action})

    def test_completed_owned_load_gets_fresh_camera_and_player_but_keeps_old_photo(self):
        self.do(self.frame)
        old = self.do(self.photo)['artifact']
        self.do(self.restore)
        before = deepcopy(self.state['testExtensionReadCursors'])
        photo = self.state['photography']
        photo['actors']['old-npc'] = {'status': 'created', 'reference': '0xFF000001', 'base': '0x000A0001',
                                     'incarnation': deepcopy(photo['observedPlayer']['incarnation'])}

        self.assertTrue(self.advance_world()['lifecycle']['worldReady'])
        self.do(self.next_group())
        with self.assertRaisesRegex(ValueError, 'already attempted'):
            self.do(self.photo)
        new = self.do({**self.photo, 'photoId': 'after-load'})['artifact']
        with self.assertRaisesRegex(ValueError, 'limit reached'):
            self.do({**self.photo, 'photoId': 'over-budget'})
        recent_camera_calls = self.model.changed_camera_calls()
        with self.assertRaises(ValueError):
            self.do({**self.next_group(), 'actor': {'referenceTag': 'old-npc'}})
        self.assertEqual(self.model.changed_camera_calls(), recent_camera_calls)
        self.do(self.restore)

        self.assertEqual(len(self.model.load_calls()), 1)
        self.assertEqual(len(self.model.photo_calls()), 2)
        admissions = [args for route, args in self.model.calls
                      if route == 'api/tool/inspect' and args.get('kind') == 'extensions']
        self.assertEqual(len(admissions), 2)
        self.assertEqual(self.state['sePhotographyAdmission']['context']['worldGeneration'], 2)
        after = self.state['testExtensionReadCursors']
        for provider in ('autotest_se_photography', 'world_observer'):
            self.assertGreater(after[provider]['sequence'], before[provider]['sequence'])
            self.assertGreater(after[provider]['epoch'], before[provider]['epoch'])
            self.assertEqual(after[provider]['worldGeneration'], 2)
        photo = self.state['photography']
        self.assertEqual(photo['photos'][self.photo['photoId']], old)
        self.assertEqual(photo['actors']['old-npc']['status'], 'invalidated-by-load')
        self.assertEqual(photo['groups']['pair']['status'], 'retired-after-load')
        self.assertEqual(old['captureIntent']['worldGeneration'], 1)
        self.assertEqual(new['captureIntent']['worldGeneration'], 2)
        self.assertEqual(photo['observedPlayer']['incarnation']['runtimeHandle'], 43)
        self.assertEqual([row['context']['worldGeneration'] for row in photo['cameraRestorations']], [1, 2])
        self.assertEqual([row['initialCamera']['pov'] for row in photo['cameraRestorations']], ['third', 'first'])

    def test_active_and_uncertain_camera_block_load_before_any_game_dispatch(self):
        self.do(self.frame)
        photo = self.state['photography']
        before = self.model.changed_camera_calls()
        for status in ('enabled', 'enabling', 'restoring'):
            for action in ('load_game', 'restart_game'):
                with self.subTest(camera=status, action=action):
                    photo['cameraStatus'] = status
                    with self.assertRaisesRegex(ValueError, 'restore the owned camera before load'):
                        self.advance_world(action)
                    self.assertEqual(self.model.changed_camera_calls(), before)
                    self.assertEqual(self.model.load_calls(), [])
                    self.assertNotIn('ownedLoadTransition', self.state)

    def test_native_camera_reactivated_after_typed_restore_blocks_load(self):
        self.do(self.frame)
        self.do(self.restore)
        self.model.camera.update(freeCam=True, freeCamOwned=False)
        camera = self.model.changed_camera_calls()
        with self.assertRaisesRegex(ValueError, 'expected engine free camera'):
            self.advance_world()
        self.assertEqual(self.model.changed_camera_calls(), camera)
        self.assertEqual(self.model.load_calls(), [])
        self.assertNotIn('ownedLoadTransition', self.state)

    def test_old_group_does_not_reframe_in_loaded_world(self):
        self.do(self.frame)
        self.do(self.restore)
        old = deepcopy(self.state['photography']['groups'])
        self.advance_world()
        camera = self.model.changed_camera_calls()
        with self.assertRaisesRegex(ValueError, 'comparison group belongs to a previous world'):
            self.do(self.frame)
        self.assertEqual(self.model.changed_camera_calls(), camera)
        for group, prior in old.items():
            self.assertEqual(self.state['photography']['groups'][group]['command'], prior['command'])
            self.assertEqual(self.state['photography']['groups'][group]['pose'], prior['pose'])

    def test_stale_native_camera_epoch_cannot_authorize_new_camera_mutation(self):
        self.do(self.frame)
        self.do(self.restore)
        self.model.stall_camera_epoch = True
        self.advance_world()
        camera = self.model.changed_camera_calls()
        old_admission = deepcopy(self.state['sePhotographyAdmission'])
        with self.assertRaisesRegex(ValueError, 'snapshot replay or unexpected native world transition'):
            self.do(self.next_group())
        self.assertEqual(self.model.changed_camera_calls(), camera)
        self.assertEqual(self.state['sePhotographyAdmission'], old_admission)

    def test_incomplete_load_is_not_replayed_or_used_to_reforge_admission(self):
        self.do(self.frame)
        self.do(self.restore)
        self.model.drop_ack = True
        with self.assertRaisesRegex(ValueError, 'acknowledgement unavailable'):
            self.advance_world()
        self.assertFalse(self.state['ownedLoadTransition']['completed'])
        with self.assertRaisesRegex(ValueError, 'Previous owned load is incomplete'):
            self.advance_world()
        with self.assertRaisesRegex(ValueError, 'Common gameplay bootstrap'):
            self.do(self.next_group())
        self.assertEqual(len(self.model.load_calls()), 1)
        self.assertEqual(self.state['sePhotographyAdmission']['context']['worldGeneration'], 1)
        self.assertEqual(len(self.model.changed_camera_calls()), 3)

    def test_different_endpoint_cannot_reuse_a_completed_load(self):
        self.do(self.frame)
        self.do(self.restore)
        self.advance_world()
        self.state['port'] += 1
        camera = self.model.changed_camera_calls()
        with self.assertRaisesRegex(ValueError, 'acknowledged owned load in the same process and endpoint'):
            self.do(self.next_group())
        self.assertEqual(self.model.changed_camera_calls(), camera)
        self.assertEqual(self.state['sePhotographyAdmission']['context']['port'], 12222)

    def test_new_admission_needs_acknowledged_load_history(self):
        self.do(self.frame)
        self.do(self.restore)
        self.advance_world()
        self.state['ownedLoadTransition']['loadIntent']['acknowledged'] = False
        camera = self.model.changed_camera_calls()
        with self.assertRaisesRegex(ValueError, 'acknowledged owned load'):
            self.do(self.next_group())
        self.assertEqual(self.model.changed_camera_calls(), camera)
        self.assertEqual(self.state['sePhotographyAdmission']['context']['worldGeneration'], 1)
