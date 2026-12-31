"""Steam shutdown and recovery tests with a harmless child process for TEMP/TMP."""
import contextlib
import json
import os
import sys
import hashlib
import zipfile
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from skyrim_autotest import native, steam_restore as steam, config, runner, vr_driver


class SteamRestoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.exe = self.root/'steam.exe'; self.exe.write_bytes(b'client')
        self.before = {'pid': 10, 'birth': 100, 'path': str(self.exe)}
        self.after = dict(self.before, pid=20, birth=200)
        self.runtime = self.root/'steamvr'
        self.driver = self.runtime/'drivers/null/bin/win64/driver_null.dll'
        self.driver.parent.mkdir(parents=True); self.driver.write_bytes(b'owned-driver')
        self.backup = self.root/'driver-original'; self.backup.write_bytes(b'original')
        self.session = SimpleNamespace(state={
            'preflight': {'runtime': str(self.runtime), 'steamClientRestart': {
                'identity': self.before, 'executableSha256': steam.digest(self.exe)}},
            'snapshots': [{'path':str(self.driver),'exists':True,'backup':str(self.backup),'sha256':steam.digest(self.backup)}],
            'driverBackend':'file','driverManifest':{'dllSha256':steam.digest(self.driver)}}, save=Mock(), log=Mock())
        self.client_temp = self.root / 'Steam Temp'
        self.client_temp.mkdir()
        self.session.state['configuration'] = {'steam_client_temp': str(self.client_temp)}
        self.current = [self.before]
        self.commands = []
        def launch(cmd, *, temp):
            self.commands.append(cmd)
            self.current[:] = [] if '-shutdown' in cmd else [self.after]
        self.launcher = Mock(side_effect=launch)
        self.stack = contextlib.ExitStack(); self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(steam, 'clients', side_effect=lambda _: list(self.current)))
        self.stack.enter_context(patch.object(native, 'alive', side_effect=lambda ident: ident in self.current))
        self.stack.enter_context(patch.object(native, 'modules', return_value=[str(self.driver)]))
        self.stack.enter_context(patch.object(steam, 'observe_module', return_value={'observed':True,'modulePath':str(self.driver),'elapsedSeconds':0}))
        self.stack.enter_context(patch.object(steam, 'idle_inventory', return_value={'helpers':[], 'runningAppHints':[]}))
        self.stack.enter_context(patch.object(steam, 'launch', self.launcher))
        self.stack.enter_context(patch.object(steam.time, 'sleep'))

    def test_opt_out_never_queries_or_closes_client(self):
        self.session.state['preflight'].pop('steamClientRestart')
        with patch.object(native, 'modules') as modules:
            steam.prepare(self.session); steam.reopen(self.session)
        modules.assert_not_called(); self.launcher.assert_not_called()

    def test_exact_loaded_owned_driver_shutdown_then_reopen_once_with_durable_intents(self):
        original_save=self.session.save
        def save():
            if self.commands:
                self.assertTrue(self.session.state['steamClientRestore']['shutdownRequested'])
            return original_save()
        self.session.save=save
        steam.prepare(self.session)
        self.assertEqual(self.commands, [[str(self.exe),'-shutdown']])
        state=self.session.state['steamClientRestore']
        self.assertTrue(state['shutdownObserved']); self.assertFalse(state['forced'])
        self.driver.write_bytes(b'original') # Ordinary verified file restoration.
        steam.reopen(self.session); steam.prepare(self.session); steam.reopen(self.session)
        self.assertEqual(self.commands, [[str(self.exe),'-shutdown'],[str(self.exe),'-silent']])
        self.assertEqual(state['after'],self.after)

    def test_both_commands_use_only_the_preflight_temp_paths(self):
        expected = {'TEMP': str(self.client_temp.resolve()), 'TMP': str(self.client_temp.resolve())}
        grant = self.session.state['preflight']['steamClientRestart']
        grant['clientTemp'] = dict(expected)
        with patch.object(steam, '_windows_user_temp', side_effect=AssertionError('explicit path')):
            steam.prepare(self.session)
            self.driver.write_bytes(b'original')
            steam.reopen(self.session)
        self.assertEqual(self.session.state['steamClientRestore']['clientTemp'], expected)
        self.assertEqual([c.kwargs for c in self.launcher.call_args_list], [{'temp': expected}] * 2)

    def test_changed_temp_refuses_before_shutdown_intent(self):
        grant = self.session.state['preflight']['steamClientRestart']
        grant['clientTemp'] = {'TEMP': str(self.root), 'TMP': str(self.root)}
        with self.assertRaisesRegex(RuntimeError, 'changed since preflight'):
            steam.prepare(self.session)
        self.assertNotIn('steamClientRestore', self.session.state)
        self.launcher.assert_not_called()

    def test_lost_temp_blocks_reopen_without_issuing_intent(self):
        steam.prepare(self.session)
        self.driver.write_bytes(b'original')
        self.client_temp.rmdir()
        with self.assertRaises(FileNotFoundError):
            steam.reopen(self.session)
        self.assertNotIn('reopenRequested', self.session.state['steamClientRestore'])
        self.assertEqual(len(self.commands), 1)
        self.client_temp.mkdir()
        steam.reopen(self.session)
        self.assertEqual(self.commands[-1][1], '-silent')

    def test_missing_or_disposable_paths_cannot_be_selected(self):
        for key in ('runtime', 'mo2', 'game', 'profiles', 'mods', 'overwrite'):
            cfg = {key: str(self.root), 'steam_client_temp': str(self.client_temp)}
            with self.subTest(key=key), self.assertRaises(ValueError):
                steam.client_temp(cfg)
        for path in ('%TEMP%', 'relative', str(self.exe), str(self.root / 'absent')):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                steam.client_temp({'steam_client_temp': path})

    def test_profile_can_use_distinct_directories_and_no_current_environment_fallback(self):
        values = dict(TEMP=str(self.client_temp.resolve()), TMP=str(self.root.resolve()))
        with patch.object(steam, '_windows_user_temp', return_value=values):
            self.assertEqual(steam.client_temp({}), values)
        with patch.object(steam, '_windows_user_temp', side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                steam.client_temp({})
            self.assertEqual(steam.client_temp({'steam_client_temp': values['TEMP']})['TMP'], values['TEMP'])

    def test_temp_setting_needs_explicit_restart_authority(self):
        base = dict(config.template(), runtime=str(self.root / 'runtime'),
                    steam_exe=str(self.exe), steam_client_temp=str(self.client_temp))
        with patch.object(config.P, 'value', {}):
            with self.assertRaisesRegex(config.ConfigurationError, 'steam_client_temp'):
                config.configure(base)
            base['allow_steam_client_restart'] = True
            self.assertEqual(config.configure(base)['steam_client_temp'], str(self.client_temp.resolve()))
            for bad in ('relative', None, 1, str(self.root / 'missing')):
                with self.subTest(bad=bad), self.assertRaises(config.ConfigurationError):
                    config.configure(dict(base, steam_client_temp=bad))

    def test_same_driver_bytes_need_no_client_restart(self):
        self.driver.write_bytes(b'original')
        steam.prepare(self.session); self.launcher.assert_not_called()

    def intermediate_archive(self):
        archive=self.root/'dependencies/driver-0ce091e.zip';archive.parent.mkdir()
        with zipfile.ZipFile(archive,'w') as z:z.writestr('null/bin/win64/driver_null.dll',b'upstream-intermediate')
        self.driver.write_bytes(b'upstream-intermediate');self.session.state.pop('driverManifest')
        self.session.state.update(owned=[],launchIntents={})
        self.stack.enter_context(patch.object(runner,'ROOT',self.root))
        self.stack.enter_context(patch.object(vr_driver,'ARCHIVE_SHA256',steam.digest(archive)))
        self.stack.enter_context(patch.object(vr_driver,'STOCK_DLL_SHA256',steam.digest(self.driver)))
        return archive

    def test_interrupted_archive_staging_identified_without_invented_adapter_manifest(self):
        self.intermediate_archive();steam.prepare(self.session)
        self.assertTrue(self.session.state['steamClientRestore']['shutdownObserved'])
        self.assertNotIn('driverManifest',self.session.state)
        self.assertEqual(self.commands,[[str(self.exe),'-shutdown']])

    def test_intermediate_payload_requires_no_launch_and_pinned_archive(self):
        archive=self.intermediate_archive();original=archive.read_bytes()
        for change in ('owned','intent','game','frame','archive','foreign-dll'):
            self.session.state.update(owned=[],launchIntents={});self.session.state.pop('game',None);self.session.state.pop('hardwareFrame',None)
            archive.write_bytes(original);self.driver.write_bytes(b'upstream-intermediate')
            if change=='owned':self.session.state['owned']=[{'role':'vr','identity':self.before}]
            if change=='intent':self.session.state['launchIntents']={'vr':{'unknown':True}}
            if change=='game':self.session.state['game']=self.before
            if change=='frame':self.session.state['hardwareFrame']={'pressed':4}
            if change=='archive':archive.write_bytes(b'changed')
            if change=='foreign-dll':self.driver.write_bytes(b'foreign')
            with self.subTest(change=change),self.assertRaisesRegex(RuntimeError,'identity unavailable'):steam.prepare(self.session)
        self.launcher.assert_not_called()

    def test_issued_shutdown_waits_within_original_window_for_unidentified_exit_rows(self):
        with patch.object(steam, 'clients', side_effect=[[self.before], [self.before],
                steam.ClientInventoryUnavailable('teardown'), []]):
            steam.prepare(self.session)
        self.assertTrue(self.session.state['steamClientRestore']['shutdownObserved'])
        self.assertEqual(self.commands, [[str(self.exe), '-shutdown']])
        self.assertTrue(any(call.kwargs.get('absenceObserved') is False for call in self.session.log.call_args_list))

    def test_reopen_waits_for_available_new_identity_without_relaunch(self):
        steam.prepare(self.session)
        with patch.object(steam, 'clients', side_effect=[[], steam.ClientInventoryUnavailable('starting'), [self.after]]):
            steam.reopen(self.session)
        self.assertTrue(self.session.state['steamClientRestore']['reopened'])
        self.assertEqual(self.commands, [[str(self.exe), '-shutdown'], [str(self.exe), '-silent']])

    def test_client_without_observed_owned_module_is_left_alone(self):
        with patch.object(steam,'observe_module',return_value={'observed':False}):steam.prepare(self.session)
        self.launcher.assert_not_called()

    def test_unavailable_module_inventory_never_closes_client(self):
        with patch.object(steam,'observe_module',side_effect=OSError('access denied')):
            with self.assertRaises(OSError):steam.prepare(self.session)
        self.launcher.assert_not_called()

    def test_changed_preflight_client_and_driver_and_backup_refuse_shutdown(self):
        for change in ['client','driver','backup','exe']:
            with self.subTest(change=change):
                self.current[:]=[self.after] if change=='client' else [self.before]
                self.driver.write_bytes(b'foreign' if change=='driver' else b'owned-driver')
                self.backup.write_bytes(b'corrupt' if change=='backup' else b'original')
                self.exe.write_bytes(b'changed-client' if change=='exe' else b'client')
                with self.assertRaises(RuntimeError):steam.prepare(self.session)
        self.launcher.assert_not_called()

    def test_shutdown_intent_is_never_replayed_after_interruption(self):
        self.session.state['steamClientRestore']={'shutdownRequested':True,'shutdownObserved':False}
        with self.assertRaisesRegex(RuntimeError,'never replay'):steam.prepare(self.session)
        self.launcher.assert_not_called()
        self.current[:]=[];steam.prepare(self.session)
        self.assertTrue(self.session.state['steamClientRestore']['shutdownObserved'])
        self.launcher.assert_not_called()

    def test_shutdown_timeout_preserves_request_and_never_force_kills(self):
        self.launcher.side_effect=None
        with patch.object(steam.time,'monotonic',side_effect=[0,46]),patch.object(native,'terminate') as terminate:
            with self.assertRaisesRegex(RuntimeError,'no force'):steam.prepare(self.session)
        self.assertTrue(self.session.state['steamClientRestore']['shutdownRequested'])
        self.assertFalse(self.session.state['steamClientRestore']['shutdownObserved'])
        terminate.assert_not_called();self.assertEqual(len(self.commands),0)
        self.assertEqual(self.launcher.call_count,1)

    def test_foreign_new_client_during_shutdown_recovery_blocks_writes(self):
        steam.prepare(self.session);self.current[:]=[self.after]
        with self.assertRaisesRegex(RuntimeError,'foreign client'):steam.prepare(self.session)

    def test_reopen_intent_observes_presence_without_replaying_launch(self):
        steam.prepare(self.session)
        self.session.state['steamClientRestore']['reopenRequested']=True
        self.current[:]=[self.after]
        steam.reopen(self.session)
        self.assertEqual(len(self.commands),1)
        self.assertTrue(self.session.state['steamClientRestore']['reopened'])

    def test_late_driver_sharing_violation_retries_only_after_observed_shutdown_once(self):
        error=PermissionError('mapped driver');error.winerror=32
        self.assertTrue(steam.retry_locked_driver(self.session,self.driver,error))
        self.assertTrue(self.session.state['steamClientRestore']['shutdownObserved'])
        self.assertFalse(steam.retry_locked_driver(self.session,self.driver,error))
        self.assertEqual(len(self.commands),1)

    def test_unrelated_file_error_or_unobserved_module_cannot_trigger_retry(self):
        error=PermissionError('mapped file');error.winerror=32
        self.assertFalse(steam.retry_locked_driver(self.session,self.backup,error))
        with patch.object(steam,'observe_module',return_value={'observed':False}):
            self.assertFalse(steam.retry_locked_driver(self.session,self.driver,error))
        self.launcher.assert_not_called()

    def test_interrupted_reopen_intent_with_no_client_never_replays(self):
        steam.prepare(self.session)
        self.session.state['steamClientRestore']['reopenRequested']=True
        with patch.object(steam.time,'monotonic',side_effect=[0,26]):
            with self.assertRaisesRegex(RuntimeError,'no launch replay'):steam.reopen(self.session)
        self.assertEqual(len(self.commands),1)


class IdleClientTests(unittest.TestCase):
    def setUp(self):
        self.exe=Path('C:/Steam/steam.exe').resolve()
        self.parent={'pid':10,'birth':100,'path':str(self.exe)}
        self.helper={'pid':11,'birth':101,'path':str(self.exe.parent/'bin/cef/steamwebhelper.exe')}

    def inventory(self, child=None, apps=None, extra=None):
        identities={10:self.parent,11:child or self.helper}
        rows=[{'pid':10,'parent':1,'name':'steam.exe'},{'pid':11,'parent':10,'name':'steamwebhelper.exe'}]+(extra or [])
        with patch.object(native,'processes',return_value=rows),patch.object(native,'identity',side_effect=identities.get), \
             patch.object(native,'alive',return_value=True),patch.object(steam,'running_apps',return_value=apps or []):
            return steam.idle_inventory(self.parent)

    def test_helper_requires_exact_directory_and_executable(self):
        self.assertEqual(len(self.inventory()['helpers']),1)
        for child in [dict(self.helper,path=str(self.exe.parent/'unrelated-game.exe')),
                      dict(self.helper,path=str(Path('C:/Elsewhere/steamwebhelper.exe').resolve()))]:
            with self.subTest(child=child),self.assertRaises(RuntimeError):self.inventory(child)

    def reuse_inventory(self, *, child_birth=99, second_rows=None, alive=None, apps=None):
        root = {'pid': 10, 'parent': 1, 'name': 'steam.exe'}
        helper = {'pid': 11, 'parent': 10, 'name': 'steamwebhelper.exe'}
        child = {'pid': 12, 'parent': 11, 'name': 'vctip.exe'}
        rows = [root, helper, child]
        foreign = {'pid': 12, 'birth': child_birth, 'path': str(self.exe.parent.parent/'VS/vctip.exe')}
        identities = {11: self.helper, 12: foreign if child_birth is not None else None}
        with patch.object(native, 'processes', side_effect=[rows, second_rows(rows) if second_rows else rows]), \
             patch.object(native, 'identity', side_effect=identities.get), \
             patch.object(native, 'alive', side_effect=alive, return_value=True), \
             patch.object(steam, 'running_apps', return_value=[], side_effect=apps):
            return steam.idle_inventory(self.parent)

    def test_stable_child_older_than_reused_helper_pid_is_excluded_with_evidence(self):
        result = self.reuse_inventory()
        self.assertEqual(result['helpers'], [{'identity': self.helper, 'parent': self.parent}])
        edge, = result['excludedParentEdges']
        self.assertEqual(edge['parent'], self.helper)
        self.assertEqual(edge['row'], {'pid': 12, 'parent': 11, 'name': 'vctip.exe'})
        self.assertEqual(edge['identity']['birth'], 99)

    def test_genuine_or_unidentified_non_helper_descendant_still_refuses(self):
        for birth in (101, 102, None):
            with self.subTest(birth=birth), self.assertRaisesRegex(RuntimeError, 'descendant'):
                self.reuse_inventory(child_birth=birth)

    def test_reused_pid_exclusion_requires_stable_rows_and_native_identities(self):
        helper_alive = iter((True, False))
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.reuse_inventory(alive=lambda ident: ident['pid'] != 11 or next(helper_alive))
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.reuse_inventory(alive=lambda ident: ident['pid'] != 12)
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.reuse_inventory(second_rows=lambda rows: [rows[0], dict(rows[1], parent=1), rows[2]])
        with self.assertRaisesRegex(RuntimeError, 'changed'):
            self.reuse_inventory(second_rows=lambda rows: [*rows, {'pid': 13, 'parent': 11, 'name': 'other.exe'}])

    def test_new_running_app_or_vr_process_blocks_exclusion(self):
        with self.assertRaisesRegex(RuntimeError, 'running applications'):
            self.reuse_inventory(apps=[[], ['1234']])
        with self.assertRaisesRegex(RuntimeError, 'Game/VR'):
            self.reuse_inventory(
                second_rows=lambda rows: [*rows, {'pid': 13, 'parent': 1, 'name': 'vrserver.exe'}])

    def test_running_app_or_any_game_vr_blocks_graceful_request(self):
        with self.assertRaisesRegex(RuntimeError,'running applications'):self.inventory(apps=['1234'])
        with self.assertRaisesRegex(RuntimeError,'Game/VR'):self.inventory(extra=[{'pid':99,'parent':1,'name':'vrserver.exe'}])

    def test_disappearing_helper_leaf_requires_a_fresh_complete_inventory(self):
        root = {'pid': 10, 'parent': 1, 'name': 'steam.exe'}
        leaf = {'pid': 11, 'parent': 10, 'name': 'steamwebhelper.exe'}
        with patch.object(native, 'processes', side_effect=[[root, leaf], [root]]) as processes, \
             patch.object(native, 'identity', return_value=None), \
             patch.object(native, 'alive', return_value=True), \
             patch.object(steam, 'running_apps', return_value=[]) as apps, \
             patch.object(steam.time, 'sleep'):
            result = steam.idle_inventory(self.parent)
        self.assertEqual(result['helpers'], [])
        self.assertEqual(result['resampledHelpers'], [leaf])
        self.assertEqual(processes.call_count, 2)
        self.assertEqual(apps.call_count, 2)

    def test_missing_helper_remains_a_blocker_when_unresolved_or_a_parent(self):
        root = {'pid': 10, 'parent': 1, 'name': 'steam.exe'}
        leaf = {'pid': 11, 'parent': 10, 'name': 'steamwebhelper.exe'}
        child = {'pid': 12, 'parent': 11, 'name': 'steamwebhelper.exe'}
        cases = [
            ([[root, leaf]] * 3, 3),
            ([[root, leaf, child]], 1),
            ([[root, leaf], [root, child]], 2),
            ([[root, leaf], [root, dict(leaf, parent=1)]], 2),
            ([[root, leaf], [root, {'pid': 13, 'parent': 1, 'name': 'vrserver.exe'}]], 2),
        ]
        for snapshots, expected in cases:
            with self.subTest(snapshots=snapshots), \
                 patch.object(native, 'processes', side_effect=snapshots) as processes, \
                 patch.object(native, 'identity', return_value=None), \
                 patch.object(native, 'alive', return_value=True), \
                 patch.object(steam, 'running_apps', return_value=[]), \
                 patch.object(steam.time, 'sleep'):
                with self.assertRaises(RuntimeError):
                    steam.idle_inventory(self.parent)
                self.assertEqual(processes.call_count, expected)

    def test_resampling_refuses_a_surviving_child_of_a_vanished_verified_parent(self):
        root = {'pid': 10, 'parent': 1, 'name': 'steam.exe'}
        helper = {'pid': 11, 'parent': 10, 'name': 'steamwebhelper.exe'}
        leaf = {'pid': 12, 'parent': 11, 'name': 'steamwebhelper.exe'}
        orphan = {'pid': 13, 'parent': 11, 'name': 'other.exe'}
        with patch.object(native, 'processes', side_effect=[[root, helper, leaf], [root, orphan]]) as processes, \
             patch.object(native, 'identity', side_effect={11: self.helper}.get), \
             patch.object(native, 'alive', return_value=True), \
             patch.object(steam, 'running_apps', return_value=[]), \
             patch.object(steam.time, 'sleep'), \
             self.assertRaisesRegex(RuntimeError, 'outside the verified ancestry'):
            steam.idle_inventory(self.parent)
        self.assertEqual(processes.call_count, 2)

    def test_opt_out_preflight_needs_no_steam_or_registry(self):
        with patch.object(steam,'clients') as clients:self.assertIsNone(steam.preflight({}))
        clients.assert_not_called()

    def test_vanished_client_row_requires_fresh_absent_inventory(self):
        row = {'pid': 10, 'name': 'steam.exe'}
        with patch.object(native, 'processes', side_effect=[[row], []]) as rows, \
             patch.object(native, 'identity', return_value=None), patch.object(steam.time, 'sleep'):
            self.assertEqual(steam.clients(self.exe), [])
        self.assertEqual(rows.call_count, 2)

    def test_persistently_unidentified_client_never_counts_as_absence(self):
        row = {'pid': 10, 'name': 'steam.exe'}
        with patch.object(native, 'processes', return_value=[row]) as rows, \
             patch.object(native, 'identity', return_value=None), patch.object(steam.time, 'sleep'), \
             self.assertRaisesRegex(RuntimeError, 'persisted'):
            steam.clients(self.exe)
        self.assertEqual(rows.call_count, 3)

    def test_resampled_client_still_requires_exact_executable_and_unique_identity(self):
        row = {'pid': 10, 'name': 'steam.exe'}
        foreign = dict(self.parent, path=str(self.exe.parent/'elsewhere/steam.exe'))
        with patch.object(native, 'processes', return_value=[row]), \
             patch.object(native, 'identity', side_effect=[None, foreign]), patch.object(steam.time, 'sleep'), \
             self.assertRaisesRegex(RuntimeError, 'Different'):
            steam.clients(self.exe)
        with patch.object(native, 'processes', return_value=[row, dict(row, pid=11)]), \
             patch.object(native, 'identity', side_effect=[self.parent, dict(self.parent, pid=11, birth=101)]), \
             self.assertRaisesRegex(RuntimeError, 'Multiple'):
            steam.clients(self.exe)

    def test_option_requires_explicit_path_and_boolean(self):
        base=config.template()
        for option in [{'allow_steam_client_restart':1},{'allow_steam_client_restart':True},
                       {'allow_steam_client_restart':True,'steam_exe':'some-other.exe'}]:
            with self.subTest(option=option),self.assertRaises(config.ConfigurationError):config.configure(dict(base,**option))

    def test_delayed_watchdog_module_is_observed_within_one_bounded_window(self):
        target=Path('C:/Steam/driver_null.dll')
        with patch.object(native,'modules',side_effect=[[],[str(target)]]), \
             patch.object(steam.time,'monotonic',side_effect=[0,.1,.25]),patch.object(steam.time,'sleep'):
            value=steam.observe_module(self.parent,target)
        self.assertTrue(value['observed']);self.assertEqual(value['elapsedSeconds'],.25)

    def test_absent_watchdog_module_observation_stops_without_shutdown(self):
        with patch.object(native,'modules',return_value=[]), \
             patch.object(steam.time,'monotonic',side_effect=[0,9,9]),patch.object(steam.time,'sleep') as sleep:
            value=steam.observe_module(self.parent,Path('C:/Steam/driver_null.dll'))
        self.assertFalse(value['observed']);sleep.assert_not_called()


@unittest.skipUnless(os.name == 'nt', 'Windows Steam environment')
class SteamEnvironmentTests(unittest.TestCase):
    def test_windows_user_paths_ignore_even_existing_runner_folders(self):
        original = steam.client_temp({})
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            with patch.dict(os.environ, TEMP=one, TMP=two):
                self.assertEqual(steam.client_temp({}), original)
                self.assertTrue({one, two}.isdisjoint(original.values()))

    def test_spawned_process_and_descendant_do_not_inherit_disposable_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            out = home / 'child.json'
            stable = home / 'Steam Temp'
            stable.mkdir()
            private = home / 'run'
            private.mkdir()
            temp = steam.client_temp({'steam_client_temp': str(stable), 'runtime': str(private)})
            read = ("import json,os;print(json.dumps([os.environ.get(k) "
                    "for k in ('TEMP','TMP','TMPDIR','TEMPDIR','TEST_KEEP')]))")
            code = ("import json,os,pathlib,sys,subprocess;"
                    "grandchild=subprocess.check_output([sys.executable,'-I','-B','-c',sys.argv[2]]);"
                    "pathlib.Path(sys.argv[1]).write_text(json.dumps([[os.environ.get(k) "
                    "for k in ('TEMP','TMP','TMPDIR','TEMPDIR','TEST_KEEP')],json.loads(grandchild)]))")
            with patch.dict(os.environ, TEMP=str(private), TMP=str(private),
                            TMPDIR=str(private), TEMPDIR=str(private), TEST_KEEP='yes'):
                proc = steam.launch([sys.executable, '-I', '-B', '-c', code, str(out), read], temp=temp)
                self.assertEqual(proc.wait(timeout=15), 0)
                self.assertEqual(os.environ['TEMP'], str(private))
                self.assertEqual(os.environ['TMP'], str(private))
            self.assertEqual(json.loads(out.read_text()), [[str(stable.resolve())] * 2 + [None, None, 'yes']] * 2)


if __name__=='__main__':unittest.main()
