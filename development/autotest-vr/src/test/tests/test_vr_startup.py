import copy
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import cli, config, process_exit, runner, vr_startup


class Clock:
    def __init__(self):
        self.wall = datetime(2026, 11, 22, 13, 42, 20).timestamp()
        self.elapsed = 0.

    def time(self):
        return self.wall + self.elapsed

    def monotonic(self):
        return self.elapsed

    def sleep(self, seconds):
        self.elapsed += seconds


class StartupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runtime = Path(directory.name)
        self.clock = Clock()
        self.state = {'deadline': self.clock.time() + 10, 'launchIntents': {}, 'owned': [],
                      'preflight': {'runtime': str(self.runtime), 'vrStartup': {
                          'monitorLog': 'unused-monitor', 'serverLog': 'unused-server'}}}
        self.session = SimpleNamespace(state=self.state, log=Mock(), save=Mock())
        self.identities = {}
        self.rows = []
        for pid, name in enumerate((*vr_startup.PRODUCERS, vr_startup.ROOM), start=10):
            relative, _ = vr_startup.custody.IMAGES[name]
            ident = {'pid': pid, 'birth': int((self.clock.wall + 11644473601) * 10_000_000),
                     'path': str(self.runtime / relative)}
            self.identities[pid] = ident
            self.state['owned'].append({'role': 'vr', 'identity': copy.deepcopy(ident)})
            self.rows.append({'pid': pid, 'name': name, 'parent': pid - 1})
        self.native = SimpleNamespace(identity=lambda pid: copy.deepcopy(self.identities.get(pid)))
        self.mon = Mock()
        self.srv = Mock()
        self.mon.read.return_value = ('Sun Nov 22 2026 13:42:23.428 [Info] - '
                                      '[System] Launching room setup, because calibration state was 201.\n')
        room = self.identities[13]['path']
        self.srv.read.return_value = (
            'Sun Nov 22 2026 13:42:23.428 [Info] - '
            '[OnMsg_LaunchApplication( openvr.tool.steamvr_room_setup )] from 10: vrmonitor\n'
            f'Sun Nov 22 2026 13:42:24.340 [Info] - AppInfoManager.ProcessConnected BEGIN 13 {room} '
            '1 openvr.tool.steamvr_room_setup\n')
        with patch.object(vr_startup, 'LogTail', side_effect=[self.mon, self.srv]):
            self.gate = vr_startup.Admission(self.session, self.native, self.clock)
        discover = patch.object(vr_startup.custody, 'discover', side_effect=lambda *_: copy.deepcopy(self.rows))
        discover.start()
        self.addCleanup(discover.stop)
        self.clock.sleep(5)

    def test_dispatch_binds_same_owned_room_and_preserves_single_write_ahead_intent(self):
        self.gate.ready()
        self.assertEqual(self.state['vrStartupAdmission']['proof']['roomPid'], 13)
        def send(timeout):
            dispatch = self.state['vrSkseDispatch']
            self.assertEqual(dispatch['outcome'], 'unknown')
            self.assertEqual(dispatch['dispatchRoomProof'], self.state['vrStartupAdmission']['proof'])
            self.assertEqual(dispatch['dispatchRoomProofSha256'], dispatch['dispatchRoomProof']['recordSha256'])
            self.assertGreaterEqual(dispatch['dispatchRoomObservedAt'], dispatch['at'])
            self.assertEqual(timeout, 5)
            self.session.save.assert_called()
            raise TimeoutError('unknown launch outcome')

        send_once = Mock(side_effect=send)
        with self.assertRaises(TimeoutError):
            self.gate.dispatch(send_once, self.runtime / 'game')
        self.assertEqual(self.state['vrSkseDispatch']['outcome'], 'unknown')
        with self.assertRaisesRegex(vr_startup.Refused, 'never replay'):
            self.gate.dispatch(send_once, self.runtime / 'game')
        send_once.assert_called_once()

    def test_room_loss_after_durable_intent_does_not_send(self):
        self.gate.ready()
        def after_save():
            self.srv.read.return_value += ('Sun Nov 22 2026 13:42:25.000 [Info] - '
                                           'Sending Quit event to process 13: steamvr_room_setup\n')
        self.session.save.side_effect = after_save
        send = Mock()
        with self.assertRaisesRegex(vr_startup.Refused, 'ended or was displaced'):
            self.gate.dispatch(send, self.runtime / 'game')
        self.assertEqual(self.state['vrSkseDispatch']['outcome'], 'not-sent')
        send.assert_not_called()

    def test_changed_prepared_inputs_refuse_before_skse_reservation(self):
        self.gate.ready()
        verify = Mock(side_effect=runner.Blocked('Prepared plugin differs at SKSE dispatch'))
        send = Mock()
        with self.assertRaisesRegex(runner.Blocked, 'Prepared plugin differs'):
            self.gate.dispatch(send, self.runtime / 'game', verify_payload=verify)
        verify.assert_called_once()
        send.assert_not_called()
        self.assertNotIn('vrSkseDispatch', self.state)
        self.assertNotIn('game', self.state['launchIntents'])

    def test_short_initial_room_connection_settles_before_admission(self):
        self.clock.elapsed = 4.4
        connected = self.srv.read.return_value
        gap = connected + 'Sun Nov 22 2026 13:42:24.460 [Info] - Process 13: steamvr_room_setup disconnected\n'
        restored = gap + connected.splitlines(keepends=True)[-1].replace('24.340', '24.700')
        self.srv.read.side_effect = lambda: connected if self.clock.elapsed < 4.46 else (
            gap if self.clock.elapsed < 4.7 else restored)
        self.gate.ready()
        self.assertAlmostEqual(self.clock.elapsed, 5.2)
        self.assertEqual(self.state['vrStartupAdmission']['proof']['roomPid'], 13)
        self.srv.read.side_effect = None
        self.srv.read.return_value = restored + 'Sun Nov 22 2026 13:42:25.150 [Info] - Process 13: steamvr_room_setup disconnected\n'
        with self.assertRaisesRegex(vr_startup.Refused, 'became unavailable'):
            self.gate.confirm_dispatch_room()

    def test_reconnect_timeout_retains_room_pid_and_underlying_deadline(self):
        self.srv.read.return_value += (
            'Sun Nov 22 2026 13:42:24.550 [Info] - Process 13: steamvr_room_setup disconnected\n')
        send = Mock()
        with self.assertRaisesRegex(vr_startup.Refused, 'Room Setup PID 13 disconnected.*startup deadline expired'):
            self.gate.dispatch(send, self.runtime / 'game')
        send.assert_not_called()
        self.assertNotIn('game', self.state['launchIntents'])
        self.assertNotIn('vrSkseDispatch', self.state)

    def test_pending_room_does_not_mask_an_earlier_custody_failure(self):
        self.srv.read.return_value += (
            'Sun Nov 22 2026 13:42:24.550 [Info] - Process 13: steamvr_room_setup disconnected\n')
        original = self.gate.sample
        with patch.object(self.gate, 'sample', side_effect=[original(), vr_startup.Refused('changed PID')]):
            with self.assertRaisesRegex(vr_startup.Refused, '^changed PID$'):
                self.gate.ready()

    def test_compositor_alone_times_out_under_the_original_deadline(self):
        self.mon.read.return_value = ''
        self.srv.read.return_value = ''
        self.rows = [self.rows[2]]
        self.state['deadline'] += 180  # The mutable guardian phase cannot extend the startup gate.
        with self.assertRaisesRegex(vr_startup.Refused, 'startup deadline expired'):
            self.gate.ready()
        self.assertNotIn('vrStartupAdmission', self.state)
        self.assertEqual(self.state['launchIntents'], {})

    def test_foreign_or_replaced_process_does_not_inherit_log_evidence(self):
        self.identities[13]['birth'] += 1
        with self.assertRaisesRegex(vr_startup.Refused, 'Foreign or unverified'):
            self.gate.ready()
        self.rows.append({'pid': 42, 'parent': 44, 'name': 'SkyrimVR.exe'})
        self.identities[13]['birth'] -= 1
        with self.assertRaisesRegex(vr_startup.Refused, 'already exists'):
            self.gate.ready()

    def test_known_missing_identity_is_pending_and_prevents_dispatch(self):
        self.identities.pop(10)
        self.assertIsNone(self.gate.sample())
        self.assertEqual(self.gate.pending_observation['state'], 'owned-identity-pending')

    def test_vr_launch_rejects_missing_pins_but_can_plan_without_launching(self):
        with self.assertRaisesRegex(runner.Blocked, 'requires SteamVR process custody'):
            vr_startup.require_configuration({'game_edition': 'vr'})
        with self.assertRaisesRegex(runner.Blocked, 'startup evidence'):
            vr_startup.require_configuration({'vr_process_custody': {'present': True}}, {})


class PublicSteamVRPreparationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        self.registration = self.folder / 'openvrpaths.vrpath'
        self.runtime = self.folder / 'Steam library' / 'SteamVR'
        self.logs = self.folder / 'logs'
        self.logs.mkdir()
        settings = self.folder / 'settings'
        settings.mkdir()
        self.paths = {'runtime': [str(self.runtime)], 'config': [str(settings)], 'log': [str(self.logs)]}
        self.registration.write_text(json.dumps(self.paths), encoding='utf-8-sig')
        self.images = {}
        for name, (relative, _) in vr_startup.custody.IMAGES.items():
            image = self.runtime / relative
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(f'Synthetic image {name}'.encode())
            self.images[name] = image

    def prepare(self, *options):
        with patch.object(runner.native, 'processes', side_effect=AssertionError('process discovery not allowed')), \
             patch.object(runner.subprocess, 'Popen', side_effect=AssertionError('launch not allowed')), \
             redirect_stdout(io.StringIO()) as stdout, redirect_stderr(io.StringIO()) as stderr:
            code = cli.main(['prepare-vr', '--openvr-paths', str(self.registration), *options])
        self.assertEqual(stderr.getvalue(), '')
        return code, json.loads(stdout.getvalue())

    def test_default_policy_accepts_the_registered_images_for_each_run(self):
        before = {path: path.read_bytes() for path in [self.registration, *self.images.values()]}
        code, result = self.prepare()
        self.assertEqual(code, 0)
        policy = {'mode': vr_startup.custody.CURRENT_MODE}
        self.assertEqual(result, {'vr_process_custody': policy})
        first, logs = vr_startup.preflight(policy, self.runtime, self.paths)
        self.assertEqual(first['mode'], vr_startup.custody.CURRENT_MODE)
        self.assertEqual(logs['monitorLog'], str(self.logs / 'vrmonitor.txt'))
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(list(self.logs.iterdir()), [])

        name = 'vrmonitor.exe'
        self.images[name].write_bytes(b'changed installed image')
        second, _ = vr_startup.preflight(policy, self.runtime, self.paths)
        self.assertEqual(first['imageSha256'][name], hashlib.sha256(before[self.images[name]]).hexdigest())
        self.assertEqual(second['imageSha256'][name], hashlib.sha256(b'changed installed image').hexdigest())
        self.assertEqual({key: value for key, value in first['imageSha256'].items() if key != name},
                         {key: value for key, value in second['imageSha256'].items() if key != name})

    def test_explicit_replay_policy_refuses_a_changed_installation(self):
        before = {path: path.read_bytes() for path in [self.registration, *self.images.values()]}
        code, result = self.prepare('--exact')
        self.assertEqual(code, 0)
        self.assertEqual(set(result), {'vr_process_custody'})
        policy = result['vr_process_custody']
        expected = {name: hashlib.sha256(before[path]).hexdigest() for name, path in self.images.items()}
        self.assertEqual(policy, {'mode': 'exact-steamvr-children-v1', 'images': expected,
                                  'runtime': str(self.runtime),
                                  'moduleSha256': hashlib.sha256(Path(vr_startup.custody.__file__).read_bytes()).hexdigest()})
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(list(self.logs.iterdir()), [])
        _, logs = vr_startup.preflight(policy, self.runtime, self.paths)
        self.assertEqual(logs['monitorLog'], str(self.logs / 'vrmonitor.txt'))
        self.images['vrmonitor.exe'].write_bytes(b'changed image')
        with self.assertRaisesRegex(ValueError, 'SteamVR runtime image changed'):
            vr_startup.preflight(policy, self.runtime, self.paths)

    def test_command_refuses_incomplete_or_unsupported_registration_without_partial_policy(self):
        for change, reason in (({'log': [str(self.folder / 'missing')]}, 'log directory'),
                               ({'external_drivers': [str(self.folder / 'custom')]}, 'External SteamVR drivers'),
                               ({'runtime': ['relative']}, 'absolute runtime')):
            self.registration.write_text(json.dumps({**self.paths, **change}), encoding='utf-8')
            with self.subTest(change=change):
                code, result = self.prepare()
                self.assertEqual(code, 2)
                self.assertEqual(result['result'], 'blocked')
                self.assertIn(reason, result['reason'])
                self.assertNotIn('vr_process_custody', result)
        self.registration.write_text(json.dumps(self.paths), encoding='utf-8')
        self.images['vrmonitor.exe'].unlink()
        code, result = self.prepare()
        self.assertEqual(code, 2)
        self.assertIn('vrmonitor.exe', result['reason'])
        self.assertNotIn('vr_process_custody', result)

    @unittest.skipUnless(os.name == 'nt', 'Public preflight CLI requires Windows')
    def test_unconfigured_vr_is_editable_but_preflight_reports_how_to_prepare(self):
        value = config.template('vr')
        value.update({name: str(self.folder / name) for name in config.REQUIRED})
        value['openvr_paths'] = str(self.registration)
        path = self.folder / 'config.json'
        path.write_text(json.dumps(value), encoding='utf-8')
        with patch.object(config.P, 'value', config.P.snapshot()), patch.object(runner, 'ROOT'), \
             patch.object(runner, 'RUNS'), patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner.native, 'processes', side_effect=AssertionError('startup policy missing')):
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli.main(['--config', str(path), 'config-check']), 0)
            self.assertTrue(json.loads(stdout.getvalue())['configurationValid'])
            with redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(cli.main(['--config', str(path), 'preflight', '--profile', 'Source']), 2)
            failure = json.loads(stdout.getvalue())['admission']['failure']
            self.assertEqual(failure['code'], 'missing_steamvr_custody')
            self.assertIn('prepare-vr', failure['reason'])


class RetainedExitTimestampTests(unittest.TestCase):
    def test_vr_parent_exit_requires_same_retained_signalled_object(self):
        expected = {'pid': 10, 'birth': 100, 'path': 'C:/SteamVR/bin/win64/vrserver.exe'}
        api = Mock()
        api.open.return_value = 42
        api.identity.return_value = expected
        api.wait.return_value = process_exit.WAIT_TIMEOUT
        api.process_filetimes.return_value = (100, 200)
        with process_exit.capture(expected, api=api) as parent:
            self.assertIsNone(parent.exact_exit_filetime())
            api.process_filetimes.assert_not_called()
            api.wait.return_value = process_exit.WAIT_OBJECT_0
            self.assertEqual(parent.exact_exit_filetime(), 200)
            api.process_filetimes.assert_called_once_with(42)
            api.process_filetimes.return_value = (101, 200)
            self.assertIsNone(parent.exact_exit_filetime())
        api.close.assert_called_once_with(42)
        self.assertIsNone(parent.exact_exit_filetime())
