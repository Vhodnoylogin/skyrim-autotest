"""Local SQLite, owned-session fixture and a real child process. No devices, models or Skyrim."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import wave

import test_owner_attach as fixtures
from test_owner_text import Terminal
from skyrim_autotest import cli, polygon
from skyrim_autotest.dialogue import Dialogue, scene_name_hints
from skyrim_autotest.speech_broker import Broker, VoiceError


SCENE = dict(schemaVersion=1, operation='tool', tool='inspect', args=dict(kind='scene'), timeoutSeconds=5)


class DialogueTest(unittest.TestCase):
    def setUp(self):
        self.h = fixtures.OwnerAttachTests()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.d = Dialogue(self.h.directory, agent=self.h.ingress['binding'])
        self.bus = self.h.bus

    def turn(self, spoken=False):
        ack = self.d.submit('x', text='{"operation":"finish","schemaVersion":1}', speech=spoken)
        item = self.d.take()
        self.assertEqual(item['commandId'], ack['commandId'])
        self.assertEqual(item['status'], 'delivered')
        return item['commandId'], item['claimId']

    def action(self):
        return self.bus.next(self.h.executor, self.h.executor_binding)['command']

    def test_human_json_remains_text_and_clarification_is_not_a_game_action(self):
        cmd, claim = self.turn()
        self.assertIsNone(self.action())
        self.assertEqual(self.d.take()['status'], 'blocked')
        with self.assertRaises(ValueError):
            self.d.reply(cmd, claim, 'Done', False)
        reply = self.d.reply(cmd, claim, 'Could you clarify?', True)
        self.assertIsNone(reply['actionId'])
        self.assertIsNone(self.action())
        with self.assertRaises(ValueError):
            self.d.act(cmd, claim, SCENE, 0)
        self.assertTrue(self.d.reply(cmd, claim, 'Could you clarify?', True)['duplicate'])
        with self.assertRaises(ValueError):
            self.d.reply(cmd, claim, 'Different', True)
        terminal = Terminal()
        self.assertEqual('displayed', self.d.receive(cmd, 0, stream=terminal)['status'])
        self.assertEqual('already-delivered', self.d.receive(cmd, 0, stream=terminal)['status'])
        self.assertEqual(terminal.getvalue().count('Could you clarify?'), 1)
        self.assertIsNone(self.action())
        with self.assertRaises(ValueError):
            self.bus.speech(self.h.player, self.d.binding, 'dialogue-reply.' + cmd, 'Bypass', cmd)

    def test_separate_observation_requires_correct_binding_then_one_reply_per_medium(self):
        with self.assertRaises(ValueError):
            Dialogue(self.h.directory, agent=dict(self.d.binding, agentId='another'))
        cmd, claim = self.turn(True)
        for request in ({'operation': 'finish'}, dict(SCENE, tool='console')):
            with self.assertRaises(ValueError):
                self.d.act(cmd, claim, request, 0)
        self.assertEqual(self.d.act(cmd, claim, SCENE, 0)['status'], 'waiting')
        self.assertTrue(self.d.act(cmd, claim, SCENE, 0)['duplicate'])
        for only in (True, False):
            with self.assertRaises(ValueError):
                self.d.reply(cmd, claim, 'Premature', only)
        act = self.action()
        key = self.h.executor, act['id'], act['claimId'], self.h.executor_binding
        self.bus.delivered(*key)
        self.bus.complete(*key, {'cell': 'RealmLorkhan'}, observed_channel=self.bus.identity())
        self.assertEqual(self.d.act(cmd, claim, SCENE, 0)['status'], 'observed')
        with self.assertRaises(ValueError):
            self.d.reply(cmd, claim, 'x'*501, False)
        reply = self.d.reply(cmd, claim, 'Realm', False)
        self.assertEqual(set(reply['outbox']), {'response', 'speech'})
        self.assertEqual(reply['actionId'], act['id'])
        render = Mock(return_value={'played': True})
        item = self.d.receive(cmd, 0, render=render)
        self.assertEqual(item['status'], 'played')
        self.assertEqual(item['ownerHeard'], 'unconfirmed')
        self.assertEqual(self.d.receive(cmd, 0, render=render)['status'], 'already-delivered')
        self.assertEqual(render.call_count, 1)
        self.assertEqual(self.d.receive(cmd, 0, stream=Terminal())['status'], 'displayed')
        self.assertEqual(self.d.take()['status'], 'waiting')

    def test_lost_voice_ack_never_replays_and_text_remains_retrievable(self):
        cmd, claim = self.turn(True)
        self.d.reply(cmd, claim, 'Clarify?', True)
        broken = Mock(side_effect=VoiceError('timeout', 'late'))
        self.assertEqual(self.d.receive(cmd, 0, render=broken)['status'], 'uncertain')
        self.assertEqual(self.d.receive(cmd, 0, render=broken)['status'], 'blocked')
        self.assertEqual(broken.call_count, 1)
        self.assertEqual(self.d.receive(cmd, 0, stream=Terminal())['status'], 'displayed')

    def test_changed_outbox_text_is_rejected_before_output(self):
        cmd, claim = self.turn(True)
        self.d.reply(cmd, claim, 'Are you sure?', True)
        with self.bus._transaction() as db:
            db.execute("UPDATE outbox SET text='Changed' WHERE command_id=? AND channel='speech'", (cmd,))
        render = Mock()
        with self.assertRaisesRegex(ValueError, 'changed before delivery'):
            self.d.receive(cmd, 0, render=render)
        render.assert_not_called()

    def test_no_provider_proof_is_not_synthesis(self):
        cmd, claim = self.turn(True)
        self.d.reply(cmd, claim, 'Question?', True)
        render = Mock(return_value={'played': False})
        self.assertEqual(self.d.receive(cmd, 0, render=render)['status'], 'uncertain')
        self.assertEqual(self.d.receive(cmd, 0, render=render)['status'], 'blocked')
        self.assertEqual(render.call_count, 1)

    def test_recheck_after_listening_and_no_repeat_capture(self):
        worker = Mock()
        def expired(*args):
            self.bus.close_interactive_route(self.h.executor, self.h.executor_binding, self.bus.identity())
            return {'text': 'Late', 'language': 'ru', 'utteranceId': 'u', 'startMs': 0, 'endMs': 1, 'audioMs': 2}
        worker.listen.side_effect = expired
        with self.assertRaises(ValueError):
            self.d.submit('record', worker=worker, input_id='mic')
        self.assertIsNone(self.bus.next(self.h.player, self.d.binding)['command'])

    def test_duplicate_listen_blocked_before_worker_and_final_routed_to_voice(self):
        worker = Mock()
        worker.listen.return_value = {'text': 'Стоп', 'language': 'ru', 'utteranceId': 'a',
                                      'startMs': 0, 'endMs': 500, 'audioMs': 660}
        self.d.submit('voice', worker=worker, input_id='mic')
        with self.assertRaises(FileExistsError):
            self.d.submit('voice', worker=worker, input_id='mic')
        self.assertEqual(worker.listen.call_count, 1)
        value = self.d.take()
        self.assertEqual((value['kind'], value['text']), ('asr.final', 'Стоп'))
        self.assertIsNone(self.action())

    def test_public_cli_typed_dialogue(self):
        path = self.h.root / 'turn.txt'
        agent = ['--conversation', self.d.binding['conversationId'], '--agent', 'model', '--provider', 'codex']
        def call(op, *args):
            with redirect_stdout(StringIO()) as out, redirect_stderr(Terminal()) as tty:
                rc = cli.main(['polygon', op, '--run-directory', str(self.h.directory), *args])
                self.assertEqual(rc, 0, out.getvalue())
            return json.loads(out.getvalue()), tty.getvalue()
        path.write_text('Что?', encoding='utf-8')
        for duplicate in (False, True):
            self.assertIs(call('submit', '--id', 'stable', '--text-file', str(path))[0]['duplicate'], duplicate)
        turn, _ = call('next', *agent)
        self.assertEqual(turn['text'], 'Что?')
        path.write_text('Что именно?', encoding='utf-8')
        args = ['--command-id', turn['commandId']]
        call('reply', *agent, *args, '--claim-id', turn['claimId'], '--clarify', '--text-file', str(path))
        self.assertIn('Что именно?', call('receive', *args)[1])


class DisplayNameTest(unittest.TestCase):
    def test_only_reversible_scene_labels_get_suggestions(self):
        original = 'РЎРѕРІРЅРіР°СЂРґ'
        scene = {'location': {'name': original, 'formId': '0x000192B2'},
                 'cell': {'name': 'Realm of Lorkhan', 'editorId': 'RealmLorkhan'}}
        hints = scene_name_hints(scene)
        self.assertEqual(hints['location']['candidate'], 'Совнгард')
        self.assertEqual(scene['location']['name'], original)
        self.assertNotIn('cell', hints)
        scene['location']['name'] = 'Р\x98РіСЂРѕРІР°СЏ РєРѕРјРЅР°С‚Р° VR'
        self.assertEqual(scene_name_hints(scene)['location']['candidate'], 'Игровая комната VR')
        for name in ('Совнгард', 'Скайрим', 'Река', 'РЎ', 'Р\x00РЎ', '\ufffd', None):
            self.assertFalse(scene_name_hints({'location': {'name': name}}))


class PlayerConsoleTest(unittest.TestCase):
    def chat(self, lines, session, worker):
        terminal = Terminal()
        terminal.write(lines)
        terminal.seek(0)
        args = polygon._parser().parse_args(
            ['chat', '--run-directory', 'example', '--input-id', 'mic', '--output-id', 'speakers'])
        with patch.object(sys, 'stdin', terminal), redirect_stderr(Terminal()):
            return polygon._chat(session, worker, args)

    def test_nonvoice_finish_detach_and_text_switch_never_start_recording(self):
        worker = Mock()
        session = Mock()
        with patch('skyrim_autotest.interactive.request_owner_finish', return_value={'status': 'queued'}) as stop:
            self.assertEqual(self.chat('/text\n\n/quit\n', session, worker)['status'], 'detached')
            stop.assert_not_called()
            self.assertEqual(self.chat('/finish\n', session, worker)['status'], 'queued')
            stop.assert_called_once_with(session.directory)
        session.submit.assert_not_called()
        worker.listen.assert_not_called()
        worker.render.assert_not_called()

    def test_device_busy_falls_back_to_text_without_repeating_listen(self):
        session = Mock()
        session.submit.side_effect = [VoiceError('busy', 'occupied'), {'commandId': 'typed'}]
        session.receive.return_value = {'status': 'displayed'}
        self.assertEqual(self.chat('\n\nTyped\n/quit\n', session, Mock())['status'], 'detached')
        self.assertEqual(session.submit.call_count, 2)
        self.assertEqual(session.submit.call_args.kwargs['text'], 'Typed')
        self.assertFalse(session.submit.call_args.kwargs['speech'])
        session.receive.assert_called_once_with('typed', 180)

    def test_missing_playback_ack_disables_both_devices(self):
        session = Mock()
        session.submit.side_effect = [{'commandId': 'first'}, {'commandId': 'next'}]
        session.receive.side_effect = [{'status': 'displayed'}, {'status': 'uncertain'}, {'status': 'displayed'}]
        self.assertEqual(self.chat('Hi\n\nContinue\n/quit\n', session, Mock())['status'], 'detached')
        self.assertEqual([r.kwargs['speech'] for r in session.submit.call_args_list], [True, False])
        self.assertEqual(session.receive.call_count, 3)

    def test_keyboard_interrupt_does_not_claim_a_clean_shutdown(self):
        with patch.object(polygon, 'run', side_effect=KeyboardInterrupt), redirect_stdout(StringIO()) as out:
            self.assertEqual(polygon.main(['chat', '--run-directory', 'example']), 130)
        self.assertIs(json.loads(out.getvalue())['gameStopRequested'], False)


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.wav = self.root / 'in.wav'
        with wave.open(str(self.wav), 'wb') as out:
            out.setparams((1, 2, 16000, 0, 'NONE', ''))
            out.writeframes(bytes(32000))
        (self.root / 'audio.json').write_text('{}')

    def broker(self, mutation='', live=False):
        code = """
