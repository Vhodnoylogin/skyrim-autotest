"""Owned Root Builder orchestration using synthetic trees and mocked transports."""
import copy
import hashlib
import json
import os
from pathlib import Path
import zipfile
import unittest
from unittest import mock

from skyrim_autotest import config, hardware, managed_profile_archive as managed, native, root_builder as rb, runner
from skyrim_autotest import launch_lineage, mo2_shutdown, vr_driver, vr_startup
if __package__:
    from . import test_root_builder as fixtures
else:
    import test_root_builder as fixtures


class RootBuilderRunnerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.RootBuilderTests(methodName='runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        previous = copy.deepcopy(config.P.value)
        previous_root, previous_runs = runner.ROOT, runner.RUNS
        self.addCleanup(lambda: setattr(config.P, 'value', previous))
        self.addCleanup(lambda: setattr(runner, 'ROOT', previous_root))
        self.addCleanup(lambda: setattr(runner, 'RUNS', previous_runs))
        self.value = config.template('vr')
        self.value.update(copy.deepcopy(self.fixture.config))
        self.value.update(runtime=str(self.root / 'runtime'), fixture_dir=None,
                          bridge_token=str(self.root / 'bridge-token.txt'),
                          openvr_paths=str(self.root / 'openvr.json'),
                          skse_logs=str(self.root / 'skse-logs'),
                          required_mods=[self.fixture.loader_mod])
        Path(self.value['bridge_token']).write_text('synthetic-token')
        runtime = self.root / 'steamvr'
        inputs = runtime / 'drivers/htc/resources/input'
        inputs.mkdir(parents=True)
        (inputs / 'vive_controller_profile.json').write_text('{}')
        settings = self.root / 'steamvr-config'
        settings.mkdir()
        (settings / 'steamvr.vrsettings').write_text('{}')
        logs = self.root / 'steamvr-logs'
        logs.mkdir()
        for name, (relative, _) in vr_startup.custody.IMAGES.items():
            image = runtime / relative
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(f'synthetic SteamVR image: {name}'.encode())
        Path(self.value['openvr_paths']).write_text(json.dumps({
            'runtime': [str(runtime)], 'config': [str(settings)], 'log': [str(logs)], 'external_drivers': []}))
        self.value['vr_process_custody'] = vr_startup.prepare_process_custody(self.value['openvr_paths'])
        (self.fixture.data / 'Backup/openvr_api.dll').write_bytes(b'synthetic stock OpenVR')
        (self.fixture.profile / 'plugins.txt').write_text('*synthetic.esm\n')
        self.fixture.ini.write_text('[General]\nselected_profile=@ByteArray(Source)\n' + self.fixture.ini.read_text())
        runner.configure(self.value)
        archive = runner.ROOT / 'dependencies/driver-dedb8ab.zip'
        archive.parent.mkdir(parents=True)
        driver = b'synthetic null driver, never loaded'
        self.resources = {name: name.encode() for name in vr_driver.RESOURCES}
        self.enterContext(mock.patch.dict(vr_driver.RESOURCES,
            {name: hashlib.sha256(data).hexdigest() for name, data in self.resources.items()}))
        with zipfile.ZipFile(archive, 'w') as stream:
            stream.writestr('null/bin/win64/driver_null.dll', driver)
            stream.writestr('null/bin/win64/driver_null.pdb', b'debug data')
            stream.writestr('null/bin/win32/driver_null.dll', b'unused')
            for name, data in self.resources.items():
                stream.writestr('null/' + name, data)
        for patch in (mock.patch.object(vr_driver, 'ARCHIVE_SHA256', runner.sha(archive)),
                      mock.patch.object(vr_driver, 'STOCK_DLL_SHA256', hashlib.sha256(driver).hexdigest()),
                      mock.patch.object(vr_driver.urllib.request, 'urlopen', side_effect=AssertionError('network forbidden')),
                      mock.patch.dict(os.environ, {'PROGRAMDATA': str(self.root / 'program-data')}),
                      mock.patch.object(native, 'alive', side_effect=lambda identity: bool(
                          identity and self.fixture.identities.get(identity['pid']) == identity))):
            patch.start()
            self.addCleanup(patch.stop)
        self.number = 0

    def preflight(self):
        return runner.preflight('Source')

    def session(self, info=None, *, run_id=None):
        self.number += 1
        run_id = run_id or 'orchestration-' + str(self.number)
        directory = runner.RUNS / run_id
        directory.mkdir(parents=True)
        owner = {'pid': 1, 'birth': 10, 'path': str(self.root / 'python.exe')}
        self.fixture.identities[1] = owner
        state = dict(id=run_id, runner=owner, snapshots=[], owned=[], launchIntents={},
                     checks=[], preflight=info if info is not None else self.preflight(),
                     configuration=config.P.snapshot(), scenario={}, driverBackend='devbench',
                     inputBackend='devbench', restored=False, result='passed')
        return runner.Session(directory, state)

    def stage(self, destination='Root/new-root-input.ini'):
        source = self.root / 'stage.ini'
        source.write_bytes(b'explicit staged Root input')
        self.value['staged_plugins'] = [{'source': str(source), 'destination': destination,
            'sha256': runner.sha(source)}]
        runner.configure(self.value)
        return config.P.overwrite / destination

    def test_configuration_requires_explicit_data_vr_and_cold_owned_mode(self):
        normalized = config.configure(self.value)
        self.assertEqual(normalized['root_builder_data'], str(self.fixture.data.resolve()))
        for change in ({'root_builder_data': None}, {'game_edition': 'se'}, {'reuse_test_profile': True}):
            with self.subTest(change=change), self.assertRaises(config.ConfigurationError):
                config.configure(dict(self.value, **change))

    def test_preflight_uses_exact_contract_and_does_not_waive_missing_loader_without_policy(self):
        other = config.P.mo2 / 'plugins/data/RootBuilder/unrelated/Backup'
        other.mkdir(parents=True)
        (other / 'openvr_api.dll').write_bytes(b'unrelated backup cannot select the instance')
        info = self.preflight()
        self.assertFalse((config.P.game / 'sksevr_loader.exe').exists())
        self.assertEqual(info['rootBuilderData'], str(self.fixture.data))
        self.assertEqual(info['stockOpenVR'], str(self.fixture.data / 'Backup/openvr_api.dll'))
        self.assertEqual(info['rootBuilder']['paths']['root_builder_data'], str(self.fixture.data))
        without_policy = dict(self.value)
        without_policy.pop('root_builder')
        runner.configure(without_policy)
        with self.assertRaisesRegex(runner.Blocked, 'Missing required file.*sksevr_loader'):
            self.preflight()

    def test_setup_closes_idle_mo2_then_prepares_before_staging_and_preserves_new_build_metadata(self):
        staged = self.stage()
        info = self.preflight()
        idle = {'pid': 11, 'birth': 100, 'path': str(config.P.mo2_exe)}
        self.fixture.identities[11] = idle
        info['idleMO2'] = idle
        session = self.session(info)
        events = []
        actual = rb.prepare
        def close(owner, identity, **kwargs):
            self.assertIs(owner, session)
            self.assertEqual(identity, idle)
            self.assertTrue(kwargs['restart'])
            events.append('close')
            self.fixture.identities.pop(identity['pid'])
        def prepare(owned, contract):
            self.assertFalse(native.alive(idle))
            self.assertFalse(staged.exists())
            events.append('prepare')
            actual(owned, contract)
            (self.fixture.data / 'BuildData.json').write_text('synthetic later build metadata')
        with mock.patch.object(mo2_shutdown, 'close', side_effect=close), mock.patch.object(rb, 'prepare', side_effect=prepare):
            session.setup()
        self.assertEqual(events, ['close', 'prepare'])
        self.assertEqual(staged.read_bytes(), b'explicit staged Root input')
        self.assertEqual((self.fixture.data / 'BuildData.json').read_text(), 'synthetic later build metadata')
        paths = [entry['path'].casefold() for entry in session.state['snapshots']]
        self.assertEqual(len(paths), len(set(paths)))
        self.assertEqual((Path(session.state['testProfile']) / 'modlist.txt').read_text(),
                         '+SKSEVR fixture\n-' + self.fixture.ocu + '\n-disabled source\n')

    def test_file_backend_prepares_neutral_pose_without_touching_legacy_devkit_actions(self):
        session = self.session()
        session.state.update(driverBackend='file', inputBackend='driver')
        actions = self.root / 'program-data/SkyrimVR Devkit/Actions'
        actions.mkdir(parents=True)
        legacy = actions / 'headset_position_changes.txt'
        legacy.write_bytes(b'operator pose\r\n')
        frame = self.root / 'program-data/SkyrimVR Autotest/frame.txt'
        temporary_frame = frame.with_suffix('.tmp')
        frame.parent.mkdir(parents=True)
        temporary_frame.write_bytes(b'original temporary frame')
        adapter = runner.ROOT / 'dependencies/driver-build/driver_null.dll'
        adapter.parent.mkdir()
        adapter.write_bytes(b'synthetic file adapter')
        manifest = {'dllSha256': runner.sha(adapter)}

        with (mock.patch.object(vr_driver, 'external_payload', return_value=(manifest, adapter.read_bytes())),
              mock.patch.object(hardware, 'PATH', frame)):
            session.setup()

        self.assertEqual(list(actions.iterdir()), [legacy])
        self.assertEqual(legacy.read_bytes(), b'operator pose\r\n')
        self.assertFalse(any(Path(row['path']).parent == actions for row in session.state['snapshots']))
        self.assertFalse(temporary_frame.exists())
        snapshot, = [row for row in session.state['snapshots'] if Path(row['path']) == temporary_frame]
        session.restore_file(snapshot)
        self.assertEqual(temporary_frame.read_bytes(), b'original temporary frame')
        parts = frame.read_text(encoding='ascii').split()
        self.assertEqual(parts[:2], ['SKYRIM_AUTOTEST', '2'])
        for start, position in ((7, [0, 1.65, 0]), (14, [-.3, 1.2, -.35]), (33, [.3, 1.2, -.35])):
            self.assertEqual([float(value) for value in parts[start:start+3]], position)
        event = json.loads((session.dir / 'steps.jsonl').read_text().splitlines()[-1])
        self.assertEqual(event['kind'], 'configured')
        self.assertEqual(event['initialPoseSource'], 'owned-neutral-frame')
        self.assertEqual(event['installedDriverSha256'], manifest['dllSha256'])
        self.assertEqual(event['upstreamDriverSha256'], vr_driver.STOCK_DLL_SHA256)
        self.assertNotIn('driverHash', event)

        driver = self.root / 'steamvr/drivers/null'
        files = {**self.resources, vr_driver.DLL: adapter.read_bytes()}
        self.assertEqual({p.relative_to(driver).as_posix(): p.read_bytes()
                          for p in driver.rglob('*') if p.is_file()}, files)
        session.verify_prepared_inputs()
        self.assertEqual(session.state['preparedInputsAtDispatch']['fileAdapterSha256'], manifest['dllSha256'])
        with mock.patch.dict(session.state, driverManifest=None), self.assertRaises(runner.Blocked):
            session.verify_prepared_inputs()
        for name, original in files.items():
            with self.subTest(member=name):
                (driver / name).write_bytes(original + b'!')
                with self.assertRaises(runner.Blocked):
                    session.verify_prepared_inputs()
                (driver / name).write_bytes(original)

    def test_bundled_driver_stages_and_restores_only_the_selected_files(self):
        from skyrim_autotest import vr_driver
        session = self.session()
        session.state.update(driverBackend='file', inputBackend='driver')
        frame = self.root / 'program-data/frame.txt'
        driver = self.root / 'steamvr/drivers/null'
        signature = vr_driver.DLL + '.sig'
        other = 'bin/win32/driver_null.dll'
        settings = next(iter(vr_driver.RESOURCES))
        initial = {vr_driver.DLL: b'original dll', signature: b'original signature',
                   settings: b'original manifest', other: b'unrelated x86 driver'}
        for name, data in initial.items():
            path = driver / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        payload = {key: key.encode() for key in [vr_driver.DLL, *vr_driver.RESOURCES]}
        with (mock.patch.object(hardware, 'PATH', frame),
              mock.patch.object(vr_driver, 'bundled', return_value=True),
              mock.patch.object(vr_driver, 'payload', side_effect=payload.copy),
              mock.patch.dict(vr_driver.BUILD, dllSha256=hashlib.sha256(payload[vr_driver.DLL]).hexdigest()),
              mock.patch.dict(vr_driver.RESOURCES, {name: hashlib.sha256(payload[name]).hexdigest()
                                                    for name in vr_driver.RESOURCES}),
              mock.patch.object(vr_driver, 'stock_archive', side_effect=AssertionError('archive accessed'))):
            session.setup()
            self.assertEqual(session.state['driverManifest'], vr_driver.manifest())
            self.assertEqual({k: (driver / k).read_bytes() for k in payload}, payload)
            self.assertFalse((driver / signature).exists())
            self.assertEqual((driver / other).read_bytes(), initial[other])
            event = json.loads((session.dir / 'steps.jsonl').read_text().splitlines()[-1])
            self.assertEqual(event['bundledDriverSha256'], vr_driver.bundle_sha256())
            self.assertNotIn('stockDriverArchiveSha256', event)
            session.verify_prepared_inputs()
            self.assertEqual(session.state['preparedInputsAtDispatch']['bundledDriverSha256'],
                             vr_driver.bundle_sha256())
            for name in [*payload, signature]:
                (driver / name).write_bytes(b'changed just before SKSE')
                with self.assertRaises(runner.Blocked):
                    session.verify_prepared_inputs()
                if name != signature:
                    (driver / name).write_bytes(payload[name])
        snapshots = [row for row in session.state['snapshots'] if Path(row['path']).is_relative_to(driver)]
        self.assertEqual({Path(row['path']).relative_to(driver).as_posix() for row in snapshots},
                         {*payload, signature})
        for row in reversed(snapshots):
            session.restore_file(row)
        self.assertEqual({p.relative_to(driver).as_posix(): p.read_bytes()
                          for p in driver.rglob('*') if p.is_file()}, initial)

    def test_stock_backend_preserves_legacy_pose_seed_and_its_snapshot(self):
        session = self.session()
        actions = self.root / 'program-data/SkyrimVR Devkit/Actions'
        actions.mkdir(parents=True)
        legacy = actions / 'headset_position_changes.txt'
        original = b'operator pose\r\n'
        legacy.write_bytes(original)

        session.setup()

        self.assertEqual(legacy.read_bytes(), b'0 1.65 0')
        self.assertEqual(len(list(actions.iterdir())), 6)
        snapshot, = [row for row in session.state['snapshots'] if Path(row['path']) == legacy]
        self.assertEqual(Path(snapshot['backup']).read_bytes(), original)
        self.assertNotIn('hardwareFrame', session.state)
        event = json.loads((session.dir / 'steps.jsonl').read_text().splitlines()[-1])
        self.assertEqual(event['initialPoseSource'], 'stock-devkit-actions')

    def test_setup_revalidates_closed_profile_settings_package_and_metadata_before_writes(self):
        staged = self.stage()
        cases = [
            (self.fixture.ini, lambda text: text.replace('autobuild=true', 'autobuild=false')),
            (self.fixture.ini, lambda text: text.replace('1\\arguments=', '1\\arguments=--unexpected')),
            (self.fixture.plugin / 'synthetic.py', lambda text: text + '# changed package\n'),
            (self.fixture.profile / 'modlist.txt', lambda text: text + '# changed profile\n'),
            (self.fixture.profile / 'plugins.txt', lambda text: text + '*changed.esm\n'),
        ]
        for path, changed in cases:
            with self.subTest(path=path.name):
                info = self.preflight()
                session = self.session(info)
                original = path.read_bytes()
                path.write_text(changed(path.read_text()))
                try:
                    with self.assertRaises((ValueError, runner.Blocked)):
                        session.setup()
                    self.assertNotIn('rootBuilder', session.state)
                    self.assertNotIn('testProfile', session.state)
                    self.assertFalse(staged.exists())
                    self.assertEqual(session.state['snapshots'], [])
                finally:
                    path.write_bytes(original)

    def test_changed_source_profile_is_refused_before_closing_idle_mo2(self):
        session = self.session()
        idle = {'pid': 11, 'birth': 100, 'path': str(config.P.mo2_exe)}
        self.fixture.identities[11] = idle
        session.state['preflight']['idleMO2'] = idle
        (self.fixture.profile / 'plugins.txt').write_text('*unverified.esm\n')
        with (mock.patch.object(mo2_shutdown, 'close') as close,
              mock.patch.object(rb, 'prepare') as prepare,
              self.assertRaisesRegex(ValueError, 'differs from preflight: plugins.txt')):
            session.setup()
        close.assert_not_called()
        prepare.assert_not_called()
        self.assertNotIn('testProfile', session.state)
        self.assertEqual(session.state['snapshots'], [])

    def test_profile_copy_uses_pinned_bytes_after_the_source_is_replaced(self):
        session = self.session()
        source = self.fixture.profile / 'plugins.txt'
        original = source.read_bytes()
        replacement = b'*unverified.esm\r\n'
        actual = rb.prepare

        def prepare_then_replace(owned, contract):
            actual(owned, contract)
            source.write_bytes(replacement)

        with mock.patch.object(rb, 'prepare', side_effect=prepare_then_replace):
            session.setup()
        copied = Path(session.state['testProfile'])
        self.assertEqual((copied / 'plugins.txt').read_bytes(), original)
        self.assertEqual(source.read_bytes(), replacement)
        proof = session.state['profileOrderInputs']
        self.assertEqual(proof['files'], session.state['preflight']['profileHashes'])
        self.assertEqual(proof['verifiedCopyBeforePreparation'], str(copied))
        events = [json.loads(line)['kind'] for line in (session.dir / 'steps.jsonl').read_text().splitlines()]
        self.assertLess(events.index('profile-order-source-verified'), events.index('profile-order-copy-verified'))

    def test_close_persisted_settings_and_new_version_metadata_refuse_prepare(self):
        session = self.session()
        idle = {'pid': 11, 'birth': 100, 'path': str(config.P.mo2_exe)}
        self.fixture.identities[11] = idle
        session.state['preflight']['idleMO2'] = idle
        original = self.fixture.ini.read_bytes()
        def close(owner, identity, **kwargs):
            self.fixture.identities.pop(identity['pid'])
            self.fixture.ini.write_text(self.fixture.ini.read_text().replace('autobuild=true', 'autobuild=false'))
        with mock.patch.object(mo2_shutdown, 'close', side_effect=close), mock.patch.object(rb, 'prepare') as prepare:
            with self.assertRaisesRegex(ValueError, 'autobuild'):
                session.setup()
        prepare.assert_not_called()
        self.assertEqual(session.state['snapshots'], [])
        self.fixture.ini.write_bytes(original)
        session = self.session()
        manifest = Path(session.state['preflight']['rootBuilder']['versionManifest'])
        manifest.write_text('{"synthetic":"new metadata after preflight"}')
        with mock.patch.object(rb, 'prepare') as prepare:
            with self.assertRaisesRegex(runner.Blocked, 'changed while closing'):
                session.setup()
        prepare.assert_not_called()
        self.assertEqual(session.state['snapshots'], [])

    def test_generic_snapshot_and_write_reject_immutable_game_executable_and_inode_alias(self):
        alias = self.root / 'external-shared-game.exe'
        os.link(self.fixture.game / 'SkyrimVR.exe', alias)
        session = self.session()
        rb.prepare(session, session.state['preflight']['rootBuilder'])
        count = len(session.state['snapshots'])
        for path in (self.fixture.game / 'SkyrimVR.exe', alias):
            with self.subTest(path=path), self.assertRaisesRegex(runner.Blocked, 'immutable hard-linked'):
                session.snapshot(path)
            with self.subTest(write=path), self.assertRaisesRegex(runner.Blocked, 'immutable hard-linked'):
                session.write(path, b'forbidden replacement')
        self.assertEqual(len(session.state['snapshots']), count)
        self.assertEqual(alias.read_bytes(), b'synthetic game')
        self.assertTrue(alias.samefile(self.fixture.game / 'SkyrimVR.exe'))

    def launch_transport(self, session, *, changed_session=None, changed_ping=None, changed_receipt=None,
                         boot_change=None, admission=None, ocu_mounted=False):
        profile = self.fixture.prepare_profile(session)
        runtime_file = self.root / 'devbench-runtime.json'
        mo2 = {'pid': 11, 'birth': 100, 'path': str(config.P.mo2_exe)}
        game = {'pid': 13, 'birth': 102, 'path': str(config.P.game / 'SkyrimVR.exe')}
        ping = {'ok': True, 'profile': session.state['testProfileName'], 'game': 'SkyrimVR',
                'modsPath': str(config.P.mods)}
        identity = {'serverBootId': 'boot-1', 'instanceId': 'instance-1', 'mo2Pid': 11,
                    'profilesPath': str(config.P.profiles), 'bridgeVersion': '2.3.7', 'protocolVersion': 1,
                    'capabilities': {'launchOperationEvidence': True, 'vfsBatchVerification': True,
                                     'expectedTargets': ['expectedServerBootId', 'expectedInstance', 'expectedProfile']}}
        receipt = {'serverBootId': 'boot-1', 'started': True, 'applied': True, 'processHandleOwned': True,
                   'pid': 12, 'key': 'boot-1:p1', 'process': {'pid': 12, 'creationTime': 101,
                   'exitTime': None, 'path': str(config.P.game / 'sksevr_loader.exe'), 'role': 'loader'}}
        ping.update(changed_ping or {})
        identity.update(changed_session or {})
        receipt.update(changed_receipt or {})
        calls = []
        frames = iter((5, 6))
        def spawn(command, role, cwd=None):
            if role == 'mo2':
                self.fixture.identities[11] = mo2
                session.state['owned'].append({'role': 'mo2', 'identity': mo2})
                if boot_change is not None:
                    boot_change(profile)
        def observe(*args, **kwargs):
            self.fixture.identities[13] = game
            session.state['owned'].append({'role': 'game', 'identity': game})
            session.state['game'] = game
            return game
        def record_launch(current, reply, bridge, manager, *, native):
            target = current.state['vrSkseDispatch']['prelaunchTarget']
            loader = {'pid': reply['pid'], 'birth': reply['process']['creationTime'], 'path': reply['process']['path']}
            current.state['launchLineage'] = {'key': reply['key'], 'loader': loader,
                'operation': {key: reply[key] for key in ('callerRunId', 'operationId', 'operationRecordId')}}
            current.log('launch-lineage-recorded', key=reply['key'], loader=loader, context=target['context'])
        def request(port, route, body=None, **kwargs):
            calls.append((port, route, copy.deepcopy(body)))
            if route == 'ping': return copy.deepcopy(ping)
            if route == 'session': return copy.deepcopy(identity)
            if route == 'vfs/verify':
                from test_bridge_vfs import observation, missing_row
                self.assertEqual(body['paths'], ['SKSE/Plugins/OpenCompositeInput.dll','Root/openvr_api.dll'])
                reply = observation()
                reply.update(profile=ping['profile'], files=[missing_row(path) for path in body['paths']])
                for side in reply['snapshot']['observations'].values():
                    side.update(serverBootId=identity['serverBootId'], instanceId=identity['instanceId'],
                                profile=ping['profile'], profilePath=str(profile))
                if ocu_mounted:
                    reply['files'][0].update(status='verified', winner='Renamed', origins=['Renamed'],
                                             real=str(config.P.mods / 'Renamed' / body['paths'][0]), sha256='b'*64)
                return reply
            if route == 'run':
                runtime_file.write_text(json.dumps({'port': 17777}))
                fresh = runner.time.time()
                os.utime(runtime_file, (fresh, fresh))
                result = {**receipt, 'op': 'run', 'binary': 'SKSE', 'callerRunId': body['callerRunId'],
                          'operationId': body['operationId'], 'operationRecordId': 'boot-1:' + 'a' * 32}
                result['process']['evidence'] = 'startApplicationHandle'
                return copy.deepcopy(result)
            if route == 'api/health':
                return {'ok': True, 'pid': 13, 'port': 17777, 'exe': 'SkyrimVR.exe', 'vr': True,
                        'frame': next(frames)}
            raise AssertionError('Unexpected transport route: ' + route)
        def dispatch(send, game_directory, *, correlation, verify_payload):
            verify_payload()
            at = runner.time.time()
            state = session.state
            state['launchIntents']['game'] = {'at': at, 'directory': str(game_directory)}
            state['vrSkseDispatch'] = {'at': at, 'outcome': 'unknown', 'correlation': correlation,
                                       'prelaunchTargetRequired': True, 'prelaunchVfsRequired': True}
            response, outcome = send(20)
            state['vrSkseDispatch']['outcome'] = outcome
            return response

        if admission is None:
            admission = mock.Mock(dispatch=dispatch, remaining=lambda: 60)
        admission.confirm_dispatch_room.return_value = {'recordSha256': 'a' * 64}
        patches = [mock.patch.object(session, 'spawn', side_effect=spawn),
                   mock.patch.object(session, 'discover'),
                   mock.patch.object(session, 'own', side_effect=AssertionError('PID-only ownership forbidden')),
                   mock.patch.object(session, 'wait_task_queue'),
                   mock.patch.object(runner.transport, 'request', side_effect=request),
                   mock.patch('skyrim_autotest.vr_startup.require_configuration'),
                   mock.patch('skyrim_autotest.vr_startup.Admission', return_value=admission),
                   mock.patch('skyrim_autotest.launch_lineage.record', side_effect=record_launch),
                   mock.patch('skyrim_autotest.launch_lineage.observe', side_effect=observe),
                   mock.patch('skyrim_autotest.editions.runtime_candidates', return_value=[runtime_file]),
                   mock.patch.object(runner.time, 'sleep')]
        return calls, patches

    def test_room_deadline_expiry_in_launch_callback_records_no_post(self):
        session = self.session()
        rb.prepare(session, session.state['preflight']['rootBuilder'])
        expired = 'SteamVR startup deadline expired before registered SKSE dispatch'
        admission = mock.Mock(session=session, clock=runner.time)
        admission.wait.return_value = {'recordSha256': 'a' * 64}
        admission.remaining.side_effect = [0.01, vr_startup.Refused(expired)]
        admission.dispatch.side_effect = vr_startup.Admission.dispatch.__get__(admission)
        calls, patches = self.launch_transport(session, admission=admission)
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

        with self.assertRaisesRegex(runner.Blocked, expired):
            session.launch()

        self.assertEqual(admission.remaining.call_count, 2)
        self.assertEqual([route for _, route, _ in calls], ['ping', 'session'])
        admission.confirm_dispatch_room.assert_not_called()
        persisted = json.loads((session.dir / 'state.json').read_text(encoding='utf-8'))
        dispatch = persisted['vrSkseDispatch']
        self.assertEqual(dispatch['outcome'], 'not-sent')
        self.assertEqual(dispatch['predispatchRefusal'], 'steamvr-room')
        self.assertEqual(dispatch['reason'], expired)
        self.assertIsNone(launch_lineage.recovery_uncertainty(persisted))

    def test_no_deferred_endpoint_or_health_from_stale_files_across_entire_deadline(self):
        session = self.session()
        rb.prepare(session, session.state['preflight']['rootBuilder'])
        calls, patches = self.launch_transport(session)
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        old = [self.root / name for name in ('data-runtime.json', 'documents-runtime.json')]
        for path in old:
            path.write_text('{"port":17777}', encoding='utf-8')
            os.utime(path, (1000000000, 1000000000))
        clock = [10.]

        def advance(seconds):
            clock[0] += seconds

        with (mock.patch('skyrim_autotest.editions.runtime_candidates', return_value=old),
              mock.patch.object(runner.time, 'monotonic', side_effect=lambda: clock[0]),
              mock.patch.object(runner.time, 'sleep', side_effect=advance),
              self.assertRaisesRegex(runner.Blocked, 'only-prelaunch-files')):
            session.launch()
        self.assertEqual(sum(route == 'run' for _, route, _ in calls), 1)
        self.assertNotIn('api/health', [route for _, route, _ in calls])
        self.assertFalse(session.state.get('port'))
        session.wait_task_queue.assert_not_called()
        persisted = json.loads((session.dir / 'state.json').read_text(encoding='utf-8'))
        failure = persisted['devbenchStartupFailure']
        self.assertEqual(failure['polls'], 150)
        self.assertEqual(failure['counts']['predatesLaunch'], 300)
        self.assertEqual(failure['counts']['healthRequests'], 0)
        self.assertNotIn('devbenchStartup', persisted)

    def test_renamed_opencomposite_in_the_effective_vfs_prevents_virtual_game_dispatch(self):
        session = self.session()
        rb.prepare(session, session.state['preflight']['rootBuilder'])
        calls, patches = self.launch_transport(session, ocu_mounted=True)
        for patch in patches:
            self.enterContext(patch)
        with self.assertRaisesRegex(runner.Blocked, 'OpenCompositeInput'):
            session.launch()
        self.assertNotIn('run', [route for _, route, _ in calls])
        self.assertEqual(session.state['vrSkseDispatch']['outcome'], 'not-sent')

    def test_launch_uses_session_identity_and_expected_guards_with_handle_backed_exited_loader(self):
        session = self.session()
        rb.prepare(session, session.state['preflight']['rootBuilder'])
        selected = 'Catalog mod existing before MO2'
        (self.fixture.mods / selected).mkdir()

        def register(profile):
            for path in (profile / 'modlist.txt', profile / 'plugins.txt', profile / 'loadorder.txt'):
                raw = rb._line_endings(path.read_bytes())
                if path.name == 'modlist.txt':
                    raw = ('-' + selected + '\n').encode() + raw
                path.write_bytes(raw.replace(b'\n', b'\r\n'))

        calls, patches = self.launch_transport(session, boot_change=register)
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        session.launch()
        self.assertEqual([route for _, route, _ in calls],
                         ['ping', 'session', 'session', 'ping', 'session', 'vfs/verify', 'run', 'api/health', 'api/health'])
        launch = next(body for _, route, body in calls if route == 'run')
        self.assertEqual({key: launch[key] for key in ('expectedServerBootId', 'expectedInstance', 'expectedProfile')},
                         {'expectedServerBootId': 'boot-1', 'expectedInstance': 'instance-1',
                          'expectedProfile': session.state['testProfileName']})
        self.assertEqual(session.state['vrSkseDispatch']['prelaunchTarget']['operationId'], launch['operationId'])
        receipt = session.state['rootBuilder']['loaderReceipt']
        proof = session.state['rootBuilder']['postBootProfileProof']
        self.assertEqual(proof['verification'], 'accepted')
        self.assertEqual(proof['registeredDisabledMods'], [selected])
        self.assertNotEqual(proof['files'], session.state['rootBuilder']['coldProfileProof']['files'])
        archived = managed.verify_archive(session.dir, session.state)
        self.assertEqual(archived['operationId'], launch['operationId'])
        self.assertEqual(archived['registeredDisabledMods'], [selected])
        self.assertEqual(archived['postBootFiles'], proof['files'])
        self.assertEqual(receipt['identity'], {'pid': 12, 'birth': 101, 'path': str(config.P.game / 'sksevr_loader.exe')})
        self.assertIsNone(native.identity(12))
        self.assertEqual(session.state['game']['pid'], 13)
        session.wait_task_queue.assert_called_once_with()

        archive_document = managed.document_path(session.dir, 'post-boot', 'plugins.txt')
        original = archive_document.read_bytes()
        archive_document.write_bytes(b'X' * len(original))
        with self.assertRaisesRegex(ValueError, 'document changed'):
            managed.verify_archive(session.dir, session.state)
        archive_document.write_bytes(original)

        journal = session.dir / 'steps.jsonl'
        original = journal.read_bytes()
        lines = original.splitlines(keepends=True)
        extra = next(row for row in lines if managed.PROFILE_EVENT.encode() in row)
        journal.write_bytes(original + extra)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            managed.verify_archive(session.dir, session.state)
        journal.write_bytes(original.replace(extra, b''))
        with self.assertRaisesRegex(ValueError, 'missing or out of order'):
            managed.verify_archive(session.dir, session.state)
        journal.write_bytes(original)

        dispatch = session.state['vrSkseDispatch']
        dispatch['prelaunchManagedProfile']['operationId'] = 'autotest-' + 'b' * 32
        with self.assertRaisesRegex(ValueError, 'differs from its dispatch'):
            managed.verify_archive(session.dir, session.state)

    def test_foreign_or_missing_bridge_session_identity_refuses_launch_before_run(self):
        changes = [{'mo2Pid': 999}, {'profilesPath': str(self.root / 'foreign-profiles')},
                   {'serverBootId': ''}, {'instanceId': ''}]
        for change in changes:
            with self.subTest(change=change):
                session = self.session()
                rb.prepare(session, session.state['preflight']['rootBuilder'])
                calls, patches = self.launch_transport(session, changed_session=change)
                try:
                    for patch in patches: patch.start()
                    with self.assertRaisesRegex(runner.Blocked, 'exact live owned MO2'):
                        session.launch()
                    self.assertNotIn('run', [route for _, route, _ in calls])
                finally:
                    for patch in reversed(patches): patch.stop()
                    self.fixture.identities.pop(11, None)

    def test_launch_refuses_changed_plugin_order_even_with_grounded_disabled_registration(self):
        session = self.session()
        rb.prepare(session, session.state['preflight']['rootBuilder'])
        (self.fixture.mods / 'Grounded').mkdir()

        def change(profile):
            (profile / 'modlist.txt').write_bytes(b'-Grounded\n' + (profile / 'modlist.txt').read_bytes())
            (profile / 'plugins.txt').write_bytes(b'synthetic.esm\n')

        calls, patches = self.launch_transport(session, boot_change=change)
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        with self.assertRaisesRegex(runner.Blocked, 'plugins.txt or loadorder.txt changed before SKSE'):
            session.launch()
        self.assertNotIn('run', [route for _, route, _ in calls])
        self.assertEqual(session.state['vrSkseDispatch']['outcome'], 'not-sent')
        self.assertEqual(session.state['vrSkseDispatch']['predispatchRefusal'], 'root-builder-profile')

    def deployed_session(self, *, existing_stage=False):
        if existing_stage:
            target = self.fixture.overwrite / 'Root/new-root-input.ini'
            target.parent.mkdir()
            target.write_bytes(b'owner Root source')
        staged = self.stage()
        session = self.session(run_id='run-1')
        rb.prepare(session, session.state['preflight']['rootBuilder'])
        session.write(staged, b'explicit staged Root input')
        self.fixture.session = session
        self.fixture.launch()
        self.fixture.deploy(session.state['rootBuilder']['contract'])
        rb.verify_started(session)
        self.fixture.ended()
        return session, staged

    def test_cleanup_excludes_helper_scope_removes_new_stage_first_and_recovery_is_idempotent(self):
        session, staged = self.deployed_session()
        protected = set(session.state['rootBuilder']['snapshotPaths'])
        actual_restore, actual_file = rb.restore, session.restore_file
        in_helper = False
        counts = {'helperFiles': 0}
        def file(entry):
            if entry['path'] in protected:
                self.assertTrue(in_helper, 'generic restoration wrote helper-managed snapshot')
                counts['helperFiles'] += 1
            actual_file(entry)
        def restore(owned):
            nonlocal in_helper
            self.assertFalse(staged.exists())
            self.assertTrue(owned.state['rootBuilderMO2Finished']['verified'])
            in_helper = True
            try: actual_restore(owned)
            finally: in_helper = False
        with mock.patch.object(session, 'discover'), mock.patch.object(session, 'collect') as collect, \
             mock.patch.object(session, 'restore_file', side_effect=file), mock.patch.object(rb, 'restore', side_effect=restore):
            session.cleanup()
            first = counts['helperFiles']
            session.cleanup()
        self.assertTrue(session.state['restored'])
        self.assertGreater(first, 0)
        self.assertEqual(counts['helperFiles'], first)
        collect.assert_called_once_with()
        self.assertFalse((self.fixture.overwrite / 'Root').exists())
        self.assertFalse((self.fixture.game / 'sksevr_loader.exe').exists())

    def test_cleanup_existing_staged_root_source_is_restored_only_by_helper(self):
        session, staged = self.deployed_session(existing_stage=True)
        actual_restore, actual_file = rb.restore, session.restore_file
        in_helper = False
        observed = []
        def file(entry):
            if Path(entry['path']) == staged:
                self.assertTrue(in_helper)
                observed.append(entry['path'])
            actual_file(entry)
        def restore(owned):
            nonlocal in_helper
            self.assertEqual(staged.read_bytes(), b'explicit staged Root input')
            in_helper = True
            try: actual_restore(owned)
            finally: in_helper = False
        with mock.patch.object(session, 'discover'), mock.patch.object(session, 'collect'), \
             mock.patch.object(session, 'restore_file', side_effect=file), mock.patch.object(rb, 'restore', side_effect=restore):
            session.cleanup()
        self.assertEqual(staged.read_bytes(), b'owner Root source')
        self.assertEqual(len(observed), 1)
        self.assertTrue(session.state['restored'])

    def test_helper_failure_leaves_restored_false_then_resumes_durable_intent(self):
        session, staged = self.deployed_session()
        actual_save = session.save
        stopped = False
        def save():
            nonlocal stopped
            actual_save()
            if not stopped and session.state['rootBuilder']['phase'] == 'restoring':
                stopped = True
                raise OSError('synthetic interruption after durable restoration intent')
        with mock.patch.object(session, 'discover'), mock.patch.object(session, 'collect') as collect, \
             mock.patch.object(session, 'save', side_effect=save):
            with self.assertRaisesRegex(OSError, 'durable restoration intent'):
                session.cleanup()
            self.assertFalse(session.state['restored'])
            self.assertEqual(session.state['restoreErrors'][0]['path'], 'root-builder-managed-view')
            self.assertFalse(staged.exists())
            self.assertTrue(Path(session.state['testProfile']).is_dir())
            self.assertIsNotNone(session.state['rootBuilder']['restoreIntent'])
            session.cleanup()
        collect.assert_called_once_with()
        self.assertTrue(session.state['restored'])
        self.assertEqual(session.state['rootBuilder']['phase'], 'restored')

    def test_foreign_process_blocks_all_file_restoration_and_finished_marker(self):
        session, staged = self.deployed_session()
        foreign = [{'pid': 99, 'parent': 0, 'name': 'ModOrganizer.exe'}]
        with mock.patch.object(session, 'discover'), mock.patch.object(session, 'collect'), \
             mock.patch.object(native, 'processes', return_value=foreign), \
             mock.patch.object(session, 'restore_file') as restore_file, mock.patch.object(rb, 'restore') as restore:
            with self.assertRaisesRegex(RuntimeError, 'Unexpected session'):
                session.cleanup()
        restore_file.assert_not_called()
        restore.assert_not_called()
        self.assertFalse(session.state['restored'])
        self.assertEqual(staged.read_bytes(), b'explicit staged Root input')
        # The fixture's earlier marker is not an authorization to bypass a fresh busy guard.
        self.assertEqual(session.state['rootBuilderMO2Finished']['at'], 123.0)


if __name__ == '__main__':
    unittest.main()
