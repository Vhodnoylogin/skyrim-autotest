"""Use only fake Bridge replies and a virtual deadline for launch reconciliation."""
import copy
from http.client import IncompleteRead
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from skyrim_autotest import launch_receipts as receipts


BOOT = 'boot-A'
ID = BOOT + ':' + 'e' * 32
MANAGER = {'pid': 70, 'birth': 99, 'path': 'D:/MO2/ModOrganizer.exe'}
GAME = 'D:/Skyrim SE'
PORT = 19111


class BridgeReceiptTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        for name, replacement in [('monotonic', lambda: self.now), ('sleep', self.advance)]:
            clock = patch.object(receipts.time, name, replacement)
            clock.start()
            self.addCleanup(clock.stop)
        self.bridge = {'session': {'serverBootId': BOOT, 'instanceId': 'test-installation', 'mo2Pid': MANAGER['pid'],
                                   'profilesPath': 'D:/MO2/profiles', 'bridgeVersion': '2.3.7', 'protocolVersion': 1,
                                   'capabilities': {'launchOperationEvidence': True,
                                                    'expectedTargets': ['expectedServerBootId', 'expectedInstance', 'expectedProfile']}},
                       'ping': {'ok': True, 'game': 'SkyrimSE', 'profile': 'Autotest-May', 'modsPath': 'D:/MO2/mods'}}
        self.session = SimpleNamespace(lock=RLock(), save=Mock(), log=Mock(), state={
            'id': 'TestRun-A', 'testProfileName': self.bridge['ping']['profile'],
            'owned': [{'role': 'mo2', 'identity': MANAGER}],
            'configuration': {'game_edition': 'se', 'bridge_port': PORT, 'game': GAME,
                              'mo2_exe': MANAGER['path'], 'profiles': 'D:/MO2/profiles', 'mods': 'D:/MO2/mods'},
        })
        self.reservation = receipts.reserve(self.session.state['id'], self.bridge['session'], MANAGER,
                                            self.session.state['testProfileName'])
        self.session.state['seSkseDispatch'] = {'outcome': 'unknown', 'correlation': self.reservation}
        self.native = SimpleNamespace(identity=lambda pid: MANAGER if pid == MANAGER['pid'] else None)
        pair = receipts.fields(self.reservation)
        immutable = {**pair, 'key': BOOT + ':p2', 'pid': 78, 'operationRecordId': ID}
        created = {'pid': 78, 'creationTime': 12345678, 'path': GAME + '/skse64_loader.exe',
                   'role': 'loader', 'evidence': 'startApplicationHandle'}
        self.launch = {**immutable, 'what': 'SKSE', 'process': dict(created, exitTime=12345679, alive=False)}
        self.result = {**immutable, 'serverBootId': BOOT, 'op': 'run', 'binary': 'SKSE', 'started': True,
                       'applied': True, 'processHandleOwned': True, 'process': dict(created, exitTime=None, alive=True)}
        self.status = {**pair, 'serverBootId': BOOT, 'route': '/run', 'id': ID, 'terminal': True,
                       'state': 'succeeded', 'httpStatus': 200, 'result': self.result, 'launch': self.launch}
        foreign = dict(self.launch, operationId='previous-operation', callerRunId='another-run')
        self.registry = {'serverBootId': BOOT, 'procs': [foreign, self.launch]}
        self.queries = []

    def advance(self, seconds):
        self.assertGreater(seconds, 0)
        self.now += seconds

    def get(self, port, route, body=None, *, token, timeout):
        self.assertEqual(port, PORT)
        self.assertIsNone(body)
        self.assertEqual(token, 'test-token')
        self.assertGreater(timeout, 0)
        self.assertLessEqual(timeout, 3.)
        self.queries.append(route)
        if route == 'procs':
            return copy.deepcopy(self.registry)
        if route.startswith('operations?'):
            self.assertEqual(parse_qs(urlparse(route).query), {'id': [ID]})
            return copy.deepcopy(self.status)
        return copy.deepcopy(self.bridge[route])

    def readback(self, **kwargs):
        return receipts.readback(self.session, 'test-token', self.reservation, 103.,
                                 request=self.get, native=self.native, **kwargs)

    def send_once(self, send):
        return receipts.send_once(self.session, send, 30., 'test-token', self.reservation, 103.,
                                  bridge=self.bridge, request=self.get, native=self.native)

    def test_returns_original_receipt_despite_fresh_exit_observation(self):
        accepted, current = self.readback()
        self.assertEqual(accepted, self.result)
        self.assertTrue(accepted['process']['alive'])
        self.assertEqual(current, self.bridge)
        self.assertEqual([route.split('?')[0] for route in self.queries],
                         ['session', 'ping', 'procs', 'operations', 'session', 'ping'])

    def test_timeout_does_not_resend_launch(self):
        send = Mock(side_effect=TimeoutError('POST response was lost'))
        self.assertEqual(self.send_once(send), (self.result, 'operation-readback'))
        send.assert_called_once_with(3.)

    def test_operator_denial_before_post_is_durable_without_operation_readback(self):
        state = self.session.state
        state['configuration']['game_edition'] = 'vr'
        state['vrSkseDispatch'] = state.pop('seSkseDispatch')
        self.bridge['ping']['game'] = 'SkyrimVR'
        error = receipts.DispatchNotSent('Qualification launch budget exhausted')
        send = Mock(side_effect=error)

        with self.assertRaises(receipts.DispatchNotSent) as caught:
            self.send_once(send)
        self.assertIs(caught.exception, error)
        self.assertEqual(self.queries, ['session', 'ping', 'session'])
        self.assertEqual(self.session.save.call_count, 2)
        dispatch = state['vrSkseDispatch']
        self.assertEqual(dispatch['outcome'], 'not-sent')
        self.assertEqual(dispatch['predispatchRefusal'], 'transport-admission')
        self.assertEqual(dispatch['reason'], str(error))
        self.assertIsNone(receipts.launch_lineage.recovery_uncertainty(state))
        with self.assertRaisesRegex(receipts.Refused, 'never replay'):
            self.send_once(send)
        send.assert_called_once_with(3.)

    def test_truncated_response_does_not_resend_launch(self):
        send = Mock(side_effect=IncompleteRead(b'{'))
        self.assertEqual(self.send_once(send), (self.result, 'operation-readback'))
        send.assert_called_once_with(3.)

    def test_pending_reply_uses_expected_opaque_id_without_a_second_dispatch(self):
        send = Mock(return_value={'pending': True, 'serverBootId': BOOT,
                                  'operation': dict(self.status, terminal=False, state='running')})
        result, outcome = self.send_once(send)
        self.assertEqual((result, outcome), (self.result, 'operation-readback'))
        self.assertEqual(self.session.state['seSkseDispatch']['operationRecordId'], ID)
        self.assertEqual(self.session.save.call_count, 2)
        send.assert_called_once()

    def test_pending_reply_persists_operation_id_in_the_exact_restart_slot(self):
        state = self.session.state
        pending = state.pop('seSkseDispatch')
        previous = {'ordinal': 1}
        state.update(gameRestartTransition={'ordinal': 2, 'skseDispatch': pending},
                     gameRestartHistory=[previous, {'ordinal': 2, 'skseDispatch': dict(pending)}])
        send = Mock(return_value={'pending': True, 'serverBootId': BOOT,
                                  'operation': dict(self.status, terminal=False, state='running')})
        self.registry['procs'] = []
        received = self.get
        def get(port, route, **kwargs):
            if route == 'procs':
                self.assertEqual(self.session.save.call_count, 2)
                self.assertEqual(state['gameRestartHistory'][1]['skseDispatch']['operationRecordId'], ID)
                self.assertEqual(state['gameRestartTransition']['skseDispatch']['operationRecordId'], ID)
            return received(port, route, **kwargs)
        self.get = get
        with self.assertRaisesRegex(receipts.Refused, 'deadline expired'):
            self.send_once(send)
        self.assertEqual(previous, {'ordinal': 1})

    def test_installed_hardware_requires_last_cold_scene_gate_before_post(self):
        state = self.session.state
        state['configuration']['game_edition'] = 'vr'
        state['driverBackend'] = 'hardware'
        state['vrSkseDispatch'] = state.pop('seSkseDispatch')
        self.bridge['ping']['game'] = 'SkyrimVR'
        send = Mock()
        with self.assertRaisesRegex(receipts.Refused, 'fresh cold-runtime scene'):
            self.send_once(send)
        self.assertEqual(state['vrSkseDispatch']['predispatchRefusal'], 'steamvr-hardware')
        self.assertEqual(state['vrSkseDispatch']['outcome'], 'not-sent')
        send.assert_not_called()

    def test_installed_hardware_keeps_last_scene_proof_and_posts_once(self):
        state = self.session.state
        state['configuration']['game_edition'] = 'vr'
        state['driverBackend'] = 'hardware'
        state['vrSkseDispatch'] = state.pop('seSkseDispatch')
        self.bridge['ping']['game'] = 'SkyrimVR'
        proof = {'recordSha256': 'a' * 64}

        def report(timeout):
            self.assertEqual(state['vrSkseDispatch']['dispatchHardwareProof'], proof)
            self.assertEqual(state['vrSkseDispatch']['dispatchHardwareProofSha256'], proof['recordSha256'])
            self.assertNotIn('dispatchRoomProof', state['vrSkseDispatch'])
            return self.result

        send, hardware_check = Mock(side_effect=report), Mock(return_value=proof)
        with patch('skyrim_autotest.vr_hardware.require_proof', return_value=proof) as require:
            result = receipts.send_once(self.session, send, 30., 'test-token', self.reservation, 103.,
                                        bridge=self.bridge, request=self.get, native=self.native,
                                        hardware_check=hardware_check)
            require.assert_called_once_with(state, proof)
        hardware_check.assert_called_once_with()
        send.assert_called_once()
        self.assertEqual(result, (self.result, 'response-observed'))

    def test_direct_reply_is_left_for_the_existing_lineage_validation(self):
        send = Mock(return_value=self.result)
        self.assertEqual(self.send_once(send), (self.result, 'response-observed'))
        send.assert_called_once()
        self.assertEqual(self.queries, ['session', 'ping', 'session'])
        checked = self.session.state['seSkseDispatch']['prelaunchTarget']
        self.assertEqual(checked['operationId'], self.reservation['operationId'])
        self.assertEqual(checked['context']['serverBootId'], BOOT)
        with self.assertRaisesRegex(receipts.Refused, 'never replay'):
            self.send_once(send)
        send.assert_called_once()

    def test_native_queued_version_drift_cannot_dispatch(self):
        from skyrim_autotest import bridge_environment
        state = self.session.state
        state['configuration']['bridge_environment'] = bridge_environment.SCHEMA
        state['launchNotice'] = dict(target=dict(edition='se',game=GAME+'/SkyrimSE.exe',gameVersion='1.5.97.0'))
        state['environmentLease'] = dict(gameVersion='1.6.640.0',game=dict(sha256='a'*64,size=123))
        send = Mock()
        with patch.object(bridge_environment, 'verify', return_value={}), \
             self.assertRaisesRegex(receipts.Refused, 'queued game and prepared game differ'):
            self.send_once(send)
        send.assert_not_called()
        self.assertEqual(state['seSkseDispatch']['predispatchRefusal'], 'game-version')
        self.assertEqual(state['seSkseDispatch']['outcome'], 'not-sent')

    def test_managed_cold_vr_dispatch_refuses_without_the_profile_verifier(self):
        state = self.session.state
        state['configuration'].update(game_edition='vr', root_builder={'mode': 'copy-5.1.1'})
        state['vrSkseDispatch'] = state.pop('seSkseDispatch')
        self.bridge['ping']['game'] = 'SkyrimVR'
        send = Mock()
        with self.assertRaisesRegex(receipts.Refused, 'copied profile verification is unavailable'):
            self.send_once(send)
        send.assert_not_called()
        self.assertEqual(state['vrSkseDispatch']['outcome'], 'not-sent')
        self.assertEqual(state['vrSkseDispatch']['predispatchRefusal'], 'root-builder-profile')

    def test_fresh_context_drift_is_not_sent(self):
        read = self.get

        def changed(port, route, **kwargs):
            actual = read(port, route, **kwargs)
            if self.queries == ['session', 'ping', 'session']:
                actual['serverBootId'] = 'boot-changed'
            return actual

        send = Mock()
        self.get = changed
        with self.assertRaisesRegex(receipts.Refused, 'changed before SKSE dispatch'):
            self.send_once(send)
        send.assert_not_called()
        self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'not-sent')
        self.assertIsNone(receipts.launch_lineage.recovery_uncertainty(self.session.state))

    def test_expiry_during_proof_save_is_not_sent(self):
        self.session.save.side_effect = lambda: self.advance(3.)
        send = Mock()
        with self.assertRaisesRegex(receipts.Refused, 'deadline expired'):
            self.send_once(send)
        send.assert_not_called()
        self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'not-sent')

    def test_shutdown_during_target_recording_is_not_sent(self):
        self.session.save.side_effect = lambda: self.session.state.update(phase='stop-and-restore')
        send = Mock()
        with self.assertRaisesRegex(receipts.Refused, 'shutdown began'):
            self.send_once(send)
        send.assert_not_called()
        self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'not-sent')

    def test_room_is_rechecked_after_bridge_reads_without_sending_when_it_is_lost(self):
        send = Mock()

        def room():
            self.assertEqual(self.queries, ['session', 'ping', 'session'])
            raise receipts.Refused('Room proof unavailable')

        with self.assertRaisesRegex(receipts.Refused, 'Room proof unavailable'):
            receipts.send_once(self.session, send, 30., 'test-token', self.reservation, 103.,
                               bridge=self.bridge, request=self.get, native=self.native, room_check=room)
        send.assert_not_called()
        self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'not-sent')

    def test_no_match_is_unknown_and_keeps_original_transport_exception(self):
        self.registry['procs'].pop()
        error = TimeoutError('original lost POST response')
        send = Mock(side_effect=error)
        with self.assertRaises(TimeoutError) as caught:
            self.send_once(send)
        self.assertIs(caught.exception, error)
        self.assertIsInstance(error.__cause__, receipts.Refused)
        self.assertFalse(any(route.startswith('operations?') for route in self.queries))
        self.assertEqual(self.now, 103.)
        send.assert_called_once()
        self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'unknown')
        self.assertTrue(receipts.launch_lineage.recovery_uncertainty(self.session.state)['restorationDeferred'])

    def test_active_readback_never_consumes_more_than_eight_extra_seconds(self):
        self.registry['procs'] = []
        send = Mock(side_effect=TimeoutError('original lost POST response'))
        with self.assertRaises(TimeoutError):
            receipts.send_once(self.session, send, 30., 'test-token', self.reservation, 250.,
                               bridge=self.bridge, request=self.get, native=self.native)
        self.assertEqual(self.now, 108.)
        send.assert_called_once_with(30.)

    def test_same_launch_id_cannot_link_a_different_caller(self):
        self.launch['callerRunId'] = 'testrun-A'
        with self.assertRaisesRegex(receipts.Refused, 'another caller'):
            self.readback()
        self.assertFalse(any(route.startswith('operations?') for route in self.queries))

    def test_duplicate_correlation_never_selects_a_registry_row(self):
        self.registry['procs'].append(dict(self.launch, key=BOOT + ':p3'))
        with self.assertRaisesRegex(receipts.Refused, 'ambiguous'):
            self.readback()
        self.assertFalse(any(route.startswith('operations?') for route in self.queries))

    def test_wrong_birth_in_original_receipt_never_establishes_custody(self):
        self.result['process']['creationTime'] += 1
        with self.assertRaisesRegex(receipts.Refused, 'retained registered SKSE process identity'):
            self.readback()

    def test_terminal_failure_after_registry_publication_is_not_launch_confirmation(self):
        self.status.update(state='failed', httpStatus=500)
        with self.assertRaisesRegex(receipts.Refused, 'successful handle-backed'):
            self.readback()

    def test_second_context_must_still_be_same_boot_and_instance(self):
        def switched(*args, **kwargs):
            reply = self.get(*args, **kwargs)
            if args[1] == 'session' and self.queries.count('session') > 1:
                reply['instanceId'] = 'different-installation'
            return reply
        with self.assertRaisesRegex(receipts.Refused, 'instance or test profile changed'):
            receipts.readback(self.session, 'test-token', self.reservation, 103., request=switched, native=self.native)

    def test_same_pending_correlation_cannot_change_opaque_id(self):
        with self.assertRaisesRegex(receipts.Refused, 'operation IDs differ'):
            self.readback(operation_record_id=BOOT + ':' + 'a' * 32)
        self.assertFalse(any(route.startswith('operations?') for route in self.queries))

    def test_pending_operation_can_settle_within_original_deadline(self):
        def settles(*args, **kwargs):
            reply = self.get(*args, **kwargs)
            if args[1].startswith('operations?') and self.now == 100.:
                reply.update(terminal=False, state='running')
            return reply
        accepted, _ = receipts.readback(self.session, 'test-token', self.reservation, 103., request=settles, native=self.native)
        self.assertEqual(accepted, self.result)
        self.assertEqual(self.now, 100.5)


if __name__ == '__main__':
    unittest.main()
