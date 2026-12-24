"""Exercise routed owner playback with a real durable bus and a modeled SAPI result."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock

from skyrim_autotest import owner_speech
from skyrim_autotest.command_bus import BusError, CommandBus


OUTPUT = r'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\AudioOutput\Tokens\ModeledHeadset'
VOICE = r'HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices\Tokens\ModeledVoice'
SPEECH = 'Закрытый ответ о текущей сцене.'
TERMINAL = {
    'outputToken': OUTPUT, 'voiceToken': VOICE, 'streamNumber': 7,
    'lastStreamNumberQueued': 7, 'runningState': 1, 'lastHResult': 0, 'waitUntilDone': True,
}


class OwnerSpeechTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.directory = root / 'receipts'
        self.directory.mkdir()
        self.database = root / 'commands.sqlite3'
        self.now = 1000.0
        self.bus = CommandBus(self.database, claim_timeout=40, clock=lambda: self.now)
        self.input = 'player-owner-fixture'
        self.action = 'game-owner-fixture'
        self.binding = {'provider': 'fixture', 'conversationId': 'owner-fixture', 'agentId': 'operator'}
        self.executor = {'provider': 'skyrim-autotest', 'conversationId': 'owner-fixture',
                         'agentId': 'owned-game-executor'}
        self.bus.open_interactive_route(self.input, self.action, self.executor, {
            'binding': self.binding, 'textSourceId': 'owner.text', 'voiceSourceId': 'owner.voice',
        }, maximum_seconds=600)

    def claim(self, session, binding):
        command = self.bus.next(session, binding)['command']
        self.bus.delivered(session, command['id'], command['claimId'], binding)
        return command

    def queue_reply(self):
        self.bus.submit(self.input, 'owner.text', 'owner-scene', 'text', 'Где сейчас игрок?',
                        expectedBinding=self.binding)
        source = self.claim(self.input, self.binding)
        self.bus.route_action(self.input, source['id'], source['claimId'], self.binding, {
            'schemaVersion': 1, 'operation': 'tool', 'tool': 'inspect',
            'args': {'kind': 'scene'}, 'timeoutSeconds': 5,
        })
        action = self.claim(self.action, self.executor)
        self.bus.complete(self.action, action['id'], action['claimId'], self.executor, {
            'outcome': 'scene-observed', 'scene': {'playerLoaded': True, 'cell': {'editorId': 'QASmoke'}},
        }, observed_channel=self.bus.identity())
        item = self.bus.reply_action(self.input, source['id'], source['claimId'], self.binding, 'speech', SPEECH)
        return source, action, item['item']

    def play(self, speak, binding=None):
        return owner_speech.deliver(self.bus, self.input, self.binding if binding is None else binding,
                                    self.directory, OUTPUT, VOICE, speak=speak, clock=lambda: self.now)

    def reply(self, source):
        reply, = self.bus.action_status(self.input, source['id'], self.binding)['replies']
        return reply

    def test_only_terminal_playback_completes_the_exact_reply(self):
        source, action, item = self.queue_reply()
        intent = self.directory / (item['id'] + '.intent.json')
        artifact = self.directory / (item['id'] + '.receipt.json')

        def provider(text, output, voice, timeout):
            self.assertEqual((text, output, voice), (SPEECH, OUTPUT, VOICE))
            self.assertGreater(timeout, 0)
            self.assertLess(timeout, self.bus.claim_timeout)
            self.assertTrue(intent.is_file())
            self.assertFalse(artifact.exists())
            self.assertIn(self.reply(source)['state'], ('claimed', 'delivered'))
            return TERMINAL.copy()

        speak = Mock(side_effect=provider)
        result = self.play(speak)
        self.assertEqual(result['status'], 'played')
        speak.assert_called_once()
        raw = artifact.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        receipt = json.loads(raw)
        expected = {'outboxId': item['id'], 'commandId': source['id'], 'actionId': action['id'],
                    'inputSessionId': self.input, 'binding': self.binding, 'channelIdentity': self.bus.identity(),
                    'outboxDigest': item['digest'], 'textSha256': hashlib.sha256(SPEECH.encode('utf-8')).hexdigest(),
                    'provider': 'windows-sapi', 'providerReceipt': TERMINAL}
        self.assertEqual({key: receipt[key] for key in expected}, expected)
        self.assertNotIn(SPEECH.encode('utf-8'), raw)
        self.assertEqual(self.reply(source), {
            'outboxId': item['id'], 'channel': 'speech', 'state': 'completed',
            'receipt': {'outboxId': item['id'], 'commandId': source['id'],
                        'binding': self.binding, 'receiptRef': 'owner-speech-' + digest},
        })
        self.assertNotIn(SPEECH, json.dumps(result, ensure_ascii=False))
        self.assertEqual(self.play(speak)['status'], 'waiting')
        speak.assert_called_once()

    def check_uncertainty_keeps_one_dispatch(self, speak):
        source, _, item = self.queue_reply()
        result = self.play(speak)
        self.assertEqual(result['status'], 'uncertain')
        self.assertNotIn(SPEECH, json.dumps(result, ensure_ascii=False))
        self.assertTrue((self.directory / (item['id'] + '.intent.json')).is_file())
        self.assertEqual(self.reply(source), {'outboxId': item['id'], 'channel': 'speech',
                                            'state': 'uncertain', 'receipt': None})
        self.assertEqual(self.play(speak)['status'], 'blocked')
        speak.assert_called_once()

    def test_timeout_stays_uncertain_without_replaying_speech(self):
        self.check_uncertainty_keeps_one_dispatch(Mock(side_effect=TimeoutError(SPEECH)))

    def test_malformed_terminal_stream_never_completes_or_replays_speech(self):
        self.check_uncertainty_keeps_one_dispatch(Mock(return_value={**TERMINAL, 'lastStreamNumberQueued': 8}))

    def test_existing_intent_prevents_speech_even_if_operator_requeues(self):
        source, _, item = self.queue_reply()
        speak = Mock(side_effect=TimeoutError)
        self.assertEqual(self.play(speak)['status'], 'uncertain')
        intent = self.directory / (item['id'] + '.intent.json')
        original = intent.read_bytes()
        self.bus.outbox_reconcile(self.input, item['id'], 'not_delivered', 'Modeled incorrect requeue')
        self.assertEqual(self.reply(source)['state'], 'pending')
        self.assertEqual(self.play(speak)['status'], 'uncertain')
        self.assertEqual(intent.read_bytes(), original)
        self.assertEqual(self.reply(source)['state'], 'uncertain')
        speak.assert_called_once()

    def test_wrong_owner_binding_fails_before_claim(self):
        source, _, _ = self.queue_reply()
        speak = Mock()
        with self.assertRaises(BusError):
            self.play(speak, {**self.binding, 'conversationId': 'another-chat'})
        self.assertEqual(self.reply(source)['state'], 'pending')
        speak.assert_not_called()

    def test_linked_outbox_without_observed_action_is_never_claimed(self):
        source, action, _ = self.queue_reply()
        with closing(sqlite3.connect(self.database)) as con, con:
            con.execute('UPDATE interactive_links SET observed=0 WHERE action_id=?', (action['id'],))
        speak = Mock()
        self.assertEqual(self.play(speak)['status'], 'blocked')
        self.assertEqual(self.reply(source)['state'], 'pending')
        speak.assert_not_called()

    def test_generic_fifo_head_stays_pending_and_is_not_skipped(self):
        old = self.bus.speech(self.input, self.binding, 'generic-speech', 'Unrelated output')['item']
        source, _, _ = self.queue_reply()
        speak = Mock()
        self.assertEqual(self.play(speak)['status'], 'blocked')
        self.assertEqual(self.reply(source)['state'], 'pending')
        first = self.bus.outbox_next(self.input, 'speech', 'legacy.consumer')['item']
        self.assertEqual(first['id'], old['id'])
        speak.assert_not_called()
