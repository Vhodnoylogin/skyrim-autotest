from array import array
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import asr_bridge, voice_listener
from skyrim_autotest.command_bus import CommandBus, dispatch
from skyrim_autotest.voice_audio import RATE, Utterances


def produce_listener_final(root, spoken):
    def recognize(argv, **_):
        output = Path(argv[argv.index('-of') + 1]).with_suffix('.asr.json')
        output.write_text(json.dumps({'transcription': [{'text': spoken}]}), encoding='utf-8')
        return SimpleNamespace(returncode=0)

    with patch.object(voice_listener.subprocess, 'run', side_effect=recognize):
        listener = voice_listener.Session(root / 'voice', {'cli': 'mock', 'model': 'mock'}, wake='')
        try:
            recorder = Utterances(listener.folder, listener.event, pause=.4, maximum=5)
            recorder.feed(array('h', [1000] * (RATE // 5)).tobytes())
            recorder.feed(array('h', [0] * (RATE // 2)).tobytes())
        finally:
            listener.close()
    return listener.heard


class ListenerBridgeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.channel = self.root / 'channel.json'
        database = self.root / 'commands.sqlite3'
        self.channel.write_text(json.dumps({
            'schemaVersion': 1, 'database': str(database), 'tokenFile': str(self.root / 'token'),
        }), encoding='utf-8')
        self.bus = CommandBus(database)
        self.session_id = 'operator-ingress'
        self.binding = {'provider': 'fixture', 'conversationId': 'thread', 'agentId': 'operator'}
        self.bus.create_session(self.session_id)
        self.bus.bind(self.session_id, self.binding)

    def produce(self):
        self.spoken = 'Полигон, где игрок?'
        return produce_listener_final(self.root, self.spoken)

    def forwarder(self, source):
        client = SimpleNamespace(
            call=lambda operation, args: dispatch(self.bus, operation, args),
            submit=lambda args: dispatch(self.bus, 'submit', args),
        )
        return asr_bridge.ASRBridge(self.channel, source, self.root / 'cursor.json',
                                    self.session_id, 'operator.voice', after=0, client=client)

    def test_final_from_actual_listener_reaches_the_bound_agent(self):
        source = self.produce()
        original = source.read_bytes()
        row = json.loads(original)
        self.assertIsNone(row['admissionError'])
        bridge = self.forwarder(source)
        self.assertEqual(bridge.once(), {'forwarded': 1, 'cursor': 1, 'partialTail': False})
        queued = self.bus.next(self.session_id, self.binding)['command']
        self.assertEqual(queued['kind'], 'asr.final')
        self.assertEqual(queued['text'], self.spoken)
        self.assertEqual(queued['metadata']['utteranceId'], row['utteranceId'])
        self.assertEqual(queued['metadata']['audioSha256'], row['audioSha256'])
        self.assertNotIn('wav', queued['metadata'])
        self.assertEqual(bridge.once()['forwarded'], 0)
        self.assertEqual(source.read_bytes(), original)

    def test_accepted_flags_with_admission_error_never_reach_the_agent(self):
        source = self.produce()
        row = json.loads(source.read_bytes())
        row['admissionError'] = 'capture failed'
        source.write_text(json.dumps(row) + '\n', encoding='utf-8')
        with self.assertRaises(asr_bridge.BridgeError):
            self.forwarder(source).once()
        self.assertIsNone(self.bus.next(self.session_id, self.binding)['command'])

    def test_earlier_final_format_without_error_field_still_works(self):
        source = self.produce()
        row = json.loads(source.read_bytes())
        del row['admissionError']
        source.write_text(json.dumps(row) + '\n', encoding='utf-8')
        self.assertEqual(self.forwarder(source).once()['forwarded'], 1)

    def test_closed_owned_route_does_not_advance_final_utterance_cursor(self):
        self.session_id = 'player-owned'
        action_session = 'game-owned'
        executor = dict(self.binding, agentId='executor')
        self.bus.open_interactive_route(self.session_id, action_session, executor, {
            'binding': self.binding, 'textSourceId': 'operator.text', 'voiceSourceId': 'operator.voice',
        }, maximum_seconds=60)
        bridge = self.forwarder(self.produce())
        self.bus.close_interactive_route(action_session, executor, self.bus.identity())
        with self.assertRaisesRegex(asr_bridge.BridgeError, 'cursor retained'):
            bridge.once()
        self.assertEqual(json.loads((self.root / 'cursor.json').read_bytes())['cursor'], 0)
        self.assertIsNone(self.bus.next(self.session_id, self.binding)['command'])
