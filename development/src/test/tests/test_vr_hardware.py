import copy
import hashlib
import json
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import raw_openvr, restart_budget, vr_hardware, vr_startup
from test_vr_startup import Clock


class HardwareFiles:
    def __init__(self, root):
        self.runtime = root / 'SteamVR'
        self.game = root / 'game'
        self.settings = root / 'config' / 'steamvr.vrsettings'
        self.registration = root / 'openvrpaths.vrpath'
        self.write(self.registration, json.dumps(
            {'runtime': [str(self.runtime)], 'config': [str(self.settings.parent)]}).encode())
        self.write_settings({})
        self.driver = self.runtime / 'drivers/lighthouse/bin/win64/driver_lighthouse.dll'
        self.game_api = self.game / 'openvr_api.dll'
        self.runtime_api = self.runtime / 'bin/win64/openvr_api.dll'
        self.pinned_files = {'driverSha256': (self.driver, b'installed lighthouse driver'),
                             'openvrApiSha256': (self.game_api, b'game OpenVR API'),
                             'runtimeApiSha256': (self.runtime_api, b'SteamVR OpenVR API')}
        pins = {'driver': 'lighthouse'}
        for key, (path, payload) in self.pinned_files.items():
            self.write(path, payload)
            pins[key] = hashlib.sha256(payload).hexdigest()
        self.config = {'game': str(self.game), 'vr_hardware': pins}

    @staticmethod
    def write(path, payload):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    def write_settings(self, value):
        self.write(self.settings, json.dumps(value).encode())

    def configured_route(self):
        return vr_hardware.configured_route(self.config, self.registration)

    @staticmethod
    def mapped_image(pin):
        path = Path(pin['path'])
        return {**pin, 'basis': vr_hardware.mapped_images.BASIS, 'mapping': {'base': '4096', 'size': '4096'},
                'backing': {'ntPath': r'\Device\HarddiskVolume1\fixture' + '\\' + path.name,
                            'physicalPath': str(path), 'volumeSerial': '1', 'fileId': '0000000000000001',
                            'size': str(path.stat().st_size), 'createdTime': '1', 'lastWriteTime': '1'}}


class HardwareRouteTests(unittest.TestCase):
    def setUp(self):
        self.files = HardwareFiles(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())

    def test_exact_driver_and_both_openvr_api_pins_are_required(self):
        files = self.files
        route = files.configured_route()
        self.assertEqual(route['mode'], vr_hardware.MODE)
        self.assertEqual(route['registration'], str(files.registration))
        self.assertEqual(route['settings'], str(files.settings))
        for label, key in (('driver', 'driverSha256'), ('openvrApi', 'openvrApiSha256'),
                           ('runtimeApi', 'runtimeApiSha256')):
            with self.subTest(pin=key):
                path, payload = files.pinned_files[key]
                self.assertEqual(route[label], {'path': str(path), 'sha256': files.config['vr_hardware'][key]})
                try:
                    files.write(path, b'unpinned bytes')
                    with self.assertRaisesRegex(ValueError, 'differs from its exact installed pin'):
                        files.configured_route()
                finally:
                    files.write(path, payload)
        del files.config['vr_hardware']['runtimeApiSha256']
        with self.assertRaisesRegex(ValueError, 'requires an installed non-null driver'):
            files.configured_route()

    def test_forced_null_other_driver_and_enabled_null_are_refused(self):
        for settings in ({'steamvr': {'forcedDriver': 'null'}},
                         {'steamvr': {'forcedDriver': 'other'}},
                         {'driver_null': {'enable': True}}):
            with self.subTest(settings=settings):
                self.files.write_settings(settings)
                with self.assertRaisesRegex(ValueError, 'enable null or force a different driver'):
                    self.files.configured_route()

    def test_benign_settings_write_is_recorded_only_after_initial_setup(self):
        files = self.files
        fields = {'steamvr': {'forcedDriver': 'lighthouse'}, 'driver_null': {'enable': False}}
        files.write_settings(fields)
        before = files.configured_route()
        state = {'configuration': files.config, 'preflight': {'vrHardware': before}}
        self.assertEqual(vr_hardware.recheck_route(state, before_setup=True), before)
        files.write_settings({**fields, 'unrelated': {'enabled': True}})
        after = vr_hardware.recheck_route(state)
        self.assertEqual(after['routing'], {'forcedDriver': 'lighthouse', 'nullEnabled': False,
                                            'sha256': hashlib.sha256(files.settings.read_bytes()).hexdigest()})
        self.assertNotEqual(before['routing']['sha256'], after['routing']['sha256'])
        with self.assertRaisesRegex(vr_startup.Refused, 'route changed'):
            vr_hardware.recheck_route(state, before_setup=True)
        files.write_settings({})
        with self.assertRaisesRegex(vr_startup.Refused, 'route changed'):
            vr_hardware.recheck_route(state)


