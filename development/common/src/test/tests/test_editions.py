import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from skyrim_autotest import config, editions, runner, cli


class EditionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        before = config.P.snapshot()
        self.addCleanup(lambda: runner.configure(before) if len(before) > 2 else setattr(config.P, 'value', before))
        self.value = config.template('se')
        for key in config.REQUIRED - {'openvr_paths'}:
            self.value[key] = str(self.root / key)
        self.value['fixture_dir'] = None
        runner.configure(self.value)
        for key in ('game', 'mo2', 'mods', 'profiles', 'overwrite', 'skse_logs'):
            Path(config.P.value[key]).mkdir(parents=True, exist_ok=True)
        for file in (config.P.mo2_exe, config.P.game / 'SkyrimSE.exe', config.P.game / 'skse64_loader.exe'):
            file.write_bytes(b'executable placeholder, never run')
        config.P.mo2_ini.write_text('[General]\nselected_profile=@ByteArray(Source)\n[customExecutables]\n'
            '1\\title=SKSE\n1\\binary=' + str(config.P.game / 'skse64_loader.exe') +
            '\n1\\workingDirectory=' + str(config.P.game) + '\n1\\arguments=\n')
        self.source = config.P.profiles / 'Source'
        self.source.mkdir()
        (self.source / 'modlist.txt').write_text('+DevBench\n')
        (self.source / 'SkyrimPrefs.ini').write_text('[Main]\nbSaveOnTravel=1\n')

    def preflight(self):
        with patch.object(runner.native, 'processes', return_value=[{'pid':4,'parent':0,'name':'System'}]):
            return runner.preflight('Source')

    def test_se_preflight_requires_neither_openvr_nor_driver_nor_vrik_higgs(self):
        info = self.preflight()
        self.assertEqual(info['gameEdition'], 'se')
        self.assertIsNone(info['runtime'])
        self.assertIsNone(info['stockOpenVR'])
        self.assertEqual(config.P.required_mods, ['DevBench'])
        self.assertNotIn('openvr_paths', config.P.value)

    def test_bridge_environment_owns_deferred_loader_and_root(self):
        (config.P.game / 'skse64_loader.exe').unlink()
        (config.P.mo2 / 'plugins/rootbuilder').mkdir(parents=True)
        (config.P.mo2 / 'plugins/mo2aibridge').mkdir(exist_ok=True)
        (config.P.mo2 / 'plugins/mo2aibridge-native.dll').touch()
        value = dict(self.value, bridge_environment='mo2-environment/1',
                     bridge_token=str(config.P.mo2 / 'plugins/mo2aibridge/mo2aibridge-token.txt'))
        config.configure(value, discover_installed=True)
        with patch('skyrim_autotest.profile_inputs.launch_files', side_effect=AssertionError), \
                patch('skyrim_autotest.profile_inputs.local_preflight', side_effect=AssertionError), \
                patch('skyrim_autotest.profile_inputs.root_builder_files', side_effect=AssertionError):
            info = self.preflight()
        self.assertEqual((info['dlls'], info['configHashes'], info['profileHashes']), ({},{},{}))
        self.assertIsNone(info['rootBuilder'])
        self.assertIsNone(info['rootBuilderPassive'])
        self.assertIsNone(info['rootBuilderData'])
        with self.assertRaisesRegex(config.ConfigurationError, 'connect again'):
            config.configure(self.value, discover_installed=True)
        with self.assertRaisesRegex(config.ConfigurationError, 'exclusive'):
            config.configure(dict(value, root_builder_passive={}))

    def test_registered_staging_only_for_bridge_and_no_local_path(self):
        row = dict(resourceId='approved-reader', destination='SKSE/Plugins/Reader.dll', sha256='a'*64)
        value = dict(self.value, bridge_environment='mo2-environment/1', staged_plugins=[row])
        plan = config.configure(value)
        self.assertEqual(config.configure(plan)['staged_plugins'], [row])
        with self.assertRaises(config.ConfigurationError):
            config.configure(dict(self.value, staged_plugins=[row]))
        for extra in (dict(resourceId='..'), dict(source='some.dll'), dict(sha256='X'),
                      dict(destination='SKSE/Plugins/../outside.dll'), dict(destination='SKSE/Plugins/other.json')):
            with self.subTest(extra=extra), self.assertRaises(config.ConfigurationError):
                config.configure(dict(value, staged_plugins=[dict(row, **extra)]))

    def test_staged_devbench_and_hit_witness_must_pin_the_same_image(self):
        witness_pin = 'a' * 64
        value = dict(self.value, engine_hit_witness={'devbenchSha256': witness_pin})
        self.assertEqual(config.configure(value)['staged_plugins'], [])
        staged = {'source': str(self.root / 'owned.dll'), 'destination': r'skse\Plugins\DEVBENCH.dll',
                  'sha256': 'b' * 64}
        with self.assertRaisesRegex(config.ConfigurationError, 'Staged DevBench DLL SHA-256 conflicts'):
            config.configure(dict(value, staged_plugins=[staged]))
        staged['sha256'] = witness_pin
        self.assertEqual(config.configure(dict(value, staged_plugins=[staged]))['staged_plugins'][0]['sha256'],
                         witness_pin)

    def test_vr_default_and_discovery_paths_remain_separate(self):
        self.assertEqual(editions.target({})['executable'], 'SkyrimVR.exe')
        for edition in ('se', 'vr'):
            result = editions.runtime_candidates(dict(game_edition=edition, overwrite=str(self.root)))
            self.assertIn('/devbench/' + edition + '/runtime.json', result[0].as_posix())
        explicit = [str(self.root / 'pinned-runtime.json')]
        self.assertEqual(editions.runtime_candidates(dict(devbench_runtime_files=explicit)), [Path(explicit[0])])

    def test_wrong_edition_vr_configuration_and_probe_are_rejected(self):
        for value in (dict(self.value, game_edition='ae'), dict(self.value, allow_background_physical_vr=True),
                      dict(self.value, allow_steam_client_restart=True)):
            with self.assertRaises(config.ConfigurationError): config.configure(value)
        for scenario in ({'kind': 'vr-hand-probe'}, {'steps': [{'tool': 'driver'}]}, {'startMode': 'new-game'}):
            with self.assertRaises(ValueError): editions.validate_scenario(self.value, scenario, 'none', 'devbench')

    def test_se_wait_file_is_bound_to_exact_inputs_and_to_wait_scenarios_only(self):
        import hashlib
        from skyrim_autotest import game_wait, se_wait, run_inputs

        action = {'action': game_wait.ACTION, 'actionId': 'one-day', 'hours': 24, 'toleranceGameHours': .1}
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
            {'name': 'one day', 'tool': 'platform', 'args': {'operation': 'input.perform', 'request': action},
             'timeout': 60, 'assert': [{'path': 'wait.completed', 'equals': True}]}]}
        scenario_path = self.root / 'wait.json'
        scenario_path.write_text(json.dumps(scenario), encoding='utf-8')
        config_path = self.root / 'params.json'
        config_path.write_text(json.dumps(self.value), encoding='utf-8')
        file = self.root / se_wait.DLL
        check = ['--config', str(config_path), 'config-check', '--scenario', str(scenario_path)]
        original = config.P.snapshot()
        vr = {'game_edition': 'vr'}
        with patch('skyrim_autotest.installation.game_version') as version, \
                patch.object(se_wait, '__file__', str(self.root / 'se_wait.py')), \
                patch.object(se_wait, 'SHA256', hashlib.sha256(b'fixture').hexdigest()):
            self.assertIs(game_wait.prepare(vr, scenario), vr)
            self.assertIs(game_wait.prepare(original, {'steps': []}), original)
            version.assert_not_called()
            version.return_value = '1.6.1170.0'
            self.assertIs(game_wait.prepare(original, scenario), original)
            version.return_value = None
            with self.assertRaisesRegex(ValueError, 'identify'):
                game_wait.prepare(original, scenario)
            version.return_value = se_wait.RUNTIME
            with self.assertRaisesRegex(ValueError, 'Missing or changed'):
                game_wait.prepare(original, scenario)
            file.write_bytes(b'fixture')
            prepared = game_wait.prepare(original, scenario)
            self.assertIs(game_wait.prepare(prepared, scenario), prepared)
            self.assertFalse(original['staged_plugins'])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code = cli.main(check)
            self.assertEqual(code, 0, output.getvalue())
            reply = json.loads(output.getvalue())
            self.assertEqual(reply['vfsPlan']['files'][0]['path'], se_wait.DESTINATION)
            pins = reply['runInputPins']
            self.assertEqual(pins['configurationSha256'], run_inputs.digest(prepared))
            self.assertFalse(config.P.staged_plugins)
            with patch.object(runner, 'recover', side_effect=RuntimeError('stop before recovery')):
                with self.assertRaisesRegex(RuntimeError, 'stop before recovery'):
                    runner.run('Source', scenario_path, input_pins=pins)
            def stop_before_lock():
                self.assertEqual(config.P.staged_plugins, prepared['staged_plugins'])
                raise RuntimeError('stop before lock')
            with patch.object(runner, 'recover'), patch.object(runner.native, 'SessionMutex', side_effect=stop_before_lock):
                with self.assertRaisesRegex(RuntimeError, 'stop before lock'):
                    runner.run('Source', scenario_path, input_pins=pins)
                self.assertFalse(config.P.staged_plugins)
            with patch.object(runner, 'recover') as recover:
                with self.assertRaises(run_inputs.InputMismatch):
                    runner.run('Source', scenario_path, input_pins=dict(pins, configurationSha256='0'*64))
                file.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'Missing or changed') as refused:
                    runner.run('Source', scenario_path, input_pins=pins)
                self.assertEqual(refused.exception.admission['stage'], 'game_wait_inputs')
                recover.assert_not_called()
            self.assertFalse((config.P.overwrite / se_wait.DESTINATION).exists())

    def test_config_check_and_run_reject_orders_without_executable_readiness_and_steps(self):
        config_path, scenario_path = self.root / 'operator.json', self.root / 'scenario.json'
        config_path.write_text(json.dumps(self.value), encoding='utf-8')
        inspection = {'name':'world', 'tool':'inspect', 'assert':[{'exists':True}]}
        base = {'schemaVersion':1, 'steps':[inspection]}
        save_step = {'name':'save', 'tool':'platform', 'args':{'operation':'object.perform', 'request':{
            'action':'save_game', 'saveTag':'sample', 'scope':'owned-disposable-profile'}}, 'assert':[{'exists':True}]}
        for scenario, reason in (
                (base, 'initial cell, pinned save or explicit New Game'),
                (dict(base, cell='VRPlayroom01'), 'startup screen'),
                (dict(base, cell='QASmoke', postSteps=[inspection]), 'postSteps'),
                (dict(base, cell='QASmoke', kind='vr-mobility-probe'), 'cannot execute declarative steps'),
                (dict(base, cell='QASmoke', steps=[save_step]), 'allow_owned_save_load')):
            with self.subTest(reason=reason), patch.object(runner, 'recover') as recover:
                scenario_path.write_text(json.dumps(scenario), encoding='utf-8')
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    code = cli.main(['--config', str(config_path), 'config-check', '--scenario', str(scenario_path)])
                self.assertEqual(code, 2)
                self.assertIn(reason, json.loads(output.getvalue())['reason'])
                with self.assertRaisesRegex(ValueError, reason):
                    runner.run('Source', scenario_path)
                recover.assert_not_called()

    def test_config_check_and_run_enforce_the_declared_photo_budget_in_both_editions(self):
        from test_se_photography import policy_fixture

        def shot(photo_id):
            request = {'action': 'capture_fixture_photo', 'actor': {'referenceTag': 'npc'}, 'photoId': photo_id,
                       'format': 'png', 'minimumWidthPixels': 640, 'minimumHeightPixels': 480,
                       'configuration': {}, 'requireActualMetadata': True, 'settleSeconds': 0,
                       'qualityPolicy': 'original-render-no-upscale'}
            return {'name': 'Capture ' + photo_id, 'tool': 'platform',
                    'args': {'operation': 'object.perform', 'request': request},
                    'assert': [{'path': 'photo.saved', 'equals': True}]}

        for edition in ('se', 'vr'):
            value = config.template(edition)
            value.update({key: str(self.root / key) for key in config.REQUIRED})
            photo = {'captureProvider': 'synthetic', 'distanceGameUnits': 800}
            if edition == 'se':
                photo['seReadback'] = policy_fixture()
            for ids, limit, reason in (
                    (('first', 'second'), 1, 'Planned fixture photos (2) exceed photography.maximumPhotos (1)'),
                    (('first', 'first'), 2, "Duplicate declared fixture photoId 'first'"),
                    (('first', 'second'), 2, None)):
                with self.subTest(edition=edition, ids=ids, limit=limit), patch.object(runner, 'recover') as recover:
                    value['photography'] = dict(photo, maximumPhotos=limit)
                    # The ordinary DevBench capture is separate from the fixture photo budget.
                    steps = [{'name': 'Diagnostic capture', 'tool': 'capture',
                              'args': {'kind': 'native'}, 'observe': True}, *[shot(photo_id) for photo_id in ids]]
                    scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': steps}
                    if edition == 'vr':
                        scenario = dict(scenario, kind='vr-hand-probe', steps=[], postSteps=steps)
                    config_path, scenario_path = self.root / 'operator.json', self.root / 'scenario.json'
                    config_path.write_text(json.dumps(value), encoding='utf-8')
                    scenario_path.write_text(json.dumps(scenario), encoding='utf-8')
                    with contextlib.redirect_stdout(io.StringIO()) as output:
                        code = cli.main(['--config', str(config_path), 'config-check', '--scenario', str(scenario_path)])
                    verdict = json.loads(output.getvalue())
                    if reason is None:
                        self.assertEqual(code, 0, verdict)
                        self.assertTrue(verdict['scenarioValid'])
                    else:
                        self.assertEqual(code, 2, verdict)
                        self.assertEqual(verdict['reason'], reason)
                        with self.assertRaises(ValueError) as refusal:
                            runner.run('Source', scenario_path)
                        self.assertEqual(str(refusal.exception), reason)
                    recover.assert_not_called()

    def test_offline_edition_rejects_flat_gameplay_and_diagnostic_mobility_backend(self):
        vr = config.template('vr')
        move = {'tool':'platform', 'args':{'operation':'input.perform', 'request':{'domain':'se-gameplay'}}}
        with self.assertRaisesRegex(ValueError, 'Skyrim SE target'):
            editions.validate_scenario(vr, {'cell':'QASmoke', 'steps':[move]}, 'file', 'driver')
        with self.assertRaisesRegex(ValueError, 'physical file adapter'):
            editions.validate_scenario(vr, {'cell':'QASmoke', 'kind':'vr-mobility-probe'}, 'file', 'devbench')

    def test_se_blocks_legacy_fixture_photo_readback_without_blocking_devbench_capture(self):
        create = {'tool': 'platform', 'args': {'operation': 'object.perform',
                                              'request': {'action': 'create_fixture_actor'}}}
        capture = {'tool': 'capture', 'args': {'kind': 'native'}}
        frame = {'tool': 'platform', 'args': {'operation': 'object.perform',
                                             'request': {'action': 'frame_fixture_actor'}}}
        measure = {'tool': 'platform', 'args': {'operation': 'world.read',
                                               'request': {'observation': 'fixture-actor-state'}}}
        for unsupported in (frame, measure, {'tool': 'photography_readback'}):
            with self.subTest(unsupported=unsupported):
                steps = {'steps': [create, unsupported]}
                with self.assertRaisesRegex(ValueError, 'Skyrim SE needs a flat camera and projection provider'):
                    editions.validate_scenario(self.value, steps, 'none', 'devbench')
                editions.validate_scenario(config.template('vr'), steps, 'file', 'driver')
        editions.validate_scenario(self.value, {'steps': [create, capture]}, 'none', 'devbench')

    def test_vr_quit_grace_is_an_explicit_vr_only_opt_in(self):
        vr = config.template('vr')
        vr.update({key: str(self.root / key) for key in config.REQUIRED})
        self.assertNotIn('vr_shutdown', config.configure(vr))
        for policy in ('console-qqq-grace-v1', 'main-menu-v1'):
            self.assertEqual(config.configure(dict(vr, vr_shutdown=policy))['vr_shutdown'], policy)
            with self.assertRaisesRegex(config.ConfigurationError, 'vr_shutdown'):
                config.configure(dict(self.value, vr_shutdown=policy))
        with self.assertRaisesRegex(config.ConfigurationError, 'vr_shutdown'):
            config.configure(dict(vr, vr_shutdown=True))

    def test_se_root_payload_and_old_cache_do_not_identify_a_plugin(self):
        (config.P.mods / 'Inactive/Root').mkdir(parents=True)
        self.preflight()
        (config.P.mods / 'DevBench/Root').mkdir(parents=True)
        cache = config.P.mo2 / 'plugins/data/RootBuilder/Skyrim/old'
        cache.mkdir(parents=True)
        self.preflight()
        (cache / 'BuildData.json').write_text('{}')
        with self.assertRaisesRegex(runner.Blocked, 'Root Builder'):
            self.preflight()

    def test_se_linked_loader_must_still_be_registered_in_game(self):
        loader = config.P.game / 'skse64_loader.exe'
        payload = config.P.mods / 'Managed/Root' / loader.name
        payload.parent.mkdir(parents=True)
        loader.rename(payload)
        try:
            loader.symlink_to(payload)
        except OSError as error:
            if getattr(error, 'winerror', None) != 1314:
                raise
            loader.hardlink_to(payload)
            resolve = Path.resolve
            link = patch.object(Path, 'resolve', lambda path, *a, **kw:
                                payload if path == loader else resolve(path, *a, **kw))
            link.start()
            self.addCleanup(link.stop)
        self.preflight()
        ini = config.P.mo2_ini
        ini.write_text(ini.read_text().replace(str(loader), str(payload)))
        with self.assertRaisesRegex(runner.Blocked, 'Registered SKSE'):
            self.preflight()

    def test_se_rejects_foreign_vr_session_and_ambiguous_root_builder(self):
        with patch.object(runner.native, 'processes', return_value=[{'name': 'SkyrimVR.exe', 'pid': 1}]):
            with self.assertRaisesRegex(runner.Blocked, 'Existing'): runner.preflight('Source')
        (config.P.mo2 / 'plugins/rootbuilder').mkdir(parents=True)
        with self.assertRaisesRegex(runner.Blocked, 'Root Builder'): self.preflight()

    def test_stale_other_game_loader_and_unqualified_reused_or_root_paths_are_rejected(self):
        config.P.mo2_ini.write_text(config.P.mo2_ini.read_text().replace('skse64_loader.exe', 'sksevr_loader.exe'))
        with self.assertRaisesRegex(runner.Blocked, 'Registered SKSE'): self.preflight()
        for change in ({'reuse_test_profile': True}, {'root_builder_data': str(self.root / 'VR')}):
            with self.assertRaises(config.ConfigurationError): config.configure(dict(self.value, **change))

    def test_native_setup_reserves_name_without_copying_or_selecting_profile(self):
        value = dict(self.value, bridge_environment='mo2-environment/1')
        runner.configure(value)
        directory = runner.RUNS / 'native-setup'
        directory.mkdir(parents=True)
        state = dict(id='20261231-190102-c11a0b', runner=None, snapshots=[], owned=[], launchIntents={},
                     checks=[], preflight=self.preflight(), configuration=config.P.snapshot(), scenario={},
                     driverBackend='none', inputBackend='devbench', restored=False)
        session = runner.Session(directory, state)
        original = config.P.mo2_ini.read_bytes()
        session.setup()
        self.assertTrue(state['bridgeOwnsProfile'])
        self.assertFalse(Path(state['testProfile']).exists())
        self.assertEqual(config.P.mo2_ini.read_bytes(), original)
        self.assertFalse(state['snapshots'])

    def test_se_setup_restores_and_archives_without_vr_write_or_driver_download(self):
        from skyrim_autotest import save_protection

        source_ini = '[General]\nsLanguage=ENGLISH'
        source_custom = '[General]\nbAlwaysActive=0\n'
        (self.source / 'Skyrim.ini').write_text(source_ini)
        (self.source / 'SkyrimCustom.ini').write_text(source_custom)
        info = self.preflight()
        directory = runner.RUNS / 'se-offline'
        directory.mkdir(parents=True)
        state = dict(id='se-offline', runner=None, snapshots=[], owned=[], launchIntents={},
                     checks=[], preflight=info, configuration=config.P.snapshot(), scenario={'requireSaveCustody': True},
                     driverBackend='none', inputBackend='devbench', restored=False)
        session = runner.Session(directory, state)
        original = config.P.mo2_ini.read_bytes()
        with (patch.object(runner, 'verified_driver_build', side_effect=AssertionError('VR driver accessed')),
              patch('urllib.request.urlopen', side_effect=AssertionError('download attempted')),
              patch.object(save_protection, 'documents_folder', return_value=self.root / 'Documents')):
            session.setup()
        paths = [p['path'] for p in state['snapshots']]
        self.assertFalse(any('openvr' in p.lower() or 'steamvr' in p.lower() for p in paths))
        self.assertTrue(Path(state['testProfile']).is_dir())
        copied = Path(state['testProfile'])
        self.assertIn('bAlwaysActive=1', (copied / 'Skyrim.ini').read_text())
        self.assertIn('sLanguage=ENGLISH', (copied / 'Skyrim.ini').read_text())
        self.assertIn('bAlwaysActive=1', (copied / 'SkyrimCustom.ini').read_text())
        self.assertEqual(len(state['seBackgroundPreparation']['files']), 2)
        with patch.object(runner.native, 'processes', return_value=[{'pid':4,'parent':0,'name':'System'}]), patch.object(session, 'collect', return_value=True):
            session.cleanup()
        self.assertTrue(state['restored'])
        self.assertEqual(state['saveCustody']['status'], 'unchanged')
        self.assertEqual(set(state['saveCustody']['roots']), {'source-profile', 'documents-saves', 'documents-mo2-alias'})
        self.assertEqual(config.P.mo2_ini.read_bytes(), original)
        self.assertFalse(Path(state['testProfile']).exists())
        self.assertTrue((directory / 'test-profile/modlist.txt').exists())
        self.assertEqual((self.source / 'SkyrimPrefs.ini').read_text(), '[Main]\nbSaveOnTravel=1\n')
        self.assertEqual((self.source / 'Skyrim.ini').read_text(), source_ini)
        self.assertEqual((self.source / 'SkyrimCustom.ini').read_text(), source_custom)
        self.assertIn('bAlwaysActive=1', (directory / 'test-profile/SkyrimCustom.ini').read_text())

    def test_se_staging_writes_the_exact_payload_that_was_hashed(self):
        from contextlib import contextmanager

        source = self.root / 'provider.dll'
        source.write_bytes(b'approved provider')
        destination = 'SKSE/Plugins/Provider.dll'
        target = config.P.overwrite / destination
        expected = runner.sha(source)
        runner.configure({**self.value, 'staged_plugins': [
            {'source': str(source), 'destination': destination, 'sha256': expected},
        ]})
        target.parent.mkdir(parents=True)
        target.write_bytes(b'original overwrite provider')
        info = self.preflight()
        directory = runner.RUNS / 'se-stage-immutable'
        directory.mkdir(parents=True)
        state = dict(id='se-stage-immutable', runner=None, snapshots=[], owned=[], launchIntents={},
                     preflight=info, configuration=config.P.snapshot(), scenario={}, driverBackend='none')
        session = runner.Session(directory, state)
        original_open = Path.open
        source_reads = []

        @contextmanager
        def open_then_replace(path, mode='r', *args, **kwargs):
            with original_open(path, mode, *args, **kwargs) as stream:
                yield stream
            if path == source and mode == 'rb':
                source_reads.append(path)
                if len(source_reads) == 1:
                    with original_open(source, 'wb') as replacement:
                        replacement.write(b'different provider after the read')

        with patch.object(Path, 'open', new=open_then_replace):
            session.setup()
        self.assertEqual(len(source_reads), 1)
        self.assertEqual(target.read_bytes(), b'approved provider')
        self.assertEqual(source.read_bytes(), b'different provider after the read')
        session.verify_prepared_inputs()
        self.assertEqual(state['preparedInputsAtDispatch']['stagedPlugins'],
                         [{'destination': str(target.resolve()), 'sha256': expected}])
        self.assertEqual(runner.sha(target), expected)

    def test_missing_ini_key_preserves_last_value_without_terminal_newline(self):
        for newline in ('\n', '\r\n'):
            with self.subTest(newline=repr(newline)):
                original = '[General]' + newline + 'sLanguage=ENGLISH'
                actual = runner.set_ini(original, 'General', 'bAlwaysActive', '1')
                self.assertEqual(actual, original + newline + 'bAlwaysActive=1' + newline)

    def test_save_custody_failure_preserves_subject_and_finishes_restoration(self):
        from skyrim_autotest import run_outcomes, save_protection

        active = config.P.profiles / 'Original'
        (active / 'saves').mkdir(parents=True)
        (self.source / 'saves').mkdir()
        (self.source / 'saves' / 'source.ess').write_bytes(b'test source bytes')
        config.P.mo2_ini.write_text(config.P.mo2_ini.read_text().replace('@ByteArray(Source)', '@ByteArray(Original)'))
        original_ini = config.P.mo2_ini.read_bytes()
        doc = self.root / 'Documents'
        physical = doc / 'My Games' / 'Skyrim Special Edition' / 'Saves'
        physical.mkdir(parents=True)
        existing = physical / 'original.ess'
        existing.write_bytes(b'test original content')
        info = self.preflight()
        directory = runner.RUNS / 'se-custody'
        directory.mkdir(parents=True)
        state = dict(id='se-custody', runner=None, snapshots=[], owned=[], launchIntents={},
                     checks=[], preflight=info, configuration=config.P.snapshot(), result='passed',
                     scenario={'requireSaveCustody': True}, executionStages=[{'name': 'scenario', 'status': 'completed'}],
                     driverBackend='none', inputBackend='devbench', restored=False)
        session = runner.Session(directory, state)
        with patch.object(save_protection, 'documents_folder', return_value=doc):
            session.setup()
        baseline = runner.read_json(directory / 'original-saves-before.json')['snapshot']['roots']
        self.assertEqual(set(baseline), {'source-profile', 'original-profile', 'documents-saves', 'documents-mo2-alias'})
        self.assertEqual(baseline['original-profile']['files'], {})
        self.assertEqual(baseline['documents-mo2-alias']['state'], 'absent')
        self.assertEqual(Path(baseline['source-profile']['path']), self.source / 'saves')
        self.assertEqual(Path(baseline['original-profile']['path']), active / 'saves')

        affected = active / 'saves' / 'unexpected.skse'
        affected.write_bytes(b'test foreign save')
        with (patch.object(runner.native, 'processes', return_value=[{'pid': 4, 'parent': 0, 'name': 'System'}]),
              patch.object(session, 'collect', return_value=True)):
            session.cleanup()
        self.assertEqual(state['saveCustody']['status'], 'changed')
        self.assertEqual(state['saveCustody']['roots']['original-profile']['added'], 1)
        self.assertEqual(state['result'], 'failed')
        self.assertEqual(run_outcomes.project(state, None, None, [])['subject']['verdict'], 'passed')
        self.assertTrue(state['restored'])
        self.assertEqual(config.P.mo2_ini.read_bytes(), original_ini)
        self.assertEqual(affected.read_bytes(), b'test foreign save')
        self.assertTrue((directory / 'test-profile').is_dir())

        # Recovery keeps the original comparison even if the external change disappears.
        affected.unlink()
        state['saveCustody'] = {'status': 'baseline-recorded', 'before': state['saveCustody']['before']}
        with patch('skyrim_autotest.save_custody.snapshot', side_effect=AssertionError('repeated sample')):
            save_protection.finish(session)
        self.assertEqual(state['saveCustody']['status'], 'changed')

    def test_original_save_baseline_refusal_precedes_profile_mutation(self):
        from skyrim_autotest import save_protection

        info = self.preflight()
        directory = runner.RUNS / 'se-custody-refused'
        directory.mkdir(parents=True)
        state = dict(id='se-custody-refused', runner=None, snapshots=[], owned=[], launchIntents={},
                     checks=[], preflight=info, configuration=config.P.snapshot(),
                     scenario={'requireSaveCustody': True}, driverBackend='none', inputBackend='devbench')
        session = runner.Session(directory, state)
        with (patch.object(save_protection, 'documents_folder', side_effect=OSError('Documents unavailable')),
              self.assertRaisesRegex(runner.Blocked, 'Original save baseline unavailable')):
            session.setup()
        self.assertEqual(state['saveCustody']['status'], 'baseline-unavailable')
        self.assertFalse(state['snapshots'])
        self.assertNotIn('testProfile', state)

    def test_se_collection_does_not_require_steamvr_metadata(self):
        info = self.preflight()
        directory = runner.RUNS / 'se-collect'; directory.mkdir(parents=True)
        session = runner.Session(directory, dict(id='se-collect', configuration=config.P.snapshot(),
            preflight=info, launchIntents={}, owned=[], snapshots=[]))
        self.assertTrue(session.collect())
        manifest = runner.read_json(directory / 'evidence/manifest.json')
        self.assertFalse(any(p.get('kind') == 'steamvr-log' for p in manifest))

    def test_dual_install_templates_isolate_runtime_and_select_actual_bridge(self):
        with patch.dict('os.environ', {'LOCALAPPDATA': str(self.root)}):
            for edition, extra, port in [('se', [], 8930), ('vr', ['--bridge-port', '8931'], 8931)]:
                directory = self.root / edition
                args = ['init', '--edition', edition, '--directory', str(directory)]
                self.assertEqual(cli.main(args + extra), 0)
                path = directory / 'config.json'
                settings = json.loads(path.read_bytes())
                self.assertEqual(Path(settings['runtime']), self.root / 'Skyrim Autotest' / edition)
                self.assertEqual(settings['bridge_port'], port)
                self.assertEqual(cli.main(args + ['--bridge-port', '9000']), 2)
                self.assertEqual(json.loads(path.read_bytes()), settings)

    def test_invalid_bridge_override_never_writes_template(self):
        directory = self.root / 'invalid'
        for port in ['0', '65536']:
            self.assertEqual(cli.main(['init', '--directory', str(directory), '--bridge-port', port]), 2)
            self.assertFalse(directory.exists())
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(['init', '--spec', 'external.json', '--bridge-port', '8931']), 2)
        self.assertIn('setup specification', output.getvalue())

    def test_se_init_does_not_supply_vr_probe_examples(self):
        dest = self.root / 'init'
        self.assertEqual(cli.main(['init', '--edition', 'se', '--directory', str(dest)]), 0)
        value = json.loads((dest / 'config.json').read_text())
        self.assertEqual(value['game_edition'], 'se')
        self.assertNotIn('openvr_paths', value)
        self.assertEqual(sorted(p.name for p in dest.glob('*.json')),
                         ['config.json', 'se-aim-pickup.scenario.json', 'se-full-cycle.scenario.json', 'se-inventory-equipment.scenario.json',
                          'se-movement-hold.scenario.json', 'se-world-smoke.json',
                          'test-extension-load-order.manifest.json', 'test-extension-load-order.scenario.json'])
