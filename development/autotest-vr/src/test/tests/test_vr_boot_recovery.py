"""Offline checks for the version-specific recovery companion, without live PIDs or queue access."""
from contextlib import nullcontext, redirect_stdout
from copy import deepcopy
import ctypes
import io
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import executor_sources, launch_lineage, runner, runner_monitor, storage
from skyrim_autotest import vr_process_custody as custody
from tools import recover_vr_reboot as reboot


BOOT = reboot.filetime(3000)


def sample(counter=1):
    point = BOOT + counter * reboot.TICKS
    return reboot.verified_boot(BOOT, BOOT, 72, BOOT + 50, point, point - BOOT)


def inventory():
    return [dict(pid=0, name='[System Process]', parent=0), dict(pid=4, name='System', parent=0),
            dict(pid=os.getpid(), name='python.exe', parent=4)]


class BootEvidenceTests(unittest.TestCase):
    def test_cli_rejects_malformed_record_and_redacts_external_diagnostics(self):
        argv = ['recovery', '--config', 'example.json', '--run-id', '20261128-111111-abcdef',
                '--ticket', 'vr-' + 'f'*32]
        for extra in (['--record', '123'], []):
            with self.subTest(record=bool(extra)), patch.object(reboot.sys, 'argv', argv + extra), \
                    patch.object(reboot, 'load_api', side_effect=ValueError('private configuration')) as load, \
                    redirect_stdout(io.StringIO()) as output:
                self.assertEqual(reboot.main(), 2)
                self.assertEqual(load.call_count, 0 if extra else 1)
                message = json.loads(output.getvalue())
                self.assertEqual(message['status'], 'refused')
                self.assertNotIn('private configuration', output.getvalue())

    def test_boot_sources_and_tick_counter_must_agree(self):
        for t, start, rec, logged, now, uptime in [
            (BOOT - 2 * reboot.TICKS, BOOT, 72, BOOT, BOOT+1, 1),
            (BOOT, BOOT, 72, BOOT, BOOT+1, 6*reboot.TICKS),
            (BOOT, BOOT, 0, BOOT, BOOT+1, 1),
            (BOOT, BOOT, 72, BOOT-1, BOOT+1, 1),
            (BOOT, BOOT, 72, BOOT+2, BOOT+1, 1),
        ]:
            with self.subTest(record=rec, start=start, logged=logged), self.assertRaises(ValueError):
                reboot.verified_boot(t, start, rec, logged, now, uptime)

    def test_every_birth_and_original_timestamp_must_predate_boot(self):
        ids = [dict(pid=10, birth=reboot.filetime(1100)), dict(pid=11, birth=reboot.filetime(1200))]
        evidence = [dict(boot=sample(i), pids=[10, 11], openProcessError=87,
                         inventorySizes=[100, 101]) for i in (1, 2)]
        reboot.validate_samples(evidence, ids, [1250])
        for birth in (0, BOOT - 1, BOOT, BOOT + 20000):
            with self.subTest(birth=birth), self.assertRaises(ValueError):
                reboot.validate_samples(evidence, [ids[0], dict(ids[1], birth=birth)], [1250])
        for moment in (3000, 3100, 0, float('nan')):
            with self.subTest(moment=moment), self.assertRaises(ValueError):
                reboot.validate_samples(evidence, ids, [1250, moment])

    def test_missing_or_changed_second_witness_fails_closed(self):
        ids = [dict(pid=10, birth=reboot.filetime(1100))]
        row = dict(boot=sample(), pids=[10], openProcessError=87, inventorySizes=[100, 101])
        for changes in (dict(boot=sample()), dict(boot=dict(sample(2), kernelRecordId=77)),
                        dict(pids=[]), dict(openProcessError=5), dict(inventorySizes=[100])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                reboot.validate_samples([row, dict(row, boot=sample(2)) | changes], ids, [1100])

    def test_system_rows_self_and_total_inventory_required(self):
        api = NS(custody=custody, runner=runner, native=Mock())
        rows = inventory()
        for bad in (rows[1:], rows[:1]+rows[2:], rows[:-1], rows+rows[:1], []):
            api.native.processes.return_value = bad
            with self.subTest(rows=bad), self.assertRaises((ValueError, custody.Refused)):
                reboot.inventory_check(api, set())

    def test_reused_pid_and_foreign_apps_block_even_without_identity(self):
        api = NS(custody=custody, runner=runner, native=Mock())
        for name in ('SkyrimSE.exe', 'sKsevr_loader.exe', 'ModOrganizer.exe', 'VRwebHelper.exe',
                     'vrmonitor.exe', 'SteamVR_Room_Setup.exe', 'Other.exe'):
            api.native.processes.return_value = inventory()+[dict(pid=10003, name=name, parent=4)]
            with self.subTest(name=name), self.assertRaises(ValueError):
                reboot.inventory_check(api, {10003} if name == 'Other.exe' else set())
        api.native.identity.assert_not_called()

    @unittest.skipUnless(os.name == 'nt', 'Win32 last error')
    def test_pid_absence_is_not_a_generic_lookup_failure(self):
        kernel = Mock()
        for code in (0, 5, 6, 87):
            def open_process(*args):
                ctypes.set_last_error(code)
                return None
            kernel.OpenProcess.side_effect = open_process
            if code == 87:
                reboot.absent(kernel, 101)
            else:
                with self.assertRaises(ValueError):
                    reboot.absent(kernel, 101)
        kernel.OpenProcess.side_effect = None
        kernel.OpenProcess.return_value = 42
        with self.assertRaises(ValueError):
            reboot.absent(kernel, 101)
        kernel.CloseHandle.assert_called_once_with(42)


@unittest.skipUnless(os.name == 'nt', 'Win32 file attributes and executor paths')
class BootRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.use(patch.object(reboot, 'ROOT', self.root))
        self.args = NS(run_id='20261128-111111-abcdef', ticket='vr-'+'a'*32, record=None,
                       config=self.root/'config.json')
        self.run = self.root / 'runtime/runs' / self.args.run_id
        self.run.mkdir(parents=True)
        self.package = self.root/'source'
        self.package.mkdir()
        self.executor = self.root/'python.exe'
        self.runtime = self.root/'SteamVR'
        for relative, _ in custody.IMAGES.values():
            path = self.runtime/relative
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b'image')
        self.cfg = dict(game_edition='vr', runtime=str(self.root/'runtime'), game=str(self.root/'Game'),
                        vr_process_custody={'mode': custody.CURRENT_MODE}, mo2_exe=str(self.root/'ModOrganizer.exe'))
        self.write(self.args.config, self.cfg)
        self.host = NS(SessionMutex=nullcontext, processes=Mock(side_effect=inventory), K=object())
        self.api = NS(config=NS(load=storage.read_json), monitor=runner_monitor, storage=storage, native=self.host,
                      runner=NS(Session=self.session, RUNS=self.run.parent, GAME_NAMES=runner.GAME_NAMES,
                                VR_ACTIVE_NAMES=runner.VR_ACTIVE_NAMES), custody=custody, lineage=launch_lineage,
                      executable=self.executor, package=self.package, sources=executor_sources)
        self.saves = 0
        self.recheck = self.use(patch.object(reboot, 'absent'))
        self.use(patch.object(reboot, 'boot_sample', side_effect=[sample(n) for n in range(1, 20)]))
        self.make_state()

    def use(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value

    @staticmethod
    def write(path, obj):
        path.write_text(json.dumps(obj), encoding='utf-8')

    def session(self, directory, state):
        session = runner.Session.__new__(runner.Session)
        session.dir = directory
        session.state = state
        session.lock = threading.RLock()
        session.heartbeat_thread_id = None
        original = session.save

        def save():
            self.saves += 1
            original()
        session.save = save
        return session

    def make_state(self):
        def actor(pid, path):
            return dict(pid=pid, birth=reboot.filetime(1000 + pid), path=str(path))

        owner, guard = actor(100, self.executor), actor(101, self.executor)
        manager = actor(102, self.cfg['mo2_exe'])
        start = actor(103, self.runtime/custody.IMAGES['vrstartup.exe'][0])
        server = actor(104, self.runtime/custody.IMAGES['vrserver.exe'][0])
        loader = actor(105, self.root/'Game/sksevr_loader.exe')
        game = actor(106, self.root/'Game/SkyrimVR.exe')
        owned = [dict(role=role, identity=who) for role, who in
                 [('mo2', manager), ('vr', start), ('vr', server), ('loader', loader), ('game', game)]]
        images = custody.preflight(self.cfg['vr_process_custody'], self.runtime)
        members = [dict(identity=who, parent=parent, origin=origin, name=name, kind='producer',
                        imageSha256=images['imageSha256'][name]) for name, who, parent, origin in
                   [('vrstartup.exe', start, owner, 'original-explicit-spawn'),
                    ('vrserver.exe', server, start, 'fresh-live-owned-parent')]]
        proof = dict(identity=start, identityVerified=True, status='exited')
        ledger = dict(mode=custody.MODE, members=members, shutdownIntents=[],
                      retired=[dict(reason='exact-exit', identity=start, proof=proof)])
        failure = dict(exceptionType='Refused',
                       reason=str(custody.Refused('exit', 'Exact owned exit is UNKNOWN; no retirement', current=server)))
        self.backup = self.run/'backups/0'
        self.backup.parent.mkdir()
        self.backup.write_bytes(b'original')
        self.write(self.package/'evidence.json', {'test': True})
        (self.run/'executor-source').mkdir()
        executor_sources.preserve(self.run/'executor-source', executor_sources.read(self.package))
        operation = dict(operationId='dispatch', callerRunId=self.args.run_id,
                         operationRecordId='bridge:'+'d'*32)
        certificate = dict(proof=dict(loader=loader, game=game), noRestartOrReplay=True,
                           initialNative=dict(game=game), finalNative=dict(game=game))
        self.state = dict(
            id=self.args.run_id, configuration=self.cfg, setupStarted=True, done=False, restored=False,
            gameEdition='vr', result='failed', phase='stop-and-restore', heartbeat=1109, driverBackend='file',
            game=game, runner=owner, owned=owned, vrProcessCustody=ledger, stateSavedAt=3400,
            executorHashes=executor_sources.catalogue(executor_sources.read(self.package)),
            launchNotice=dict(id=self.args.ticket, edition='vr', build='0.5.1'),
            preflight=dict(runtime=str(self.runtime), vrProcessCustody=images),
            guardianStartup=dict(status='ready', pid=guard['pid'], identity=guard, nonce='f'*32,
                                 requestedAt=1100, readyAt=1101),
            launchIntents={name: dict(at=at) for name, at in [('mo2', 1102), ('vr', 1103), ('game', 1105)]},
            vrSkseDispatch=dict(at=1105, outcome='response-observed', correlation=dict(operation, serverBootId='bridge')),
            launchLineage=dict(schemaVersion=1, status='admitted', runId=self.args.run_id, manager=manager, loader=loader,
                               context=dict(serverBootId='bridge'), intent=dict(at=1105), operation=operation,
                               certificate=certificate),
            snapshots=[dict(exists=True, backup=str(self.backup), path=str(self.root/'data'), sha256=storage.sha(self.backup)),
                       dict(exists=False, path=str(self.root/'absent'))],
            executionStages=[dict(name='recovery', status='failed', failure=failure)])
        self.file = self.run/'state.json'
        self.write(self.file, self.state)
        self.write(self.run/'guardian-ready.json', dict(runId=self.args.run_id, nonce='f'*32, runner=owner,
                                                      guardian=guard, schemaVersion=1))
        for name in ('heartbeat.json', 'input-state.json'):
            self.write(self.run/name, dict(schemaVersion=1, id=self.args.run_id, runner=owner, at=1111,
                                          healthy=True, recovery=dict(owned=owned)))

    def verify(self):
        return reboot.execute(self.api, self.args)

    def refused(self):
        before = self.file.read_bytes()
        with self.assertRaises((ValueError, custody.Refused, OSError, RuntimeError)):
            self.verify()
        self.assertEqual(before, self.file.read_bytes())
        self.assertEqual(self.saves, 0)

    def test_check_record_and_consumption_by_unmodified_custody(self):
        before = self.file.read_bytes()
        report = self.verify()
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(report['status'], 'verified')
        self.assertEqual(report['inventories'], [3]*4)
        self.assertEqual(report['identities'], 7)
        self.assertEqual((report['backups'], report['snapshots'], report['pendingVR']), (1, 2, 1))
        self.assertEqual(self.recheck.call_count, 14)
        self.args.record = report['check']
        recorded = self.verify()
        self.assertEqual((recorded['status'], self.saves), ('recorded', 1))
        result = storage.read_json(self.file)
        unchanged = deepcopy(result)
        evidence = unchanged.pop('previousBootRecovery')
        self.assertFalse(evidence['exactExitObserved'])
        self.assertEqual(evidence['processActions'], 0)
        self.assertEqual(evidence['check'], report['check'])
        row = unchanged['vrProcessCustody']['retired'].pop()
        self.assertEqual(row, dict(identity=self.state['owned'][2]['identity'], reason=reboot.BASIS,
                                   previousBootCheck=report['check']))
        unchanged['stateSavedAt'] = self.state['stateSavedAt']
        self.assertEqual(unchanged, self.state)
        session = NS(state=result)
        self.assertEqual(custody.active_members(session), [])
        self.assertEqual(custody.active_owned(session), [r for r in result['owned'] if r['role'] != 'vr'])
        self.assertEqual(custody.plan(inventory(), {}, custody.active_owned(session), [],
                                      result['launchIntents']['vr'], custody._policy(session)), [])
        self.assertEqual(self.backup.read_bytes(), b'original')
        self.saves = 0
        self.refused()

    def sandbox_recovery(self):
        # Keep the executor's actual recovery, discovery, shutdown guards,
        # file restoration and outcome code. No host processes or real profiles.
        self.use(patch.object(runner, 'RUNS', self.run.parent))
        self.use(patch.object(runner, 'configure'))
        self.use(patch.object(runner.native, 'SessionMutex', nullcontext))
        self.use(patch.object(runner.native, 'processes', side_effect=inventory))
        self.use(patch.object(runner.native, 'identity', return_value=None))
        self.use(patch.object(runner.native, 'alive', return_value=False))
        self.use(patch.object(runner.native, 'close', side_effect=AssertionError('No close')))
        self.use(patch.object(runner.native, 'terminate', side_effect=AssertionError('No terminate')))
        self.use(patch.object(runner, 'request', side_effect=AssertionError('No Bridge request')))
        for name in ('collect', 'report', 'observe_game_exit', 'reopen_mo2'):
            self.use(patch.object(runner.Session, name))
        target = self.root / 'data'
        target.write_bytes(b'staged')
        (self.root / 'absent').write_bytes(b'created for this session')
        with self.assertRaisesRegex(custody.Refused, 'Exact owned exit is UNKNOWN'):
            runner.recover()
        self.assertEqual(target.read_bytes(), b'staged')
        self.assertTrue((self.root / 'absent').exists())
        self.args.record = self.verify()['check']
        self.assertEqual(self.verify()['status'], 'recorded')
        self.assertEqual(target.read_bytes(), b'staged')
        return target

    def test_ordinary_recover_restores_only_after_previous_boot_checkpoint(self):
        target = self.sandbox_recovery()
        runner.recover()
        state = storage.read_json(self.file)
        self.assertTrue(state['done'] and state['restored'])
        self.assertEqual(state['restoreErrors'], [])
        self.assertEqual(state['result'], 'failed')
        self.assertEqual(state['owned'], self.state['owned'])
        self.assertEqual(target.read_bytes(), b'original')
        self.assertFalse((self.root / 'absent').exists())
        target.write_bytes(b'later change')
        runner.recover()
        self.assertEqual(target.read_bytes(), b'later change')

    def test_new_steamvr_instance_after_record_still_blocks_recovery(self):
        target = self.sandbox_recovery()
        runner.native.processes.side_effect = lambda: inventory()+[dict(pid=555, parent=4, name='vrserver.exe')]
        with self.assertRaises(custody.Refused):
            runner.recover()
        self.assertFalse(storage.read_json(self.file)['restored'])
        self.assertEqual(target.read_bytes(), b'staged')
        self.assertTrue((self.root / 'absent').exists())

    def test_changed_state_config_identity_and_runtime(self):
        self.args.record = self.verify()['check']
        for changes in (dict(id='different'), dict(restored=True), dict(done=True), dict(result='passed'),
                        dict(restoringFiles=True), dict(reopenMO2=True), dict(driverBackend='hardware'),
                        dict(phase='gameplay'), dict(launchNotice=dict(self.state['launchNotice'], id='other')),
                        dict(executionStages=[]), dict(heartbeat=3001), dict(borrowedMO2={'pid': 99}),
                        dict(otherwiseHarmless=True)):
            with self.subTest(field=list(changes)[0]):
                self.write(self.file, dict(self.state, **changes))
                self.refused()
        self.write(self.file, self.state)
        extra = self.run.parent/'extra'
        extra.mkdir()
        self.refused()
        extra.rmdir()
        self.write(self.args.config, dict(self.cfg, changed=True))
        self.refused()

    def test_no_snapshot_or_ledger_repair_on_conflicting_evidence(self):
        self.args.record = self.verify()['check']
        unexpected = self.run/'executor-source/other.data'
        unexpected.write_bytes(b'extra item')
        self.refused()
        unexpected.unlink()
        self.backup.write_bytes(b'changed')
        self.refused()
        self.backup.write_bytes(b'original')
        for name in ('guardian-ready.json', 'heartbeat.json', 'input-state.json', 'executor-source/evidence.json'):
            file = self.run/name
            before = file.read_bytes()
            self.write(file, {'schemaVersion': 0})
            self.refused()
            file.write_bytes(before)
        (self.runtime/custody.IMAGES['vrmonitor.exe'][0]).write_bytes(b'different')
        self.refused()

    def test_history_must_agree_with_ownership_and_admission(self):
        for modify in [
            lambda s: s['vrProcessCustody']['members'].pop(),
            lambda s: s['vrProcessCustody']['members'][0].update(origin='guessed'),
            lambda s: s['vrProcessCustody']['members'][1].update(parent=s['runner']),
            lambda s: s['vrProcessCustody']['members'][1].update(imageSha256='0'*64),
            lambda s: s['vrProcessCustody']['retired'][0]['proof'].update(identityVerified=False),
            lambda s: s['vrProcessCustody']['shutdownIntents'].append({'outcome': 'unknown'}),
            lambda s: s['owned'].append(s['owned'][1]),
            lambda s: s.update(otherProcess=dict(pid=567, birth=BOOT)),
            lambda s: s['launchLineage'].update(status='recorded'),
            lambda s: s['launchLineage']['certificate']['proof'].update(game=s['runner']),
            lambda s: s.pop('vrSkseDispatch'),
            lambda s: s['vrSkseDispatch']['correlation'].update(serverBootId='other'),
            lambda s: s['guardianStartup'].update(pid=800),
            lambda s: s['executionStages'][0]['failure'].update(reason='changed'),
        ]:
            state = deepcopy(self.state)
            modify(state)
            self.write(self.file, state)
            self.refused()

    def test_rechecks_immediately_before_checkpoint(self):
        self.args.record = self.verify()['check']
        unexpected = inventory()+[dict(pid=57, parent=4, name='VRserver.exe')]
        self.host.processes.side_effect = [inventory(), inventory(), inventory(), inventory(), unexpected]
        self.refused()

    def test_sidecar_drift_during_final_inventory_is_refused(self):
        self.args.record = self.verify()['check']
        original = self.run/'input-state.json'
        calls = 0

        def processes():
            nonlocal calls
            calls += 1
            if calls == 5:
                original.write_bytes(original.read_bytes()+b' ')
            return inventory()

        self.host.processes.side_effect = processes
        self.refused()
        self.assertEqual(calls, 5)

    def test_failure_to_obtain_the_session_mutex_is_final(self):
        self.host.SessionMutex = Mock(side_effect=RuntimeError('in use'))
        self.refused()
        self.host.processes.assert_not_called()

    def test_hardlinked_state_or_foreign_path_fails_before_write(self):
        self.args.record = self.verify()['check']
        try:
            os.link(self.file, self.root/'other.json')
        except PermissionError:
            self.skipTest('OS does not permit hardlink fixtures in this sandbox')
        self.refused()
        with self.assertRaises(ValueError):
            reboot.ordinary(self.root/'..'/'outside')
