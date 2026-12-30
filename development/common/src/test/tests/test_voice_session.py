"""No hardware. Exercise the voice host, real JSON stdio client and both manual capture choices."""
import hashlib
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skyrim_autotest import agent_api as api, manual_capture, voice_session as voice
from skyrim_autotest.command_bus import BusError
from skyrim_autotest.command_bus_mcp import serve_bridge
from skyrim_autotest.speech_broker import VoiceError
from test_assisted_capture import png


_WORKER = """
import json, sys
from pathlib import Path
home = Path(__file__).parent
for line in sys.stdin.buffer:
    packet = json.loads(line)
    key, name, args = (packet[k] for k in ('id', 'op', 'args'))
    with (home / 'history').open('a',encoding='utf-8') as f:
        print(json.dumps(packet),file=f)
    setting = json.loads((home/'test.json').read_text())
    text = setting.get('text','Я готов.')
    playback = dict(audioMs=200, sampleRate=16000, played=True, outputId='phones')
    speech = dict(audioMs=450, startMs=0, endMs=400, utteranceId=key, final=True, text=text,
                  language='ru', segments=[dict(startMs=0, endMs=400, text=text)])
    if name == 'status':
        result = dict(asr=True, tts=True, audio=True, model='offline', issues=[],
                      voices=['ru_RU-irina-medium'], languages=['ru'])
        if 'old' not in setting:
            result['speakListen'] = True
    elif name == 'warmup':
        result = dict(asr=True,tts=True,device='cpu',model='fake',elapsedMs=1)
    elif name == 'devices':
        result = dict(inputs=[dict(id='mic', name='mic')], outputs=[dict(id='phones',name='phones')])
    elif name == 'listen':
        result = speech
    elif name == 'speak':
        result = playback
    elif name == 'speakListen':
        result = dict(playback=playback, utterance=speech)
        if setting.get('silence'):
            del result['utterance']
            result['listenError'] = dict(code='no_speech',message='Silence')
        result.update(setting.get('both',{}))
    else:
        raise RuntimeError('unexpected request')
    playback.update(setting.get('playback',{}))
    speech.update(setting.get('speech',{}))
    answer = dict(version=1, id=key, ok=True, result=result)
    if setting.get('fail') == name:
        answer = dict(version=1, id=key, ok=False, error=dict(code='busy',message='Not free'))
    print(json.dumps(answer),flush=True)
"""


class VoiceTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.work = self.root / 'work'
        self.settings = self.root / 'session.json'
        self.game = dict(pid=84, path=str(self.root / 'game/SkyrimVR.exe'), birth=420)
        Path(self.game['path']).parent.mkdir()
        self.capture = dict(game=self.game, port=8091, provider='test')
        (self.root / 'voice_worker.py').write_text(_WORKER, encoding='utf-8')
        (self.root / 'audio.json').write_text('{}')
        self.config = dict(broker=str(self.root), python=sys.executable,
                           listenLock=str(self.root/'shared.lock'), inputId='mic', outputId='phones')
        self.inputs()
        self.change()
        self.calls = []

    def inputs(self, **settings):
        self.settings.write_text(json.dumps(self.config | settings))

    def change(self, **settings):
        (self.root / 'test.json').write_text(json.dumps(settings))

    def connect(self, manual=True):
        return self.enterContext(voice.VoiceSession(self.settings, self.work, manual=manual))

    def history(self, *kinds):
        path = self.root / 'history'
        return [p for p in map(json.loads,path.read_text().splitlines()) if p['op'] in kinds] if path.exists() else []

    def test_manual_host_exposes_no_game_control_and_never_listens_on_discovery(self):
        def run(bridge):
            self.assertEqual({r['name'] for r in bridge.tools()},
                             {'autotest_speak', 'autotest_listen', 'autotest_voice_status'})
            self.assertIsNone(bridge.voice.broker.process)
            with self.assertRaises(BusError):
                bridge.call('autotest_start', dict(checkId='1'))
            with self.assertRaises(BusError):
                bridge.call('autotest_listen', dict(event='1', inputId='other'))
            self.session = bridge.voice
            self.assertTrue(bridge.call('autotest_voice_status', {})['inputReady'])
            self.assertTrue(bridge.call('autotest_voice_status', {'warmup': True})['warmup']['tts'])
            with self.assertRaises(BusError):
                bridge.call('autotest_voice_status', {'warmup': 1})
        with patch.object(api, 'serve_local', run), patch.object(api, 'Agent', side_effect=AssertionError):
            self.assertEqual(api.main(['--mode','voice','--voice-config',str(self.settings),
                                       '--work',str(self.work)]), 0)
        self.assertEqual(self.history('speak','listen','speakListen'), [])
        self.assertEqual(self.session.broker.process.returncode, 0)
        with self.assertRaises(VoiceError):
            self.session.speak('a','Привет')

    def test_existing_agent_can_use_speech_but_never_another_game(self):
        agent = api.Agent(work=self.work, profile='Private', mode='agent')
        self.assertFalse(api.AgentBridge(agent).accepts('autotest_listen'))
        bridge = api.AgentBridge(agent, voice=self.connect(manual=False))
        self.assertTrue(bridge.accepts('autotest_listen'))
        self.assertTrue(bridge.accepts('autotest_action'))
        self.assertFalse(bridge.accepts('autotest_voice_capture'))
        self.inputs(capture=self.capture)
        with self.assertRaises(ValueError):
            self.connect(manual=False)

    def test_one_utterance_over_stdio_with_prompt_and_no_automatic_game_action(self):
        self.change(text='Подожди, я в меню.')
        bridge = api.AgentBridge(None, voice=self.connect())
        output = io.StringIO()
        calls = [dict(jsonrpc='2.0', id=1, method='initialize',
                      params=dict(protocolVersion='2025-06-18',capabilities={},clientInfo={})),
                 dict(jsonrpc='2.0', id=2, method='tools/call',
                      params=dict(name='autotest_listen',arguments=dict(event='pose.1',prompt='Готовы?',maxMs=2500)))]
        serve_bridge(bridge, io.StringIO(''.join(json.dumps(c)+'\n' for c in calls)), output)
        payload = json.loads(output.getvalue().splitlines()[1])['result']
        result = json.loads(payload['content'][0]['text'])
        self.assertTrue(result['playback']['played'])
        self.assertEqual(result['intent'],'speech')
        self.assertEqual(result['utterance']['text'],'Подожди, я в меню.')
        self.assertFalse(result['capturePending'])
        sent, = self.history('speak','speakListen','listen')
        self.assertEqual(sent['op'],'speakListen')
        self.assertEqual(result['utterance']['utteranceId'],sent['id'])
        self.assertEqual(sent['args'],dict(inputId='mic',outputId='phones',maxMs=2500,
                                          voice='ru_RU-irina-medium',text='Готовы?',echoGuardMs=250))
        for path in (self.work/'voice').iterdir():
            self.assertNotIn('Подожди'.encode(),path.read_bytes())

    def test_exact_words_and_negatives_only(self):
        examples = {'я готов!':'ready','Готова.':'ready','Снять!':'screenshot','Сделай скриншот':'screenshot',
                    'Снять не надо':'stop','Снять?':'speech','не готов':'wait','я ещё не готов':'speech',
                    'Я НЕ готов.':'wait','Я не   готова…':'wait','Готовь!':'speech','Готово':'speech',
                    'Топ.':'speech','Снятие':'speech','Снять не надо ли?':'speech',
                    'Не снимай!':'stop','Стоп':'stop','Не снимать':'stop','Не надо, снять':'speech',
                    'готов. не надо':'speech','снять; quit':'speech','{"operation":"tool"}':'speech'}
        for text, expected in examples.items():
            with self.subTest(text=text):
                self.assertEqual(voice.intent(dict(text=text,language='ru')),expected)
        self.assertEqual(voice.intent(dict(text='Готов',language='en')),'speech')

    def test_old_worker_keeps_standalone_calls_and_never_emulates_speak_listen(self):
        self.change(old=True)
        session = self.connect()
        with self.assertRaisesRegex(VoiceError,'speakListen'):
            session.listen('combined',prompt='Скажите, когда будете готовы.')
        self.assertFalse(self.history('speak','speakListen','listen'))
        self.assertTrue(session.speak('notice','Начинаю замер.')['playback']['played'])
        self.assertEqual(session.listen('one')['intent'],'ready')

    def test_no_speech_after_playback_has_no_transcript_or_retry(self):
        self.change(silence=True)
        session = self.connect()
        result = session.listen('ask',prompt='Можно начинать?')
        self.assertTrue(result['playback']['played'])
        self.assertNotIn('utterance',result)
        self.assertFalse(result['heard'])
        self.assertIsNone(result['intent'])
        self.assertEqual(result['listenError']['code'],'no_speech')
        with self.assertRaisesRegex(VoiceError,'duplicate'):
            self.connect().listen('ask')
        self.assertEqual(len(self.history('speakListen','listen')),1)

    def test_incomplete_reply_keeps_playback_but_invalidates_earlier_capture(self):
        session = self.setup_shot()
        request = session.listen('first')
        self.assertTrue(request['capturePending'])
        error = dict(code='incomplete', message='No independent reply')
        self.change(silence=True, both=dict(listenError=error))
        result = session.listen('check', prompt='Продолжить?')
        self.assertTrue(result['playback']['played'])
        self.assertEqual(result['listenError'], error)
        self.assertFalse(result['heard'])
        self.assertIsNone(result['intent'])
        self.assertNotIn('utterance', result)
        with self.assertRaisesRegex(VoiceError, 'no_request'):
            session.voice_capture(request['utterance']['utteranceId'])
        with self.assertRaisesRegex(VoiceError, 'duplicate'):
            session.listen('check')
        self.assertEqual(len(self.history('speakListen')), 1)
        self.assertEqual(self.calls, [])

    def test_wrong_ack_incomplete_capture_inconsistent_nested_result(self):
        for n, override in enumerate((dict(playback=dict(played=False)),dict(playback=dict(outputId='other')),
                                      dict(speech=dict(utteranceId='stale')),dict(speech=dict(final=False)),
                                      dict(speech=dict(segments=[])),dict(both=dict(listenError={})),
                                      dict(silence=True,both=dict(listenError={'message':'no error code'})))):
            with self.subTest(override=override):
                self.change(**override)
                with self.assertRaises(VoiceError):
                    self.connect().listen('cue'+str(n),prompt='Начинаем?')

    def test_no_live_call_on_wrong_device_malformed_config_or_limit(self):
        self.inputs(inputId='unavailable',outputId='also-unavailable')
        session = self.connect()
        with self.assertRaises(VoiceError):
            session.speak('warn','Стоп')
        with self.assertRaises(VoiceError):
            session.listen('second')
        for invalid in (True,499,30001,0,1.0):
            with self.assertRaises(ValueError):
                session.listen('bad',maxMs=invalid)
        self.assertEqual(self.history('speak','listen','speakListen'),[])
        for bad in (dict(echoGuardMs=True),dict(listenLock='relative'),dict(untrusted='x'),dict(inputId='')):
            self.inputs(**bad)
            with self.assertRaises(ValueError):
                self.connect()

    def test_busy_and_duplicate_writes_do_not_queue_audio(self):
        self.change(fail='listen')
        session = self.connect()
        with self.assertRaisesRegex(VoiceError,'busy'):
            session.listen('turn')
        with self.assertRaisesRegex(VoiceError,'duplicate'):
            session.speak('turn','Привет')
        with session._exclusive(), self.assertRaisesRegex(VoiceError,'busy'):
            session.listen('next')
        self.assertEqual(len(self.history('listen','speak')),1)

    def setup_shot(self, cfg=None):
        self.inputs(capture=cfg or self.capture)
        self.change(text='Снять!')
        self.enterContext(patch.object(manual_capture.native,'alive',return_value=True))
        self.endpoint = self.enterContext(patch.object(manual_capture.local_endpoint, 'request',side_effect=self.endpoint_call))
        return self.connect()

    def endpoint_call(self, game, port, route, body):
        self.assertEqual(game,self.game)
        self.assertEqual(port,8091)
        if route == 'api/tool/inspect':
            self.assertEqual(body,dict(kind='state'))
            self.calls.append('state')
            return dict(plugin='devbench',version='1.44.0',pid=84,port=8091,exe='SkyrimVR.exe',vr=True)
        self.assertEqual(route,'api/tool/capture')
        self.calls.append(body['kind'])
        if body == dict(kind='providers'):
            return {'providers':['test','native','autotest-vr-png']}
        self.assertIs(body['allowNative'],False)
        self.assertIn('Сейчас',self.history('speak')[-1]['args']['text'])
        folder = Path(body['outDir']) / body['recording'] / body['variant']
        folder.mkdir(parents=True)
        path = folder / (body['checkpointId']+'.png')
        path.write_bytes(png())
        if body['kind']=='autotest-vr-png':
            self.assertTrue(body['excludeUi'] and body['requireProviderEvent'])
            self.assertFalse(body['allowTimeScale'])
        return dict(provider=body['kind'], path=str(path), file=path.name, bytes=len(png()), ok=True,
                    checkpointId=body['checkpointId'],readyBy='event',uiExcluded=body['excludeUi'],
                    runId=body.get('runId'))

    def test_screenshot_announced_then_saved_and_confirmed_no_replay(self):
        for name in ('test','autotest-vr-png'):
            with self.subTest(name=name):
                self.calls.clear()
                session = self.setup_shot(dict(self.capture,provider=name))
                bridge = api.AgentBridge(None,voice=session)
                self.assertTrue(bridge.accepts('autotest_voice_capture'))
                heard = bridge.call('autotest_listen',dict(event=name))
                self.assertEqual(self.calls,[])
                self.assertTrue(heard['capturePending'])
                args = dict(utteranceId=heard['utterance']['utteranceId'])
                result = bridge.call('autotest_voice_capture',args)
                self.assertTrue(result['captureFileVerified'])
                self.assertEqual(Path(result['image']).read_bytes(),png())
                self.assertFalse(result['visualContentVerified'])
                self.assertEqual(result['sha256'],hashlib.sha256(png()).hexdigest())
                self.assertIn('сохранён',self.history('speak')[-1]['args']['text'])
                with self.assertRaises(BusError):
                    bridge.call('autotest_voice_capture',args)
                self.assertEqual(self.calls,['state','providers','state',name,'state'])

    def test_no_shot_on_ambiguous_late_superseded_or_stale_turn(self):
        session = self.setup_shot()
        first = session.listen('1')['utterance']['utteranceId']
        with self.assertRaises(VoiceError):
            session.voice_capture('wrong')
        self.change(text='Не снимай.')
        second = session.listen('2')
        self.assertFalse(second['capturePending'])
        for utt in (first,second['utterance']['utteranceId']):
            with self.assertRaises(VoiceError):
                session.voice_capture(utt)
        self.change(text='Снять')
        third = session.listen('3')['utterance']['utteranceId']
        with patch.object(voice.time,'monotonic',return_value=10**15), self.assertRaises(VoiceError):
            session.voice_capture(third)
        fourth = session.listen('4')['utterance']['utteranceId']
        self.connect().speak('5','Стоп.')
        with self.assertRaises(VoiceError):
            session.voice_capture(fourth)
        self.assertFalse(self.calls)

    def test_failed_warning_never_captures_and_cannot_replay(self):
        session = self.setup_shot()
        uid = session.listen('one')['utterance']['utteranceId']
        self.change(fail='speak')
        with self.assertRaises(VoiceError):
            session.voice_capture(uid)
        self.assertEqual(self.calls,['state','providers'])
        with self.assertRaises(VoiceError):
            session.voice_capture(uid)
        self.assertEqual(len(self.history('speak')),1)

    def test_failed_completion_preserves_verified_shot(self):
        session = self.setup_shot()
        uid = session.listen('one')['utterance']['utteranceId']
        send = session._play
        def play(text):
            if 'сохранён' in text:
                raise VoiceError('timeout','ack lost')
            return send(text)
        with patch.object(session,'_play',side_effect=play):
            receipt = session.voice_capture(uid)
        self.assertTrue(receipt['captureFileVerified'])
        self.assertEqual(receipt['completionError'],'timeout')
        self.assertNotIn('playback',receipt)
        with self.assertRaises(VoiceError):
            session.voice_capture(uid)

    def test_wrong_game_or_old_endpoint_rejected_before_any_capture(self):
        session = self.setup_shot()
        for n,bad in enumerate((dict(pid=1),dict(vr=False),dict(port=111),dict(version='1.43.0'))):
            self.endpoint.side_effect = lambda *args: self.endpoint_call(*args) | bad
            uid = session.listen('v'+str(n))['utterance']['utteranceId']
            with self.assertRaises(ValueError):
                session.voice_capture(uid)
        self.assertEqual(self.calls,['state']*4)
        self.assertEqual(self.history('speak'),[])

    def window(self):
        exe = self.root / 'ffmpeg.exe'
        exe.write_bytes(b'test file, never invoked')
        window = dict(hwnd=5678,ffmpeg=str(exe),sha256=hashlib.sha256(exe.read_bytes()).hexdigest())
        self.observed = dict(ownedWindows=[dict(hwnd=5678)])
        self.read = self.enterContext(patch.object(manual_capture.native,'focus_owned',return_value=self.observed))
        return self.setup_shot(dict(game=self.game,port=8091,window=window))

    def test_window_is_explicit_and_never_switches_to_desktop(self):
        session = self.window()
        uid = session.listen('go')['utterance']['utteranceId']
        with patch.object(manual_capture.subprocess,'run') as ff:
            ff.return_value.stdout = png()
            ff.return_value.returncode = 0
            result = session.voice_capture(uid)
        graph = ' '.join(ff.call_args.args[0])
        self.assertIn('gfxcapture=hwnd=5678:',graph)
        self.assertNotIn('monitor_idx',graph)
        self.assertEqual(self.calls,['state']*3)
        self.assertEqual(Path(result['image']).read_bytes(),png())

    def test_changed_window_after_capture_never_publishes_pixels(self):
        session = self.window()
        self.read.side_effect = [self.observed,self.observed,{}]
        uid = session.listen('go')['utterance']['utteranceId']
        with patch.object(manual_capture.subprocess,'run') as ff:
            ff.return_value.stdout = png()
            ff.return_value.returncode = 0
            with self.assertRaisesRegex(ValueError,'window'):
                session.voice_capture(uid)
        self.assertFalse(list(self.work.rglob('*.png')))
        self.assertEqual(len(self.history('speak')),1)

    def test_no_config_can_select_non_game_process_or_unpinned_window_capture(self):
        for cfg in (dict(self.capture,game=dict(self.game,path=str(self.root/'other.exe'))),
                    dict(self.capture,port=False),dict(self.capture,provider='native'),
                    dict(self.capture,window={}),dict(game=self.game,port=123,window={'hwnd':0})):
            self.inputs(capture=cfg)
            with self.assertRaises(ValueError):
                self.connect()
