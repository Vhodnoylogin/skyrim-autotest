"""Cold and cross-edition launch regressions. No real board, Steam or Skyrim."""
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import admission_receipts, dashboard, devbench_startup as boot, runner, steam_restore as steam
from skyrim_autotest.launch_attempts import await_free_host
from skyrim_autotest.session_guard import Blocked


class HandoffTests(unittest.TestCase):
    def setUp(self):
        # Use the test's private Dashboard even if the host has another installation.
        self.enterContext(patch('skyrim_autotest.queue_client.current', return_value=dashboard))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.board = Path(tmp.name) / 'board.db'
        self.exe = Path(tmp.name) / 'Steam.exe'
        self.exe.write_bytes(b'fake')
        self.cfg = {'steam_exe': str(self.exe), 'allow_steam_client_restart': True}
        self.client = {'pid': 23, 'birth': 123, 'path': str(self.exe)}

    def test_foreign_manager_delays_first_position_without_closing_or_starting(self):
        trace = StringIO()
        with (patch.object(dashboard, '_busy_processes', side_effect=[['ModOrganizer.exe (321)'], []]) as busy,
              patch.object(dashboard.time, 'sleep'), redirect_stderr(trace)):
            notice = await_free_host('se', 'new', 'test', database=self.board)
        self.assertEqual(busy.call_count, 2)
        self.assertIn('waitingForHost', trace.getvalue())
        self.assertEqual(len(dashboard.operate(self.board, 'list')['notices']), 1)
        dashboard.withdraw(notice, 'se')

    def test_host_visibility_error_and_wait_timeout_withdraw_own_notice(self):
        for problem in (ValueError('unavailable'), ['SkyrimVR.exe (321)']):
            with (patch.object(dashboard, '_busy_processes', side_effect=[problem]),
                  self.assertRaises((ValueError, dashboard.LaunchQueued)), redirect_stderr(StringIO())):
                await_free_host('vr', 'new', 'test', timeout=0, database=self.board)
            self.assertEqual(dashboard.operate(self.board, 'list')['notices'], [])

    def test_registry_handoff_requires_same_client_and_verified_idle_inventory(self):
        with (patch.object(steam, 'clients', return_value=[self.client]) as clients,
              patch.object(steam, 'idle_inventory', side_effect=[steam.ClientBusy('app'), {'helpers': []}]),
              patch.object(steam.time, 'sleep'), patch.object(steam.subprocess, 'Popen') as start):
            result = steam.preflight(self.cfg)
            self.assertEqual(result['idleRechecks'], 1)
            self.assertEqual(set(result['clientTemp']), {'TEMP', 'TMP'})
            self.assertEqual(result['idleInventory'], {'helpers': []})
            self.assertEqual(clients.call_count, 2)
            start.assert_not_called()

    def test_busy_client_does_not_relax_steam_custody(self):
        for snapshots, error, code in (
                ([[self.client]] * 22, steam.ClientBusy('private'), 'steam_active_apps'),
                ([[self.client], [dict(self.client, birth=999)]], steam.ClientBusy('private'), 'steam_client'),
                ([[self.client]], RuntimeError('private'), 'steam_inventory')):
            with (patch.object(steam, 'clients', side_effect=snapshots),
                  patch.object(steam, 'idle_inventory', side_effect=error),
                  patch.object(steam.time, 'sleep'), self.assertRaises(Blocked) as caught):
                steam.preflight(self.cfg)
            receipt = admission_receipts.failure('preflight', caught.exception)
            self.assertEqual(receipt['code'], code)
            self.assertNotIn('private', str(receipt))

    def test_missing_file_driver_detected_before_posting(self):
        state = SimpleNamespace(runtime=self.exe.parent, value={'game_edition': 'vr'})
        with (patch.object(runner, 'P', state), patch.object(dashboard, 'await_turn') as post,
              self.assertRaisesRegex(Blocked, 'build-driver')):
            runner.dispatch('VR', 'test', requester='world')
        post.assert_not_called()


class FirstDispatchTests(unittest.TestCase):
    def setUp(self):
        self.clock = 0
        self.h = dict(pid=101, port=8999, exe='SkyrimSE.exe', vr=False, frame=4, ok=True,
                      lastTaskFrame=-1, lastLifecycle=None, pendingTasks=0)
        self.session = Mock(state={'game': {'pid': 101}, 'port': 8999,
                                   'devbenchStartup': {'healthSamples': [self.h]}})
        self.native = Mock()
        self.native.alive.return_value = True

    def wait(self, fn, deadline=10):
        def advance(t):
            self.clock += t
        def read(port, endpoint, **opts):
            self.assertEqual((port, endpoint), (8999, 'api/health'))
            return dict(self.h, **fn(self.clock))
        with patch.object(boot.time, 'monotonic', lambda: self.clock), patch.object(boot.time, 'sleep', advance):
            boot.wait_for_dispatch(self.session, deadline, request=read, native=self.native)

    def test_rendering_is_not_task_readiness(self):
        for vr in (True, False):
            self.h.update(vr=vr, exe='SkyrimVR.exe' if vr else 'SkyrimSE.exe')
            self.clock = 0
            self.wait(lambda t: dict(frame=int(t*60)+4, lastLifecycle='dataLoaded' if t>=2 else None))
            self.assertGreaterEqual(self.clock, 6)
            self.session.tool.assert_not_called()

    def test_known_completed_task_does_not_incur_cold_delay(self):
        self.wait(lambda t: {'lastTaskFrame': 4})
        self.assertEqual(self.clock, 0)

    def test_no_probe_on_lost_identity_stall_or_pending_work(self):
        for change in ({'pid': 9}, {'frame': 3}, {'port': 1}, {'vr': True},
                       {'lastLifecycle': 'dataLoaded'}, {'pendingTasks': 1, 'lastTaskFrame': 2}):
            self.clock = 0
            with self.assertRaises(Blocked):
                self.wait(lambda t: change)
        self.native.alive.return_value = False
        with self.assertRaises(Blocked):
            self.wait(lambda t: {'lastTaskFrame': 4})
        self.session.log.assert_not_called()
