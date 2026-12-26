"""Replay paired SE movement with owned actions, real evidence and modeled native state."""

import copy
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_extension, interactive, platform, runner, se_motion
from skyrim_autotest.command_bus import BusError, CommandBus
from test_qualification_se_motion import CONFIG, GAME, MODULES, MOVEMENT, RUN, WORLD
from test_qualification_se_motion import Session as NativeMotion


class InteractiveMotionTests(unittest.TestCase):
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
                         'seMoveHold': True,
                         'agentInput': {'binding': self.agent, 'textSourceId': 'player.text',
                                        'voiceSourceId': 'player.voice'}}
        self.device = NativeMotion(self.directory)
        clock = self.device.clock
        clock.now = time.monotonic()
        self.time = SimpleNamespace(time=time.time, monotonic=clock.monotonic,
                                    monotonic_ns=clock.monotonic_ns, sleep=self.advance)
        self.action = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'platform',
                       'args': copy.deepcopy(MOVEMENT['args']), 'timeoutSeconds': 25}
        del self.action['args']['request']['actionId']
        self.action['args']['request']['durationSeconds'] = 2
        self.device_moves = True
        self.owner = {'pid': 789, 'birth': 24680, 'path': str(root / 'python.exe')}
        self.state = {**self.device.state, 'runner': self.owner,
                      'owned': [{'role': 'game', 'identity': GAME}], 'testProfile': 'owned-se',
                      'gameplayBootstrap': {'completed': True},
                      'initialWorldTransition': {**self.device.state['initialWorldTransition'],
                                                 'completed': True, 'cursor': 2},
                      'configuration': {**copy.deepcopy(CONFIG), 'runtime': str(runtime),
                                        'interactive_session': self.settings}}
        self.session = runner.Session.__new__(runner.Session)
        self.session.state, self.session.dir, self.session.lock = self.state, self.directory, threading.RLock()
        self.session.heartbeat_failed, self.session.observe_game_exit = threading.Event(), Mock()
        self.session.save, self.session.phase, self.session.log = self.save, self.phase, self.log
        self.source, self.link = None, None
        self.accepted_during_hold = False

    def advance(self, seconds):
        self.device.clock.now += seconds

    def save(self):
        (self.directory / 'state.json').write_text(json.dumps(self.state), encoding='utf-8')

    def phase(self, name, seconds):
        self.state.update(phase=name, deadline=time.time() + seconds)
        self.save()

    def log(self, kind, **values):
        runner.Session.log(self.session, kind, **values)
        if kind == 'interactive-ready':
            self.bus.submit(self.source_session, 'player.text', 'move', 'text', 'Walk forward')
            self.source = self.bus.next(self.source_session, self.agent)['command']
            self.bus.delivered(self.source_session, self.source['id'], self.source['claimId'], self.agent)
            self.link = self.bus.route_action(self.source_session, self.source['id'],
                                              self.source['claimId'], self.agent, self.action)
        if kind == 'interactive-action-rejected':
            interactive.request_owner_finish(self.directory)
        if kind == 'interactive-observation-completed':
            self.bus.complete(self.source_session, self.source['id'], self.source['claimId'], self.agent)
            interactive.request_owner_finish(self.directory)

    def endpoint(self, port, route, args=None, timeout=None):
        self.assertEqual(port, WORLD['port'])
        self.advance(.002)
        if route == 'api/health':
            return {'pid': GAME['pid']}
        if route == 'api/events?since=2':
            return {'headSeq': 2, 'events': []}
        if route == 'api/tools':
            return {'tools': [{'name': 'input', 'inputSchema': {
                'properties': {'expectedGeneration': {'type': 'integer', 'minimum': 1}}}}]}
        if route == 'api/tool/input':
            return self.device.input(args)
        if route == 'api/tool/inspect':
            packet = self.device.inspect(args)
            if args.get('action') == 'snapshot':
                if not self.device_moves:
                    packet['player']['position'] = [0., 2., 3.]
                    packet['locomotion']['moving'] = False
                if self.device.lease and not self.accepted_during_hold:
                    self.bus.submit(self.source_session, 'player.text', 'while-held', 'text', 'Where am I')
                    self.assertEqual(self.bus.status(self.source_session)['commands'], {'delivered': 1, 'received': 1})
                    self.accepted_during_hold = True
            return packet
        if route == 'api/tool/menu':
            return {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}
        if route == 'api/tool/papyrus':
            # The qualification fixture emits real typed native envelopes.
            return self.device.tool('papyrus', args, timeout=timeout, deadline=None)
        raise AssertionError((route, args))

    def execute(self):
        def mapped_module(_backend, game, pin):
            self.assertEqual(game, GAME)
            module = MODULES['images'][pin['basename'].casefold()]
            self.assertEqual(module['sha256'], pin['sha256'])
            return module

        with (patch.object(interactive.native, 'alive', side_effect=lambda identity: identity in (GAME, self.owner)),
              patch.object(inspect_extension, '_module', side_effect=mapped_module),
              patch.object(interactive, 'time', self.time), patch.object(platform, 'time', self.time),
              patch('skyrim_autotest.platform_client.time', self.time), patch.object(runner.transport, 'time', self.time),
              patch.object(runner, 'time', self.time), patch.object(se_motion, 'time', self.time),
              patch.object(runner.transport, 'request', side_effect=self.endpoint)):
            return interactive.run(self.session, self.settings)

    def receipt(self):
        return self.bus.action_status(self.source_session, self.source['id'], self.agent)

    def journal(self):
        return [json.loads(line) for line in (self.directory / 'steps.jsonl').read_text(encoding='utf-8').splitlines()]

    def check_edges_and_release(self):
        rows = self.journal()
        action_id = self.link['actionId']
        edges = [row for row in rows if row.get('kind') == 'tool' and row.get('tool') == 'input'
                 and row['args']['action'] in ('down', 'up', 'releaseAll')]
        down, up = edges
        self.assertEqual([row['args']['action'] for row in edges], ['down', 'up'])
        self.assertTrue(all(row['interactiveActionId'] == action_id for row in edges))
        self.assertEqual(down['args']['owner'], up['args']['owner'])
        self.assertEqual(down['args']['key'], up['args']['key'])
        self.assertEqual(up['args']['expectedGeneration'], down['result']['generation'])
        self.assertIsNone(self.device.lease)
        self.assertNotIn('activeSemanticCommandId', self.state)
        attempt, = self.state['seMotionAttempts'].values()
        self.assertEqual(attempt['commandId'], action_id)
        self.assertTrue(attempt['keyboardNeutral'])
        self.assertTrue(self.accepted_during_hold)
        return rows, attempt

    def test_original_player_input_joins_observed_native_movement_after_release(self):
        result = self.execute()
        self.assertEqual(result['reason'], 'owner-finished')
        receipt = self.receipt()
        self.assertEqual(receipt['state'], 'completed')
        self.assertTrue(receipt['observed'])
        self.assertEqual(receipt['result']['outcome'], 'movement-observed')
        self.assertEqual(receipt['result']['actionId'], self.link['actionId'])
        self.assertEqual(receipt['result']['movementActionId'], 'routed-' + self.link['actionId'])
        rows, attempt = self.check_edges_and_release()
        self.assertEqual(attempt['status'], 'completed')
        self.assertGreaterEqual(attempt['movement']['distanceGameUnits'], 20)
        self.assertEqual(attempt['world'], WORLD)
        self.assertTrue(all(sample['moving'] is False for sample in attempt['settled']))
        completed, = [row for row in rows if row['kind'] == 'interactive-observation-completed']
        self.assertEqual(completed['actionId'], self.link['actionId'])
        self.assertEqual(completed['source']['digest'], self.source['digest'])

    def test_available_session_budget_must_cover_hold_and_reserve(self):
        self.settings['maximumSeconds'] = 19
        self.assertEqual(self.execute()['reason'], 'owner-finished')
        receipt = self.receipt()
        self.assertFalse(receipt['observed'])
        self.assertFalse(receipt['result']['executed'])
        self.assertIn('cannot contain the SE movement hold and its reserve', receipt['result']['reason'])
        self.assertNotIn('seMotionAttempts', self.state)
        self.assertFalse(any(row['kind'] == 'tool' for row in self.journal()))

    def test_scoped_release_can_succeed_without_an_observed_movement_or_reply(self):
        self.device_moves = False
        with self.assertRaisesRegex(interactive.InteractiveError, 'No qualifying horizontal movement'):
            self.execute()
        receipt = self.receipt()
        self.assertFalse(receipt['observed'])
        self.assertEqual(receipt['state'], 'uncertain')
        rows, attempt = self.check_edges_and_release()
        self.assertEqual(attempt['status'], 'released')
        self.assertNotIn('interactive-observation-completed', {row['kind'] for row in rows})
        with self.assertRaises(BusError):
            self.bus.reply_action(self.source_session, self.source['id'], self.source['claimId'],
                                  self.agent, 'response', 'Movement succeeded')
