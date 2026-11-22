"""Synthetic retained Bridge handles cannot become guessed game ownership."""
import copy
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import launch_lineage as lineage


EPOCH = 116_444_736_000_000_000
MANAGER = {'pid': 10, 'birth': EPOCH + 900 * 10_000_000, 'path': 'D:/MO2/ModOrganizer.exe'}
LOADER = {'pid': 20, 'birth': EPOCH + 1000 * 10_000_000 + 100, 'path': 'D:/SkyrimVR/sksevr_loader.exe'}
GAME = {'pid': 30, 'birth': LOADER['birth'] + 100, 'path': 'D:/SkyrimVR/SkyrimVR.exe'}
EXIT = GAME['birth'] + 100
BOOT = 'current-boot'


def process(identity, *, role, alive, exit_time=None, exit_code=None, **extra):
    return {'pid': identity['pid'], 'creationTime': identity['birth'], 'path': identity['path'],
            'role': role, 'alive': alive, 'exitTime': exit_time, 'exit': exit_code, **extra}


class LaunchLineageTests(unittest.TestCase):
    def setUp(self):
        self.clock = patch.object(lineage.time, 'monotonic', return_value=100.)
        self.wall = patch.object(lineage.time, 'time', return_value=1000.)
        self.clock.start(); self.wall.start()
        self.addCleanup(self.clock.stop); self.addCleanup(self.wall.stop)
        self.prepare()

    def prepare(self):
        self.session = SimpleNamespace(lock=threading.RLock(), save=Mock(), log=Mock(), state={
            'id': 'owned-run', 'configuration': {'game_edition': 'vr', 'mo2_exe': MANAGER['path'],
                'game': 'D:/SkyrimVR', 'profiles': 'D:/MO2/profiles', 'mods': 'D:/MO2/mods', 'bridge_port': 18982},
            'testProfileName': 'Autotest-owned', 'owned': [{'role': 'mo2', 'identity': MANAGER}],
            'launchIntents': {'game': {'at': 999.9, 'directory': 'D:/SkyrimVR'}},
            'phase': 'start-skse', 'deadline': 1180.})
        self.bridge = {'session': {'serverBootId': BOOT, 'instanceId': 'exact-instance', 'mo2Pid': 10,
                                   'profilesPath': 'D:/MO2/profiles', 'mutation': None},
                       'ping': {'ok': True, 'profile': 'Autotest-owned', 'game': 'SkyrimVR',
                                'modsPath': 'D:/MO2/mods', 'busy': {'pids': []}}}
        self.launch = {'key': BOOT + ':p2', 'pid': 20, 'serverBootId': BOOT, 'started': True,
            'applied': True, 'processHandleOwned': True,
            'process': process(LOADER, role='loader', alive=True, evidence='startApplicationHandle')}
        self.row = {'key': BOOT + ':p2', 'what': 'SKSE', 'pid': 20, 'alive': False, 'exit': 0,
            'process': process(LOADER, role='loader', alive=False, exit_time=EXIT, exit_code=0,
                               evidence='startApplicationHandle'),
            'gameAlive': True, 'gameChildren': [process(GAME, role='game', alive=True,
                                                      evidence='parentChain', parentPid=20)]}
        old = {**LOADER, 'pid': 19, 'birth': LOADER['birth'] - 10_000_000}
        self.old = {'key': BOOT + ':p1', 'what': 'SKSE', 'pid': 19, 'alive': False, 'exit': 0,
            'process': process(old, role='loader', alive=False, exit_time=LOADER['birth'] - 1, exit_code=0),
            'gameAlive': False, 'gameChildren': []}
        self.procs = {'serverBootId': BOOT, 'procs': [self.old, self.row]}
        self.identities = {10: MANAGER, 20: LOADER, 30: GAME}
        self.rows = [lineage.SENTINEL, {'pid': 10, 'parent': 1, 'name': 'ModOrganizer.exe'},
                     {'pid': 30, 'parent': 20, 'name': 'SkyrimVR.exe'}]
        self.native = SimpleNamespace(identity=Mock(side_effect=lambda pid: self.identities.get(pid)),
                                      alive=Mock(side_effect=lambda identity: self.identities.get(identity['pid']) == identity),
                                      processes=Mock(side_effect=lambda: copy.deepcopy(self.rows)))
        self.request = Mock(side_effect=self.read)

    def read(self, port, route, **kwargs):
        self.assertEqual(port, 18982)
        self.assertEqual(kwargs['token'], 'private-token')
        self.assertGreater(kwargs['timeout'], 0)
        self.assertLessEqual(kwargs['timeout'], 2)
        if route == 'procs':
            return copy.deepcopy(self.procs)
        reply = copy.deepcopy(self.bridge[route])
        if route == 'ping':
            reply['busy'] = {'changing': self.request.call_count}
        return reply

    def record(self):
        result = lineage.record(self.session, self.launch, self.bridge, MANAGER, native=self.native)
        self.identities[20] = None
        self.session.state['phase'] = 'wait-devbench'
        return result

    def observe(self, deadline=110.):
        return lineage.observe(self.session, 'private-token', deadline, request=self.request, native=self.native)

    def test_exact_key_with_old_closed_row_and_changing_busy_context_is_admitted_once(self):
        frozen = self.record()
        self.assertEqual(frozen['key'], BOOT + ':p2')
        self.assertEqual(frozen['runId'], 'owned-run')
        self.assertEqual(frozen['loader'], LOADER)
        self.assertEqual(frozen['manager'], MANAGER)
        self.assertEqual(self.session.state['owned'][-1], {'role': 'loader', 'identity': LOADER})
        self.assertNotIn('busy', frozen['context'])
        self.assertEqual(self.observe(), GAME)
        record = self.session.state['launchLineage']
        self.assertEqual(record['status'], 'admitted')
        self.assertEqual(record['certificate']['proof']['loaderExitTime'], EXIT)
        self.assertTrue(record['certificate']['noRestartOrReplay'])
        self.assertEqual(self.session.state['owned'][-1], {'role': 'game', 'identity': GAME})
        self.assertEqual(self.session.state['game'], GAME)
        self.assertEqual([call.args[1] for call in self.request.call_args_list].count('procs'), 2)
        with self.assertRaises(lineage.Refused):
            self.observe()
        self.assertEqual(sum(row['role'] == 'game' for row in self.session.state['owned']), 1)

    def test_known_live_loader_or_exited_loader_pending_child_does_not_claim_game(self):
        for live in (True, False):
            with self.subTest(live=live):
                self.prepare()
                self.record()
                self.row.update(alive=live, exit=None if live else 0, gameAlive=None, gameChildren=[])
                self.row['process'].update(alive=live, exitTime=None if live else EXIT, exit=None if live else 0)
                self.assertIsNone(self.observe())
                self.assertFalse(any(row['role'] == 'game' for row in self.session.state['owned']))
                self.assertEqual(self.session.state['launchLineage']['status'], 'recorded')

    def test_foreign_or_ambiguous_retained_certificate_never_grants_custody(self):
        def changed_boot(): self.procs['serverBootId'] = 'foreign'
        def duplicate(): self.procs['procs'].append(copy.deepcopy(self.row))
        def missing(): self.procs['procs'].remove(self.row)
        def late_birth(): self.row['gameChildren'][0]['creationTime'] = EXIT + 1
        def failed_loader(): self.row['exit'] = 1
        def indirect(): self.row['gameChildren'][0]['parentPid'] = 19
        def ambiguous(): self.row['gameChildren'].append(copy.deepcopy(self.row['gameChildren'][0]))
        def live_old(): self.old['alive'] = True
        def wrong_path(): self.row['gameChildren'][0]['path'] = 'D:/Other/SkyrimVR.exe'
        for change in (changed_boot, duplicate, missing, late_birth, failed_loader, indirect, ambiguous, live_old, wrong_path):
            with self.subTest(change=change.__name__):
                self.prepare(); self.record(); change()
                with self.assertRaises(lineage.Refused): self.observe()
                self.assertFalse(any(row['role'] == 'game' for row in self.session.state['owned']))

    def test_native_reuse_inventory_and_process_query_failures_are_not_adopted(self):
        changes = ('reused-parent', 'listed-parent-unqueryable', 'foreign-game', 'changed-game', 'wrong-parent')
        for change in changes:
            with self.subTest(change=change):
                self.prepare(); self.record()
                if change == 'reused-parent': self.identities[20] = {**LOADER, 'birth': EXIT + 1}
                elif change == 'listed-parent-unqueryable': self.rows.append({'pid': 20, 'parent': 10, 'name': 'sksevr_loader.exe'})
                elif change == 'foreign-game': self.rows.append({'pid': 40, 'parent': 1, 'name': 'SkyrimSE.exe'})
                elif change == 'changed-game': self.identities[30] = {**GAME, 'birth': EXIT + 1}
                elif change == 'wrong-parent': self.rows[-1]['parent'] = 19
                with self.assertRaises(lineage.Refused): self.observe()
                self.assertFalse(any(row['role'] == 'game' for row in self.session.state['owned']))

    def test_profile_boot_or_original_intent_change_is_terminal(self):
        for change in ('profile', 'boot', 'intent', 'phase', 'manager'):
            with self.subTest(change=change):
                self.prepare(); self.record()
                if change == 'profile': self.bridge['ping']['profile'] = 'User-profile'
                elif change == 'boot': self.bridge['session']['serverBootId'] = 'new-boot'
                elif change == 'intent': self.session.state['launchIntents']['game']['at'] += 1
                elif change == 'phase': self.session.state['phase'] = 'subject-running'
                elif change == 'manager': self.identities[10] = {**MANAGER, 'birth': LOADER['birth']}
                with self.assertRaises(lineage.Refused): self.observe()
                self.assertFalse(any(row['role'] == 'game' for row in self.session.state['owned']))

    def test_deadline_and_poll_bounds_do_not_restart_or_extend_wait(self):
        self.record()
        with self.assertRaises(lineage.Refused): self.observe(100.)
        self.request.assert_not_called()
        self.row.update(alive=True, exit=None, gameAlive=None, gameChildren=[])
        self.row['process'].update(alive=True, exitTime=None, exit=None)
        self.assertIsNone(self.observe(105.))
        self.assertEqual(self.session.state['launchLineage']['budget']['endMonotonic'], 105.)
        with patch.object(lineage.time, 'monotonic', return_value=106.):
            with self.assertRaises(lineage.Refused): self.observe(120.)
        self.session.state['launchLineage']['polls'] = 32
        with self.assertRaises(lineage.Refused): self.observe()

    def test_record_needs_owned_live_manager_exact_handle_and_original_boot(self):
        for change in ('handle', 'path', 'boot', 'manager', 'replay'):
            with self.subTest(change=change):
                self.prepare()
                if change == 'handle': self.launch['processHandleOwned'] = False
                elif change == 'path': self.launch['process']['path'] = 'D:/Other/sksevr_loader.exe'
                elif change == 'boot': self.launch['serverBootId'] = 'foreign'
                elif change == 'manager': self.identities[10] = None
                elif change == 'replay': self.session.state['launchLineage'] = {}
                with self.assertRaises(lineage.Refused):
                    lineage.record(self.session, self.launch, self.bridge, MANAGER, native=self.native)
                self.request.assert_not_called()

    def test_explicit_borrowed_manager_remains_unowned_and_bound_to_preflight_instance(self):
        self.session.state['owned'] = []
        self.session.state['borrowedMO2'] = copy.deepcopy(MANAGER)
        self.session.state['configuration']['reuse_test_profile'] = True
        self.session.state['preflight'] = {'bridgeSession': copy.deepcopy(self.bridge['session'])}
        self.record()
        self.assertEqual(self.observe(), GAME)
        self.assertEqual([row['role'] for row in self.session.state['owned']], ['loader', 'game'])
        for change in ('reuse', 'instance'):
            with self.subTest(change=change):
                self.prepare()
                self.session.state.update(owned=[], borrowedMO2=copy.deepcopy(MANAGER),
                    preflight={'bridgeSession': copy.deepcopy(self.bridge['session'])})
                self.session.state['configuration']['reuse_test_profile'] = change != 'reuse'
                if change == 'instance': self.session.state['preflight']['bridgeSession']['instanceId'] = 'old-instance'
                with self.assertRaises(lineage.Refused):
                    lineage.record(self.session, self.launch, self.bridge, MANAGER, native=self.native)
                self.assertFalse(self.session.state['owned'])


if __name__ == '__main__': unittest.main()
