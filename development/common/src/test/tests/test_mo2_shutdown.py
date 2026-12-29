"""Only an owned or explicitly selected manager may get a guarded close request."""
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import game_shutdown, mo2_shutdown as stop, mo2_downloads as channel, native
from skyrim_autotest.session_guard import Blocked

MANAGER = dict(pid=77, birth=123456, path=r'D:\instance\ModOrganizer.exe')
BOOT = dict(instanceId='a'*64, serverBootId='b'*32)


def reading(state='idle', seq=1):
    return dict(**BOOT, state=state, seq=seq, closeBlocked=state != 'idle', pid=77,
                birth=123456, updatedTickMs=777)


class ManagerClose(unittest.TestCase):
    def setUp(self):
        self.config = dict(mo2_exe=MANAGER['path'], profiles=r'D:\instance\profiles',
                           mods=r'D:\instance\mods', bridge_port=8930, game_edition='vr',
                           bridge_token='control.key', game=r'D:\game')
        self.state = dict(id='test', owned=[dict(role='mo2', identity=MANAGER)],
                          configuration=self.config, testProfileName='Test', mo2DownloadSession=BOOT)
        self.session = SimpleNamespace(state=self.state, guard_shutdown=Mock(), phase=Mock(), log=Mock(),
                                       save=Mock(), discover=Mock())
        self.live = dict(**BOOT, mo2Pid=77, profilesPath=self.config['profiles'],
                         capabilities={'guardedMO2Close': True})
        self.ping = dict(profile='Test', ok=True, busyKnown=True, busy=None,
                         game='SkyrimVR', modsPath=self.config['mods'])
        self.enterContext(patch.object(stop.Path, 'read_text', return_value='secret'))
        self.enterContext(patch.object(native, 'identity', return_value=MANAGER))
        self.enterContext(patch.object(native, 'alive', return_value=True))
        self.read = self.enterContext(patch.object(channel, 'snapshot', return_value=reading()))
        self.wait = self.enterContext(patch.object(channel, 'wait'))
        self.request = self.enterContext(patch.object(stop.transport, 'request'))
        self.request.side_effect = [self.live, self.ping, dict(requested=True)]
        self.retained = Mock()
        self.retained.snapshot.side_effect = [dict(status='running'), dict(status='exited')]
        self.enterContext(patch.object(stop.process_exit, 'capture', return_value=nullcontext(self.retained)))
        self.kill = self.enterContext(patch.object(native, 'terminate'))
        self.broad = self.enterContext(patch.object(native, 'close'))

    def tearDown(self):
        self.kill.assert_not_called()
        self.broad.assert_not_called()

    def test_two_transfers_settling_and_exit_without_native_fallback(self):
        self.read.side_effect = [reading('busy'), reading('busy', 2), reading('settling', 3),
                                 reading('idle', 4), reading('idle', 4)]
        game_shutdown.stop_owned_processes(self.session)
        self.assertEqual(self.wait.call_count, 3)
        self.assertEqual(self.request.call_count, 3)
        port, route, body = self.request.call_args.args
        self.assertEqual((port, route, body['target'], body['expectedDownloadSeq']), (8930, 'window', 'mo2', 4))
        self.assertEqual(body['expectedBirth'], MANAGER['birth'])
        self.assertEqual(body['expectedProfile'], 'Test')
        self.assertNotIn('secret', str(self.session.log.mock_calls))
        self.assertEqual([c.args for c in self.session.phase.call_args_list],
                         [('stop-and-restore-downloads', 645), ('stop-and-restore', 150)])

    def test_failed_or_partial_download_never_sends_close_even_before_dispatch(self):
        self.state.pop('mo2DownloadSession')
        self.state['seSkseDispatch'] = {'outcome': 'bridge-refused-before-start'}
        for state in ('failed', 'paused', 'unknown'):
            with self.subTest(state=state), self.assertRaisesRegex(Blocked, state):
                self.read.return_value = reading(state)
                game_shutdown.stop_owned_processes(self.session)
        self.request.assert_not_called()

    def test_lost_reply_needs_observed_exit_and_is_never_replayed(self):
        self.request.side_effect = [self.live, self.ping, OSError('lost')]
        self.retained.snapshot.side_effect = [dict(status='running'), dict(status='unavailable')]
        with self.assertRaisesRegex(Blocked, 'not confirmed'):
            game_shutdown.stop_owned_processes(self.session)
        self.assertEqual(self.request.call_count, 3)

    def test_explicit_restart_only_reopens_after_authorized_attempt(self):
        info = dict(bridgeSession=self.live, originalBridgeProfile='Test', idleMO2=MANAGER)
        self.state.update(preflight=info, owned=[])
        self.read.return_value = reading('paused')
        with self.assertRaises(Blocked):
            stop.close(self.session, MANAGER, restart=True)
        self.assertNotIn('reopenMO2', self.state)
        self.read.return_value = reading()
        self.request.side_effect = [self.live, self.ping, OSError('reply lost')]
        stop.close(self.session, MANAGER, restart=True)
        self.assertTrue(self.state['reopenMO2'])

    def test_missing_exit_or_timeout_preserves_the_original_manager(self):
        self.retained.snapshot.side_effect = None
        self.retained.snapshot.return_value = dict(status='running')
        with patch.object(stop, 'EXIT_WAIT', 0), self.assertRaisesRegex(Blocked, 'not confirmed'):
            game_shutdown.stop_owned_processes(self.session)
        self.assertEqual(self.request.call_count, 3)

    def test_borrowed_manager_or_changed_boot_never_receives_close(self):
        self.state['borrowedMO2'] = MANAGER
        with self.assertRaisesRegex(Blocked, 'borrowed'):
            game_shutdown.stop_owned_processes(self.session)
        self.state.pop('borrowedMO2')
        self.state['mo2DownloadSession'] = dict(BOOT, serverBootId='c'*32)
        with self.assertRaisesRegex(Blocked, 'session-changed'):
            game_shutdown.stop_owned_processes(self.session)
        self.request.assert_not_called()

    def test_new_transfer_before_post_requires_fresh_idle_and_target_checks(self):
        self.read.side_effect = [reading(), reading('busy', 2), reading('busy', 2), reading('settling', 3),
                                 reading('idle', 4), reading('idle', 4)]
        self.request.side_effect = [self.live, self.ping, self.live, self.ping, dict(requested=True)]
        stop.close(self.session, MANAGER)
        self.assertEqual([c.args[1] for c in self.request.call_args_list],
                         ['session', 'ping', 'session', 'ping', 'window'])
        self.assertEqual(self.request.call_args.args[2]['expectedDownloadSeq'], 4)

    def test_changed_profile_blocks_mutation(self):
        self.request.side_effect = [self.live, dict(self.ping, profile='Another')]
        with self.assertRaisesRegex(Blocked, 'idle check failed'):
            stop.close(self.session, MANAGER)
        self.assertEqual(self.request.call_count, 2)

    def test_wait_budget_does_not_restart_on_a_second_transfer(self):
        self.read.side_effect = [reading('busy'), reading('idle', 2), reading('busy', 3), reading('busy', 3)]
        clock = Mock()
        clock.monotonic.side_effect = [0, 0, stop.DOWNLOAD_WAIT + .01]
        with patch.object(stop, 'time', clock), self.assertRaisesRegex(Blocked, 'wait expired'):
            stop.close(self.session, MANAGER)
        self.session.phase.assert_called_once()
        self.assertEqual([c.args[1] for c in self.request.call_args_list], ['session', 'ping'])

    def test_new_boot_before_post_does_not_rearm_even_with_a_higher_sequence(self):
        self.read.side_effect = [reading(), dict(reading('busy', 2), serverBootId='c' * 32)]
        with self.assertRaisesRegex(Blocked, 'session changed'):
            stop.close(self.session, MANAGER)
        self.assertEqual(self.request.call_count, 2)

    def race(self, *, late=True, tamper=None):
        sent = []
        receipt = {}
        busy = reading('busy', 2)
        self.read.side_effect = [reading(), reading()] + [busy] * (2 if late else 1) + [
            reading('settling', 3), reading('idle', 4), reading('idle', 4)]
        states = ['running', 'running', 'unavailable'] if tamper else ['running'] * (3 if late else 2) + ['exited']
        self.retained.snapshot.side_effect = [dict(status=s) for s in states]

        def serve(port, route, body=None, **_):
            if route == 'session':
                return self.live
            if route == 'ping':
                return self.ping
            if route == 'window':
                sent.append(body)
                if len(sent) > 1:
                    return dict(requested=True)
                result = dict(pid=77, target='mo2', shutdownObserved=False, downloadSeq=1, requested=late)
                if not late:
                    result.update(applied=False, reason='downloadsChanged')
                receipt.update(id=BOOT['serverBootId'] + ':' + 'a' * 32, route='/window', terminal=True,
                               state='succeeded' if late else 'refused', operationId=body['operationId'],
                               httpStatus=200, result=result, stages=[])
                return dict(result, serverBootId=BOOT['serverBootId'], operation=receipt)
            self.assertEqual(route, 'operations?id=' + receipt['id'])
            status = dict(receipt, serverBootId=BOOT['serverBootId'], stages=[dict(stage='mo2CloseDeferredForDownloads')])
            return dict(status, **(tamper or {}))

        self.request.side_effect = serve
        with patch.object(stop.time, 'sleep'):
            stop.close(self.session, MANAGER)
        return sent

    def test_only_a_proven_deferral_rearms_with_a_new_key_and_fresh_observation(self):
        first, second = self.race()
        self.assertNotEqual(first['operationId'], second['operationId'])
        self.assertEqual((first['expectedDownloadSeq'], second['expectedDownloadSeq']), (1, 4))

    def test_early_refusal_has_no_scheduled_close_to_wait_for(self):
        self.assertEqual([b['expectedDownloadSeq'] for b in self.race(late=False)], [1, 4])
        self.assertFalse(any(c.args[1].startswith('operations') for c in self.request.call_args_list))

    def test_foreign_or_incomplete_receipt_never_allows_a_second_request(self):
        for mismatch in (dict(operationId='other'), dict(id='other'), dict(serverBootId='other'),
                         dict(terminal=False), dict(stages=[]), dict(route='/run'), dict(result={})):
            self.request.reset_mock()
            with self.subTest(mismatch=mismatch), self.assertRaisesRegex(Blocked, 'not confirmed'):
                self.race(tamper=mismatch)
            self.assertEqual([c.args[1] for c in self.request.call_args_list].count('window'), 1)
            self.assertEqual(sum(c.args[1].startswith('operations?') for c in self.request.call_args_list), 1)

    def test_missing_qt_evidence_uses_bounded_readback_and_never_replays(self):
        self.retained.snapshot.side_effect = None
        self.retained.snapshot.return_value = dict(status='running')
        self.read.return_value = reading('busy', 2)
        body = dict(expectedServerBootId=BOOT['serverBootId'], expectedPid=77, expectedDownloadSeq=1,
                    operationId='client')
        result = dict(target='mo2', pid=77, downloadSeq=1, requested=True, shutdownObserved=False)
        operation = dict(id=BOOT['serverBootId'] + ':' + 'e' * 32, operationId='client', terminal=True,
                         state='succeeded', httpStatus=200, route='/window', result=result, stages=[])
        reply = dict(result, serverBootId=BOOT['serverBootId'], operation=operation)
        for response, reads in ((dict(operation, serverBootId=BOOT['serverBootId']), 6), (OSError('lost'), 1)):
            with self.subTest(reads=reads), patch.object(stop, 'time') as clock:
                clock.monotonic.return_value = 0
                clock.sleep.side_effect = lambda seconds: setattr(clock.monotonic, 'return_value',
                                                                  clock.monotonic.return_value + seconds)
                self.request.reset_mock()
                self.request.side_effect = [reply] + [response] * reads
                with self.assertRaisesRegex(Blocked, 'not confirmed'):
                    stop._attempt(self.session, MANAGER, 8930, 'secret', body, False)
                self.assertEqual(clock.monotonic.return_value, stop.EXIT_WAIT)
                self.assertEqual(self.request.call_count, 1 + reads)
                self.assertEqual(sum(c.args[1] == 'window' for c in self.request.call_args_list), 1)
