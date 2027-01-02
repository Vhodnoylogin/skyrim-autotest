"""Exercise the launcher side of the native Bridge environment protocol."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import bridge_environment as env, profile_inputs


class EnvironmentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        token = Path(tmp.name) / 'token'
        token.write_text('private')
        self.cfg = dict(bridge_environment=env.SCHEMA, game_edition='se', bridge_port=8930,
                        bridge_token=str(token), mo2=tmp.name)
        self.manager = dict(pid=123, birth=5, path=r'D:\MO2\ModOrganizer.exe')
        self.bridge = dict(instanceId='i', serverBootId='b', mo2Pid=123,
                           capabilities=dict(environment=env.SCHEMA))
        self.state = dict(configuration=self.cfg, owned=[], testProfileName='Test', preflight=dict(profile='Base'))
        self.saved = []
        self.session = SimpleNamespace(state=self.state, save=lambda: self.saved.append(str(self.state)))
        self.row = dict(schema=env.SCHEMA, instanceId='i', serverBootId='b', profile='Test',
                        state='idle', ready=False, leaseId=None)
        self.posts = []
        self.pending = self.lose = False
        self.enterContext(patch.object(env.native, 'identity', return_value=self.manager))
        self.enterContext(patch.object(env.transport, 'request', self.request))

    def request(self, port, route, body=None, *, token, timeout):
        self.assertEqual((port, token), (8930, 'private'))
        if route == 'environment':
            return self.row.copy()
        if route.startswith('environment?sourceProfile=Base&devbench=1'):
            self.assertIn('expectedProfile=Original', route)
            return dict(self.row, sourceOrder=dict(profile='Base', primaryPlugins=[],
                orderSha256={k:'1'*64 for k in ('plugins.txt','loadorder.txt','modlist.txt')},
                devbench=dict(sha256='a'*64, mod='Host', real='D:/Mods/Host/SKSE/Plugins/devbench.dll')))
        if route.startswith('environment?saves='):
            return self.row.copy()
        if route == 'operations?id=b%3A' + '1'*32:
            return self.op
        self.assertIn(body['operationId'], self.saved[-1])
        self.assertEqual((body['expectedInstance'], body['expectedServerBootId'], body['expectedProfile']),
                         ('i', 'b', self.row['profile']))
        self.posts.append(route)
        if route == 'environment/prepare':
            self.assertEqual(body['sourceProfile'], self.state['preflight']['profile'])
            if 'testProfile' in body:
                if 'protectConfigs' not in body:
                    self.assertEqual(body['vfsPins'], [])
                self.row.update(originalProfile=self.row['profile'], testProfile=body['testProfile'],
                                profile=body['testProfile'], evidence=dict(profileReady=True, vfsReady=True))
                self.row['evidence']['vfs'] = {'mismatches':0}
                if 'protectConfigs' in body:
                    self.guarded(body)
                if 'screenshots' in body:
                    self.screen = dict(mode='native', preferencesVerified=True, originalsVerified=True,
                                       defaultBaseNameVerified=True, protectedFiles=3, protectionActive=True,
                                       initialIndex=100000 + int(env.sha256(self.state['id'].encode()).hexdigest()[:6], 16))
                    self.row['evidence']['profile'] = dict(screenshots=self.screen)
                if 'activationHandStartupFixture' in body:
                    self.hand = dict(setting='bActivateWithBothWands:VRInput', value=True, preferencesVerified=True,
                                     sourceVerified=True, files=[dict(name=name, sourcePresent=False,
                                     sourceSha256=env.sha256(b'').hexdigest(), preparedSha256='c'*64)
                                     for name in ('skyrim.ini','skyrimprefs.ini')])
                    self.row['evidence'].setdefault('profile', {})['activationHandStartupFixture'] = self.hand
                if 'ownedSaves' in body:
                    self.data = dict(body['ownedSaves'], localDirectory='D:/Profiles/'+body['testProfile']+'/saves',
                        probeVerified=True, pairs=[], checkpointLaunchOperationId=None,
                        mapping=dict(marker='a'*32, nonce='b'*32, sha256=env.sha256(b'b'*32).hexdigest(),
                                     preparedBeforeLaunch=True))
                    self.row['evidence']['profile'] = dict(ownedSaves=self.data)
                if 'vrCalibration' in body:
                    self.row['evidence']['profile'] = dict(vrCalibration=dict(body['vrCalibration'],
                        sourceVerified=True, preferencesVerified=True, heightOffset='-1.250',
                        beforePresent=False, beforeSha256=env.sha256(b'').hexdigest(), preparedSha256='f'*64))
                if 'stagedPlugins' in body:
                    self.plugins = body['stagedPlugins']
                    self.row['evidence']['stagedPlugins'] = [dict(p, sourceVerified=True, copyVerified=True,
                        vfsVerified=True) for p in self.plugins]
                if 'saveFixture' in body:
                    self.row['evidence']['profile'] = dict(saveFixture=dict(body['saveFixture'],
                        sourceVerified=True, copyVerified=True, localDirectory=r'D:\Profiles\Test\saves'))
            self.row.update(runtime=body['runtime'], sourceProfile=body['sourceProfile'], leaseId=body['leaseId'],
                            state='prepared', ready=True)
        elif route == 'environment/checkpoint':
            self.data.update(pairs=body['pairs'], checkpointLaunchOperationId=body['launchOperationId'])
            self.row.update(state='prepared', ready=True)
        else:
            self.assertEqual(route, 'environment/restore')
            if hasattr(self, 'screen'):
                self.screen['protectionActive'] = False
            if hasattr(self, 'data'):
                if self.data['pairs']:
                    self.assertEqual(body['saveReceipt'], {k:self.data[k] for k in ('pairs','checkpointLaunchOperationId')})
                else:
                    self.assertNotIn('saveReceipt', body)
                self.data.update(clientReceiptAccepted=bool(self.data['pairs']))
            self.assertEqual(body['leaseId'], self.row['leaseId'])
            self.row.update(state='restored')
            if 'originalProfile' in self.row:
                self.row.update(profile=self.row['originalProfile'], ready=True, recoveryRequired=False)
                self.row['evidence'].update(profileRestored=True)
                if 'configProtection' in self.row['evidence']:
                    self.row['evidence']['configProtection']['protectionActive'] = False
                    self.row['evidence'].pop('requirements')
                if hasattr(self, 'plugins'):
                    self.row['evidence']['stagedPlugins'] = [dict(p, removed=True, vfsRestored=True)
                                                             for p in self.plugins]
        if self.lose:
            raise TimeoutError
        self.op = dict(route='/'+route, operationId=body['operationId'], id='b:' + '1'*32, terminal=True,
                       state='succeeded', httpStatus=200, serverBootId='b', result=dict(self.row, applied=True))
        return dict(self.row, applied=True, operation=dict(self.op, terminal=not self.pending))

    def prepare(self):
        env.prepare(self.session, self.bridge, self.manager, 'private')

    def managed(self):
        self.cfg.update(profiles='D:/Profiles', mods='D:/Mods', overwrite='D:/Overwrite', required_mods=['Host'])
        self.bridge['capabilities'].update(environmentScope=env.SCOPE, environmentSourceOrder='profile-order/1',
            environmentRequirements='profile-requirements/1', environmentConfigProtection='source-mod-configs/1',
            environmentSourceDevBench='source-devbench/1', environmentOriginalSaves='original-saves/1',
            environmentStagedPlugins='registered-overwrite/1', environmentDevBenchConfig='registered-json/1')
        item = dict(resourceId='Ready', kind='stagedPlugin', sha256='d'*64, destination=env.DEV_CONFIG,
                    beforeSha256='b'*64)
        self.row.update(profile='Original', resources=dict(schema='mo2-environment-resources/1',
                                                          state='loaded', entries=[item]))
        self.state.update(id='20261231-190102-c11a0b', scenario=dict(requireSaveCustody=True))

    def guarded(self, body):
        self.assertIn(dict(path='SKSE/Plugins/devbench.dll', sha256='a'*64,
                           real=r'd:\mods\host\skse\plugins\devbench.dll'), body['vfsPins'])
        self.assertEqual(body['requiredMods'], ['Host'])
        self.assertTrue(body['protectConfigs'])
        order = dict(modOrderSha256='3'*64, pluginOrderSha256='4'*64)
        requirements = {k:body[k] for k in ('requiredMods','pluginOrder') if k in body}
        proof = self.row['evidence']
        proof.update(gameVersion='1.7.104.0', game=dict(sha256='5'*64, size=300),
                     observedOrder=order, requirements=dict(requirements, verified=True, **order),
                     configProtection=dict(files=3, bytes=124, sha256='b'*64, verified=True, protectionActive=True))
        if body.get('originalSaves'):
            roots = {k:dict(files=0,bytes=0,directories=0,state='absent',sha256='5'*64) for k in
                     ('original-profile','source-profile','documents-saves','documents-mo2-alias')}
            proof['originalSaves'] = dict(roots=roots, verified=True, sha256='c'*64)

    def test_managed_source_custody_and_requirements(self):
        from skyrim_autotest import bridge_run
        self.managed()
        self.cfg.update(plugin_order_pins=dict(active=['A.esp']),
                        vfs_pins=[dict(path='A.esp', real='D:/Mods/Host/A.esp', sha256='1'*64)])
        def prepare():
            bridge_run.prepare(self.session, self.bridge, self.manager, 'private', 'Original')
        for cap in ('environmentRequirements','environmentConfigProtection','environmentSourceDevBench',
                    'environmentSourceOrder','environmentOriginalSaves'):
            with patch.dict(self.bridge['capabilities'], {cap:None}), self.assertRaises(env.Blocked):
                prepare()
        self.assertFalse(self.posts)
        with patch.dict(self.cfg, bridge_source_order={}), self.assertRaisesRegex(env.Blocked, 'order changed'):
            prepare()
        with patch.dict(self.cfg, inspect_dependencies={'observer': {'modules': {'DevBench.dll': '9'*64}}}), \
                self.assertRaisesRegex(env.Blocked, 'inspect dependency pin'):
            prepare()
        self.assertFalse(self.posts)
        prepare()
        self.assertEqual(self.plugins, [dict(resourceId='Ready', sha256='d'*64, destination=env.DEV_CONFIG)])
        self.assertNotIn('staged_plugins', self.cfg)
        proof = self.row['evidence']
        self.assertEqual(proof['requirements']['pluginOrder'], dict(active=['A.esp'], inactive=[]))
        for change in [dict(gameVersion='1.6.1170.0'), dict(game=dict(sha256='1'*64, size=300)), dict(game=None)]:
            with self.subTest(change=change), patch.dict(proof, change), self.assertRaises(env.Blocked):
                env.verify(self.state, 'private', self.request, 1)
        for section, key, wrong in (('requirements','requiredMods',[]), ('requirements','verified',1),
                                    ('requirements','pluginOrder',{}), ('observedOrder','pluginOrderSha256','8'*64),
                                    ('configProtection','files',True), ('configProtection','bytes',25),
                                    ('configProtection','protectionActive',False), ('originalSaves','roots',{}),
                                    ('originalSaves','sha256','f'*64)):
            with self.subTest(section=section, key=key), patch.dict(proof[section], {key:wrong}), self.assertRaises(env.Blocked):
                env.verify(self.state, 'private', self.request, 1)
        self.assertEqual(self.state['saveCustody']['status'], 'baseline-recorded')
        env.restore(self.session)
        self.assertEqual(self.state['saveCustody']['status'], 'unchanged')
        self.assertFalse(self.state['environmentLease']['returnedConfigProtection']['protectionActive'])

    def test_delegated(self):
        self.row.update(profile='Original')
        self.bridge['capabilities']['environmentScope'] = env.SCOPE
        env.prepare(self.session, self.bridge, self.manager, 'private', original_profile='Original')
        env.verify(self.state, 'private', self.request, 1)
        for field in ('profileReady', 'vfsReady'):
            with patch.dict(self.row['evidence'], {field: False}), self.assertRaises(env.Blocked):
                env.verify(self.state, 'private', self.request, 1)
        env.restore(self.session)
        self.assertEqual(self.row['profile'], 'Original')

    def test_reduced_profile(self):
        self.row.update(profile='Original')
        self.state['preflight']['profile'] = 'Base +'
        self.bridge['capabilities'].update(environmentScope=env.SCOPE,
            environmentSourceOrder='profile-order/1', environmentCopiedProfileMods='se-reduction/1')
        hashes = dict.fromkeys(('modlist.txt','plugins.txt','loadorder.txt'), 'a'*64)
        policy = dict(enabledMods=['Trial'], enabledPlugins=['Trial.esp'], reason='minimal')
        def request(port, route, body=None, **kwargs):
            if route == 'environment?sourceProfile=Base+%2B':
                return dict(self.row, sourceOrder=dict(profile='Base +', orderSha256=hashes,
                                                       primaryPlugins=['Skyrim.esm']))
            if route == 'environment/prepare':
                self.assertEqual(body['orderSha256'], hashes)
                self.assertEqual(body['copiedProfileMods'], policy)
                self.assertEqual(body['sourceProfile'], 'Base +')
                reply = self.request(port, route, body, **kwargs)
                profile = dict(activationVerified=True, additionalPrimaryPlugins=['Skyrim.esm'],
                    copiedProfileMods=dict(sourceHashes=hashes, projectedHashes=hashes,
                        enabledMods=['Trial'], enabledPlugins=['Trial.esp']))
                self.row['evidence']['profile'] = profile
                reply['operation']['result']['evidence']['profile'] = profile
                return reply
            return self.request(port, route, body, **kwargs)
        with patch.object(env.transport, 'request', request):
            def prepare(pins=None):
                env.prepare(self.session, self.bridge, self.manager, 'private', original_profile='Original',
                            copied_profile_mods=policy, order_sha256=pins)
            with self.assertRaises(env.Blocked):
                prepare({})
            self.assertFalse(self.posts)
            prepare()
            profile = self.row['evidence']['profile']
            for bad in (dict(activationVerified=False), dict(additionalPrimaryPlugins=['Foreign.esp'])):
                with patch.dict(profile, bad), self.assertRaises(env.Blocked):
                    env.verify(self.state, 'private', request, 1)
            with patch.dict(profile['copiedProfileMods'], enabledMods=[]), self.assertRaises(env.Blocked):
                env.verify(self.state, 'private', request, 1)
            env.restore(self.session)

    def test_devbench_writes_defaults_even_when_the_starting_bytes_match(self):
        from skyrim_autotest import bridge_run
        item = dict(destination=env.DEV_CONFIG, sha256='b'*64)
        self.cfg['staged_plugins'] = [item]
        registry = dict(schema='mo2-environment-resources/1', state='absent', entries=[])
        row = dict(instanceId='i', serverBootId='b', profile='Original', resources=registry)
        with patch.object(bridge_run.transport, 'request', return_value=row):
            with self.assertRaises(env.Blocked):
                bridge_run._resources(self.cfg, self.bridge, 'Original', 'private')
            registry.update(state='loaded', entries=[dict(item, kind='stagedPlugin', resourceId='Config')])
            self.assertEqual(bridge_run._resources(self.cfg, self.bridge, 'Original', 'private'),
                             (None, [dict(item, resourceId='Config')]))

    def test_registered_resources(self):
        self.row.update(profile='Original')
        caps = self.bridge['capabilities']
        caps.update(environmentScope=env.SCOPE, environmentVrCalibration='registered-preferences/1',
                    environmentStagedPlugins='registered-overwrite/1')
        calibration = dict(resourceId='VR.1', sourceSha256='c'*64)
        plugins = [dict(resourceId=n, sha256='a'*64, destination='SKSE/Plugins/'+n+'.dll') for n in ('A','B')]
        def prepare():
            env.prepare(self.session, self.bridge, self.manager, 'private', original_profile='Original',
                        vr_calibration=calibration, staged_plugins=plugins)
        with self.assertRaises(env.Blocked):
            prepare()
        self.cfg['game_edition'] = 'vr'
        with patch.dict(self.cfg, vr_hardware={}), self.assertRaises(env.Blocked):
            prepare()
        with patch.dict(calibration, resourceId='VR.'), self.assertRaises(env.Blocked):
            prepare()
        with patch.dict(plugins[0], destination='SKSE/Plugins/../other.dll'), self.assertRaises(env.Blocked):
            prepare()
        plugins.append(dict(resourceId='Config', sha256='d'*64, destination=env.DEV_CONFIG))
        with self.assertRaises(env.Blocked):
            prepare()
        caps['environmentDevBenchConfig'] = 'registered-json/1'
        self.assertFalse(self.posts)
        prepare()
        evidence = self.row['evidence']
        before = evidence['stagedPlugins']
        height = evidence['profile']['vrCalibration']
        for key in height:
            with patch.dict(height, {key:None}), self.assertRaises(env.Blocked):
                env.verify(self.state, 'private', self.request, 1)
        with patch.dict(evidence, stagedPlugins=before[::-1]), self.assertRaises(env.Blocked):
            env.verify(self.state, 'private', self.request, 1)
        with patch.dict(before[-1], beforeSha256='a'*64), self.assertRaises(env.Blocked):
            env.verify(self.state, 'private', self.request, 1)
        with patch.dict(before[0], vfsVerified=False), self.assertRaises(env.Blocked):
            env.verify(self.state, 'private', self.request, 1)
        env.restore(self.session)
        with patch.dict(evidence, stagedPlugins=before):
            self.assertFalse(env._matches(self.row, self.state['environmentLease'], 'restored'))

    def start_owned(self):
        self.row.update(profile='Original')
        run = '20261231-190102-c11a0b'
        self.state.update(id=run, testProfileName='Autotest-'+run)
        self.bridge.update(profilesPath='D:/Profiles')
        self.bridge['capabilities'].update(environmentScope=env.SCOPE, environmentOwnedSaves='client-save-pairs/2')
        env.prepare(self.session, self.bridge, self.manager, 'private', original_profile='Original',
                    owned_saves=dict(mode='devbench-files', devbenchSha256='d'*64))
        self.row.update(state='awaitingCheckpoint', ready=False, recoveryRequired=False)
        self.data.update(launchOperationId='run1', complete=True, candidates=[])

    def test_native_uses_only_one_registered_config_or_an_explicit_pin(self):
        from skyrim_autotest import bridge_run
        self.managed()
        registry = self.row['resources']
        for entries in ([], registry['entries'] * 2):
            with patch.dict(registry, entries=entries), self.assertRaisesRegex(env.Blocked, 'Register one'):
                bridge_run.prepare(self.session, self.bridge, self.manager, 'private', 'Original')
        self.assertFalse(self.posts)
        del self.row['resources']
        self.cfg['vfs_pins'] = [dict(path=env.DEV_CONFIG, real='D:/Overwrite/'+env.DEV_CONFIG, sha256='c'*64)]
        with self.assertRaisesRegex(env.Blocked, 'protected mod'):
            bridge_run.prepare(self.session, self.bridge, self.manager, 'private', 'Original')
        self.cfg['vfs_pins'] = [dict(path=env.DEV_CONFIG, real='D:/Mods/Host/'+env.DEV_CONFIG, sha256='c'*64)]
        bridge_run.prepare(self.session, self.bridge, self.manager, 'private', 'Original')
        self.assertNotIn('stagedPlugins', self.state['environmentLease'])
        env.restore(self.session)

    def test_runner_virtual_options(self):
        from skyrim_autotest import bridge_run
        self.managed()
        self.row.update(profile='Original')
        run = '20261231-190102-c11a0b'
        self.state.update(id=run, testProfileName='Autotest-'+run,
                          scenario=dict(activationHandStartupFixture=True,
                                        steps=[dict(tool='capture', args=dict(kind='native'))]))
        self.bridge['capabilities'].update(environmentScope=env.SCOPE,
            environmentScreenshots='profile-counter/1', environmentActivationHand='virtual-vr-wands/1')
        def start():
            bridge_run.prepare(self.session, self.bridge, self.manager, 'private', 'Original')
        with self.assertRaises(env.Blocked):
            start()
        self.cfg.update(game_edition='vr', vr_hardware={})
        with self.assertRaises(env.Blocked):
            start()
        self.assertFalse(self.posts)
        del self.cfg['vr_hardware']
        start()
        self.assertEqual(self.state['nativeScreenshotIndex'], self.screen['initialIndex'])
        env.verify(self.state, 'private', self.request, 1)
        for row, key in ((self.screen,'protectedFiles'), (self.screen,'protectionActive'),
                         (self.screen,'initialIndex'), (self.hand,'value'), (self.hand,'files'),
                         (self.row['evidence']['vfs'],'mismatches')):
            with patch.dict(row, {key:99}), self.assertRaises(env.Blocked):
                env.verify(self.state, 'private', self.request, 1)
        env.restore(self.session)
        self.assertFalse(self.screen['protectionActive'])

    def test_checkpoint_after_return(self):
        from skyrim_autotest import bridge_run
        self.start_owned()
        lease = self.state['environmentLease']
        lease['launchOperationId'] = 'run1'
        with patch.object(env.time, 'sleep'), patch.object(env, '_read', side_effect=[
                self.pending_return(), self.row, self.row, self.row,
                TimeoutError(), TimeoutError()]):
            with self.assertRaises(TimeoutError):
                bridge_run.checkpoint_after_exit(self.session, 'private')
        bridge_run.checkpoint_after_exit(self.session, 'private')
        self.assertEqual(self.posts.count('environment/checkpoint'), 1)
        env.restore(self.session)

    def test_bound_incomplete_cxx_observation_is_retryable_only_as_a_read(self):
        self.start_owned()
        lease = self.state['environmentLease']
        with patch.dict(self.data, complete=False, candidates=[], probeVerified=False,
                        reason='incompleteSaveObservation'):
            with self.assertRaises(env.IncompleteSnapshot):
                env.save_candidates(self.session, 'private', 'run1', after_exit=True)
            self.assertIsNone(env.saves.receipt(self.row['evidence'], lease, 'awaitingCheckpoint'))
            for wrong in (dict(complete=True), dict(candidates=[{}]), dict(probeVerified=0),
                          dict(launchOperationId='other'), dict(reason='other'), dict(mapping={})):
                with self.subTest(wrong=wrong), patch.dict(self.data, wrong), self.assertRaises(env.Blocked) as e:
                    env.save_candidates(self.session, 'private', 'run1')
                self.assertNotIsInstance(e.exception, env.IncompleteSnapshot)
        self.assertEqual(env.save_candidates(self.session, 'private', 'run1'), [])
        self.assertEqual(len(self.posts), 1)

    def test_refused_checkpoint_records_terminal_receipt_without_committing_or_replaying(self):
        self.start_owned()
        lease = self.state['environmentLease']
        def refuse(port, route, body=None, **kwargs):
            if route != 'environment/checkpoint':
                return self.request(port, route, body, **kwargs)
            self.posts.append(route)
            self.op = dict(route='/'+route, operationId=body['operationId'], id='b:'+'1'*32,
                terminal=True, state='refused', httpStatus=200, serverBootId='b',
                result=dict(applied=False, ready=False, recoveryRequired=False, error='private changed'))
            return dict(serverBootId='b', operation=dict(self.op, terminal=False))
        with patch.object(env.transport, 'request', refuse), patch.object(env.time, 'sleep'):
            with self.assertRaisesRegex(env.Blocked, 'redacted.*changed'):
                env.checkpoint(self.session, 'private', 'run1', [])
            with self.assertRaises(env.Blocked):
                env.checkpoint(self.session, 'private', 'run1', [])
        self.assertEqual(self.posts.count('environment/checkpoint'), 1)
        self.assertEqual(lease['lastFailure'], dict(action='checkpoint', operationId=lease['checkpointOperation'],
            id=self.op['id'], state='refused', terminal=True, applied=False, ready=False, recoveryRequired=False,
            error='[redacted] changed'))
        self.assertTrue(any('pendingOperation' in s for s in self.saved))
        self.assertIn('lastFailure', self.saved[-1])
        self.assertNotIn('pendingOperation', lease)
        self.assertIsNone(lease.get('checkpointLaunchOperationId'))
        self.assertEqual(lease['pendingCheckpoint'], dict(launchOperationId='run1', pairs=[]))

    def test_empty_checkpoint(self):
        self.start_owned()
        with patch.dict(self.data, complete=False), self.assertRaises(env.Blocked):
            env.checkpoint(self.session, 'private', 'run1', [])
        with self.assertRaises(env.Blocked):
            env.checkpoint(self.session, 'private', 'other', [])
        self.assertEqual(len(self.posts), 1)
        env.checkpoint(self.session, 'private', 'run1', [])
        env.restore(self.session)
        self.assertFalse(self.state['environmentLease']['clientReceiptAccepted'])

    def test_owned_restart_lost_checkpoint(self):
        self.start_owned()
        pairs = [dict(saveStem='Autotest_20261231_190102_c11a0b_Trial', essSha256='c'*64,
                      skseSha256='d'*64, essBytes=200, skseBytes=50)]
        self.data.update(candidates=pairs)
        with self.assertRaises(env.Blocked):
            env.checkpoint(self.session, 'private', 'run1', [])
        self.lose = True
        env.checkpoint(self.session, 'private', 'run1', pairs)
        env.checkpoint(self.session, 'private', 'run1', pairs)
        self.assertEqual(self.posts.count('environment/checkpoint'), 1)
        self.lose = False
        self.row.update(state='awaitingCheckpoint', ready=False)
        self.data.update(launchOperationId='run2')
        env.checkpoint(self.session, 'private', 'run2', pairs)
        with patch.object(env.saves, 'collect', side_effect=OSError), self.assertRaises(OSError):
            env.restore(self.session)
        self.assertNotIn('environment/restore', self.posts)
        with patch.object(env.saves, 'collect', return_value=dict(checkpointLaunchOperationId='run2', pairs=pairs)), \
                patch.object(env.saves, 'confirm'):
            self.lose = True
            with self.assertRaises(TimeoutError):
                env.restore(self.session)
            env.restore(self.session)
        self.assertEqual(self.posts.count('environment/restore'), 1)
        self.assertTrue(self.state['environmentLease']['clientReceiptAccepted'])

    def test_save_pair(self):
        self.row.update(profile='Original')
        self.bridge.update(profilesPath='D:/Profiles')
        caps = self.bridge['capabilities']
        caps.update(environmentScope=env.SCOPE)
        pins = dict(saveStem='Trial', essSha256='a'*64, skseSha256='b'*64)
        def prepare(pair):
            env.prepare(self.session, self.bridge, self.manager, 'private',
                        original_profile='Original', save_fixture=pair)
        with self.assertRaises(env.Blocked):
            prepare(pins)
        caps.update(environmentSaveFixture='source-profile-pair/1')
        for invalid in (dict(pins, saveStem='../Trial'), dict(pins, path='other'), dict(pins, essSha256='')):
            with self.assertRaises(env.Blocked):
                prepare(invalid)
        self.assertFalse(self.posts)
        prepare(pins)
        pair = self.row['evidence']['profile']['saveFixture']
        for key in pair:
            with patch.dict(pair, {key:'other'}), self.assertRaises(env.Blocked):
                env.verify(self.state, 'private', self.request, 1)
        env.verify(self.state, 'private', self.request, 1)
        env.restore(self.session)
        with patch.dict(pair, copyVerified=False):
            self.assertFalse(env._matches(self.row, self.state['environmentLease'], 'restored'))

    def test_partial_rollback(self):
        self.row.update(profile='Original')
        self.bridge['capabilities']['environmentScope'] = env.SCOPE
        self.lose = True
        with self.assertRaises(TimeoutError):
            env.prepare(self.session, self.bridge, self.manager, 'private', original_profile='Original')
        self.lose = False
        self.row.update(profile='Original', state='blocked', ready=False, recoveryRequired=True)
        for key in ('serverBootId', 'instanceId', 'leaseId', 'testProfile', 'originalProfile', 'profile'):
            with patch.dict(self.row, {key:'other'}), self.assertRaises(env.Blocked):
                env.restore(self.session)
        self.assertEqual(len(self.posts), 1)
        env.restore(self.session)
        self.assertEqual(self.posts[-1], 'environment/restore')

    def test_round_trip(self):
        self.prepare()
        env.verify(self.state, 'private', self.request, 1)
        env.restore(self.session)
        env.restore(self.session)
        self.assertEqual(self.posts, ['environment/prepare', 'environment/restore'])
        self.assertNotIn('private', str(self.saved))

    def pending_return(self):
        return dict(self.row, state='restoring', ready=False, recoveryRequired=False,
                    reason='deploymentReturnPending')

    def test_return_before_restart_and_shutdown(self):
        self.prepare()
        pending = self.pending_return()
        replies = [pending, self.row.copy(), pending, self.row.copy()]
        def poll(*args, **kwargs):
            return replies.pop(0) if replies else self.request(*args, **kwargs)
        with patch.object(env.time, 'sleep') as pause, patch.object(env.transport, 'request', poll):
            env.verify(self.state, 'private', poll, 5)
            env.restore(self.session)
        self.assertEqual(pause.call_count, 2)
        self.assertEqual(self.posts, ['environment/prepare', 'environment/restore'])

    def test_pending_return_must_match(self):
        self.prepare()
        for key in ('leaseId', 'profile', 'serverBootId', 'instanceId', 'reason', 'ready', 'recoveryRequired'):
            with patch.dict(self.row, self.pending_return()), patch.dict(self.row, {key:'other'}), \
                    patch.object(env.time, 'sleep') as pause, self.assertRaises(env.Blocked):
                env.restore(self.session)
            pause.assert_not_called()
        self.assertEqual(self.posts, ['environment/prepare'])

    def test_pending_return_deadline(self):
        self.prepare()
        with patch.dict(self.row, self.pending_return()), patch.object(env.time, 'sleep'), \
                patch.object(env.time, 'monotonic', side_effect=[0, 0, .1, 1]), \
                self.assertRaisesRegex(env.Blocked, 'timed out'):
            env.verify(self.state, 'private', self.request, 1)
        self.assertEqual(self.posts, ['environment/prepare'])

    def test_bound_launch_and_restart(self):
        from skyrim_autotest import launch_receipts as receipts
        def reserve():
            return receipts.reserve('run', self.bridge, self.manager, 'Test')
        with self.assertRaises(receipts.DispatchNotSent):
            receipts.run_body(self.state, reserve())
        self.prepare()
        lease = self.state['environmentLease']
        first, second = [receipts.run_body(self.state, reserve()) for _ in range(2)]
        self.assertNotEqual(first['operationId'], second['operationId'])
        for body in (first, second):
            self.assertEqual(body['leaseId'], lease['leaseId'])
            self.assertFalse({'args', 'cwd'} & body.keys())
        for key in ('instanceId', 'serverBootId', 'profile', 'manager'):
            with self.assertRaises(receipts.DispatchNotSent):
                receipts.run_body(self.state, dict(reserve(), **{key: 'other'}))
        env.restore(self.session)
        with self.assertRaises(receipts.DispatchNotSent):
            receipts.run_body(self.state, reserve())

    def test_pending_virtual(self):
        self.cfg['game_edition'] = 'vr'
        self.pending = True
        self.prepare()
        self.assertEqual(self.row['runtime'], 'vr-virtual')
        env.restore(self.session)

    def test_hardware(self):
        self.cfg.update(game_edition='vr', vr_hardware={})
        self.prepare()
        self.assertEqual(self.row['runtime'], 'vr-hardware')

    def test_lost_replies(self):
        self.lose = True
        with self.assertRaises(TimeoutError):
            self.prepare()
        with self.assertRaises(TimeoutError):
            env.restore(self.session)
        env.restore(self.session)
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(self.state['environmentLease']['state'], 'restored')

    def test_foreign(self):
        self.prepare()
        for key in ('profile','sourceProfile','instanceId','serverBootId','schema','leaseId','runtime','ready','state'):
            with self.subTest(key=key), patch.dict(self.row, {key:'foreign'}):
                with self.assertRaises(env.Blocked):
                    env.verify(self.state, 'private', self.request, 1)
                with self.assertRaises(env.Blocked):
                    env.restore(self.session)
        self.assertEqual(len(self.posts), 1)

    def test_no_capability(self):
        self.bridge['capabilities'].clear()
        with self.assertRaises(env.Blocked):
            self.prepare()
        self.assertFalse(self.posts)

    def test_blocked_before_prepare(self):
        self.row.update(state='blocked', reason='foreignDeployment')
        with self.assertRaisesRegex(env.Blocked, 'foreignDeployment'):
            self.prepare()
        self.assertFalse(self.posts)
        self.assertNotIn('environmentLease', self.state)

    def test_refused_before_change(self):
        def refused(*args, **kwargs):
            reply = self.request(*args, **kwargs)
            if 'operation' in reply:
                reply['operation'].update(state='refused', result=dict(
                    state='blocked', reason='foreignDeployment', recoveryRequired=False, applied=False, ready=False))
            return reply
        with patch.object(env.transport, 'request', refused), self.assertRaisesRegex(env.Blocked, 'foreignDeployment'):
            self.prepare()
        env.restore(self.session)
        self.assertEqual(self.posts, ['environment/prepare'])

    def test_already_occupied(self):
        self.row.update(leaseId='elsewhere', state='prepared', ready=True)
        with self.assertRaises(env.Blocked):
            self.prepare()
        self.assertFalse(self.posts)

    def test_active_game(self):
        self.prepare()
        self.state['owned'].append(dict(role='game', identity={}))
        with patch.object(env.native, 'alive', return_value=True), self.assertRaises(env.Blocked):
            env.restore(self.session)
        self.assertEqual(len(self.posts), 1)

    def test_no_local_backup_required(self):
        for edition in ('se', 'vr'):
            self.assertEqual(profile_inputs.root_builder_files(self.cfg, None, edition), (None,)*4)

    def test_manager_closed_only_after_restore(self):
        from skyrim_autotest import game_shutdown, mo2_shutdown
        self.state['owned'] = [dict(role='mo2', identity=self.manager)]
        self.session.guard_shutdown = self.session.discover = lambda: None
        self.prepare()
        with patch.object(env.native, 'alive', return_value=True), patch.object(mo2_shutdown, 'close') as close:
            with patch.dict(self.row, profile='SomeoneElse'), self.assertRaises(env.Blocked):
                game_shutdown.stop_owned_processes(self.session)
            close.assert_not_called()
            close.side_effect = lambda *_: self.assertEqual(self.row['state'], 'restored')
            game_shutdown.stop_owned_processes(self.session)
            close.assert_called_once_with(self.session, self.manager)

    def test_unconfirmed_restore_not_replayed(self):
        self.prepare()
        with patch.object(env.transport, 'request', side_effect=[self.row, TimeoutError]), self.assertRaises(TimeoutError):
            env.restore(self.session)
        with self.assertRaisesRegex(env.Blocked, 'refusing replay'):
            env.restore(self.session)
        self.assertEqual(self.posts, ['environment/prepare'])

    def test_foreign_operation_receipt(self):
        def unrelated(*args, **kwargs):
            result = self.request(*args, **kwargs)
            if 'operation' in result:
                result['operation']['operationId'] = 'other'
            return result
        with patch.object(env.transport, 'request', unrelated), self.assertRaises(env.Blocked):
            self.prepare()
        env.restore(self.session)
        self.assertEqual(self.row['state'], 'restored')
