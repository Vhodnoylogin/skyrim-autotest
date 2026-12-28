"""Offline checks of the correlated launch recovery contract."""
import copy
from itertools import product
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import launch_lineage, launch_receipts, launch_recovery, launch_refusal, restart_budget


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
        self.session.dir = Path(temp.name)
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

    def prepare_busy_refusal(self, version='2.3.8'):
        self.closed = True
        state = self.session.state
        dispatch = state['seSkseDispatch']
        self.session_reply.update(bridgeVersion=version, bridgeBuildSha256='b' * 64, mutation=None)
        self.ping.update(busy=None, busyKnown=True, mainThread='ok')
        cfg, context = launch_lineage.verify_context(state, {'session': self.session_reply, 'ping': self.ping},
                                                     self.manager, native=self.native)
        target = {'runId': state['id'], 'bridgePort': cfg['bridgePort'], 'manager': self.manager,
                  'context': context, 'bridgeVersion': version, 'operationId': self.tags['operationId'],
                  'observedAt': dispatch['at'] + .1}
        dispatch.update(outcome='response-observed', prelaunchTarget=target, prelaunchTargetRequired=True)
        body = {'op': 'run', 'applied': False, 'busy': True, 'reason': 'busy', 'blocked': 'launch', 'why': 'busy',
                'running': {'processScanComplete': True, 'pids': [], 'mo2Run': []}}
        operation = dict(launch_receipts.fields(dispatch['correlation']), id=self.operation, route='/run',
                         terminal=True, state='refused', httpStatus=200, result=body,
                         stages=[{'stage': stage, 'monotonicSec': tick} for tick, stage in
                                 enumerate(('accepted', 'running', 'refused'))])
        self.refusal_rows = [
            {'kind': 'phase', 'name': 'start-skse', 'at': dispatch['at'] - .1},
            {'kind': 'skse-predispatch-bridge-verified', 'at': dispatch['at'] + .1, **target},
            {'kind': 'mo2-launch', 'at': dispatch['at'] + .2,
             'result': dict(body, operation=operation, serverBootId=self.boot)}
        ]
        self.refusal_status = dict(copy.deepcopy(operation), serverBootId=self.boot)
        self.refusal_procs = {'serverBootId': self.boot, 'procs': [], 'launchedByMO2': [], 'running': 0, 'busy': None}

        def request(port, route, *, token, timeout):
            self.assertEqual((port, token), (18882, self.token))
            self.assertTrue(0 < timeout <= 8)
            self.routes.append(route)
            replies = {'session': self.session_reply, 'ping': self.ping, 'procs': self.refusal_procs,
                       'operations?id=test-boot%3A' + 'a' * 32: self.refusal_status}
            return copy.deepcopy(replies[route])

        self.request = request

    def write_refusal_journal(self):
        (self.session.dir / 'steps.jsonl').write_text(
            ''.join(json.dumps(row) + '\n' for row in self.refusal_rows), encoding='utf-8')

    def test_initial_se_busy_refusal_discharges_the_dispatch_without_launch_or_process_action(self):
        self.prepare_busy_refusal()
        self.write_refusal_journal()
        self.assertTrue(self.recover())
        state = self.session.state
        dispatch = state['seSkseDispatch']
        self.assertEqual(dispatch['outcome'], launch_refusal.OUTCOME)
        proof = dispatch['refusalProof']
        self.assertEqual(proof['originalJournal']['line'], 3)
        self.assertEqual(proof['operationRecordId'], self.operation)
        self.assertEqual(len(proof['readback']['observations']), 2)
        self.assertEqual(self.routes, ['session', 'ping', 'procs', 'operations?id=test-boot%3A' + 'a' * 32,
                                       'session', 'ping', 'procs'])
        self.assertIsNone(launch_lineage.recovery_uncertainty(state))
        self.assertNotIn('game', state)
        self.assertNotIn('startupRecoveryUncertainty', state)
        self.assertFalse(self.recover())
        proof['readback']['observations'][1]['bridgeProcesses']['launchedByMO2'] = [24]
        self.assertTrue(launch_lineage.recovery_uncertainty(state)['restorationDeferred'])

    def test_bridge_239_refusal_binds_both_samples_and_rejects_foreign_proof(self):
        self.prepare_busy_refusal('2.3.9')
        self.write_refusal_journal()
        self.assertTrue(self.recover())
        state = self.session.state
        dispatch = state['seSkseDispatch']
        self.assertEqual(dispatch['outcome'], launch_refusal.OUTCOME)
        self.assertIsNone(launch_lineage.recovery_uncertainty(state))
        samples = dispatch['refusalProof']['readback']['observations']
        self.assertEqual([row['context']['bridgeVersion'] for row in samples], ['2.3.9', '2.3.9'])
        for sample in samples:
            for field, value in [('bridgeVersion', '2.3.8'), ('instanceId', 'foreign')]:
                with self.subTest(field=field), patch.dict(sample['context'], {field: value}):
                    self.assertFalse(launch_refusal.valid(state, dispatch))
        with patch.dict(samples[1], bridgeBuildSha256='c' * 64):
            self.assertFalse(launch_refusal.valid(state, dispatch))
        with patch.dict(dispatch['prelaunchTarget'], bridgeVersion='2.3.8'):
            self.assertFalse(launch_refusal.valid(state, dispatch))

    def test_unrecognized_bridge_versions_cannot_prove_a_busy_refusal(self):
        for version in ('2.3.7', '2.3.10', '2.4.9', '2.3.9-dev'):
            with self.subTest(version=version):
                self.prepare_busy_refusal(version)
                self.write_refusal_journal()
                dispatch = self.session.state['seSkseDispatch']
                proof = launch_refusal.observe(self.session, dispatch, time.monotonic() + 8,
                                               read=self.request, token=self.token, native=self.native)
                self.assertIsNone(proof)
                self.assertEqual(self.routes, [])

    def test_busy_refusal_keeps_the_fence_on_conflicting_original_or_current_evidence(self):
        controls = {
            'duplicate-original': lambda: self.refusal_rows.append(self.refusal_rows[-1]),
            'journal-version': lambda: self.refusal_rows[1].update(bridgeVersion='2.3.9'),
            'current-version': lambda: self.session_reply.update(bridgeVersion='2.3.9'),
            'wrong-boot': lambda: self.refusal_status.update(serverBootId='new-boot'),
            'wrong-operation': lambda: self.refusal_status.update(operationId='other'),
            'not-terminal': lambda: self.refusal_status.update(terminal=False),
            'attempt-with-handle': lambda: self.refusal_status.update(launch={'pid': 24}),
            'retained-loader': lambda: self.refusal_procs['procs'].append({'pid': 24}),
            'unknown-busy': lambda: self.ping.update(busyKnown=False),
            'active-mutation': lambda: self.session_reply.update(mutation={'op': '/run'}),
            'foreign-game': lambda: setattr(self, 'closed', False),
            'manager-identity-changed': lambda: setattr(self.native, 'identity', lambda _: None),
        }
        original_native = self.native.identity
        for label, change in controls.items():
            with self.subTest(label=label):
                self.native.identity = original_native
                self.prepare_busy_refusal()
                change()
                self.write_refusal_journal()
                self.assertFalse(self.recover())
                self.assertTrue(launch_lineage.recovery_uncertainty(self.session.state)['restorationDeferred'])
                self.assertEqual(self.session.state['seSkseDispatch']['outcome'], 'response-observed')
                self.assertNotIn('refusalProof', self.session.state['seSkseDispatch'])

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

    def test_only_the_closed_game_of_the_matching_dispatch_can_supply_log_times(self):
        self.closed = True
        self.assertTrue(self.recover())
        state = self.session.state
        entry = state['launchLineage']['closedProcessProof']['entry']
        child = entry['gameChildren'][0]
        child['exit'] = 1
        self.assertEqual(launch_lineage.closed_log_lifetime(state, state), (self.game, child['exitTime'], 1))
        for row, key, value in ((entry, 'operationId', 'other'), (child, 'alive', True),
                                (child, 'parentPid', 100), (child, 'path', self.loader['path']),
                                (child, 'exitTime', None), (state, 'owned', [])):
            with self.subTest(key=key), patch.dict(row, {key: value}):
                with self.assertRaises(launch_lineage.Refused):
                    launch_lineage.closed_log_lifetime(state, state)
        self.assertNotIn('game', state)

    def test_no_retained_child_keeps_empty_native_inventory_behind_the_fence(self):
        self.closed, self.child_retained = True, False
        self.assertFalse(self.recover())
        self.assertTrue(launch_lineage.recovery_uncertainty(self.session.state)['processBindingPending'])
        self.assertEqual(self.session.state['launchReadbackRecovery']['outcome'], 'deferred')

    def record_direct_reply(self, edition):
        state = self.session.state
        if edition == 'vr':
            self.ping['game'] = 'SkyrimVR'
            self.loader['path'] = self.directory + r'\sksevr_loader.exe'
            self.game['path'] = self.directory + r'\SkyrimVR.exe'
            state['configuration']['game_edition'] = 'vr'
            state['vrSkseDispatch'] = state.pop('seSkseDispatch')
        dispatch = state[edition + 'SkseDispatch']
        dispatch['outcome'] = 'response-observed'
        state['phase'] = 'start-skse'
        launch = self.request(18882, 'operations?id=fixture', token=self.token, timeout=1.)['result']
        self.routes.clear()
        launch_lineage.record(self.session, launch, {'session': self.session_reply, 'ping': self.ping},
                              self.manager, native=self.native)
        state['phase'] = 'stop-and-restore'

    def test_direct_vr_receipt_requires_exact_child_evidence(self):
        self.record_direct_reply('vr')
        self.closed, self.child_retained = True, False
        state = self.session.state
        self.assertTrue(launch_lineage.recovery_uncertainty(state)['processBindingPending'])
        self.assertFalse(self.recover())
        self.assertTrue(launch_lineage.recovery_uncertainty(state)['processBindingPending'])
        self.child_retained = True
        self.assertTrue(self.recover())
        self.assertIsNone(launch_lineage.recovery_uncertainty(state))
        self.assertIn('closedProcessProof', state['launchLineage'])
        self.assertNotIn('game', state)
        self.assertEqual(state['vrSkseDispatch']['outcome'], 'response-observed')
        self.assertTrue(self.routes)
        self.assertTrue(all(route in ('session', 'ping', 'procs') for route in self.routes))

    def test_direct_se_receipt_can_bind_a_live_child_during_shutdown(self):
        self.record_direct_reply('se')
        self.assertTrue(self.recover())
        state = self.session.state
        self.assertEqual(state['game'], self.game)
        self.assertEqual(state['seSkseDispatch']['outcome'], 'response-observed')
        self.assertNotIn('startupRecoveryUncertainty', state)
        self.assertTrue(all(route in ('session', 'ping', 'procs') for route in self.routes))

    def test_direct_receipt_cannot_close_with_another_operations_child(self):
        self.record_direct_reply('vr')
        self.closed = True
        self.tags['operationId'] = 'other-operation'
        self.assertFalse(self.recover())
        state = self.session.state
        self.assertNotIn('closedProcessProof', state['launchLineage'])
        self.assertTrue(launch_lineage.recovery_uncertainty(state)['processBindingPending'])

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


