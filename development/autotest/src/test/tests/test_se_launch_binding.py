"""Exercise SE startup and cleanup with synthetic Bridge and process observations."""

import copy
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import editions, launch_lineage, native, runner

from test_bridge_vfs import absence_pins, missing_row, observation


TARGET_FIELDS = ['expectedServerBootId', 'expectedInstance', 'expectedProfile']
FILETIME_EPOCH = 116444736000000000


class SELaunchBindingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        root_mo2, root_game = root / 'MO2', root / 'Game'
        root_mo2.mkdir()
        root_game.mkdir()
        ini = root_mo2 / 'ModOrganizer.ini'
        ini.write_text(
            '[customExecutables]\n1\\title=SKSE\n'
            f'1\\binary={root_game / "skse64_loader.exe"}\n1\\workingDirectory={root_game}\n',
            encoding='utf-8',
        )
        token = root_mo2 / 'bridge-token'
        token.write_text('test-token', encoding='ascii')
        paths = {'mo2': root_mo2, 'mo2_exe': root_mo2 / 'ModOrganizer.exe', 'mo2_ini': ini,
                 'game': root_game, 'profiles': root_mo2 / 'profiles', 'mods': root_mo2 / 'mods',
                 'bridge_token': token}
        self.runtime = root / 'runtime.json'
        self.configuration = {
            **{name: str(path) for name, path in paths.items()}, 'game_edition': 'se',
            'bridge_port': 18982, 'se_new_game_ui': True, 'devbench_runtime_files': [str(self.runtime)],
        }
        self.wall, self.monotonic = 1700000000., 20.
        birth = FILETIME_EPOCH + int(self.wall * 10_000_000)
        self.manager = {'pid': 100, 'birth': birth - 1, 'path': str(paths['mo2_exe'])}
        self.loader = {'pid': 101, 'birth': birth + 1, 'path': str(root_game / 'skse64_loader.exe')}
        self.game = {'pid': 102, 'birth': birth + 2, 'path': str(root_game / 'SkyrimSE.exe')}
        self.identities = {}
        self.parent = self.loader['pid']
        self.calls, self.mode = [], 'success'
        self.frames = iter((5, 6, 8))
        self.profile, self.boot, self.instance = 'Autotest-SE', 'test-boot', 'test-instance'
        self.bridge = {
            'serverBootId': self.boot, 'instanceId': self.instance, 'mo2Pid': self.manager['pid'],
            'profilesPath': str(paths['profiles']), 'protocolVersion': 1, 'bridgeVersion': '2.3.7',
            'capabilities': {'launchOperationEvidence': True, 'expectedTargets': TARGET_FIELDS[:],
                             'vfsBatchVerification': True},
        }
        self.state = {'id': 'test-se-run', 'owned': [], 'launchIntents': {}, 'snapshots': [],
                      'testProfileName': self.profile, 'scenario': {}, 'restored': False,
                      'preflight': {'loaderContract': editions.validate_mo2_loader(
                          ini.read_text(encoding='utf-8'), self.configuration)}}
        self.session = runner.Session(root, self.state)
        self.state['configuration'] = self.configuration
        self.patch(runner, 'P', SimpleNamespace(**paths, value=self.configuration, bridge_port=18982,
                                                snapshot=lambda: dict(self.configuration)))
        self.patch(runner.transport, 'request', self.request)
        self.patch(runner.time, 'time', lambda: self.wall)
        self.patch(runner.time, 'monotonic', lambda: self.monotonic)
        self.patch(runner.time, 'sleep', self.advance)
        self.patch(native, 'identity', lambda pid: self.identities.get(pid))
        self.patch(native, 'alive', lambda ident: bool(ident and self.identities.get(ident['pid']) == ident))
        self.patch(native, 'processes', self.processes)
        self.close, self.terminate, self.restore = Mock(), Mock(), Mock()
        self.patch(native, 'close', self.close)
        self.patch(native, 'terminate', self.terminate)
        self.patch(native, 'focus_owned', Mock(return_value={'focused': False}))
        self.patch(self.session, 'restore_file', self.restore)
        self.patch(self.session, 'spawn', self.spawn)
        self.patch(self.session, 'observe_game_exit', Mock())
        self.patch(self.session, 'wait_task_queue', Mock(side_effect=AssertionError('SE world not loaded')))

    def patch(self, owner, name, replacement):
        patcher = patch.object(owner, name, replacement)
        patcher.start()
        self.addCleanup(patcher.stop)

    def spawn(self, command, role, cwd=None):
        self.assertEqual((command, role, cwd), ([self.manager['path']], 'mo2', self.configuration['mo2']))
        self.identities[self.manager['pid']] = self.manager
        self.state['owned'].append({'role': 'mo2', 'identity': self.manager})
        self.session.save()

    def advance(self, seconds):
        self.wall += seconds
        self.monotonic += seconds

    def processes(self):
        rows = [launch_lineage.SENTINEL]
        if self.manager['pid'] in self.identities:
            rows.append({'pid': self.manager['pid'], 'parent': 1, 'name': 'ModOrganizer.exe'})
        if self.game['pid'] in self.identities:
            rows.append({'pid': self.game['pid'], 'parent': self.parent, 'name': 'SkyrimSE.exe'})
        return rows

    def receipt(self):
        return {'key': self.boot + ':p1', 'pid': self.loader['pid'], 'serverBootId': self.boot,
                'started': True, 'applied': True, 'processHandleOwned': True,
                'op': 'run', 'binary': 'SKSE', **self.operation,
                'process': {'pid': self.loader['pid'], 'path': self.loader['path'],
                            'creationTime': self.loader['birth'], 'role': 'loader', 'alive': True,
                            'evidence': 'startApplicationHandle'}}

    def request(self, port, route, body=None, *, token=None, timeout=12):
        self.calls.append(route)
        self.assertGreater(timeout, 0)
        if route.startswith('api/'):
            self.assertEqual(port, 18888)
            self.assertIsNone(token)
            self.assertEqual(self.state['game'], self.game)
            self.assertEqual(self.state['launchLineage']['status'], 'admitted')
            if route == 'api/health':
                return {'ok': True, 'pid': self.game['pid'], 'port': port, 'exe': 'SkyrimSE.exe',
                        'vr': False, 'frame': next(self.frames)}
            if route == 'api/tools':
                self.assertIsNone(body)
                self.assertTrue(self.state['seStartupAdmission']['completed'])
                self.assertEqual(self.state['seStartupAdmission']['game'], self.game)
                return {'tools': []}  # Older provider, no optional batch or strict save capabilities.
            self.assertEqual(route, 'api/events?since=0')
            return {'headSeq': 2, 'events': [
                {'seq': 1, 'topic': 'lifecycle', 'data': {'event': 'dataLoaded'}},
                {'seq': 2, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': True}},
            ]}
        self.assertEqual((port, token), (18982, 'test-token'))
        if route == 'ping':
            return {'ok': True, 'profile': self.profile, 'game': 'SkyrimSE',
                    'modsPath': self.configuration['mods']}
        if route == 'session':
            return copy.deepcopy(self.bridge)
        if route == 'run':
            persisted = json.loads((self.session.dir / 'state.json').read_bytes())
            self.assertEqual(persisted['seSkseDispatch']['outcome'], 'unknown')
            self.assertEqual(persisted['seSkseDispatch']['at'], persisted['launchIntents']['game']['at'])
            self.assertEqual([body[field] for field in TARGET_FIELDS], [self.boot, self.instance, self.profile])
            self.operation = {field: body[field] for field in ('callerRunId', 'operationId')}
            self.operation['operationRecordId'] = self.boot + ':' + 'a' * 32
            for field in ('callerRunId', 'operationId'):
                self.assertEqual(persisted['seSkseDispatch']['correlation'][field], body[field])
            if self.mode == 'lost':
                self.parent = self.manager['pid']
                self.identities[self.game['pid']] = dict(self.game, birth=self.game['birth'] + 500)
                raise TimeoutError('Lost test launch reply')
            start = self.wall
            self.advance(1)
            self.runtime.write_text('{"port": 18888}', encoding='ascii')
            os.utime(self.runtime, (start + .5, start + .5))
            self.identities[self.game['pid']] = self.game
            if self.mode == 'lost-after-start':
                raise TimeoutError('Confirmed launch reply lost in transport')
            return self.receipt()
        if route == 'procs':
            return {'serverBootId': self.boot, 'running': 0,
                    'procs': [] if self.mode == 'lost' else [self.retained_row()]}
        if route == 'operations?id=' + self.boot + '%3A' + 'a' * 32:
            return {'route': '/run', 'id': self.operation['operationRecordId'], 'serverBootId': self.boot,
                    'callerRunId': self.operation['callerRunId'], 'operationId': self.operation['operationId'],
                    'terminal': True, 'state': 'succeeded', 'httpStatus': 200,
                    'result': self.receipt(), 'launch': self.retained_row()}
        raise AssertionError('Unexpected route: ' + route)

    def retained_row(self):
        receipt = self.receipt()
        child = {'pid': self.game['pid'], 'path': self.game['path'], 'creationTime': self.game['birth'],
                 'role': 'game', 'evidence': 'parentChain', 'parentPid': self.loader['pid'],
                 'alive': True, 'exitTime': None, 'exit': None}
        loader = dict(receipt['process'], alive=False, exitTime=self.loader['birth'] + 50, exit=0)
        return {'key': receipt['key'], 'what': 'SKSE', 'pid': self.loader['pid'], 'alive': False,
                'process': loader, 'exit': 0, 'gameAlive': True, 'gameChildren': [child], **self.operation}

    def test_lost_reply_reconciles_the_original_operation_then_admits_the_game(self):
        self.mode = 'lost-after-start'
        self.session.launch()
        self.assertEqual(self.calls.count('run'), 1)
        lookup = 'operations?id=' + self.boot + '%3A' + 'a' * 32
        self.assertLess(self.calls.index(lookup), self.calls.index('api/health'))
        self.assertEqual(self.state['seSkseDispatch']['outcome'], 'operation-readback')
        self.assertEqual(self.state['launchLineage']['receiptSource'], 'bridge-operation-status')
        self.assertEqual(self.state['seStartupAdmission']['game'], self.game)

    def test_old_bridge_is_refused_before_run_or_reserving_skse(self):
        self.bridge.pop('capabilities')
        self.bridge.pop('protocolVersion')
        with self.assertRaisesRegex(runner.Blocked, '(?i)Bridge'):
            self.session.launch()
        self.assertNotIn('run', self.calls)
        self.assertNotIn('seSkseDispatch', self.state)
        self.assertNotIn('game', self.state['launchIntents'])

    def test_lost_reply_cannot_adopt_lookalike_or_release_the_environment(self):
        self.mode = 'lost'
        with self.assertRaisesRegex((TimeoutError, runner.Blocked), 'Lost test launch reply'):
            self.session.launch()
        with self.assertRaisesRegex(runner.Blocked, '(?i)reserved'):
            self.session.launch()
        self.session.discover()
        self.assertEqual(self.state['owned'], [{'role': 'mo2', 'identity': self.manager}])
        for present in (True, False):
            with self.subTest(present=present):
                if not present:
                    del self.identities[self.game['pid']]
                with self.assertRaisesRegex(RuntimeError, 'lacks an exact loader receipt'):
                    self.session._cleanup()
                self.assertTrue(self.state['startupRecoveryUncertainty']['restorationDeferred'])
        self.assertEqual(self.calls.count('run'), 1)
        self.close.assert_not_called()
        self.terminate.assert_not_called()
        self.restore.assert_not_called()

    def test_health_and_native_main_menu_follow_exact_skse64_child(self):
        self.session.launch()
        self.assertEqual(self.calls.count('run'), 1)
        self.assertEqual(self.state['seSkseDispatch']['outcome'], 'response-observed')
        self.assertEqual(self.state['owned'], [{'role': 'mo2', 'identity': self.manager},
                                              {'role': 'loader', 'identity': self.loader},
                                              {'role': 'game', 'identity': self.game}])
        self.assertEqual(self.state['seStartupAdmission']['game'], self.game)
        self.assertIs(self.state['seStartupAdmission']['completed'], True)
        self.assertNotIn('gameplayBootstrap', self.state)
        self.session.wait_task_queue.assert_not_called()

    def test_se_native_close_remains_available_without_devbench_port(self):
        from skyrim_autotest import game_shutdown

        self.session.launch()
        self.state.pop('port')
        self.configuration['se_shutdown'] = 'window-close-v1'
        with patch.object(game_shutdown, 'request_and_wait', side_effect=RuntimeError('Native close boundary')) as close:
            with self.assertRaisesRegex(RuntimeError, 'Native close boundary'):
                self.session._cleanup()
        close.assert_called_once_with(self.session, seconds=30, route='window-close')

    def test_passive_root_builder_verifies_the_same_boot_before_skse_dispatch(self):
        from skyrim_autotest import root_builder_passive

        self.state['rootBuilderPassive'] = {'phase': 'prepared'}
        with patch.object(root_builder_passive, 'before_launch', side_effect=lambda _: self.calls.append('passive-prepare')) as prepare, \
             patch.object(root_builder_passive, 'verify_boot', side_effect=lambda *_: self.calls.append('passive-verify')) as verify:
            self.session.launch()
        prepare.assert_called_once_with(self.session)
        verify.assert_called_once_with(self.session, self.bridge)
        stages = [route for route in self.calls if route.startswith('passive-') or route == 'run']
        self.assertEqual(stages, ['passive-prepare', 'passive-verify', 'run'])

    def stage_provider(self):
        overwrite = self.session.dir / 'overwrite'
        target = overwrite / 'SKSE/Plugins/Provider.dll'
        target.parent.mkdir(parents=True)
        target.write_bytes(b'pinned')
        pin = runner.sha(target)
        self.configuration.update(overwrite=str(overwrite), staged_plugins=[{
            'destination': 'SKSE/Plugins/Provider.dll', 'sha256': pin,
        }])
        self.state['stagedPlugins'] = [{'destination': str(target.resolve()), 'sha256': pin}]
        self.state['testProfile'] = str(Path(self.configuration['profiles']) / self.profile)
        return target

    def test_staged_destination_drift_after_mo2_start_refuses_skse(self):
        target = self.stage_provider()
        def request(port, route, *args, **kwargs):
            if route == 'session':
                target.write_bytes(b'mutated while MO2 was starting')
            return self.request(port, route, *args, **kwargs)

        with patch.object(runner.transport, 'request', side_effect=request), \
             self.assertRaisesRegex(runner.Blocked, 'Prepared plugin differs at SKSE dispatch'):
            self.session.launch()
        self.assertIn('session', self.calls)
        self.assertNotIn('run', self.calls)
        self.assertNotIn('seSkseDispatch', self.state)

    def vfs_response(self, target, *, winner, pin=None, plugin_rows=None, changed_rows=None):
        if pin is None:
            staged = self.configuration['staged_plugins'][0]
            pin = {'path': staged['destination'], 'sha256': staged['sha256']}
        path = pin['path']
        profile = {'serverBootId': self.boot, 'instanceId': self.instance, 'profile': self.profile,
                   'profilePath': self.state['testProfile'], 'modCount': 2, 'modOrderSha256': 'a' * 64,
                   'pluginCount': 1, 'pluginOrderSha256': 'b' * 64,
                   'bridgeMutation': {'generation': 0, 'active': False}}
        if plugin_rows is not None:
            import hashlib

            roster = sorted(plugin_rows, key=lambda row: row['plugin'])
            digest_rows = [(row['plugin'], row['active'], row['priority'], row['loadOrder']) for row in roster]
            profile.update(pluginCount=len(roster), pluginOrderSha256=hashlib.sha256(
                json.dumps(digest_rows, ensure_ascii=False).encode('utf-8')).hexdigest())
            roster_reply = plugin_rows if changed_rows is None else changed_rows
        reply = {'profile': self.profile, 'count': 1, 'complete': True,
                 'snapshot': {'state': 'no-observed-divergence', 'mappingRechecked': True, 'nativeAtomic': False,
                              'diskAtomic': False, 'externalWritersTracked': False,
                              'unobservedIntermediateChangesPossible': True,
                              'observations': {'before': profile, 'after': copy.deepcopy(profile)}},
                 'files': [{'path': path, 'status': 'verified', 'winner': 'Resolved', 'origins': ['Resolved'],
                            'archive': None, 'real': str(winner), 'sha256': pin['sha256']}]}

        def request(port, route, body=None, *, token=None, timeout=12):
            if route == 'vfs/verify':
                self.calls.append(route)
                self.assertEqual(body, {'paths': [path], 'expectedServerBootId': self.boot,
                                        'expectedInstance': self.instance, 'expectedProfile': self.profile})
                self.assertEqual(token, 'test-token')
                self.assertGreater(timeout, 0)
                self.assertTrue(target.is_file())
                return reply
            if route == 'plugins' and plugin_rows is not None:
                self.calls.append(route)
                self.assertIsNone(body)
                self.assertEqual(token, 'test-token')
                self.assertGreater(timeout, 0)
                return {'count': len(roster_reply), 'plugins': roster_reply}
            if route == 'run':
                persisted = json.loads((self.session.dir / 'state.json').read_bytes())
                proof = persisted['seSkseDispatch']['prelaunchVfs']
                self.assertEqual(proof['observation']['files'][0]['real'], str(winner))
                self.assertEqual(proof['operationId'], body['operationId'])
                self.assertIs(persisted['seSkseDispatch']['prelaunchVfsRequired'], True)
            return self.request(port, route, body, token=token, timeout=timeout)
        return request

    def test_staged_dll_winner_is_verified_and_persisted_before_skse(self):
        target = self.stage_provider()
        with patch.object(runner.transport, 'request', side_effect=self.vfs_response(target, winner=target)):
            self.session.launch()
        self.assertEqual(self.calls.count('vfs/verify'), 1)
        self.assertEqual(self.calls.count('run'), 1)
        self.assertLess(self.calls.index('vfs/verify'), self.calls.index('run'))
        self.assertEqual(self.state['seSkseDispatch']['prelaunchVfs']['schemaVersion'], 1)

    def stage_ordered_plugin(self):
        from skyrim_autotest.plugin_order import policy

        overwrite = self.session.dir / 'overwrite'
        overwrite.mkdir()
        target = overwrite / 'Graphless.esp'
        target.write_bytes(b'test ESP stage')
        pin = {'path': target.name, 'sha256': runner.sha(target)}
        self.configuration.update(overwrite=str(overwrite), staged_plugins=[{
            'destination': target.name, 'sha256': pin['sha256'],
        }], plugin_order_pins=policy({'active': [target.name], 'lastActive': target.name,
                                      'inactive': ['Old Override.esp']}))
        self.state['stagedPlugins'] = [{'destination': str(target), 'sha256': pin['sha256']}]
        self.state['testProfile'] = str(Path(self.configuration['profiles']) / self.profile)
        roster = [{'plugin': target.name, 'active': True, 'priority': 1, 'loadOrder': 1},
                  {'plugin': 'Skyrim.esm', 'active': True, 'priority': 0, 'loadOrder': 0},
                  {'plugin': 'Old Override.esp', 'active': False, 'priority': 2, 'loadOrder': -1}]
        return target, pin, roster

    def test_staged_esp_winner_and_activated_roster_are_bound_to_the_same_skse_request(self):
        from skyrim_autotest.launch_vfs import require_proof

        target, pin, roster = self.stage_ordered_plugin()
        with patch.object(runner.transport, 'request', side_effect=self.vfs_response(target, winner=target, pin=pin, plugin_rows=roster)):
            self.session.launch()
        self.assertEqual([route for route in self.calls if route in ('vfs/verify', 'plugins', 'run')],
                         ['vfs/verify', 'plugins', 'run'])
        dispatch = self.state['seSkseDispatch']
        proof = dispatch['prelaunchVfs']
        self.assertEqual(proof['pluginOrder'][0], roster[0])
        require_proof(proof, state=self.state, target=dispatch['prelaunchTarget'])
        with self.assertRaisesRegex(ValueError, 'frozen plan or reserved SKSE operation'):
            require_proof({key: value for key, value in proof.items() if key != 'pluginOrder'},
                          state=self.state, target=dispatch['prelaunchTarget'])

    def test_esp_vfs_winner_that_is_disabled_refuses_before_skse(self):
        target, pin, roster = self.stage_ordered_plugin()
        roster[0].update(active=False, loadOrder=-1)
        with (patch.object(runner.transport, 'request', side_effect=self.vfs_response(target, winner=target, pin=pin, plugin_rows=roster)),
              self.assertRaisesRegex(runner.Blocked, 'Required active MO2 plugin is disabled: Graphless.esp')):
            self.session.launch()
        self.assertIn('plugins', self.calls)
        self.assertNotIn('run', self.calls)
        self.assertEqual(self.state['seSkseDispatch']['outcome'], 'not-sent')

    def test_plugin_roster_drift_from_vfs_sample_refuses_before_skse(self):
        target, pin, roster = self.stage_ordered_plugin()
        changed = copy.deepcopy(roster)
        changed[0]['priority'] += 1
        transport = self.vfs_response(target, winner=target, pin=pin, plugin_rows=roster, changed_rows=changed)
        with (patch.object(runner.transport, 'request', side_effect=transport),
              self.assertRaisesRegex(runner.Blocked, 'MO2 native plugin order differs from the verified VFS snapshot')):
            self.session.launch()
        self.assertNotIn('run', self.calls)

    def prepare_expanded_vfs_plan(self):
        pins = absence_pins(152)
        self.configuration['vfs_pins'] = pins
        self.state['testProfile'] = str(Path(self.configuration['profiles']) / self.profile)
        return [pin['path'] for pin in pins]

    def test_legacy_path_capacity_is_refused_before_reserving_skse(self):
        self.prepare_expanded_vfs_plan()
        with self.assertRaisesRegex(runner.Blocked, '(?i)vfs.*152.*128|vfs.*128.*152'):
            self.session.launch()
        self.assertIn('session', self.calls)
        self.assertNotIn('vfs/verify', self.calls)
        self.assertNotIn('run', self.calls)
        self.assertNotIn('seSkseDispatch', self.state)

    def assert_capacity_drift_refused(self, before, after):
        self.prepare_expanded_vfs_plan()
        capacities = iter((256, before, after))

        def request(port, route, *args, **kwargs):
            result = self.request(port, route, *args, **kwargs)
            if route == 'session':
                result['capabilities']['vfsBatchPathLimit'] = next(capacities)
            return result

        with patch.object(runner.transport, 'request', side_effect=request), \
             self.assertRaisesRegex(runner.Blocked, '(?i)vfs'):
            self.session.launch()
        self.assertEqual(self.calls.count('session'), 3)
        self.assertNotIn('vfs/verify', self.calls)
        self.assertNotIn('run', self.calls)
        dispatch = self.state['seSkseDispatch']
        self.assertEqual((dispatch['outcome'], dispatch['predispatchRefusal']), ('not-sent', 'bridge-vfs'))
        self.assertNotIn('prelaunchVfs', dispatch)

    def test_capacity_drift_from_original_is_refused_even_when_fresh_samples_agree(self):
        self.assert_capacity_drift_refused(200, 200)

    def test_capacity_drift_between_fresh_samples_is_refused_before_loading(self):
        self.assert_capacity_drift_refused(256, 200)

    def test_expanded_vfs_proof_is_persisted_before_the_only_skse_request(self):
        paths = self.prepare_expanded_vfs_plan()
        self.bridge['capabilities']['vfsBatchPathLimit'] = 256
        reply = observation()
        reply.update(profile=self.profile, count=len(paths), files=[missing_row(path) for path in paths])
        for boundary in reply['snapshot']['observations'].values():
            boundary.update(serverBootId=self.boot, instanceId=self.instance, profile=self.profile,
                            profilePath=self.state['testProfile'])

        def request(port, route, body=None, *, token=None, timeout=12):
            if route == 'vfs/verify':
                self.calls.append(route)
                self.assertEqual(body, {'paths': paths, 'expectedServerBootId': self.boot,
                                        'expectedInstance': self.instance, 'expectedProfile': self.profile})
                return reply
            if route == 'run':
                persisted = json.loads((self.session.dir / 'state.json').read_bytes())
                proof = persisted['seSkseDispatch']['prelaunchVfs']
                self.assertEqual(proof['operationId'], body['operationId'])
                self.assertEqual((proof['schemaVersion'], proof['vfsBatchPathLimit']), (2, 256))
                self.assertEqual([entry['path'] for entry in proof['entries']], paths)
                self.assertEqual(proof['observation']['count'], len(paths))
            return self.request(port, route, body, token=token, timeout=timeout)

        with patch.object(runner.transport, 'request', side_effect=request):
            self.session.launch()
        self.assertEqual([route for route in self.calls if route in ('vfs/verify', 'run')], ['vfs/verify', 'run'])

    def test_byte_limited_vfs_persists_both_passes_before_the_only_skse_request(self):
        complete = observation()
        self.configuration['vfs_pins'] = [
            {key: row[key] for key in ('path', 'real', 'sha256')} for row in complete['files']]
        self.state['testProfile'] = str(Path(self.configuration['profiles']) / self.profile)
        complete['profile'] = self.profile
        for boundary in complete['snapshot']['observations'].values():
            boundary.update(serverBootId=self.boot, instanceId=self.instance, profile=self.profile,
                            profilePath=self.state['testProfile'])
        limited = copy.deepcopy(complete)
        limited['complete'] = False
        limited['files'][1].update(status='byte-limit', sha256=None)
        parts = [{**complete, 'count': 1, 'files': [row]} for row in complete['files']]
        replies = iter([limited, *parts, *parts])

        def request(port, route, body=None, *, token=None, timeout=12):
            if route == 'vfs/verify':
                self.calls.append(route)
                reply = next(replies)
                self.assertEqual(body['paths'], [row['path'] for row in reply['files']])
                return reply
            if route == 'run':
                dispatch = json.loads((self.session.dir / 'state.json').read_bytes())['seSkseDispatch']
                proof = dispatch['prelaunchVfs']
                self.assertEqual(proof['operationId'], body['operationId'])
                self.assertEqual(proof['schemaVersion'], 3)
                self.assertEqual(proof['byteLimitedObservation'], limited)
                self.assertEqual(proof['batches'], [
                    {'observation': reply, 'recheck': reply} for reply in parts])
            return self.request(port, route, body, token=token, timeout=timeout)

        with patch.object(runner.transport, 'request', side_effect=request):
            self.session.launch()
        self.assertEqual([route for route in self.calls if route in ('vfs/verify', 'run')],
                         ['vfs/verify'] * 5 + ['run'])

    def test_same_byte_vfs_file_from_a_different_winner_stops_skse(self):
        target = self.stage_provider()
        other = self.session.dir / 'other' / target.name
        other.parent.mkdir()
        other.write_bytes(target.read_bytes())
        with patch.object(runner.transport, 'request', side_effect=self.vfs_response(target, winner=other)), \
             self.assertRaisesRegex(runner.Blocked, 'physical winner'):
            self.session.launch()
        self.assertEqual(self.calls.count('vfs/verify'), 1)
        self.assertNotIn('run', self.calls)
        dispatch = self.state['seSkseDispatch']
        self.assertEqual((dispatch['outcome'], dispatch['predispatchRefusal']), ('not-sent', 'bridge-vfs'))
        self.assertNotIn('prelaunchVfs', dispatch)

    def test_explicit_installed_nif_winner_is_verified_without_staging(self):
        from skyrim_autotest.launch_vfs import normalize_pins

        relative = 'Meshes/Test/Actor.nif'
        winner = Path(self.configuration['mods']) / 'Test Asset' / relative
        winner.parent.mkdir(parents=True)
        winner.write_bytes(b'nif fixture')
        pin = {'path': relative, 'sha256': runner.sha(winner), 'real': str(winner)}
        self.configuration['vfs_pins'] = [pin]
        self.state['testProfile'] = str(Path(self.configuration['profiles']) / self.profile)

        with patch.object(runner.transport, 'request', side_effect=self.vfs_response(winner, winner=winner, pin=pin)):
            self.session.launch()
        self.assertEqual([route for route in self.calls if route in ('vfs/verify', 'run')], ['vfs/verify', 'run'])
        self.assertEqual(self.state['seSkseDispatch']['prelaunchVfs']['entries'], normalize_pins([pin]))
        self.assertNotIn('stagedPlugins', self.state)

    def test_unexpected_loose_winner_is_preserved_without_sending_skse(self):
        from skyrim_autotest import launch_recovery, run_review

        relative = 'SKSE/Plugins/example/Legacy.xml'
        winner = Path(self.configuration['mods']) / 'Inherited Overlay' / relative
        winner.parent.mkdir(parents=True)
        winner.write_bytes(b'<Legacy/>')
        sha = runner.sha(winner)
        self.configuration['vfs_pins'] = [{'path': relative, 'absent': True}]
        self.state['testProfile'] = str(Path(self.configuration['profiles']) / self.profile)
        reply = self.vfs_response(winner, winner=winner, pin={'path': relative, 'sha256': sha})

        def request(port, route, *args, **kwargs):
            result = reply(port, route, *args, **kwargs)
            if route == 'vfs/verify':
                result['files'][0].update(winner='Inherited Overlay', origins=['Inherited Overlay'])
            return result

        with patch.object(runner.transport, 'request', side_effect=request), \
             self.assertRaisesRegex(runner.Blocked, 'required to be absent'):
            self.session.launch()
        self.assertEqual(self.calls.count('vfs/verify'), 1)
        self.assertNotIn('run', self.calls)
        self.assertNotIn('game', self.state)
        self.assertNotIn('launchLineage', self.state)
        state = json.loads((self.session.dir / 'state.json').read_bytes())
        dispatch = state['seSkseDispatch']
        self.assertEqual((dispatch['outcome'], dispatch['predispatchRefusal']), ('not-sent', 'bridge-vfs'))
        self.assertNotIn('prelaunchVfs', dispatch)
        proof = dispatch['prelaunchVfsRefusal']
        self.assertEqual(proof['files'], [{'path': relative, 'status': 'verified', 'winner': 'Inherited Overlay',
                                         'origins': ['Inherited Overlay'], 'archive': None, 'real': str(winner),
                                         'sha256': sha}])
        journal = self.session.dir / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        line, recorded = next((line, row) for line, row in enumerate(rows, 1)
                              if row['kind'] == 'skse-predispatch-vfs-refused')
        self.assertEqual({key: value for key, value in recorded.items() if key not in ('at', 'kind')}, proof)
        projected = run_review.summarize(state, journal)['processStartup']
        self.assertFalse(projected['bridgeVfsVerified'])
        self.assertEqual(projected['bridgeVfsRefusal'], {
            'reasonCode': 'required-vfs-path-present', 'operationId': proof['operationId'], 'sourceLine': line,
            'conflicts': [{'path': relative, 'winner': 'Inherited Overlay', 'sha256': sha}],
        })
        recovery = Mock(side_effect=AssertionError('Unsent operation must not query the Bridge'))
        self.state['phase'] = 'stop-and-restore'
        self.assertFalse(launch_recovery.recover_pending(self.session, request=recovery, native=native))
        recovery.assert_not_called()

    def test_tool_based_quit_is_skipped_until_devbench_is_attached(self):
        from skyrim_autotest import game_shutdown, menu_shutdown

        self.session.launch()
        self.state.pop('port')
        self.close.side_effect = RuntimeError('Native fallback boundary')
        for setting in ({}, {'se_shutdown': 'main-menu-v1'}):
            with self.subTest(setting=setting), patch.object(game_shutdown, 'request_and_wait') as console, \
                 patch.object(menu_shutdown, 'request_and_wait') as menu:
                self.configuration.update(setting)
                with self.assertRaisesRegex(RuntimeError, 'Native fallback boundary'):
                    self.session._cleanup()
                console.assert_not_called()
                menu.assert_not_called()
