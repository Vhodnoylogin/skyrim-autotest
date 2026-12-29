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

    def test_race_with_new_transfer_or_changed_profile_blocks_mutation(self):
        self.read.side_effect = [reading(), reading('busy', 2)]
        with self.assertRaisesRegex(Blocked, 'session changed'):
            stop.close(self.session, MANAGER)
        self.assertEqual(self.request.call_count, 2)
        self.read.side_effect = None
        self.request.side_effect = [self.live, dict(self.ping, profile='Another')]
        with self.assertRaisesRegex(Blocked, 'idle check failed'):
            stop.close(self.session, MANAGER)
        self.assertEqual(self.request.call_count, 4)