import json, sys, time
for line in sys.stdin.buffer:
    request=json.loads(line)
    key=request['id']
    result=dict(utteranceId=key, text='Проверка', final=True, language='ru',audioMs=1000,startMs=0,endMs=500,
                segments=[dict(startMs=0,endMs=500,text='Проверка',score=0.8)])
    answer=dict(version=1,id=key,ok=True,result=result)
    if request['op']=='speak':
        answer['result']=dict(audioMs=300,sampleRate=16000,played=True,outputId='headphones')
    MUTATION
    print(json.dumps(answer),flush=True)
""".replace('MUTATION', mutation)
        (self.root / 'voice_worker.py').write_text(code, encoding='utf-8')
        return Broker(self.root, python=sys.executable, lock=self.root / 'voice.lock' if live else None)

    def test_correlated_sequential_replies_live_device_ids_and_no_overwrite(self):
        with self.broker() as client:
            one = client.transcribe(self.wav)
            two = client.transcribe(self.wav)
            self.assertNotEqual(one['utteranceId'], two['utteranceId'])
            with self.assertRaises(ValueError):
                client.listen('whatever')
            with self.assertRaises(ValueError):
                client.render('hello', output_id='headphones')
            with self.assertRaises(ValueError):
                client.render('hello', wav=self.wav)
        with self.broker(live=True) as client:
            self.assertTrue(client.render('hello', output_id='headphones')['played'])
            self.assertEqual(client.listen('mic')['text'], 'Проверка')
            with self.assertRaises(VoiceError):
                client.render('hello', output_id='other')

    def test_existing_output_and_oversized_input_rejected_before_worker(self):
        args = polygon._parser().parse_args(['receive', '--run-directory', 'example',
                                             '--command-id', 'cmd', '--wav', str(self.wav)])
        with self.assertRaisesRegex(ValueError, 'new WAV'):
            polygon._render(args, Mock())
        with self.wav.open('ab') as stream:
            stream.truncate(4 * 1024 * 1024 + 1)
        with self.broker() as client, self.assertRaisesRegex(ValueError, '4 MiB'):
            client.transcribe(self.wav)

    def test_wrong_response_provisional_empty_cut_invalid_utf8_and_oversize(self):
        for bad in ("answer['id']='wrong'", "answer['version']=True", "result['final']=False",
                    "result['endMs']=1500", "result['text']='other'", "result['segments']=[]",
                    "print('x'*65537,flush=True)", "print('{\"id\":1,\"id\":2}',flush=True)",
                    "sys.stdout.buffer.write(bytes([255,10]));sys.stdout.flush()", "sys.exit(0)"):
            with self.subTest(bad=bad), self.broker(bad) as client:
                with self.assertRaises(ValueError):
                    client.transcribe(self.wav)
                self.assertIsNotNone(client.process.poll())

    def test_provider_rejection_preserves_session_timeout_closes_it(self):
        with self.broker("answer=dict(version=1,id=key,ok=False,error=dict(code='incomplete',message='cut'))") as client:
            with self.assertRaisesRegex(VoiceError, 'incomplete'):
                client.transcribe(self.wav)
            self.assertIsNone(client.process.poll())
        with self.broker('time.sleep(30)', live=True) as client:
            with self.assertRaisesRegex(VoiceError, 'timeout'):
                client.render('test', output_id='headphones', seconds=.25)
            self.assertIsNotNone(client.process.poll())