class RecoveryAxiomTests(unittest.TestCase):
    def test_correlated_dispatch_recovery_against_exhaustive_boolean_projection(self):
        # Exercise the real predicate for every combination of this projection.
        for edition, outcome, child, owned, time_match, operation_match in product(
                ('se', 'vr', 'restart'), (None, 'not-sent', 'unknown', 'response-observed', 'operation-readback'),
                ('absent', 'unbound', 'closed', 'admitted'), (False, True), (False, True), (False, True)):
            case = (edition, outcome, child, owned, time_match, operation_match)
            with self.subTest(case=case):
                state = {'id': 'A', 'owned': [{'role': 'loader', 'identity': {'pid': 21}}] if owned else []}
                scope, key = state, edition + 'SkseDispatch'
                if edition == 'restart':
                    scope, key = {'ordinal': 2, 'previousLaunchKey': 'boot:p1'}, 'skseDispatch'
                    state.update(ownedGameRestartCount=2, gameRestartTransition=scope)
                if outcome is not None:
                    scope[key] = {'outcome': outcome, 'at': 1, 'ordinal': 2,
                                  'correlation': {'callerRunId': 'A', 'operationId': 'op', 'serverBootId': 'boot'}}
                if child != 'absent':
                    lineage = {'schemaVersion': 1, 'runId': 'A', 'loader': {'pid': 21},
                               'status': 'admitted' if child == 'admitted' else 'recorded',
                               'intent': {'at': 1 if time_match else 2}, 'context': {'serverBootId': 'boot'},
                               'restartOrdinal': 2, 'previousLaunchKey': 'boot:p1',
                               'operation': {'callerRunId': 'A', 'operationId': 'op' if operation_match else 'other',
                                             'operationRecordId': 'boot:' + 'a' * 32}}
                    if child == 'closed':
                        lineage['closedProcessProof'] = {'boot': 'boot', 'entry': {}}
                    scope['launchLineage'] = lineage
                # Permission predicate from the specification, independent of receipt source.
                expect_clear = outcome in (None, 'not-sent') or (
                    outcome in ('response-observed', 'operation-readback') and
                    child in ('closed', 'admitted') and all((owned, time_match, operation_match)))
                self.assertEqual(launch_lineage.recovery_uncertainty(state) is None, expect_clear)


if __name__ == '__main__':
    unittest.main()
