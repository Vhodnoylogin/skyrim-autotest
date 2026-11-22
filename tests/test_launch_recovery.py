"""Offline end-to-end checks for read-only cleanup of a lost Bridge response."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import launch_lineage, launch_receipts, launch_recovery, restart_budget


class LaunchRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        token_file = Path(temp.name) / 'bridge-token'
        self.token = 'test-private-bridge-token'
        token_file.write_text(self.token, encoding='utf-8')
        self.boot = 'test-boot'
        self.operation = self.boot + ':' + 'a' * 32
        self.profile = 'Autotest-isolated'
        self.directory = r'D:\SkyrimSE'
        at = time.time() - 3
        birth = int((at + 1 + 11_644_473_600) * 10_000_000)
        self.manager = {'pid': 17, 'birth': birth - 20_000_000, 'path': r'D:\TestMO2\ModOrganizer.exe'}
        self.loader = {'pid': 24, 'birth': birth, 'path': self.directory + r'\skse64_loader.exe'}
        self.game = {'pid': 34, 'birth': birth + 30, 'path': self.directory + r'\SkyrimSE.exe'}
        self.session_reply = {'serverBootId': self.boot, 'instanceId': 'test-instance', 'mo2Pid': 17,
                              'profilesPath': r'D:\TestMO2\profiles', 'protocolVersion': 1,
                              'bridgeVersion': '2.3.7', 'capabilities': {'launchOperationEvidence': True,
                                  'expectedTargets': ['expectedProfile', 'expectedInstance', 'expectedServerBootId']}}
        reservation = launch_receipts.reserve('test-run', self.session_reply, self.manager, self.profile)
        self.ping = {'ok': True, 'game': 'SkyrimSE', 'profile': self.profile, 'modsPath': r'D:\TestMO2\mods'}
        state = {'id': 'test-run', 'phase': 'stop-and-restore', 'deadline': time.time() + 30,
                 'testProfileName': self.profile, 'owned': [{'role': 'mo2', 'identity': self.manager}],
                 'configuration': {'game_edition': 'se', 'game': self.directory, 'mo2_exe': self.manager['path'],
                                   'profiles': self.session_reply['profilesPath'], 'mods': self.ping['modsPath'],
                                   'bridge_port': 18882, 'bridge_token': str(token_file)},
                 'launchIntents': {'game': {'at': at, 'directory': self.directory}},
                 'seSkseDispatch': {'at': at, 'outcome': 'unknown', 'correlation': reservation},
                 'startupRecoveryUncertainty': {'outcome': 'unknown', 'restorationDeferred': True}}
        self.session = SimpleNamespace(state=state, lock=threading.RLock(), log=Mock(), save=Mock())
        self.tags = dict(launch_receipts.fields(reservation), operationRecordId=self.operation, key=self.boot + ':p1')
        self.closed = False
        self.child_retained = True
        self.prior_row = None
        self.routes = []
        self.native = SimpleNamespace(identity=self.identity, alive=lambda ident: self.identity(ident['pid']) == ident,
                                      processes=self.inventory, close=Mock(), terminate=Mock())

    def identity(self, pid):
        return {17: self.manager, 34: None if self.closed else self.game}.get(pid)

    def inventory(self):
        rows = [launch_lineage.SENTINEL, {'pid': 17, 'name': 'ModOrganizer.exe', 'parent': 9}]
        if not self.closed:
            rows.append({'pid': 34, 'name': 'SkyrimSE.exe', 'parent': 24})
        return rows

    def card(self, identity, role, alive, exit_time=None, **details):
        return dict(pid=identity['pid'], path=identity['path'], creationTime=identity['birth'], role=role,
                    alive=alive, exitTime=exit_time, exit=None if alive else 0, **details)

    def row(self):
        child = self.card(self.game, 'game', not self.closed, self.game['birth'] + 100 if self.closed else None,
                          evidence='parentChain', parentPid=self.loader['pid'])
        closed = self.card(self.loader, 'loader', False, self.loader['birth'] + 80, evidence='startApplicationHandle')
        return dict(self.tags, what='SKSE', pid=self.loader['pid'], process=closed, alive=False, exit=0,
                    gameChildren=[child] if self.child_retained else [],
                    gameAlive=not self.closed if self.child_retained else None)

    def request(self, port, route, *, token, timeout):
        self.assertEqual((port, token), (18882, self.token))
        self.assertTrue(0 < timeout <= 8)
        self.routes.append(route)
        if route in ('session', 'ping'):
            return copy.deepcopy(self.session_reply if route == 'session' else self.ping)
        if route == 'procs':
            return {'serverBootId': self.boot, 'procs': ([self.prior_row] if self.prior_row else []) + [self.row()]}
        if route.startswith('operations?id='):
            process = self.card(self.loader, 'loader', True, evidence='startApplicationHandle')
            receipt = dict(self.tags, process=process, serverBootId=self.boot, pid=self.loader['pid'],
                           binary='SKSE', op='run', started=True, applied=True, processHandleOwned=True)
            return dict(id=self.operation, route='/run', terminal=True, state='succeeded', httpStatus=200,
                        result=receipt, launch=self.row(), serverBootId=self.boot,
                        operationId=self.tags['operationId'], callerRunId=self.tags['callerRunId'])
        raise AssertionError('Unexpected recovery route: ' + route)

    def recover(self):
        answer = launch_recovery.recover_pending(self.session, request=self.request, native=self.native)
        self.native.close.assert_not_called()
        self.native.terminate.assert_not_called()
        return answer

    def test_authenticated_live_child_enters_normal_cleanup_without_a_gameplay_probe(self):
        self.assertTrue(self.recover())
        self.assertEqual(self.session.state['game'], self.game)
        self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'operation-readback')
        self.assertEqual(self.session.state['launchReadbackRecovery']['outcome'], 'live-process-bound')
        self.assertNotIn('startupRecoveryUncertainty', self.session.state)
        self.assertNotIn('port', self.session.state)
        self.assertEqual(self.session.state['phase'], 'stop-and-restore')

    def test_exact_retained_closed_game_clears_fence_without_claiming_it_as_live(self):
        self.closed = True
        self.assertTrue(self.recover())
        self.assertIn('closedProcessProof', self.session.state['launchLineage'])
        self.assertEqual(self.session.state['launchReadbackRecovery']['outcome'], 'closed-processes-bound')
        self.assertNotIn('game', self.session.state)
        route_count = len(self.routes)
        self.assertFalse(self.recover())
        self.assertEqual(len(self.routes), route_count)

    def test_no_retained_child_keeps_empty_native_inventory_behind_the_fence(self):
        self.closed, self.child_retained = True, False
        self.assertFalse(self.recover())
        self.assertTrue(launch_lineage.recovery_uncertainty(self.session.state)['processBindingPending'])
        self.assertEqual(self.session.state['launchReadbackRecovery']['outcome'], 'deferred')

    def test_abandoned_warm_record_retains_ordinal_and_updates_persisted_history(self):
        state = self.session.state
        original_dispatch = state['seSkseDispatch']
        original_at = original_dispatch['at'] - 2
        previous_loader = dict(self.loader, pid=23, birth=self.loader['birth'] - 1000)
        previous_game = dict(self.game, pid=33, birth=previous_loader['birth'] + 30)
        cfg, context = launch_lineage.verify_context(state, {'session': self.session_reply, 'ping': self.ping},
                                                     self.manager, native=self.native)
        self.prior_row = {'key': self.boot + ':p1', 'what': 'SKSE', 'pid': 23, 'alive': False,
                          'gameAlive': False,
                          'process': self.card(previous_loader, 'loader', False, previous_loader['birth'] + 80,
                                               evidence='startApplicationHandle'),
                          'gameChildren': [self.card(previous_game, 'game', False, previous_game['birth'] + 100,
                                                     evidence='parentChain', parentPid=23)]}
        self.tags['key'] = self.boot + ':p2'
        scenario = {'steps': [{'name': 'replace', 'tool': 'platform', 'args': {'operation': 'input.perform',
                               'request': {'action': 'restart_game'}}}]}
        plan = restart_budget.plan(scenario)
        original_lineage = {'schemaVersion': 1, 'status': 'admitted', 'runId': state['id'],
                            'configuration': cfg, 'context': context, 'manager': self.manager,
                            'key': self.prior_row['key'], 'loader': previous_loader,
                            'intent': {'at': original_at}, 'certificate': {'proof': {'game': previous_game}}}
        transition = {'stage': 'launching', 'ordinal': 1, 'completed': False, 'beforeGame': previous_game,
                      'plannedStep': plan['slots'][0], 'previousLaunchKey': self.prior_row['key'],
                      'previousClosed': self.prior_row, 'skseDispatch': dict(original_dispatch, ordinal=1)}
        state.update(seSkseDispatch={'at': original_at, 'outcome': 'response-observed'}, launchLineage=original_lineage,
                     ownedGameRestartCount=1, scenario=scenario, ownedGameRestartBudget=plan,
                     activeScenarioStep=plan['slots'][0], gameRestartTransition=transition,
                     gameRestartHistory=[copy.deepcopy(transition)])
        state['owned'].extend([{'role': 'loader', 'identity': previous_loader}, {'role': 'game', 'identity': previous_game}])
        self.closed, self.child_retained = True, False
        self.assertFalse(self.recover())  # Only the original replacement loader was recorded.
        self.session.state = json.loads(json.dumps(state))
        self.child_retained = True
        self.assertTrue(self.recover())
        after = self.session.state
        self.assertNotIn('game', after)
        self.assertEqual(after['launchLineage'], original_lineage)
        self.assertEqual(after['launchReadbackRecovery']['restartOrdinal'], 1)
        replacement_proof = after['gameRestartTransition']['launchLineage']['closedProcessProof']
        self.assertEqual(after['gameRestartHistory'][-1]['launchLineage']['closedProcessProof'], replacement_proof)

    def test_read_failure_preserves_status_and_does_not_log_token(self):
        with patch.object(launch_receipts, 'readback', side_effect=RuntimeError(self.token)):
            self.assertFalse(self.recover())
        self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'unknown')
        self.assertTrue(self.session.state['startupRecoveryUncertainty']['restorationDeferred'])
        self.assertNotIn(self.token, self.session.state['launchReadbackRecovery']['reason'])
        self.assertNotIn(self.token, str(self.session.log.call_args_list))

    def test_recovery_outside_cleanup_never_reads_mo2(self):
        self.session.state['phase'] = 'se-native-startup-events'
        self.assertFalse(self.recover())
        self.assertEqual(self.routes, [])


if __name__ == '__main__':
    unittest.main()
