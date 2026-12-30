"""No recorder, game or audio device is started by these checks."""
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import config, connection, interactive, scenarios, video


def step(action, **args):
    return dict(tool='capture.video.' + action, args=args, name=action,
                **({'assert': [{'path':'status', 'equals':'stopped'}]} if action == 'stop' else {'observe':True}))


class VideoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cfg = dict(width=1280, height=720, fps=60, codec='libx264', maxSeconds=30, maxMiB=64)
        for key, name in video._BINARIES.items():
            p = self.root/name
            p.write_bytes(key.encode())
            self.cfg[key] = dict(path=str(p), sha256=hashlib.sha256(key.encode()).hexdigest())
        self.options = dict(video_capture=self.cfg, game_edition='se')
        self.session = SimpleNamespace(dir=self.root, state=dict(configuration=self.options, id='take1'), log=Mock())
        self.steps = [step('start', name='trial'), step('mark', label='First sample'), step('stop')]

    def test_hashes_and_dimensions(self):
        self.assertIn('video_capture', config.CONFIG_KEYS)
        self.assertEqual(video.policy(self.cfg), self.cfg)
        for change in (dict(fps=True), dict(maxSeconds=601), dict(width=255), dict(codec='other'),
                       dict(extraArgs=['-i', 'desktop']), dict(maxMiB=0), dict(ffprobe=self.cfg['ffmpeg'])):
            with self.subTest(change), self.assertRaises(ValueError):
                video.policy(self.cfg | change)
        (self.root/'ffmpeg.exe').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'approved hash'):
            video.policy(self.cfg)

    def test_valid_plan_and_optional_dependency(self):
        plan = dict(schemaVersion=1, steps=self.steps)
        scenarios.validate(plan, self.options)
        with self.assertRaisesRegex(ValueError, 'video_capture'):
            scenarios.validate(plan, {'game_edition':'se'})
        scenarios.validate(dict(schemaVersion=1, steps=[dict(tool='inspect', args={'kind':'state'}, name='state',
                                  **{'assert':[{'path':'ready','equals':True}]})]), {'game_edition':'se'})

    def test_reject_unmatched_or_unbounded_commands(self):
        first, mark, last = self.steps
        for steps in ([first], [mark], [last], [first, first, last], [first, last, last],
                      [first, last, step('start',name='TRIAL'), last], [first, dict(mark, poll=True), last],
                      [step('start', name='../save'),last], [step('start', name='ok', hwnd=10),last],
                      [first, step('mark', label='x\nmore'), last], [first, step('stop', path='/tmp/x')],
                      [first, step('restart')], [step('start', name='hi', codec='internal'),last]):
            with self.subTest(steps), self.assertRaises(ValueError):
                video.validate_sequence(steps, self.options)

    def test_live_tools_require_explicit_host_setup(self):
        for enabled in (True, False):
            cfg = dict(self.options) if enabled else dict(game_edition='se')
            connection.prepare_session(cfg,self.root, SimpleNamespace(mode='agent', seconds=45))
            allowed = cfg['interactive_session']
            self.assertEqual(video.TOOLS.issubset(allowed['allowedTools']),enabled)
            request = dict(schemaVersion=1, operation='tool', tool='capture.video.mark',
                           args={'label':'hello'}, timeoutSeconds=10)
            if enabled:
                self.assertEqual(interactive._request(json.dumps(request),allowed,self.session),request)
            else:
                with self.assertRaises(interactive.InteractiveError):
                    interactive._request(json.dumps(request),allowed,self.session)

    def test_require_matching_image_and_unique_window(self):
        game = dict(pid=1,birth=2,path=str(self.root/'SkyrimSE.exe'))
        self.session.state['game'] = game
        self.options['game'] = str(self.root)
        window = dict(hwnd=123, **{'class':'Skyrim Special Edition'})
        with patch('skyrim_autotest.native.focus_owned') as focus, patch('skyrim_autotest.native.alive', return_value=True):
            for wins in ([], [window, window], [{'class':'another','hwnd':1}]):
                focus.return_value={'ownedWindows':wins}
                with self.assertRaises(ValueError):
                    video.game_window(self.session)
            focus.return_value={'ownedWindows':[window]}
            self.assertEqual(video.game_window(self.session),dict(pid=1,birth=2,hwnd=123))
            focus.assert_called_with(game,activate=False)
            game['path'] = str(self.root/'another.exe')
            with self.assertRaises(ValueError):
                video.game_window(self.session)

    def test_abort_does_not_claim_a_final_file(self):
        with patch.object(video,'Recording') as cls:
            recorder = cls.return_value
            actions = iter(self.steps)
            def execute_next():
                row = next(actions)
                return video.execute(self.session, row['tool'],row['args'],5)
            execute_next()
            recorder.send.side_effect=TimeoutError()
            with self.assertRaises(TimeoutError):
                execute_next()
            video.cleanup(self.session)
            recorder.close.assert_called_once()
            self.assertNotIn('recordings', self.session.state)
            with self.assertRaises(ValueError):
                execute_next()

    def test_changed_script_and_external_directory_are_rejected_before_spawn(self):
        with patch.object(video,'game_window',return_value={'hwnd':42}), patch.object(video.subprocess,'Popen') as proc:
            (self.root/'AutotestVideo.py').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):
                video.Recording(self.session,'safe', self.cfg)
            proc.assert_not_called()
