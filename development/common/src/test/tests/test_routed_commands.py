from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from skyrim_autotest.command_bus import BusError, CommandBus
from skyrim_autotest.command_bus_mcp import StdioBridge


class RoutedCommandsTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.database = root / 'commands.sqlite3'
        self.now = 1_000.0
        self.bus = CommandBus(self.database, claim_timeout=30, clock=lambda: self.now)
        self.inputs = 'input-20261202-100000-abcdef'
        self.actions = 'game-20261202-100000-abcdef'
        self.agent = {'provider': 'fixture', 'conversationId': 'thread-one', 'agentId': 'operator'}
        self.executor = {'provider': 'skyrim-autotest', 'conversationId': '20261202-100000-abcdef',
                         'agentId': 'owned-game-executor'}
        self.admission = {'binding': self.agent, 'textSourceId': 'operator.text', 'voiceSourceId': 'operator.voice'}
        self.scene = {'schemaVersion': 1, 'operation': 'tool', 'tool': 'inspect',
                      'args': {'kind': 'scene'}, 'timeoutSeconds': 5}
        self.readback = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': '0x00032AE7'}}
        self.bus.open_interactive_route(self.inputs, self.actions, self.executor, self.admission, maximum_seconds=60)

    def submit(self, event, text='Where is the player?', *, kind='text', source='operator.text'):
        return self.bus.submit(self.inputs, source, event, kind, text, expectedBinding=self.agent)

    def claim_input(self):
        command = self.bus.next(self.inputs, self.agent)['command']
        self.bus.delivered(self.inputs, command['id'], command['claimId'], self.agent)
        return command

    def route(self, source, action=None):
        return self.bus.route_action(self.inputs, source['id'], source['claimId'], self.agent,
                                     self.scene if action is None else action)

    def claim_action(self):
        command = self.bus.next(self.actions, self.executor)['command']
        self.bus.delivered(self.actions, command['id'], command['claimId'], self.executor)
        return command

    def complete_action(self, action, *, observed=True):
        return self.bus.complete(self.actions, action['id'], action['claimId'], self.executor, self.readback,
                                 observed_channel=self.bus.identity() if observed else None)

    def status(self, source):
        return self.bus.action_status(self.inputs, source['id'], self.agent)

    def reply(self, source):
        return self.bus.reply_action(self.inputs, source['id'], source['claimId'], self.agent,
                                     'response', 'The player is in QASmoke.')

    def test_both_directions_reject_wrong_owner_and_commit_expiry_without_reclaim(self):
        self.submit('text.delivery')
        command = self.claim_input()
        self.bus.speech(self.inputs, self.agent, 'speech.delivery', 'Answer')
        item = self.bus.outbox_next(self.inputs, 'speech', 'listener')['item']
        self.bus.outbox_delivered(self.inputs, item['id'], item['claimId'], 'listener')
        lanes = [(command, self.agent, self.executor, self.bus.renew, self.bus.complete),
                 (item, 'listener', 'stranger', self.bus.outbox_renew, self.bus.outbox_complete)]
        self.now += 3
        for row, owner, foreign, renew, complete in lanes:
            args = self.inputs, row['id'], row['claimId']
            with self.assertRaises(BusError):
                complete(*args, foreign)
            self.assertEqual(renew(*args, owner)['claimUntil'], self.now + 30)
        self.now += 30
        for row, owner, _, renew, complete in lanes:
            with self.assertRaisesRegex(BusError, 'Expired'):
                renew(self.inputs, row['id'], row['claimId'], owner)
            with self.assertRaises(BusError):
                complete(self.inputs, row['id'], row['claimId'], owner)
        restarted = CommandBus(self.database, clock=lambda: self.now, initialize=False)
        self.assertEqual(restarted.next(self.inputs, self.agent)['blocked']['state'], 'uncertain')
        self.assertEqual(restarted.outbox_next(self.inputs, 'speech', 'listener')['blocked']['state'], 'uncertain')
        with self.assertRaises(BusError):
            restarted.reconcile(self.inputs, command['id'], None, 'not_delivered', 'Missing binding')
        with self.assertRaises(BusError):
            restarted.outbox_reconcile(self.inputs, item['id'], 'not_delivered', 'Consumer cannot retry',
                                        claimId=item['claimId'], consumerId='listener')
        restarted.reconcile(self.inputs, command['id'], self.agent, 'not_delivered', 'Verified absent')
        restarted.outbox_reconcile(self.inputs, item['id'], 'not_delivered', 'Verified absent')
        self.assertNotEqual(restarted.next(self.inputs, self.agent)['command']['claimId'], command['claimId'])
        self.assertNotEqual(restarted.outbox_next(self.inputs, 'speech', 'listener')['item']['claimId'], item['claimId'])

    def test_human_ingress_remains_durable_while_agent_and_executor_are_busy(self):
        self.submit('text.one')
        first = self.claim_input()
        route = self.route(first)
        first_action = self.claim_action()
        self.assertEqual(first_action['id'], route['actionId'])

        reopened = CommandBus(self.database, claim_timeout=30, clock=lambda: self.now)
        second = reopened.submit(self.inputs, 'operator.text', 'text.two', 'text', 'Read the position',
                                 expectedBinding=self.agent)['command']
        voiced = reopened.submit(self.inputs, 'operator.voice', 'voice.one', 'asr.final', 'Где игрок?',
                                 expectedBinding=self.agent)['command']
        self.assertEqual(reopened.status(self.inputs)['commands'], {'delivered': 1, 'received': 2})
        self.assertEqual(reopened.status(self.actions)['commands'], {'delivered': 1})
        self.assertEqual(reopened.next(self.inputs, self.agent),
                         {'command': None, 'blocked': {'id': first['id'], 'state': 'delivered'}})

        self.complete_action(first_action)
        self.bus.complete(self.inputs, first['id'], first['claimId'], self.agent)
        second_live = self.claim_input()
        self.assertEqual(second_live['id'], second['id'])
        self.assertFalse(self.route(second_live)['duplicate'])
        self.complete_action(self.claim_action())
        self.bus.complete(self.inputs, second_live['id'], second_live['claimId'], self.agent)
        final = self.claim_input()
        self.assertEqual((final['id'], final['kind'], final['text']), (voiced['id'], 'asr.final', 'Где игрок?'))
        self.assertFalse(self.route(final)['duplicate'])

    def test_unadmitted_or_invalid_movement_cannot_consume_the_source_link(self):
        self.submit('text.move')
        source = self.claim_input()
        motion = {'domain': 'se-gameplay', 'action': 'move-hold', 'direction': 'forward',
                  'durationSeconds': 2, 'locomotion': 'not-swimming', 'minimumTravelGameUnits': 10}
        movement = {**self.scene, 'tool': 'platform', 'timeoutSeconds': 20,
                    'args': {'operation': 'input.perform', 'request': motion}}
        with self.assertRaisesRegex(BusError, 'not admitted'):
            self.route(source, movement)
        with self.assertRaisesRegex(BusError, 'reserve 18 seconds'):
            self.route(source, {**movement, 'timeoutSeconds': 19})
        with self.assertRaisesRegex(BusError, 'one bounded'):
            self.route(source, {**movement, 'args': {**movement['args'], 'request': dict(motion, actionId='forged')}})
        self.assertFalse(self.route(source)['duplicate'])

    def test_handoff_and_capture_are_explicit_permissions_and_mcp_actions(self):
        self.submit('text.owner')
        source = self.claim_input()
        takeover = {**self.scene, 'tool': 'platform', 'args': {'operation': 'control.handoff'}}
        screenshot = {**self.scene, 'tool': 'capture', 'args': {'kind': 'original-png'}}
        for action in takeover, screenshot:
            with self.assertRaisesRegex(BusError, 'not admitted'):
                self.route(source, action)
        self.assertFalse(self.route(source)['duplicate'])
        from skyrim_autotest.command_bus_mcp import tools_list

        command = next(tool for tool in tools_list() if tool['name'] == 'command_route_action')
        possibilities = command['inputSchema']['properties']['action']['oneOf']
        for args in (takeover['args'], screenshot['args']):
            self.assertTrue(any(item['properties']['args'].get('const') == args for item in possibilities))

    def test_new_bus_reads_the_old_se_permission_without_granting_vr(self):
        with closing(sqlite3.connect(self.database)) as con, con:
            con.execute('INSERT INTO interactive_se_move_routes VALUES(?)', (self.actions,))
        self.bus = CommandBus(self.database, claim_timeout=30, clock=lambda: self.now)
        self.submit('text.legacy-movement')
        source = self.claim_input()
        motion = {'domain': 'vr-gameplay', 'action': 'move-hold', 'direction': 'forward',
                  'durationSeconds': 1, 'minimumTravelGameUnits': 10}
        action = {**self.scene, 'tool': 'platform', 'timeoutSeconds': 25,
                  'args': {'operation': 'input.perform', 'request': motion}}
        with self.assertRaisesRegex(BusError, 'not admitted'):
            self.route(source, action)
        motion.update(domain='se-gameplay', durationSeconds=2, locomotion='not-swimming')
        self.assertFalse(self.route(source, action)['duplicate'])

    def test_exact_replay_is_idempotent_and_changed_input_or_action_is_refused(self):
        issued = self.submit('text.one')
        self.assertEqual(self.submit('text.one'), {**issued, 'duplicate': True})
        with self.assertRaisesRegex(BusError, 'different immutable content'):
            self.submit('text.one', 'Changed text')
        source = self.claim_input()
        first = self.route(source)
        self.assertEqual(self.route(source), {**first, 'duplicate': True})
        with self.assertRaisesRegex(BusError, 'different routed action'):
            self.route(source, {**self.scene, 'timeoutSeconds': 6})
        action = self.claim_action()
        provenance, deadline = self.bus.routed_source(self.actions, action['id'], action['claimId'], self.executor,
                                                      self.bus.identity())
        self.assertEqual(provenance, {'sessionId': self.inputs, 'commandId': source['id'], 'sourceId': 'operator.text',
                                      'sourceEventId': 'text.one', 'kind': 'text', 'digest': source['digest']})
        self.assertEqual(deadline, source['claimUntil'])
        with closing(sqlite3.connect(self.database)) as con, con:
            con.execute('UPDATE commands SET text=? WHERE id=?', ('Changed retained text', source['id']))
        with self.assertRaisesRegex(BusError, 'lost its original input'):
            self.bus.routed_source(self.actions, action['id'], action['claimId'], self.executor, self.bus.identity())
        with self.assertRaisesRegex(BusError, 'lost its original input'):
            self.complete_action(action)
        self.assertFalse(self.status(source)['observed'])

    def test_new_player_events_refuse_closed_or_expired_routes_without_losing_original_receipt(self):
        original = self.submit('text.original')
        self.now = 1060.0
        with self.assertRaisesRegex(BusError, 'closed or expired'):
            self.submit('text.at-deadline')
        self.assertEqual(self.submit('text.original'), {**original, 'duplicate': True})

        self.now = 1010.0
        self.bus.close_interactive_route(self.actions, self.executor, self.bus.identity())
        with self.assertRaisesRegex(BusError, 'closed or expired'):
            self.submit('voice.after-close', kind='asr.final', source='operator.voice')
        self.assertEqual(self.submit('text.original'), {**original, 'duplicate': True})
        with self.assertRaisesRegex(BusError, 'different immutable content'):
            self.submit('text.original', 'Modified event')
        self.assertEqual(self.bus.status(self.inputs)['commands'], {'received': 1})

    def test_agent_can_discover_and_call_route_action_over_stdio(self):
        bridge = StdioBridge(self.bus)

        def call(method, params):
            return bridge.handle({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params})['result']

        call('initialize', {'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {}})
        tools = {tool['name']: tool for tool in call('tools/list', {})['tools']}
        self.assertEqual(tools['command_route_action']['inputSchema']['properties']['action']['type'], 'object')
        self.submit('text.mcp')
        source = self.claim_input()
        arguments = {'sessionId': self.inputs, 'commandId': source['id'], 'claimId': source['claimId'],
                     'binding': self.agent, 'action': self.scene}
        value = call('tools/call', {'name': 'command_route_action', 'arguments': arguments})
        receipt = json.loads(value['content'][0]['text'])
        self.assertEqual(self.claim_action()['id'], receipt['actionId'])
        for name in ('command_action_status', 'command_reply_action'):
            self.assertIn(name, tools)

    def test_frozen_bindings_and_foreign_action_sessions_cannot_use_an_owned_link(self):
        for session, binding in ((self.inputs, self.agent), (self.actions, self.executor)):
            with self.subTest(session=session), self.assertRaisesRegex(BusError, 'owned interactive route'):
                self.bus.bind(session, {**binding, 'conversationId': 'foreign-thread'})
        self.submit('text.one')
        source = self.claim_input()
        self.route(source)
        action = self.claim_action()
        self.bus.create_session('game-foreign')
        self.bus.bind('game-foreign', self.executor)
        with self.assertRaisesRegex(BusError, 'does not exist in this session'):
            self.bus.routed_source('game-foreign', action['id'], action['claimId'], self.executor, self.bus.identity())
        with self.assertRaisesRegex(BusError, 'channel changed'):
            self.bus.routed_source(self.actions, action['id'], action['claimId'], self.executor,
                                   {**self.bus.identity(), 'channelId': '0' * 32})

    def test_unlinked_machine_request_and_input_from_wrong_source_cannot_prove_observation(self):
        self.submit('foreign.one', kind='asr.final', source='operator.text')
        source = self.claim_input()
        with self.assertRaisesRegex(BusError, 'from the admitted source'):
            self.route(source)
        self.bus.submit(self.actions, 'operator.actions', 'unlinked.one', 'text', json.dumps(self.scene))
        action = self.claim_action()
        with self.assertRaisesRegex(BusError, 'no active owned input route'):
            self.bus.routed_source(self.actions, action['id'], action['claimId'], self.executor, self.bus.identity())
        with self.assertRaisesRegex(BusError, 'no active owned input route'):
            self.complete_action(action)

    def test_late_completion_cannot_observe_after_original_input_claim_expires(self):
        self.submit('text.one')
        source = self.claim_input()
        self.route(source)
        self.now += 10
        action = self.claim_action()
        self.now += 21
        with self.assertRaisesRegex(BusError, 'Expired command claim'):
            self.complete_action(action)
        self.assertEqual(self.bus.status(self.inputs)['commands'], {'uncertain': 1})
        self.assertEqual(self.status(source), {'actionId': action['id'], 'sessionId': self.actions, 'state': 'delivered',
                                               'observed': False, 'result': None, 'replies': []})

    def test_unobserved_completion_cannot_queue_a_linked_response(self):
        self.submit('text.one')
        source = self.claim_input()
        self.route(source)
        self.complete_action(self.claim_action(), observed=False)
        self.assertFalse(self.status(source)['observed'])
        with self.assertRaisesRegex(BusError, 'completed owned observation'):
            self.reply(source)
        self.assertIsNone(self.bus.outbox_next(self.inputs, 'response', 'fixture.outputs')['item'])

    def test_observation_and_exact_output_receipt_remain_separate(self):
        self.submit('text.one')
        source = self.claim_input()
        self.route(source)
        with self.assertRaisesRegex(BusError, 'completed owned observation'):
            self.reply(source)
        action = self.claim_action()
        self.complete_action(action)
        self.assertTrue(self.status(source)['observed'])
        self.assertEqual(self.status(source)['result'], self.readback)
        self.assertEqual(self.status(source)['replies'], [])
        with self.assertRaisesRegex(BusError, 'reserved linked replies'):
            self.bus.respond(self.inputs, source['id'], source['claimId'], self.agent,
                             'action-reply.' + action['id'], 'An unauthorized linked result')

        reply = self.reply(source)
        self.assertEqual(self.reply(source), {**reply, 'duplicate': True})
        item = self.bus.outbox_next(self.inputs, 'response', 'fixture.outputs')['item']
        self.assertEqual((item['id'], item['commandId'], item['binding']), (reply['item']['id'], source['id'], self.agent))
        args = (self.inputs, item['id'], item['claimId'], 'fixture.outputs')
        self.bus.outbox_delivered(*args)
        expected = {'outboxId': item['id'], 'commandId': source['id'], 'binding': self.agent,
                    'receiptRef': 'fixture-app-message-17'}
        for invalid in ({}, {**expected, 'outboxId': action['id']}, {**expected, 'commandId': action['id']},
                        {**expected, 'binding': self.executor}, {**expected, 'receiptRef': ''}):
            with self.subTest(receipt=invalid), self.assertRaisesRegex(BusError, 'exact output provider receipt'):
                self.bus.outbox_complete(*args, invalid)
        self.assertEqual(self.status(source)['replies'], [{'outboxId': item['id'], 'channel': 'response',
                                                            'state': 'delivered', 'receipt': None}])
        self.assertFalse(self.bus.outbox_complete(*args, expected)['duplicate'])
        self.assertTrue(self.bus.outbox_complete(*args, expected)['duplicate'])
        self.assertEqual(self.status(source)['replies'], [{'outboxId': item['id'], 'channel': 'response',
                                                            'state': 'completed', 'receipt': expected}])
