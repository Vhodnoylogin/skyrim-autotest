"""Replay paired VR movement through the real driver protocol and owned-world guards."""

import copy
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import hardware, inspect_extension, interactive, mobility_probe, platform, runner, vr_control
from skyrim_autotest.command_bus import BusError, CommandBus
from skyrim_autotest.restart_budget import digest
from pex_samples import file_reply, native_script
from test_qualification_vr import CELL, GAME, IMAGE, INPUT, OWNER, REGISTRY, SERVER, WORLD, native_sample


RUN = '20261124-000000-facade'
DEV_BENCH = {**IMAGE, 'path': r'D:\Synthetic\DevBench.dll', 'sha256': 'a' * 64}
DIRECT_MOVEMENT = 'bDirectMovementWithWands:VRInput'
QUICK_TELEPORT = 'bEnableTouchpadQuickTeleport:VRInput'


class InteractiveVRMotionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        runtime = root / 'runtime'
        self.directory = runtime / 'runs' / RUN
        self.directory.mkdir(parents=True)
        channel = root / 'channel.json'
        database = root / 'commands.sqlite3'
        channel.write_text(json.dumps({'schemaVersion': 1, 'database': str(database),
                                      'tokenFile': str(root / 'token')}), encoding='utf-8')
        self.bus = CommandBus(database)
        self.source_session = 'player-' + RUN
        self.agent = {'provider': 'codex', 'conversationId': 'owner-chat', 'agentId': 'agent'}
        self.settings = {'channelConfig': str(channel), 'maximumSeconds': 40,
                         'allowedTools': ['inspect', 'platform'], 'sourceId': 'operator.actions',
                         'vrMoveHold': {'role': 'left', 'devbenchSha256': DEV_BENCH['sha256'],
                                        'observerSha256': IMAGE['sha256']},
                         'agentInput': {'binding': self.agent, 'textSourceId': 'player.text',
                                        'voiceSourceId': 'player.voice'}}
        self.scene = {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan', 'formId': CELL}}
        self.owner = {'pid': 39, 'birth': 99, 'path': str(root / 'python.exe')}
        self.state = {'id': RUN, 'game': GAME, 'runner': self.owner, 'port': WORLD['port'],
                      'devbenchVersion': '1.44.0',
                      'devbenchFeatures': dict(game=GAME, port=WORLD['port'], scriptFiles=True),
                      'owned': [{'role': 'game', 'identity': GAME}, {'role': 'vr', 'identity': SERVER}],
                      'ownedWorldGeneration': 1, 'testProfile': 'owned-vr',
                      'initialWorldTransition': {'afterGame': GAME, 'worldGeneration': 1, 'scene': self.scene,
                                                 'completed': True, 'cursor': 2},
                      'gameplayBootstrap': {'completed': True}, 'inputBackend': 'driver', 'driverBackend': 'file',
                      'driverManifest': {'dllSha256': 'c' * 64}, 'hardwareOwner': OWNER,
                      'hardwareFrame': hardware.neutral(),
                      'configuration': {'runtime': str(runtime), 'game_edition': 'vr',
                                        'interactive_session': self.settings}}
        self.session = runner.Session.__new__(runner.Session)
        self.session.dir, self.session.state = self.directory, self.state
        self.session.lock, self.session.heartbeat_failed = threading.RLock(), threading.Event()
        self.session.heartbeat_thread_id = self.session.heartbeat_error = None
        self.session.observe_game_exit = Mock()
        self.original_log = self.session.log
        self.session.log = self.log
        self.action = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'platform', 'timeoutSeconds': 25,
                       'args': {'operation': 'input.perform', 'request': {
                           'domain': 'vr-gameplay', 'action': 'move-hold', 'direction': 'forward',
                           'durationSeconds': 1, 'minimumTravelGameUnits': 10}}}
        self.frame_path = root / 'driver' / 'frame.txt'
        self.real_publish = hardware.publish
        self.now = time.monotonic()
        self.time = SimpleNamespace(time=time.time, monotonic=lambda: self.now,
                                    monotonic_ns=lambda: round(self.now * 1_000_000_000), sleep=self.advance)
        self.source = self.link = self.active_since = None
        self.sample_sequence, self.neutral_position = 0, 0.
        self.device_moves, self.lose_focus = True, False
        self.accepted_during_hold = False

    def advance(self, seconds):
        self.now += seconds

    def tick_ms(self):
        return round(self.now * 1000)

    def log(self, kind, **values):
        self.original_log(kind, **values)
        if kind == 'interactive-ready':
            self.bus.submit(self.source_session, 'player.text', 'move-vr', 'text', 'Take a step forward')
            self.source = self.bus.next(self.source_session, self.agent)['command']
            self.bus.delivered(self.source_session, self.source['id'], self.source['claimId'], self.agent)
            self.link = self.bus.route_action(self.source_session, self.source['id'],
                                              self.source['claimId'], self.agent, self.action)
        if kind == 'interactive-observation-completed':
            self.bus.complete(self.source_session, self.source['id'], self.source['claimId'], self.agent)
            interactive.request_owner_finish(self.directory)

    def movement_position(self):
        if self.device_moves and self.active_since is not None:
            return (self.now - self.active_since) * 40
        return self.neutral_position

    def model_driver(self, frame, *, hold_until_tick_ms=None):
        publication = self.real_publish(frame, hold_until_tick_ms=hold_until_tick_ms)
        ack = ('SKYRIM_AUTOTEST_ACK', 2, f"{SERVER['pid']}-{SERVER['birth']}", OWNER,
               publication['sequence'], publication['command'], self.tick_ms(), publication['expiresTickMs'],
               7, 0, 0)
        self.frame_path.with_name('ack.txt').write_text(' '.join(map(str, ack)), encoding='ascii')
        if hardware.active(frame):
            if self.active_since is None:
                self.active_since = self.now
            if not self.accepted_during_hold:
                self.bus.submit(self.source_session, 'player.text', 'while-vr-held', 'text', 'What room is this?')
                self.assertEqual(self.bus.status(self.source_session)['commands'], {'delivered': 1, 'received': 1})
                self.accepted_during_hold = True
        else:
            self.neutral_position = self.movement_position()
            self.active_since = None
        return publication

    def focus(self, ident, *, activate=False, timeout=3):
        self.assertEqual(ident, GAME)
        self.assertFalse(activate)
        focused = self.active_since is None or not self.lose_focus
        return {'focused': focused, 'requested': False, 'foreground': {'pid': GAME['pid'] if focused else 1234}}

    def endpoint(self, port, route, args=None, timeout=None):
        self.assertEqual(port, WORLD['port'])
        self.advance(.004)
        if route == 'api/health':
            return {'pid': GAME['pid']}
        if route == 'api/events?since=2':
            return {'headSeq': 2, 'events': []}
        if route == 'api/tool/inspect':
            if args == {'kind': 'scene'}:
                return self.scene
            if args == {'kind': 'extensions'}:
                return REGISTRY
            if args.get('kind') == 'world_observer':
                self.assertEqual(args['refs'], ['0x00000014'])
                self.sample_sequence += 1
                return native_sample(self.sample_sequence, [self.movement_position(), 1., 4.])
        if route == 'api/tool/menu':
            return {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}
        if route == 'api/tool/input':
            self.assertEqual(args, INPUT)
            frame = copy.deepcopy(self.state['hardwareFrame'])
            for role in ('hmd', 'left', 'right'):
                frame[role]['valid'] = True
            return {'source': 'physical_openvr', 'frame': frame}
        if route == 'api/tool/files':
            self.assertEqual(args, dict(action='read', root='data', path='Scripts/Utility.pex', encoding='base64'))
            return file_reply('Utility', native_script('Utility', 'GetINIBool', 'bool', ['string']))
        if route == 'api/tool/papyrus':
            script = args['script']
            function = {'Game': 'IsMovementControlsEnabled', 'Utility': 'GetINIBool'}[script]
            if args['action'] == 'describe':
                self.assertEqual(script, 'Game')
                return {'name': script, 'globalFunctions': [{'name': function, 'native': True,
                         'params': [], 'returnType': 'bool'}]}
            self.assertEqual(args['action'], 'call')
            self.assertEqual(args['function'], function)
            value = (args['args'] == [] if script == 'Game'
                     else {DIRECT_MOVEMENT: True, QUICK_TELEPORT: False}[args['args'][0]])
            return {'called': True, 'returnedType': 'bool', 'returned': value}
        raise AssertionError((route, args))

    def execute(self):
        from skyrim_autotest import vr_motion

        def mapped_module(_backend, game, pin):
            self.assertEqual(game, GAME)
            module = {'devbench.dll': DEV_BENCH, 'skyrimworldobserver.dll': IMAGE}[pin['basename'].casefold()]
            self.assertEqual(pin['sha256'], module['sha256'])
            return module

        with (patch.object(runner.native, 'alive', side_effect=lambda identity: identity in (GAME, SERVER, self.owner)),
              patch.object(runner.native, 'identity', side_effect=lambda pid: SERVER if pid == SERVER['pid'] else None),
              patch.object(runner.native, 'focus_owned', side_effect=self.focus),
              patch.object(inspect_extension, '_module', side_effect=mapped_module),
              patch.object(interactive, 'time', self.time), patch.object(platform, 'time', self.time),
              patch('skyrim_autotest.platform_client.time', self.time), patch.object(runner.transport, 'time', self.time),
              patch.object(runner, 'time', self.time), patch.object(vr_control, 'time', self.time),
              patch.object(mobility_probe, 'time', self.time), patch.object(vr_motion, 'time', self.time),
              patch.object(hardware, 'PATH', self.frame_path), patch.object(hardware, '_SEQUENCES', {}),
              patch.object(hardware, 'tick_ms', self.tick_ms), patch.object(hardware, 'publish', self.model_driver),
              patch.object(runner.transport, 'request', side_effect=self.endpoint)):
            self.session.publish_hardware(self.state['hardwareFrame'], new_command=True)
            return interactive.run(self.session, self.settings)

    def receipt(self):
        return self.bus.action_status(self.source_session, self.source['id'], self.agent)

    def check_neutral(self):
        rows = [json.loads(line) for line in (self.directory / 'steps.jsonl').read_text(encoding='utf-8').splitlines()]
        active, = [row for row in rows if row.get('kind') == 'driver' and row.get('action') == 'publish'
                   and hardware.active(row['frame'])]
        neutral, = [row for row in rows if row.get('kind') == 'driver' and row.get('action') == 'release']
        self.assertLess(rows.index(active), rows.index(neutral))
        self.assertTrue(all(row['interactiveActionId'] == self.link['actionId'] for row in (active, neutral)))
        self.assertEqual(active['frame']['left']['controller'],
                         {'pressed': 1 << 32, 'touched': 1 << 32, 'axes': [[0, 1], [0, 0], [0, 0], [0, 0], [0, 0]]})
        self.assertEqual(active['frame']['right'], neutral['frame']['right'])
        self.assertEqual(active['frame']['hmd'], neutral['frame']['hmd'])
        for row in (active, neutral):
            self.assertTrue(row['result']['acknowledgedByDriver'])
            self.assertEqual(row['result']['driverInstance'], f"{SERVER['pid']}-{SERVER['birth']}")
            self.assertEqual(row['result']['publication']['owner'], OWNER)
        self.assertFalse(hardware.active(self.state['hardwareFrame']))
        self.assertTrue(self.accepted_during_hold)
        return rows

    def test_witnessed_openvr_displacement_and_neutral_complete_the_paired_action(self):
        self.assertEqual(self.execute()['reason'], 'owner-finished')
        receipt = self.receipt()
        self.assertEqual(receipt['state'], 'completed')
        self.assertTrue(receipt['observed'])
        movement = receipt['result']
        self.assertEqual(movement['outcome'], 'movement-observed')
        self.assertEqual(movement['inputBackend'], 'virtual-openvr-file')
        self.assertEqual(movement['movementActionId'], 'routed-' + self.link['actionId'])
        attempt = self.state['vrMotionAttempts'][movement['movementActionId']]
        self.assertEqual(attempt['status'], 'completed')
        self.assertEqual(attempt['world'], {**WORLD, 'runId': RUN})
        self.assertEqual(movement['receiptSha256'], digest(attempt))
        self.assertGreaterEqual(movement['horizontalDistanceGameUnits'], 10)
        self.assertTrue(movement['neutralObserved'])
        self.assertFalse(hardware.active(attempt['neutralGameInput']['frame']))
        rows = self.check_neutral()
        complete, = [row for row in rows if row['kind'] == 'interactive-observation-completed']
        self.assertEqual(complete['source']['digest'], self.source['digest'])

    def test_missing_script_transport_blocks_before_a_motion_pulse(self):
        self.state['devbenchFeatures']['scriptFiles'] = False
        with self.assertRaisesRegex(interactive.InteractiveError, 'files.read'):
            self.execute()
        self.assertFalse(self.accepted_during_hold)
        self.assertIsNone(self.active_since)
        self.assertFalse(hardware.active(self.state['hardwareFrame']))

    def test_driver_ack_with_no_displacement_never_publishes_success(self):
        self.device_moves = False
        with self.assertRaisesRegex(interactive.InteractiveError, 'No qualifying horizontal VR movement'):
            self.execute()
        attempt = self.check_unobserved()
        self.assertEqual(attempt['status'], 'released')
        self.assertEqual(attempt['horizontalDistanceGameUnits'], 0)

    def test_background_virtual_input_still_needs_displacement_and_neutral_release(self):
        self.state['configuration']['allow_background_physical_vr'] = True
        self.lose_focus = True
        self.assertEqual(self.execute()['reason'], 'owner-finished')
        self.assertTrue(self.receipt()['observed'])
        self.check_neutral()

    def test_focus_loss_neutralizes_without_replaying_the_pulse(self):
        self.lose_focus = True
        with self.assertRaisesRegex(interactive.InteractiveError, 'Owned VR foreground unavailable'):
            self.execute()
        attempt = self.check_unobserved()
        self.assertEqual(attempt['status'], 'uncertain')
        self.assertNotIn('heldSamples', attempt)

    def check_unobserved(self):
        rows = self.check_neutral()
        self.assertNotIn('interactive-observation-completed', {row['kind'] for row in rows})
        receipt = self.receipt()
        self.assertEqual(receipt['state'], 'uncertain')
        self.assertFalse(receipt['observed'])
        with self.assertRaises(BusError):
            self.bus.reply_action(self.source_session, self.source['id'], self.source['claimId'],
                                  self.agent, 'response', 'Movement succeeded')
        attempt, = self.state['vrMotionAttempts'].values()
        self.assertTrue(attempt['neutralDriver']['driverReceipt']['controlsNeutral'])
        return attempt