class HardwareAdmissionTests(unittest.TestCase):
    def setUp(self):
        files = HardwareFiles(Path(self.enterContext(tempfile.TemporaryDirectory())).resolve())
        self.route = files.configured_route()
        self.game = files.game
        self.runtime = files.runtime
        self.clock = Clock()
        self.state = {'deadline': self.clock.time() + 10, 'launchIntents': {}, 'owned': [],
                      'configuration': files.config, 'driverBackend': 'hardware',
                      'preflight': {'runtime': str(self.runtime), 'vrHardware': self.route}}
        self.session = SimpleNamespace(state=self.state, log=Mock(), save=Mock())
        self.identities = {}
        self.rows = []
        for pid, name in enumerate(vr_startup.PRODUCERS, start=10):
            self.add_vr_process(pid, name)
        self.server = copy.deepcopy(self.identities[11])
        self.native = SimpleNamespace(identity=lambda pid: copy.deepcopy(self.identities.get(pid)),
                                      processes=lambda: copy.deepcopy(self.rows),
                                      modules=Mock(return_value=[self.route['driver']['path']]),
                                      close=Mock(), terminate=Mock())
        self.scene = {'scenePid': 0, 'headsetConnected': True, 'calibrationState': 1}
        self.driver_image = files.mapped_image(self.route['driver'])
        self.game_image = files.mapped_image(self.route['openvrApi'])
        self.scene_inventory = self.enterContext(patch.object(
            raw_openvr, 'scene_inventory', side_effect=lambda *_: copy.deepcopy(self.scene)))
        self.observe = self.enterContext(patch.object(
            vr_hardware.mapped_images, 'observe', side_effect=self.observe_mapping))
        self.enterContext(patch.object(vr_startup.custody, 'discover',
                                       side_effect=lambda *_: copy.deepcopy(self.rows)))
        self.gate = vr_hardware.Admission(self.session, self.native, self.clock)

    def add_vr_process(self, pid, name):
        relative, _ = vr_startup.custody.IMAGES[name]
        identity = {'pid': pid, 'birth': 100 + pid, 'path': str(self.runtime / relative)}
        self.identities[pid] = identity
        self.state['owned'].append({'role': 'vr', 'identity': copy.deepcopy(identity)})
        self.rows.append({'pid': pid, 'name': name, 'parent': 0})

    def observe_mapping(self, identity, pins, _, *, loader_paths, absent_modules):
        if identity == self.server:
            name = 'driver_lighthouse.dll'
            image = self.driver_image
            self.assertEqual(absent_modules, (vr_hardware.NULL,))
        else:
            self.assertEqual(identity, self.state['game'])
            name = 'openvr_api.dll'
            image = self.game_image
            self.assertEqual(absent_modules, ())
        self.assertEqual(pins, {name: image['sha256']})
        self.assertEqual(loader_paths, {name: image['path']})
        return {'images': {name: copy.deepcopy(image)}}

    def test_admitted_route_is_attached_to_the_only_dispatch_and_game_image(self):
        self.gate.ready()
        admitted = self.state['vrStartupAdmission']['proof']
        self.assertEqual(admitted['identities'], {
            name: self.identities[pid] for pid, name in enumerate(vr_startup.PRODUCERS, start=10)})
        self.assertEqual(admitted['scene'], self.scene)
        self.assertEqual(admitted['driver'], self.driver_image)
        self.assertIs(admitted['nullAbsent'], True)
        self.assertIs(admitted['roomSetupObserved'], False)

        def send(timeout):
            dispatch = self.state['vrSkseDispatch']
            self.assertEqual(dispatch['outcome'], 'unknown')
            self.assertEqual(dispatch['dispatchHardwareProof'], admitted)
            self.assertNotIn('dispatchRoomProof', dispatch)
            expected = restart_budget.digest({key: value for key, value in admitted.items()
                                              if key != 'recordSha256'})
            self.assertEqual(dispatch['dispatchHardwareProofSha256'], expected)
            self.assertGreaterEqual(dispatch['dispatchHardwareObservedAt'], dispatch['at'])
            self.assertEqual(self.state['launchIntents']['game']['directory'], str(self.game))
            self.assertGreater(timeout, 0)
            return {'started': True}

        send_once = Mock(side_effect=send)
        self.assertEqual(self.gate.dispatch(send_once, self.game), {'started': True})
        self.assertEqual(self.state['vrSkseDispatch']['outcome'], 'response-observed')
        with self.assertRaisesRegex(vr_startup.Refused, 'never replay'):
            self.gate.dispatch(send_once, self.game)
        send_once.assert_called_once()
        for call in self.scene_inventory.call_args_list:
            self.assertEqual(call.args[0], self.route['runtimeApi']['path'])

        game = {'pid': 32, 'birth': 132, 'path': str(self.game / 'SkyrimVR.exe')}
        self.identities[game['pid']] = game
        self.state['game'] = game
        self.scene['scenePid'] = game['pid']
        self.gate.confirm_game(game, time.monotonic() + 5)
        self.assertEqual(self.state['vrHardwareGameOpenVR'], {
            'mode': vr_hardware.MODE, 'game': game, 'vrserver': self.server, 'gameOpenVR': self.game_image,
            'scene': self.scene,
            'dispatchProofSha256': self.state['vrSkseDispatch']['dispatchHardwareProofSha256'],
            'deviceInput': 'not-observed'})
        self.assertEqual(vr_hardware.review(self.state), {
            'mode': vr_hardware.MODE, 'driverProofRecorded': True, 'gameOpenVRProofRecorded': True,
            'physicalControlEvidence': 'not-observed'})
        self.state['vrHardwareGameOpenVR']['scene']['scenePid'] = 412
        self.assertTrue(vr_hardware.review(self.state)['driverProofRecorded'])
        self.assertFalse(vr_hardware.review(self.state)['gameOpenVRProofRecorded'])

    def test_null_driver_never_dispatches(self):
        self.native.modules.return_value.append(str(self.runtime / 'bin/win64' / vr_hardware.NULL))
        send = Mock()
        with self.assertRaisesRegex(vr_startup.Refused, 'null driver is loaded'):
            self.gate.dispatch(send, self.game)
        send.assert_not_called()
        self.observe.assert_not_called()
        self.scene_inventory.assert_not_called()
        self.assertNotIn('vrSkseDispatch', self.state)

    def test_room_setup_blocks_initial_admission(self):
        self.add_vr_process(18, vr_startup.ROOM)
        self.assertIsNone(self.gate.sample())
        self.assertEqual(self.gate.pending_observation, {'state': 'room-setup-active'})
        self.observe.assert_not_called()
        self.assertNotIn('vrStartupAdmission', self.state)

    def test_room_setup_after_reservation_prevents_the_send(self):
        self.gate.ready()

        def add_room_after_reservation():
            if not any(row['pid'] == 18 for row in self.rows):
                self.add_vr_process(18, vr_startup.ROOM)

        self.session.save.side_effect = add_room_after_reservation
        send = Mock()
        with self.assertRaisesRegex(vr_startup.Refused, 'startup conditions changed'):
            self.gate.dispatch(send, self.game)
        send.assert_not_called()
        self.assertEqual(self.state['vrSkseDispatch']['outcome'], 'not-sent')
        self.assertNotIn('dispatchHardwareProof', self.state['vrSkseDispatch'])

    def test_replaced_producer_prevents_the_send(self):
        self.gate.ready()
        self.identities[self.server['pid']]['birth'] += 1
        send = Mock()
        with self.assertRaisesRegex(vr_startup.Refused, 'Foreign or unverified SteamVR process'):
            self.gate.dispatch(send, self.game)
        send.assert_not_called()
        self.assertNotIn('vrSkseDispatch', self.state)

    def test_headset_and_calibration_must_be_observed(self):
        for changes in ({'headsetConnected': False, 'calibrationState': 1},
                        {'headsetConnected': True, 'calibrationState': 200}):
            with self.subTest(changes=changes):
                self.scene.update(changes)
                self.assertIsNone(self.gate.sample())
                self.assertEqual(self.gate.pending_observation, {'state': 'headset-or-calibration-pending'})
        self.assertNotIn('vrStartupAdmission', self.state)

    def test_foreign_scene_refuses_dispatch_and_preserves_runtime(self):
        self.scene['scenePid'] = 412
        send = Mock()
        with self.assertRaisesRegex(vr_startup.Refused, 'active scene; preserving the runtime'):
            self.gate.dispatch(send, self.game)
        send.assert_not_called()
        self.assertNotIn('vrSkseDispatch', self.state)
        self.session.log.assert_any_call('vr-hardware-foreign-scene-observed', scenePid=412, server=self.server)

    def test_guard_close_refuses_runtime_with_a_new_scene(self):
        vr_hardware.guard_close(self.session, self.native)
        self.scene['scenePid'] = 412
        with self.assertRaisesRegex(vr_startup.Refused, 'active scene; preserving the runtime'):
            vr_hardware.guard_close(self.session, self.native)
        self.native.close.assert_not_called()
        self.native.terminate.assert_not_called()
        self.session.log.assert_any_call('vr-hardware-foreign-scene-observed', scenePid=412, server=self.server)


    def test_close_guard_allows_only_the_owned_room_while_it_has_the_scene(self):
        self.add_vr_process(18, vr_startup.ROOM)
        room = self.identities[18]
        monitor = next(ident for ident in self.identities.values()
                       if Path(ident['path']).name == 'vrmonitor.exe')
        self.scene['scenePid'] = room['pid']
        custody = {'shutdownDeadline': {'monotonic': time.monotonic() + 5, 'wall': time.time() + 5},
                   'shutdownIntents': [{'identity': monitor, 'outcome': 'unknown'}]}
        self.state['vrProcessCustody'] = custody
        transport = vr_hardware.CloseGuard(self.session, self.native)
        with self.assertRaisesRegex(vr_startup.Refused, 'active scene'):
            transport.close(monitor)
        self.assertEqual(custody['shutdownIntents'], [])
        self.assertEqual(custody['hardwareCloseRefusals'][0]['outcome'], 'not-sent')
        self.native.close.assert_not_called()
        custody['shutdownIntents'] = [{'identity': room, 'outcome': 'unknown'}]
        transport.close(room)
        self.native.close.assert_called_once_with(room)
        self.assertEqual(custody['shutdownIntents'][0]['outcome'], 'unknown')

    def test_owned_close_transport_uncertainty_is_retained(self):
        monitor = next(ident for ident in self.identities.values()
                       if Path(ident['path']).name == 'vrmonitor.exe')
        custody = {'shutdownDeadline': {'monotonic': time.monotonic() + 5, 'wall': time.time() + 5},
                   'shutdownIntents': [{'identity': monitor, 'outcome': 'unknown'}]}
        self.state['vrProcessCustody'] = custody
        self.native.close.side_effect = OSError('uncertain window message')
        with self.assertRaisesRegex(OSError, 'uncertain window'):
            vr_hardware.CloseGuard(self.session, self.native).close(monitor)
        self.assertEqual(custody['shutdownIntents'][0]['outcome'], 'unknown')
        self.assertNotIn('hardwareCloseRefusals', custody)

if __name__ == '__main__':
    unittest.main()
