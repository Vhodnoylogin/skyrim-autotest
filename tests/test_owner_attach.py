"""Read-only attach and explicit voice adapters against one owned command bus."""

from contextlib import closing, redirect_stderr, redirect_stdout
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import unittest
from unittest.mock import Mock, patch

import test_interactive_finish as hold_fixture
from test_asr_bridge import produce_listener_final
from test_owner_speech import OUTPUT, TERMINAL, VOICE
from skyrim_autotest import asr_bridge, cli, interactive, owner_attach, owner_speech
from skyrim_autotest.command_bus import BusError, CommandBus, load_config
from skyrim_autotest.command_bus_http import CommandHTTPServer
from skyrim_autotest.restart_budget import digest


TOKEN = 'temporary-local-test-token-' + '8' * 40
ACTIONS = ['inspect-scene', 'owner-handoff']


class OwnerAttachTests(unittest.TestCase):
    def setUp(self):
        self.fixture = hold_fixture.InteractiveFinishTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.bus = self.fixture.bus
        self.directory = self.fixture.directory
        self.channel = self.fixture.channel
        self.root = self.fixture.root
        self.state = self.fixture.state
        self.run_id = self.fixture.run_id
        self.executor = self.fixture.session_id
        self.executor_binding = self.fixture.binding
        self.player = 'player-' + self.run_id
        self.ingress = {'binding': {'provider': 'codex', 'conversationId': 'owner-fixture-chat', 'agentId': 'model'},
                        'textSourceId': 'player.text', 'voiceSourceId': 'player.voice'}
        self.fixture.settings.update(agentInput=copy.deepcopy(self.ingress), ownerScene={},
                                     allowedTools=['inspect', 'platform'])
        self.bus.open_interactive_route(self.player, self.executor, self.executor_binding, self.ingress,
                                        self.fixture.settings['maximumSeconds'], owner_actions=('owner-handoff',))
        config = load_config(self.channel)
        Path(config['tokenFile']).write_text(TOKEN + '\n', encoding='ascii')
        self.state['interactiveSession'] = {
            'sessionId': self.executor, 'binding': self.executor_binding, 'sourceId': 'operator.actions',
            'channelConfig': str(self.channel), 'channelIdentity': self.bus.identity(), 'ready': True,
            'channelConfigurationSha256': digest(config), 'maximumSeconds': self.fixture.settings['maximumSeconds'],
            'liveQualified': False, 'timeoutPolicy': 'stop',
            'agentInput': {**copy.deepcopy(self.ingress), 'sessionId': self.player, 'actions': ACTIONS.copy()},
        }
        self.fixture.save()
        self.enterContext(patch.object(interactive.native, 'alive', side_effect=self.fixture.alive))

    def database_write(self, sql, parameters=()):
        with closing(sqlite3.connect(self.bus.database)) as connection:
            connection.execute(sql, parameters)
            connection.commit()

    def route_expiry(self):
        with closing(sqlite3.connect(self.bus.database.as_uri() + '?mode=ro', uri=True)) as connection:
            return connection.execute('SELECT expires FROM interactive_routes WHERE input_session=?',
                                      (self.player,)).fetchone()[0]

    def start_receiver(self, bus=None):
        target = bus if bus is not None else self.bus
        server = CommandHTTPServer(('127.0.0.1', 0), target, TOKEN)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        thread.start()

        def close():
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.addCleanup(close)
        config = load_config(self.channel)
        config['port'] = server.server_port
        self.channel.write_text(json.dumps(config), encoding='utf-8')
        self.state['interactiveSession']['channelConfigurationSha256'] = digest(load_config(self.channel))
        self.fixture.save()
        return server

    def capture_command(self, command, arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = command(arguments)
        return code, json.loads(stdout.getvalue()), stderr.getvalue()

    def test_attach_reads_exact_live_pair_without_mutating_state_or_queue(self):
        self.state['deadline'] = time.time() + 7
        self.fixture.save()
        state_before = (self.directory / 'state.json').read_bytes()
        database_before = self.bus.database.read_bytes()
        before = self.bus.status(self.player)
        attached = owner_attach.describe(self.directory)
        self.assertEqual(attached, {
            'schemaVersion': 1, 'status': 'ready', 'runId': self.run_id, 'edition': 'se',
            'channelConfig': str(self.channel), 'channelIdentity': self.bus.identity(),
            'expiresAtUnixSeconds': min(self.state['deadline'], self.route_expiry()),
            'agentInput': {**self.ingress, 'sessionId': self.player, 'actions': ACTIONS},
            'http': {'host': '127.0.0.1', 'port': load_config(self.channel)['port'], 'verified': False},
        })
        self.assertNotIn(TOKEN, json.dumps(attached))
        self.assertEqual((self.directory / 'state.json').read_bytes(), state_before)
        self.assertEqual(self.bus.database.read_bytes(), database_before)
        self.assertEqual(self.bus.status(self.player), before)

    @unittest.skipUnless(os.name == 'nt', 'Interactive owner CLI is Windows-only')
    def test_public_cli_emits_only_descriptor_json(self):
        attached = owner_attach.describe(self.directory)
        code, emitted, errors = self.capture_command(cli.main, ['attach-interactive', '--run-directory', str(self.directory)])
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(emitted, attached)

    def test_executor_ready_state_is_attachable_until_owner_finish(self):
        running = hold_fixture.InteractiveFinishTests()
        self.addCleanup(running.doCleanups)
        running.setUp()
        descriptors = []

        def event(name, details):
            if name == 'interactive-ready':
                descriptor = owner_attach.describe(running.directory)
                self.assertEqual(descriptor['agentInput'], details['agentInput'])
                descriptors.append(descriptor)
                interactive.request_owner_finish(running.directory)

        session = running.routed_fixture(event)
        with patch.object(interactive.native, 'alive', side_effect=running.alive):
            result = interactive.run(session, running.settings)
            with self.assertRaises((ValueError, BusError)):
                owner_attach.describe(running.directory)
        self.assertEqual(result['reason'], 'owner-finished')
        self.assertEqual(len(descriptors), 1)
        self.assertEqual(descriptors[0]['agentInput']['actions'], ['inspect-scene'])

    def test_authenticates_loopback_database_and_refuses_foreign_listener(self):
        server = self.start_receiver()
        attached = owner_attach.describe(self.directory, check_http=True)
        self.assertEqual(attached['http'], {'host': '127.0.0.1', 'port': server.server_port, 'verified': True})
        foreign = CommandBus(self.root / 'foreign.sqlite3')
        foreign.open_interactive_route(self.player, self.executor, self.executor_binding, self.ingress, 30,
                                       owner_actions=('owner-handoff',))
        server.bus = foreign
        with self.assertRaises((ValueError, BusError)):
            owner_attach.describe(self.directory, check_http=True)
        self.assertEqual(foreign.status(self.player)['commands'], {})
        self.assertEqual(self.bus.status(self.player)['commands'], {})

    def test_attach_refuses_route_closed_during_authenticated_identity_read(self):
        self.start_receiver()
        identity = self.bus.identity()

        def close_route_and_identify():
            self.bus.close_interactive_route(self.executor, self.executor_binding, identity)
            return identity

        with (patch.object(self.bus, 'identity', side_effect=close_route_and_identify) as listener,
              self.assertRaises((ValueError, BusError))):
            owner_attach.describe(self.directory, check_http=True)
        listener.assert_called_once()
        self.assertEqual(self.route_expiry(), 0)

    def test_refuses_expired_closed_or_inconsistent_database_routes(self):
        self.database_write('UPDATE interactive_action_permissions SET action_kind=? WHERE action_session=?',
                            ('capture-original-png', self.executor))
        with self.assertRaises((ValueError, BusError)):
            owner_attach.describe(self.directory)
        self.database_write('UPDATE interactive_action_permissions SET action_kind=? WHERE action_session=?',
                            ('owner-handoff', self.executor))
        self.database_write('UPDATE interactive_routes SET expires=? WHERE input_session=?',
                            (time.time() - 1, self.player))
        with self.assertRaises((ValueError, BusError)):
            owner_attach.describe(self.directory)
        self.bus.close_interactive_route(self.executor, self.executor_binding, self.bus.identity())
        with self.assertRaises((ValueError, BusError)):
            owner_attach.describe(self.directory)
        self.assertEqual(self.bus.status(self.player)['commands'], {})

    def test_refuses_replaced_channel_or_foreign_live_process(self):
        original = self.channel.read_bytes()
        self.state['owned'][0]['identity'] = dict(self.fixture.game, birth=self.fixture.game['birth'] + 1)
        self.fixture.save()
        with self.assertRaises((ValueError, BusError)):
            owner_attach.describe(self.directory)
        self.state['owned'][0]['identity'] = self.fixture.game
        self.fixture.save()
        config = load_config(self.channel)
        other = self.root / 'missing.sqlite3'
        config['database'] = str(other)
        self.channel.write_text(json.dumps(config), encoding='utf-8')
        with self.assertRaises((ValueError, BusError)):
            owner_attach.describe(self.directory)
        self.state['interactiveSession']['channelConfigurationSha256'] = digest(load_config(self.channel))
        self.fixture.save()
        with self.assertRaises((ValueError, BusError)):
            owner_attach.describe(self.directory)
        self.assertFalse(other.exists())
        self.channel.write_bytes(original)

    def test_asr_directory_mode_forwards_only_fresh_explicitly_selected_records(self):
        self.start_receiver()
        first = self.root / 'source-one'
        second = self.root / 'source-two'
        first.mkdir()
        second.mkdir()
        old = json.loads(produce_listener_final(first, 'Старая фраза').read_bytes())
        fresh = json.loads(produce_listener_final(second, 'Где сейчас игрок?').read_bytes())
        fresh['seq'] = 2
        source = self.root / 'source.jsonl'
        source.write_text('\n'.join((json.dumps(old), json.dumps(fresh))) + '\n', encoding='utf-8')
        original = source.read_bytes()
        cursor = self.root / 'cursor.json'
        arguments = ['--run-directory', str(self.directory), '--source', str(source), '--state', str(cursor), '--once']
        with patch.object(self.bus, 'submit', wraps=self.bus.submit) as submit:
            code, result, errors = self.capture_command(asr_bridge.main, [*arguments, '--after', '1'])
            self.assertEqual((code, errors), (0, ''))
            self.assertEqual((result['forwarded'], result['cursor']), (1, 2))
            submit.assert_called_once()
            self.assertEqual(submit.call_args.kwargs['expectedChannel'], self.bus.identity())
            self.assertEqual(submit.call_args.kwargs['expectedBinding'], self.ingress['binding'])
            code, repeated, _ = self.capture_command(asr_bridge.main, arguments)
            self.assertEqual(code, 0)
            self.assertEqual((repeated['forwarded'], repeated['cursor']), (0, 2))
            self.assertEqual(submit.call_count, 1)
        queued = self.bus.next(self.player, self.ingress['binding'])['command']
        self.assertEqual(queued['text'], 'Где сейчас игрок?')
        self.assertEqual(queued['kind'], 'asr.final')
        self.assertEqual(queued['sourceId'], self.ingress['voiceSourceId'])
        self.assertEqual(source.read_bytes(), original)

    def test_asr_refuses_receiver_retarget_after_bound_status_without_advancing(self):
        receiver = self.start_receiver()
        foreign = CommandBus(self.root / 'foreign.sqlite3')
        foreign.open_interactive_route(self.player, self.executor, self.executor_binding, self.ingress, 30,
                                       owner_actions=('owner-handoff',))
        status = self.bus.status

        def retarget_after_status(session_id=None):
            result = status(session_id)
            receiver.bus = foreign
            return result

        source = produce_listener_final(self.root, 'Новая фраза для исходного сеанса')
        cursor = self.root / 'cursor.json'
        with patch.object(self.bus, 'status', side_effect=retarget_after_status):
            code, result, _ = self.capture_command(asr_bridge.main, [
                '--run-directory', str(self.directory), '--source', str(source), '--state', str(cursor),
                '--after', '0', '--once',
            ])
        self.assertEqual(code, 2)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(json.loads(cursor.read_bytes())['cursor'], 0)
        self.assertEqual(self.bus.status(self.player)['commands'], {})
        self.assertEqual(foreign.status(self.player)['commands'], {})

    def queue_speech(self):
        binding = self.ingress['binding']
        self.bus.submit(self.player, self.ingress['textSourceId'], 'speak-answer', 'text', 'Where is the player?')
        source = self.bus.next(self.player, binding)['command']
        self.bus.delivered(self.player, source['id'], source['claimId'], binding)
        self.bus.route_action(self.player, source['id'], source['claimId'], binding, {
            'schemaVersion': 1, 'operation': 'tool', 'tool': 'inspect', 'args': {'kind': 'scene'}, 'timeoutSeconds': 5,
        })
        action = self.bus.next(self.executor, self.executor_binding)['command']
        self.bus.delivered(self.executor, action['id'], action['claimId'], self.executor_binding)
        self.bus.complete(self.executor, action['id'], action['claimId'], self.executor_binding,
                          {'outcome': 'scene-observed', 'scene': {'playerLoaded': True}},
                          observed_channel=self.bus.identity())
        self.bus.reply_action(self.player, source['id'], source['claimId'], binding, 'speech', 'Игрок в тестовой сцене.')
        return source['id']

    @unittest.skipUnless(os.name == 'nt', 'The SAPI delivery entrypoint is Windows-only')
    def test_speech_directory_mode_uses_exact_binding_and_explicit_devices(self):
        command_id = self.queue_speech()
        receipts = self.root / 'receipts'
        arguments = ['deliver', '--run-directory', str(self.directory), '--receipt-directory', str(receipts),
                     '--output-token', OUTPUT, '--voice-token', VOICE]
        speak = Mock(return_value=TERMINAL.copy())
        with patch.object(owner_speech, 'speak_windows', speak):
            code, result, errors = self.capture_command(owner_speech.main, arguments)
        self.assertEqual((code, errors), (0, ''))
        self.assertEqual(result['status'], 'played')
        self.assertEqual(speak.call_count, 1)
        self.assertEqual(speak.call_args.args[:3], ('Игрок в тестовой сцене.', OUTPUT, VOICE))
        reply, = self.bus.action_status(self.player, command_id, self.ingress['binding'])['replies']
        self.assertEqual(reply['state'], 'completed')
        self.assertEqual(reply['receipt']['receiptRef'], result['receiptRef'])

    @unittest.skipUnless(os.name == 'nt', 'The SAPI delivery entrypoint is Windows-only')
    def test_speech_directory_mode_refuses_closed_route_before_claim_or_playback(self):
        command_id = self.queue_speech()
        self.bus.close_interactive_route(self.executor, self.executor_binding, self.bus.identity())
        receipts = self.root / 'receipts'
        with patch.object(owner_speech, 'speak_windows') as speak:
            code, result, _ = self.capture_command(owner_speech.main, [
                'deliver', '--run-directory', str(self.directory), '--receipt-directory', str(receipts),
                '--output-token', OUTPUT, '--voice-token', VOICE,
            ])
        self.assertEqual(code, 2)
        self.assertEqual(result['status'], 'unavailable')
        speak.assert_not_called()
        reply, = self.bus.action_status(self.player, command_id, self.ingress['binding'])['replies']
        self.assertEqual(reply['state'], 'pending')


if __name__ == '__main__':
    unittest.main()
