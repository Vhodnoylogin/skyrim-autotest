"""Exercise owner handoff and original capture through the durable input route."""

import copy
import hashlib
import json
from pathlib import Path
import time
import unittest
from unittest.mock import patch

from skyrim_autotest import editions, inspect_extension, interactive, owner_scene, runner
from skyrim_autotest.command_bus import BusError
from skyrim_autotest.restart_budget import digest
from skyrim_autotest.se_gameplay import INPUT_CONTRACT
from test_assisted_capture import png
from test_capture_events import event
import test_interactive_finish as finish_fixture
import test_interactive_vr_motion as vr_fixture
import test_vr_hardware as hardware_fixture
from test_qualification_se_motion import CONFIG, MOVEMENT


CELL = '0x00032AE7'
DESCRIPTOR = {'description': 'Synthetic Open Shaders original screenshot provider'}
HANDOFF = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'platform',
           'args': {'operation': 'control.handoff'}, 'timeoutSeconds': 15}
SCREENSHOT = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'capture',
              'args': {'kind': 'original-png'}, 'timeoutSeconds': 20}
INSPECT = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'inspect',
           'args': {'kind': 'scene'}, 'timeoutSeconds': 5}


class InteractiveOwnerSceneTests(unittest.TestCase):
    def setUp(self):
        self.fixture = finish_fixture.InteractiveFinishTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.session = self.fixture.routed_fixture(self.on_event)
        self.bus = self.fixture.bus
        self.game = self.fixture.game
        self.state = self.fixture.state
        self.settings = self.fixture.settings
        self.settings.update(allowedTools=['inspect', 'platform', 'capture'], seMoveHold=True,
                             ownerScene={'capture': {'provider': 'openshaders',
                                 'devbenchSha256': 'a' * 64, 'module': {
                                     'basename': 'CommunityShaders.dll', 'sha256': 'b' * 64,
                                     'descriptorSha256': digest(DESCRIPTOR)}}})
        self.scene = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': CELL}}
        self.state.update(testProfile='owned-se', initialWorldTransition={
            'completed': True, 'afterGame': self.game, 'worldGeneration': 1, 'cursor': 2, 'scene': self.scene})
        self.state['configuration']['se_motion'] = copy.deepcopy(CONFIG['se_motion'])
        self.movement = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'platform',
                         'args': copy.deepcopy(MOVEMENT['args']), 'timeoutSeconds': 25}
        del self.movement['args']['request']['actionId']
        self.sources, self.links, self.observations = {}, {}, {}
        self.native_events, self.capture_requests = [], []
        self.file_present, self.cross_cell, self.attempt_movement = True, False, True
        self.image = png()
        self.created_image = None
        self.focus_observations = []
        self.change_world_during_focus = False
        self.focus_calls = 0

    def focus(self, game, *, activate):
        self.assertEqual(game, self.game)
        self.assertIs(activate, False)
        self.focus_calls += 1
        if self.change_world_during_focus:
            self.state['ownedWorldGeneration'] += 1
        if self.focus_observations:
            return self.focus_observations.pop(0)
        return {'focused': True, 'requested': False, 'foreground': {'pid': game['pid']}}

    def submit(self, identifier):
        self.bus.submit(self.fixture.input_session, 'player.text', identifier, 'text',
                        'Owner scene command ' + identifier)

    def route(self, identifier, action):
        source = self.bus.next(self.fixture.input_session, self.fixture.agent)['command']
        self.assertEqual(source['sourceEventId'], identifier)
        self.bus.delivered(self.fixture.input_session, source['id'], source['claimId'], self.fixture.agent)
        self.sources[identifier] = source
        self.links[identifier] = self.bus.route_action(self.fixture.input_session, source['id'],
            source['claimId'], self.fixture.agent, action)

    def issue(self, identifier, action):
        self.submit(identifier)
        self.route(identifier, action)

    def complete(self, identifier):
        source = self.sources[identifier]
        self.bus.complete(self.fixture.input_session, source['id'], source['claimId'], self.fixture.agent)

    def on_event(self, kind, detail):
        if kind == 'interactive-ready':
            self.issue('initial-handoff' if self.focus_observations else 'handoff', HANDOFF)
        if kind == 'interactive-action-rejected':
            self.assertEqual(detail['commandId'], self.links['move']['actionId'])
            self.complete('move')
            self.issue('screenshot', SCREENSHOT)
        if kind == 'interactive-manual-action-uncertain':
            self.assertEqual(detail['commandId'], self.links['screenshot']['actionId'])
            self.assertTrue(detail['gameRetained'])
            interactive.request_owner_finish(self.fixture.directory)
        if kind == 'interactive-observation-completed':
            identifier = detail['source']['sourceEventId']
            self.observations[identifier] = detail
            if identifier == 'initial-handoff':
                self.assertNotIn('ownerSceneHandoff', self.state)
                self.assertTrue(self.state['interactiveSession']['ready'])
                self.assertEqual(detail['result']['outcome'], 'owner-focus-required')
                source = self.sources[identifier]
                self.bus.reply_action(self.fixture.input_session, source['id'], source['claimId'],
                                      self.fixture.agent, 'response', 'Focus Skyrim and request handoff again.')
                self.complete(identifier)
                self.issue('handoff', HANDOFF)
                return
            self.complete(identifier)
            if identifier == 'handoff':
                self.assertTrue(self.state['interactiveSession']['ready'])
                if self.attempt_movement:
                    self.issue('move', self.movement)
                else:
                    self.issue('screenshot', SCREENSHOT)
            elif identifier == 'screenshot':
                self.route('while-capturing', INSPECT)
            elif identifier == 'while-capturing':
                interactive.request_owner_finish(self.fixture.directory)

    def render(self, args):
        self.capture_requests.append(args)
        checkpoint = 'owner-' + self.links['screenshot']['actionId']
        capture_root = self.fixture.directory / 'interactive-captures'
        self.assertEqual(args['checkpointId'], checkpoint)
        self.assertEqual(Path(args['outDir']), capture_root)
        self.assertEqual((args['kind'], args['recording'], args['variant']), ('openshaders', 'owner', 'original'))
        for field in ('requireProviderEvent', 'excludeUi'):
            self.assertIs(args[field], True)
        for field in ('allowNative', 'allowTimeScale'):
            self.assertIs(args[field], False)
        self.assertEqual(len(self.capture_requests), 1)
        self.created_image = capture_root / 'owner' / 'original' / (checkpoint + '.png')
        if self.file_present:
            self.created_image.parent.mkdir(parents=True, exist_ok=True)
            with self.created_image.open('xb') as output:
                output.write(self.image)
        self.submit('while-capturing')
        self.assertEqual(self.bus.status(self.fixture.input_session)['commands'].get('received'), 1)
        request_id = f"{checkpoint}#{args['runId']}#1"
        receipt = {'kind': 'screenshot', 'requestId': request_id, 'readyBy': 'event', 'runId': args['runId'],
                   'cellFormID': int(CELL, 16), 'checkpointId': checkpoint, 'ok': True, 'provider': 'openshaders',
                   'uiExcluded': True, 'inconclusive': False, 'degraded': [], 'sceneMismatch': False,
                   'file': self.created_image.name, 'path': self.created_image.as_posix(), 'bytes': len(self.image),
                   'width': 1, 'height': 1}
        self.native_events = [event(3, 'capture.ready', {'requestId': request_id, 'renderFrame': 14,
                              'ok': True, 'uiExcluded': True, 'width': 1, 'height': 1}),
                              event(4, 'capture.saved', copy.deepcopy(receipt))]
        if self.cross_cell:
            self.native_events.append(event(5, 'scene.cellLoaded', {'cell': 'DifferentCell'}))
        return receipt

    def endpoint(self, port, route, args=None, timeout=None):
        self.assertEqual(port, self.state['port'])
        if route == 'api/health':
            return {'pid': self.game['pid']}
        if route.startswith('api/events?since='):
            cursor = int(route.split('=')[1])
            rows = [row for row in self.native_events if row['seq'] > cursor]
            return {'headSeq': self.native_events[-1]['seq'] if self.native_events else 2, 'events': rows}
        if route == 'api/tool/inspect':
            if args == {'kind': 'scene'}:
                return self.scene
            if args.get('kind') == 'world_observer':
                return {'ok': True, 'refs': []}
        if route == 'api/tool/menu':
            return {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}
        if route == 'api/tool/input':
            self.assertEqual(args, {'device': 'keyboard', 'action': 'status'})
            return {'contract': INPUT_CONTRACT, 'device': 'keyboard', 'ready': True, 'held': []}
        if route == 'api/tools':
            return {'tools': [{'name': 'capture', 'inputSchema': {
                'properties': {'requireProviderEvent': {'type': 'boolean'}}}}]}
        if route == 'api/tool/capture':
            if args == {'kind': 'extensions'}:
                return {'extensions': [{'kind': 'openshaders', 'descriptor': DESCRIPTOR}]}
            return self.render(args)
        if route == 'api/tool/openshaders.feature':
            if args == {'action': 'list'}:
                return [{'shortName': name, 'version': 'fixture', 'loaded': True}
                        for name in ('Screenshot', 'HDRDisplay')]
            if args == {'action': 'get', 'shortName': 'HDRDisplay'}:
                return {'enableHDR': False, 'hdrAutoDetected': True}
        raise AssertionError((route, args))

    def execute(self):
        def mapped_module(_backend, game, pin):
            self.assertEqual(game, self.game)
            name = pin['basename']
            self.assertEqual(pin['sha256'], {'devbench.dll': 'a' * 64,
                                            'communityshaders.dll': 'b' * 64}[name.casefold()])
            return {'path': str(self.fixture.root / name), 'sha256': pin['sha256'],
                    'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
                    'basis': 'unique loaded module path and stable disk image'}

        with (patch.object(interactive.native, 'alive', side_effect=self.fixture.alive),
              patch.object(interactive.native, 'focus_owned', side_effect=self.focus),
              patch.object(inspect_extension, '_module', side_effect=mapped_module),
              patch.object(runner.transport, 'request', side_effect=self.endpoint)):
            return interactive.run(self.session, self.settings)

    def status(self, identifier):
        return self.bus.action_status(self.fixture.input_session, self.sources[identifier]['id'], self.fixture.agent)

    def journal(self):
        return [json.loads(row) for row in (self.fixture.directory / 'steps.jsonl').read_text(encoding='utf-8').splitlines()]

    def foreign_focus(self):
        return {'focused': False, 'requested': False, 'reason': 'observe-only',
                'targetWindow': 111, 'foreground': {'pid': self.game['pid'] + 1, 'hwnd': 222}}

    def test_return_fences_old_player_input_even_when_routed_after_return(self):
        from skyrim_autotest import owner_return
        self.settings['ownerScene']['returnHotkey'] = 'ctrl-shift-f10'
        self.settings['maximumSeconds'] = 50
        actual = interactive._perform_routed
        moves = []

        def dispatch(session, action_id, request, deadline, settings, verify):
            if request == self.movement:
                moves.append(action_id)
                return {'outcome': 'fixture-action'}
            return actual(session, action_id, request, deadline, settings, verify)

        def event(kind, detail):
            if kind == 'interactive-ready':
                self.issue('handoff', HANDOFF)
            elif kind == 'interactive-observation-completed':
                key = detail['source']['sourceEventId']
                self.complete(key)
                if key == 'handoff':
                    self.submit('stale')
                else:
                    self.assertEqual(key, 'fresh')
                    interactive.request_owner_finish(self.fixture.directory)
            elif kind == 'interactive-owner-returned':
                self.route('stale', self.movement)
            elif kind == 'interactive-action-rejected':
                self.assertEqual(detail['commandId'], self.links['stale']['actionId'])
                self.complete('stale')
                self.issue('fresh', self.movement)
            elif kind == 'interactive-owner-return-refused':
                self.fail(detail)

        self.session = self.fixture.routed_fixture(event)
        keys = [(False,) * 3] + [(True,) * 3] * 9 + [(False,) * 3] * 2
        with (patch.object(owner_return, '_keys', side_effect=keys),
              patch.object(interactive, '_perform_routed', side_effect=dispatch)):
            self.assertEqual(self.execute()['reason'], 'owner-finished')
        self.assertEqual(moves, [self.links['fresh']['actionId']])
        receipt = self.state['interactiveSession']['ownerReturn']
        self.assertEqual(receipt['handoffActionId'], self.links['handoff']['actionId'])
        self.assertEqual(receipt['throughSequence'], self.sources['stale']['sequence'])
        self.assertFalse(self.status('stale')['observed'])
        self.assertTrue(self.status('fresh')['observed'])

    def test_known_foreground_refusal_keeps_hold_and_can_be_answered(self):
        self.focus_observations = [self.foreign_focus()]
        self.assertEqual(self.execute()['reason'], 'owner-finished')
        refusal = self.status('initial-handoff')
        self.assertEqual(refusal['state'], 'completed')
        self.assertTrue(refusal['observed'])
        self.assertIs(refusal['result']['executed'], False)
        self.assertEqual(refusal['result']['actionId'], self.links['initial-handoff']['actionId'])
        self.assertEqual(refusal['result']['focus'], self.foreign_focus())
        self.assertEqual(refusal['result']['game'], self.game)
        self.assertEqual(refusal['result']['worldGeneration'], 1)
        self.assertEqual([(reply['channel'], reply['state']) for reply in refusal['replies']],
                         [('response', 'pending')])
        self.assertEqual(self.focus_calls, 2)
        self.assertEqual(self.status('handoff')['result']['outcome'], 'owner-controls-ready')
        self.assertEqual(self.status('screenshot')['result']['outcome'], 'original-png-verified')
        self.assertEqual(len(self.capture_requests), 1)

    def test_stale_foreground_refusal_is_not_observed(self):
        self.focus_observations = [self.foreign_focus()]
        self.change_world_during_focus = True
        with self.assertRaisesRegex(interactive.InteractiveError, 'world|World'):
            self.execute()
        result = self.status('initial-handoff')
        self.assertFalse(result['observed'])
        self.assertEqual(result['state'], 'uncertain')
        self.assertNotIn('ownerSceneHandoff', self.state)
        self.assertEqual(self.capture_requests, [])

    def test_missing_visible_window_is_not_a_confirmed_foreground_refusal(self):
        self.focus_observations = [{'focused': False, 'requested': False, 'reason': 'no-owned-visible-window'}]
        with self.assertRaisesRegex(interactive.InteractiveError, 'must have foreground'):
            self.execute()
        self.assertFalse(self.status('initial-handoff')['observed'])
        self.assertNotIn('ownerSceneHandoff', self.state)
        self.assertEqual(self.capture_requests, [])

    def test_handoff_blocks_automation_but_keeps_original_capture_inspect_and_finish(self):
        self.assertEqual(self.execute()['reason'], 'owner-finished')
        handoff = self.status('handoff')
        self.assertTrue(handoff['observed'])
        self.assertEqual(handoff['result']['outcome'], 'owner-controls-ready')
        self.assertIs(handoff['result']['automationInputPaused'], True)
        self.assertEqual(handoff['result']['controlScope'], 'se-player')
        self.assertEqual(handoff['result']['receiptSha256'], digest(self.state['ownerSceneHandoff']))
        blocked = self.status('move')
        self.assertFalse(blocked['observed'])
        self.assertEqual(blocked['result']['outcome'], 'rejected')
        self.assertIs(blocked['result']['executed'], False)
        screenshot = self.status('screenshot')
        self.assertTrue(screenshot['observed'])
        self.assertEqual(screenshot['result']['outcome'], 'original-png-verified')
        self.assertEqual(self.created_image.read_bytes(), self.image)
        self.assertIs(screenshot['result']['visualContentVerified'], False)
        record = self.state['ownerSceneCaptures'][self.links['screenshot']['actionId']]
        self.assertEqual(record['status'], 'verified')
        self.assertEqual(record['rendererEvidence']['renderFrame'], 14)
        self.assertEqual(record['handoffActionId'], self.links['handoff']['actionId'])
        self.assert_collected_capture(screenshot['result'])
        self.assertTrue(self.status('while-capturing')['observed'])
        rows = self.journal()
        original, = [row for row in rows if row.get('kind') == 'tool' and row.get('tool') == 'capture'
                     and row['args'] == self.capture_requests[0]]
        self.assertEqual(original['interactiveActionId'], self.links['screenshot']['actionId'])
        self.assertEqual(original['result']['requestId'], self.native_events[0]['data']['requestId'])
        self.assertEqual(screenshot['result']['sha256'], hashlib.sha256(self.image).hexdigest())
        source = self.observations['screenshot']['source']
        self.assertEqual(source['digest'], self.sources['screenshot']['digest'])
        self.assertFalse(any(row.get('kind') == 'driver' for row in rows))

    def assert_collected_capture(self, result):
        artifacts = {}

        def copy_file(source, name, kind, *, required):
            self.assertTrue(required)
            data = source.read_bytes()
            artifacts[kind] = source
            return {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}

        owner_scene.collect(self.session, copy_file)
        self.assertEqual(artifacts, {'owner-capture-receipt': Path(result['captureReceipt']),
                                     'owner-capture-original': self.created_image})
        self.created_image.write_bytes(self.image[:-1] + bytes([self.image[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, 'Original owner PNG changed before collection'):
            owner_scene.collect(self.session, copy_file)

    def test_capture_with_perfect_events_and_a_missing_file_never_sends_success(self):
        self.attempt_movement = False
        self.file_present = False
        self.check_failed_capture('Provider image missing')

    def test_capture_with_original_file_but_a_cell_transition_never_sends_success(self):
        self.attempt_movement = False
        self.cross_cell = True
        self.check_failed_capture('cell or world transition')
        self.assertEqual(self.created_image.read_bytes(), self.image)

    def check_failed_capture(self, reason):
        result = self.execute()
        self.assertEqual(result['reason'], 'owner-finished')
        self.assertEqual(result['uncertainCommandIds'], [self.links['screenshot']['actionId']])
        uncertain, = [row for row in self.journal() if row['kind'] == 'interactive-manual-action-uncertain']
        self.assertIn(reason, uncertain['error'])
        self.assertIs(uncertain['replayed'], False)
        self.assertEqual(len(self.capture_requests), 1)
        screenshot = self.status('screenshot')
        self.assertFalse(screenshot['observed'])
        self.assertEqual(screenshot['state'], 'uncertain')
        source = self.sources['screenshot']
        with self.assertRaises(BusError):
            self.bus.reply_action(self.fixture.input_session, source['id'], source['claimId'],
                                  self.fixture.agent, 'response', 'I captured your screenshot')


class InteractiveVROwnerHandoffTests(unittest.TestCase):
    def test_handoff_certifies_virtual_control_neutrality_without_claiming_physical_takeover(self):
        fixture = vr_fixture.InteractiveVRMotionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        del fixture.settings['vrMoveHold']
        fixture.settings['ownerScene'] = {}
        fixture.action = copy.deepcopy(HANDOFF)
        self.assertEqual(fixture.execute()['reason'], 'owner-finished')
        receipt = fixture.receipt()
        self.assertTrue(receipt['observed'])
        result = receipt['result']
        self.assertEqual(result['outcome'], 'owner-controls-ready')
        self.assertEqual(result['controlScope'], 'vr-virtual-input-neutral')
        self.assertTrue(result['automationInputPaused'])
        self.assertEqual(result['edition'], 'vr')
        retained = fixture.state['ownerSceneHandoff']
        self.assertEqual(result['receiptSha256'], digest(retained))
        witness = retained['neutralInput']
        self.assertTrue(witness['driver']['driverReceipt']['controlsNeutral'])
        self.assertFalse(witness['driver']['driverReceipt']['gameConsumptionProven'])
        self.assertEqual(witness['gameInput']['source'], 'physical_openvr')
        rows = (json.loads(line) for line in (fixture.directory / 'steps.jsonl').read_text(encoding='utf-8').splitlines())
        self.assertFalse(any(row['kind'] == 'driver' and row['action'] in ('publish', 'release') for row in rows))


class InstalledVROwnerSceneTests(unittest.TestCase):
    def setUp(self):
        self.scenes = InteractiveOwnerSceneTests()
        self.scenes.setUp()
        self.addCleanup(self.scenes.doCleanups)
        self.hardware = hardware_fixture.HardwareAdmissionTests()
        self.hardware.setUp()
        self.addCleanup(self.hardware.doCleanups)

        fixture = self.scenes
        hardware = self.hardware
        fixture.attempt_movement = False
        del fixture.settings['seMoveHold']
        fixture.game['path'] = str(hardware.game / 'SkyrimVR.exe')
        hardware.gate.ready()
        hardware.gate.dispatch(lambda _: {'started': True}, hardware.game)
        hardware.state['game'] = fixture.game
        hardware.identities[fixture.game['pid']] = fixture.game
        hardware.scene['scenePid'] = fixture.game['pid']
        hardware.gate.confirm_game(fixture.game, time.monotonic() + 5)
        hardware.scene_inventory.reset_mock()

        fixture.state['configuration'].update(hardware.state['configuration'], game_edition='vr')
        fixture.state.update({key: copy.deepcopy(hardware.state[key]) for key in
                              ('preflight', 'vrSkseDispatch', 'vrHardwareGameOpenVR')})
        fixture.state.update(driverBackend='hardware', inputBackend='devbench')
        self.enterContext(patch.object(interactive.native, 'identity', side_effect=hardware.native.identity))
        endpoint = fixture.endpoint

        def observe_only(port, route, args=None, timeout=None):
            self.assertNotIn(route, ('api/tool/input', 'api/tool/driver'))
            return endpoint(port, route, args, timeout)

        fixture.endpoint = observe_only

    def test_physical_handoff_and_png_share_the_installed_scene_without_synthetic_input(self):
        fixture = self.scenes
        self.assertEqual(fixture.execute()['reason'], 'owner-finished')
        result = fixture.status('handoff')['result']
        self.assertEqual(result['controlScope'], owner_scene.HARDWARE_SCOPE)
        self.assertTrue(result['automationInputPaused'])
        self.assertEqual(result['edition'], 'vr')
        original = fixture.state['ownerSceneHandoff']
        self.assertEqual(result['receiptSha256'], digest(original))
        self.assertNotIn('neutralInput', original)
        self.assertEqual(original['hardwareScene']['deviceInput'], 'not-observed')
        self.assertEqual(original['hardwareScene']['scene'], self.hardware.scene)
        self.assertEqual(original['hardwareScene']['vrserver'], self.hardware.server)
        png_result = fixture.status('screenshot')['result']
        self.assertEqual(png_result['outcome'], 'original-png-verified')
        capture = fixture.state['ownerSceneCaptures'][png_result['actionId']]
        self.assertEqual(capture['hardwareSceneBefore'], original['hardwareScene'])
        self.assertEqual(capture['hardwareSceneAfter'], original['hardwareScene'])
        self.assertEqual(self.hardware.scene_inventory.call_count, 3)
        self.assertEqual(len(fixture.capture_requests), 1)
        self.assertNotIn('hardwareFrame', fixture.state)
        self.assertFalse(any(row['kind'] == 'driver' or row.get('tool') == 'input' for row in fixture.journal()))

    def test_foreign_scene_refuses_before_handoff(self):
        self.hardware.scene['scenePid'] += 1
        fixture = self.scenes
        with self.assertRaisesRegex(interactive.InteractiveError, 'lost the active Skyrim SteamVR scene'):
            fixture.execute()
        self.assertNotIn('ownerSceneHandoff', fixture.state)
        self.assertEqual(fixture.capture_requests, [])

    def test_admission_refuses_a_leftover_synthetic_frame(self):
        fixture = self.scenes
        fixture.state['hardwareFrame'] = {}
        with self.assertRaisesRegex(ValueError, 'without virtual input'):
            fixture.execute()
        self.hardware.scene_inventory.assert_not_called()

    def test_new_driver_mapping_refuses_before_handoff(self):
        fixture = self.scenes
        previous = self.hardware.driver_image
        self.hardware.driver_image = {**previous, 'mapping': {**previous['mapping'], 'base': '8192'}}
        with self.assertRaisesRegex(interactive.InteractiveError, 'driver mapping changed'):
            fixture.execute()
        self.hardware.scene_inventory.assert_not_called()
        self.assertNotIn('ownerSceneHandoff', fixture.state)

    def test_scene_loss_before_capture_does_not_dispatch(self):
        fixture = self.scenes
        scene = copy.deepcopy(self.hardware.scene)
        self.hardware.scene_inventory.side_effect = [scene, {**scene, 'headsetConnected': False}]
        self.assertEqual(fixture.execute()['reason'], 'owner-finished')
        self.assertEqual(fixture.capture_requests, [])
        action = fixture.links['screenshot']['actionId']
        self.assertEqual(fixture.state['ownerSceneCaptures'][action]['status'], 'unavailable-or-uncertain')
        self.assertFalse(fixture.status('screenshot')['observed'])

    def test_scene_loss_after_renderer_preserves_png_without_reporting_success_or_replaying(self):
        fixture = self.scenes
        scene = copy.deepcopy(self.hardware.scene)
        self.hardware.scene_inventory.side_effect = [scene, scene, {**scene, 'calibrationState': 200}]
        self.assertEqual(fixture.execute()['reason'], 'owner-finished')
        self.assertEqual(len(fixture.capture_requests), 1)
        action = fixture.links['screenshot']['actionId']
        capture = fixture.state['ownerSceneCaptures'][action]
        self.assertTrue(fixture.created_image.is_file())
        self.assertEqual(capture['status'], 'unavailable-or-uncertain')
        self.assertIn('window', capture)
        self.assertNotIn('hardwareSceneAfter', capture)
        self.assertFalse(fixture.status('screenshot')['observed'])

    def test_static_policy_admits_real_and_virtual_routes_and_preserves_virtual_only_move(self):
        config = self.scenes.state['configuration']
        scenario = {'cell': 'QASmoke', 'steps': []}
        editions.validate_scenario(config, scenario, *editions.input_route(config))
        with self.assertRaisesRegex(ValueError, 'requires owned installed SteamVR'):
            editions.validate_scenario(config, scenario, 'file', 'driver')
        with self.assertRaisesRegex(ValueError, 'requires owned installed SteamVR'):
            editions.validate_scenario(config, scenario, 'hardware', 'driver')
        virtual = {key: value for key, value in config.items() if key != 'vr_hardware'}
        editions.validate_scenario(virtual, scenario, *editions.input_route(virtual))
        config['interactive_session']['vrMoveHold'] = {}
        with self.assertRaisesRegex(ValueError, 'vrMoveHold requires.*virtual'):
            editions.validate_scenario(config, scenario, *editions.input_route(config))
