"""Admission, registered initialization and guardian failures have distinct evidence."""
from contextlib import ExitStack, nullcontext, redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import (cli, config, dashboard, guardian_startup, qualification_inputs, qualification_modules,
                             qualification_run, queue, run_inputs, runner)


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        # Use the test's private Dashboard even if the host has another installation.
        self.queue = self.enterContext(patch('skyrim_autotest.queue_client.current', return_value=dashboard))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(dashboard, 'DEFAULT_DB', self.root / 'test-dashboard.sqlite3'))
        self.runtime = self.root / 'runtime'
        self.scenario = self.root / 'scenario.json'
        self.scenario.write_text(json.dumps({'schemaVersion':1, 'cell':'QASmoke', 'steps':[
            {'name':'world', 'tool':'inspect', 'args':{'kind':'scene'}, 'assert':[{'exists':True}]}]}), encoding='utf-8')
        self.configuration = self.root / 'config.json'
        value = config.template('se')
        for field in config.REQUIRED - {'openvr_paths'}:
            value[field] = str(self.root / field)
        self.configuration.write_text(json.dumps(value), encoding='utf-8')
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(config.P, 'value', config.P.snapshot()))
        stack.enter_context(patch.object(runner, 'ROOT', runner.ROOT))
        stack.enter_context(patch.object(runner, 'RUNS', runner.RUNS))
        runner.configure(value)

    def receipts(self):
        return sorted((self.runtime / 'admission-receipts').glob('*.json'))

    def checked_input_pins(self):
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(cli.main(['--config', str(self.configuration), 'config-check',
                                       '--scenario', str(self.scenario)]), 0)
        return json.loads(stdout.getvalue())['runInputPins']

    def test_cli_board_exhaustion_returns_one_report_and_advances_other_edition(self):
        board = self.root / 'launch.sqlite3'
        dashboard.operate(board, 'post', id='first', requester='Model', build='v1', edition='se')
        dashboard.operate(board, 'post', id='second', requester='Other', build='v2', edition='vr')
        calls = []

        def fake_run(*args, terminal_sink, **kwargs):
            calls.append(kwargs['launch_notice'])
            terminal_sink({'result': 'blocked', 'run': str(len(calls)), 'restored': True},
                          {'done': True, 'restored': True, 'result': 'blocked',
                           'executionStages': [{'name': 'launch', 'status': 'blocked'},
                                               {'name': 'cleanup', 'status': 'completed'}]})
            return 1

        with patch.object(runner, 'run', side_effect=fake_run), patch.object(runner.native, 'SessionMutex'), \
             patch('skyrim_autotest.launch_attempts.time.sleep'), redirect_stdout(io.StringIO()) as out:
            code = cli.main(['--config', str(self.configuration), 'run', '--json', '--profile', 'Source',
                             '--scenario', str(self.scenario), '--board-db', str(board), '--board-id', 'first',
                             '--board-requester', 'Model', '--launch-attempts', '2'])
        self.assertEqual(code, 1)
        report = json.loads(out.getvalue())
        self.assertTrue(report['launchNoticeClosed'])
        self.assertEqual([a['run'] for a in report['launchAttempts']], ['1', '2'])
        self.assertEqual(calls, [(board, 'first', 'Model')] * 2)
        self.assertEqual(dashboard.require_turn(board, 'second', 'Other', 'vr')['position'], 0)

    def test_launch_board_refuses_the_queued_edition_before_native_work(self):
        board = self.root / 'board.sqlite3'
        dashboard.operate(board, 'post', id='vr-first', requester='Other', build='v1', edition='vr')
        dashboard.operate(board, 'post', id='se-second', requester='Model', build='v2', edition='se')

        with patch.object(runner, 'recover') as recover, patch.object(runner.native, 'SessionMutex') as mutex:
            with self.assertRaises(dashboard.LaunchQueued):
                runner.run('Source', self.scenario, launch_notice=(board, 'se-second', 'Model'))
            recover.assert_not_called()
            mutex.assert_not_called()

        receipt, = self.receipts()
        recorded = runner.read_json(receipt)
        self.assertEqual(recorded['stage'], 'launch_board')
        self.assertEqual(recorded['failure']['code'], 'launch_queued')
        self.assertEqual(recorded['failure']['position'], 1)
        self.assertFalse(recorded['gameLaunchDispatched'])

    def test_valid_ticket_does_not_mask_scenario_failure(self):
        board = self.root / 'board.sqlite3'
        dashboard.operate(board, 'post', id='request', requester='Model', build='v2', edition='se')
        with patch('skyrim_autotest.editions.validate_scenario', side_effect=ValueError('scenario')):
            with self.assertRaisesRegex(ValueError, 'scenario'):
                runner.run('Source', self.scenario, launch_notice=(board, 'request', 'Model'))
        receipt, = self.receipts()
        self.assertEqual(runner.read_json(receipt)['stage'], 'edition_and_backend')

    def test_launch_board_rechecks_open_notice_under_session_mutex(self):
        board = self.root / 'board.sqlite3'
        dashboard.operate(board, 'post', id='request', requester='Model', build='v2', edition='se')

        def cancel_during_recovery():
            dashboard.operate(board, 'close', id='request', requester='Model')

        with patch.object(runner, 'recover', side_effect=cancel_during_recovery), \
             patch.object(runner.native, 'SessionMutex', side_effect=nullcontext) as mutex, \
             patch.object(runner, 'preflight') as preflight:
            with self.assertRaisesRegex(ValueError, 'No matching open launch request'):
                runner.run('Source', self.scenario, launch_notice=(board, 'request', 'Model'))
            self.assertEqual(mutex.call_count, 2 if os.name == 'nt' else 1)
            preflight.assert_not_called()

        receipt, = self.receipts()
        self.assertEqual(runner.read_json(receipt)['stage'], 'launch_board')

    def test_two_invalid_json_requests_create_distinct_receipts_without_recovery(self):
        raw = b'{"cell": malformed}'
        self.scenario.write_bytes(raw)
        with patch.object(runner, 'recover') as recover:
            for _ in range(2):
                with self.assertRaises(json.JSONDecodeError):
                    runner.run('Source', self.scenario, order={'id':'order-1', 'owner':'private-owner'})
            recover.assert_not_called()
        paths = self.receipts()
        self.assertEqual(len(paths), 2)
        for path in paths:
            receipt = runner.read_json(path)
            self.assertEqual(receipt['requestId'], path.stem)
            self.assertEqual(receipt['stage'], 'scenario_decode')
            self.assertEqual(receipt['failure']['code'], 'invalid_json')
            self.assertEqual(receipt['scenarioSha256'], sha256(raw).hexdigest())
            self.assertEqual(receipt['orderId'], 'order-1')
            self.assertFalse(receipt['runRegistered'])
            self.assertFalse(receipt['subjectStarted'])
            self.assertNotIn('private-owner', path.read_text())
        self.assertFalse(runner.RUNS.exists())

    def test_preflight_refusal_is_linked_in_cli_after_the_lock_released(self):
        class Lock:
            released = False

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.released = True

        lock = Lock()
        atomic_json = runner.atomic_json

        def publish(path, data):
            self.assertTrue(lock.released)
            atomic_json(path, data)

        with patch.object(runner.native, 'SessionMutex', return_value=lock), \
             patch('skyrim_autotest.admission_receipts.atomic_json', side_effect=publish), redirect_stdout(io.StringIO()) as output:
            rc = cli.main(['--config', str(self.configuration), 'preflight', '--profile', 'Source'])
        self.assertEqual(rc, 2)
        result = json.loads(output.getvalue())
        self.assertEqual(result['admission']['stage'], 'preflight')
        self.assertEqual(result['admission']['failure']['code'], 'missing_mo2')
        self.assertEqual(Path(result['admission']['receipt']), self.receipts()[0])
        self.assertEqual(runner.read_json(self.receipts()[0])['command'], 'preflight')

    def test_missing_world_keeps_typed_admission_refusal_before_recovery(self):
        scenario = runner.read_json(self.scenario)
        del scenario['cell']
        self.scenario.write_text(json.dumps(scenario), encoding='utf-8')
        with patch.object(runner, 'recover') as recover:
            with self.assertRaisesRegex(ValueError, 'explicit New Game'):
                runner.run('Source', self.scenario)
            recover.assert_not_called()
        receipt, = self.receipts()
        failure = runner.read_json(receipt)['failure']
        self.assertEqual(failure['code'], 'missing_initial_world')
        self.assertIn('explicit New Game', failure['reason'])

    def test_installed_order_cannot_bypass_another_edition_or_leave_a_ticket(self):
        board = self.root / 'dashboard.sqlite3'
        dashboard.operate(board, 'post', id='vr', requester='Other', build='v1', edition='vr')
        item = dict(id='queued', status='ordered', owner='chat', profile='Source',
                    scenario=str(self.scenario), scenarioHash=runner.sha(self.scenario))
        runner.atomic_json(queue.queue_file(), [item])
        with (patch.object(dashboard, 'DEFAULT_DB', board),
              patch('skyrim_autotest.component_selection.selected', return_value=('se', 'semi-test')),
              patch.object(runner.native, 'SessionMutex', return_value=nullcontext()),
              patch.object(runner, 'recover'), patch.object(runner, 'run') as start):
            with self.assertRaises(dashboard.LaunchQueued):
                queue.main(['next'])
        start.assert_not_called()
        self.assertEqual(queue.read(), [item])
        self.assertEqual([row['id'] for row in dashboard.operate(board, 'list')['notices']], ['vr'])

    def test_failed_mutex_before_launch_releases_only_the_automatic_notice(self):
        board = self.root / 'dashboard.sqlite3'
        with (patch.object(dashboard, 'DEFAULT_DB', board),
              patch.object(dashboard, '_busy_processes', return_value=[]),
              patch.object(runner.native, 'SessionMutex', side_effect=runner.native.Busy('owner active')),
              patch.object(runner, 'run') as start):
            with self.assertRaises(runner.native.Busy):
                runner.dispatch('Source', self.scenario, requester='Agent')
        start.assert_not_called()
        self.assertEqual(dashboard.operate(board, 'list')['notices'], [])

    def test_http_error_does_not_persist_peer_content_in_receipt_or_queue(self):
        self.queue.return_value = None
        token = 'synthetic-reflected-credential'
        error = runner.HTTPResponseError(401, 'procs', token, {'exceptionWhat':token})
        item = {'id':'order-1', 'status':'ordered', 'owner':'chat', 'profile':'Source',
                'scenario':str(self.scenario), 'scenarioHash':runner.sha(self.scenario)}
        runner.atomic_json(queue.queue_file(), [item])
        with patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner, 'recover'), patch.object(runner, 'preflight', side_effect=error):
            with self.assertRaises(runner.HTTPResponseError) as raised:
                queue.main(['next'])
        self.assertIs(raised.exception, error)
        receipt = runner.read_json(self.receipts()[0])
        self.assertEqual(receipt['failure']['route'], 'procs')
        self.assertEqual(receipt['failure']['httpStatus'], 401)
        self.assertEqual(queue.read()[0]['status'], 'reported')
        for path in (self.receipts()[0], queue.queue_file(), self.runtime / 'queue-events.jsonl'):
            self.assertNotIn(token, path.read_text(encoding='utf-8'))
        self.assertFalse(runner.RUNS.exists())

    def test_failed_receipt_write_keeps_the_original_refusal(self):
        with patch('skyrim_autotest.admission_receipts.atomic_json', side_effect=OSError('synthetic write refusal')):
            with self.assertRaises(FileNotFoundError) as raised:
                runner.run('Source', self.root / 'missing.json')
        self.assertEqual(raised.exception.admission['stage'], 'scenario_read')
        self.assertEqual(raised.exception.admission['receiptWriteError'], 'OSError')
        self.assertNotIn('receipt', raised.exception.admission)

    def test_guardian_spawn_failure_finishes_registered_run_without_native_cleanup(self):
        self.queue.return_value = None
        identity = {'pid':17, 'birth':6, 'path':'python.exe'}
        pins = self.checked_input_pins()
        with patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner.native, 'identity', return_value=identity), \
             patch.object(runner.native, 'alive', return_value=True), \
             patch.object(runner, 'recover'), patch.object(runner, 'preflight', return_value={'profile':'Source'}), \
             patch.object(runner.Session, 'setup') as setup, patch.object(runner.Session, '_cleanup') as cleanup, \
             patch.object(guardian_startup.subprocess, 'Popen', side_effect=OSError('guardian unavailable')) as spawn, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(runner.run('Source', self.scenario, input_pins=pins), 1)
        spawn.assert_called_once()
        setup.assert_not_called()
        cleanup.assert_not_called()
        result_path, = runner.RUNS.glob('*/result.json')
        result = runner.read_json(result_path)
        state = runner.read_json(result_path.with_name('state.json'))
        self.assertTrue(state['done'])
        self.assertFalse(state['setupStarted'])
        self.assertTrue(state['restorationNotRequired'])
        self.assertEqual(result['admissionId'], state['admissionId'])
        self.assertEqual(result['dispatchInputs'], {**pins, 'verifiedFields': list(run_inputs.FIELDS)})
        self.assertEqual(run_inputs.verify_record(state, result), result['dispatchInputs'])
        result['dispatchInputs']['configurationSha256'] = 'a' * 64
        with self.assertRaisesRegex(ValueError, 'differs from the archived'):
            run_inputs.verify_record(state, result)
        self.assertEqual(result['outcomes']['subject']['status'], 'not_started')
        self.assertEqual(result['outcomes']['restoration'], 'not_required')
        self.assertEqual(result['outcomes']['stages'][0]['name'], 'initialization')
        self.assertEqual(result['outcomes']['stages'][0]['lastPhase'], 'start-independent-guardian')
        self.assertEqual(result['guardianStartup']['status'], 'spawn_requested')
        self.assertEqual(self.receipts(), [])

    @unittest.skipUnless(os.name == 'nt', 'public run CLI requires Windows')
    def test_machine_run_reports_progress_separately_from_terminal_result(self):
        self.queue.return_value = None
        from skyrim_autotest.vr_hardware_pickup import _cue

        identity = {'pid': 17, 'birth': 6, 'path': 'python.exe'}

        def progress_fixture():
            _cue(Mock(), 'Controller pickup test cue')

        with (
            patch.object(runner.native, 'SessionMutex', return_value=nullcontext()),
            patch.object(runner.native, 'identity', return_value=identity),
            patch.object(runner.native, 'alive', return_value=True),
            patch.object(runner, 'recover', side_effect=progress_fixture),
            patch.object(runner, 'preflight', return_value={'profile': 'Source'}),
            patch.object(guardian_startup.subprocess, 'Popen', side_effect=OSError('guardian unavailable')),
            patch.object(runner.Session, 'setup') as setup,
        ):
            for flags in (['--json'], []):
                with self.subTest(flags=flags), redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                    code = cli.main(['--config', str(self.configuration), 'run', '--profile', 'Source',
                                     '--scenario', str(self.scenario), *flags])
                    self.assertEqual(code, 1)
                    lines = out.getvalue().splitlines()
                    if flags:
                        self.assertEqual(len(lines), 1)
                        self.assertIn('start-independent-guardian', err.getvalue())
                        self.assertIn('Controller pickup test cue', err.getvalue())
                    else:
                        self.assertIn('start-independent-guardian', lines[:-1])
                        self.assertIn('Controller pickup test cue', lines[:-1])
                        self.assertEqual(err.getvalue(), '')
                    terminal = json.loads(lines[-1])
                    result = runner.read_json(Path(terminal['run']) / 'result.json')
                    self.assertEqual(terminal['result'], 'failed')
                    self.assertEqual(terminal['admissionId'], result['admissionId'])
                    self.assertEqual(terminal['restored'], result['restored'])
        setup.assert_not_called()

    def test_raw_and_semantic_replacements_fail_before_recovery(self):
        scenario = json.loads(self.scenario.read_bytes())
        scenario['steps'][0]['assert'] = [{'path': 'playerLoaded', 'equals': True}]
        self.scenario.write_text(json.dumps(scenario), encoding='utf-8')
        original = self.scenario.read_bytes()
        pins = self.checked_input_pins()
        changed = json.loads(original)
        changed['steps'][0]['assert'][0]['equals'] = 1
        self.assertEqual(changed, scenario)
        self.scenario.write_text(json.dumps(changed), encoding='utf-8')
        for field in ('scenarioPlanSha256', 'scenarioBytesSha256'):
            with self.subTest(field=field), patch.object(runner, 'recover') as recover:
                with self.assertRaisesRegex(run_inputs.InputMismatch, field):
                    runner.run('Source', self.scenario, input_pins={'schemaVersion': 1, field: pins[field]})
                recover.assert_not_called()
        self.scenario.write_bytes(original)
        changed_config = {**config.P.snapshot(), 'bridge_port': 34123}
        runner.configure(changed_config)
        with patch.object(runner, 'recover') as recover:
            with self.assertRaisesRegex(run_inputs.InputMismatch, 'configurationSha256'):
                runner.run('Source', self.scenario, input_pins=pins)
            with self.assertRaisesRegex(run_inputs.InputMismatch, 'executorSourceSha256'):
                runner.run('Source', self.scenario,
                           input_pins={'schemaVersion': 1, 'executorSourceSha256': 'a' * 64})
            recover.assert_not_called()
        receipts = [runner.read_json(p) for p in self.receipts()]
        self.assertEqual({row['failure']['inputField'] for row in receipts}, set(run_inputs.FIELDS))
        self.assertTrue(all(row['stage'] == 'dispatch_inputs' and row['gameLaunchDispatched'] is False
                            for row in receipts))
        self.assertFalse(runner.RUNS.exists())

    def test_queue_binds_the_scenario_even_if_it_changes_after_its_hash_check(self):
        self.queue.return_value = None
        item = {'id': 'changed-order', 'status': 'ordered', 'owner': 'chat', 'profile': 'Source',
                'scenario': str(self.scenario), 'scenarioHash': runner.sha(self.scenario)}
        runner.atomic_json(queue.queue_file(), [item])
        raw = self.scenario.read_bytes()

        def replace_after_hash(path):
            self.assertEqual(Path(path), self.scenario)
            self.scenario.write_bytes(raw + b'\n')  # Semantically unchanged bytes still violate the queue pin.
            return item['scenarioHash']

        with patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner, 'sha', side_effect=replace_after_hash), patch.object(runner, 'recover') as recover:
            with self.assertRaisesRegex(run_inputs.InputMismatch, 'scenarioBytesSha256'):
                queue.main(['next'])
        recover.assert_called_once()  # Initial queue housekeeping only, no runner intake recovery.
        self.assertEqual(queue.read()[0]['result'], 'blocked')
        self.assertFalse(runner.RUNS.exists())

    def test_qualification_rejects_changed_profile_or_provider_before_setup(self):
        approved = {'edition': 'se', 'profile': 'Source', 'sourcePath': str(config.P.profiles / 'Source'),
                    'sourceHashes': {'modlist.txt': 'a' * 64}, 'moduleSha256': {'devbench.dll': 'c' * 64}}
        pins = {'schemaVersion': 1, run_inputs.PROFILE_FIELD: qualification_inputs.profile_input_sha256(approved)}
        for hashes, modules in (({'modlist.txt': 'b' * 64}, approved['moduleSha256']),
                                (approved['sourceHashes'], {'devbench.dll': 'd' * 64})):
            with (self.subTest(hashes=hashes, modules=modules),
                  patch.object(qualification_run, 'canonical_scenario', return_value=True),
                  patch.object(qualification_inputs, 'plan'),
                  patch.object(qualification_modules, 'preflight_pins', return_value=modules),
                  patch.object(runner.native, 'SessionMutex', return_value=nullcontext()),
                  patch.object(runner, 'recover'),
                  patch.object(runner, 'preflight', return_value={'profile': 'Source', 'profileHashes': hashes}),
                  patch.object(runner.Session, 'setup') as setup):
                with self.assertRaises(run_inputs.InputMismatch) as error:
                    runner.run('Source', self.scenario, input_pins=pins)
                self.assertEqual(error.exception.field, run_inputs.PROFILE_FIELD)
                self.assertEqual(error.exception.admission['stage'], 'qualification_preflight')
                receipt = runner.read_json(Path(error.exception.admission['receipt']))
                self.assertFalse(receipt['gameLaunchDispatched'])
                setup.assert_not_called()
        self.assertFalse(runner.RUNS.exists())

    def test_full_cycle_admission_keeps_the_original_error_and_precise_stage(self):
        refusal = ValueError('Pinned qualification input unavailable')
        for stage, planning_error, preflight_error in (
            ('qualification_inputs', refusal, None), ('qualification_preflight', None, refusal),
        ):
            with (
                self.subTest(stage=stage), patch.object(qualification_run, 'canonical_scenario', return_value=True),
                patch.object(qualification_inputs, 'plan', side_effect=planning_error),
                patch.object(qualification_modules, 'preflight_pins', side_effect=preflight_error),
                patch.object(runner.native, 'SessionMutex', return_value=nullcontext()),
                patch.object(runner, 'recover'), patch.object(runner, 'preflight'),
            ):
                with self.assertRaises(ValueError) as raised:
                    runner.run('Source', self.scenario)
                self.assertIs(raised.exception, refusal)
                self.assertEqual(refusal.admission['stage'], stage)
                receipt = runner.read_json(Path(refusal.admission['receipt']))
                self.assertFalse(receipt['gameLaunchDispatched'])
        self.assertFalse(runner.RUNS.exists())

    def test_interrupt_after_first_atomic_write_keeps_the_durable_run_for_recovery(self):
        identity = {'pid':17, 'birth':6, 'path':'python.exe'}
        original_save = runner.Session.save

        def save_then_interrupt(session):
            original_save(session)
            raise KeyboardInterrupt()

        with patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner.native, 'identity', return_value=identity), \
             patch.object(runner.native, 'alive', return_value=True), \
             patch.object(runner, 'recover'), patch.object(runner, 'preflight', return_value={'profile':'Source'}), \
             patch.object(runner.Session, 'save', save_then_interrupt):
            with self.assertRaises(KeyboardInterrupt) as raised:
                runner.run('Source', self.scenario)
        directory = raised.exception.run_directory
        self.assertEqual(self.receipts(), [])
        self.assertFalse(runner.read_json(directory / 'state.json')['done'])
        with patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner.native, 'alive', return_value=False), \
             patch.object(runner.Session, '_cleanup') as cleanup:
            runner.recover()
        cleanup.assert_not_called()
        result = runner.read_json(directory / 'result.json')
        self.assertEqual(result['outcomes']['subject']['status'], 'not_started')
        self.assertEqual(result['outcomes']['restoration'], 'not_required')

    def test_guardian_readback_requires_current_identity_and_nonce(self):
        directory = runner.RUNS / 'identity-test'
        directory.mkdir(parents=True)
        owner = {'pid':42, 'birth':6, 'path':'python.exe'}
        with patch.object(runner.native, 'alive', return_value=True):
            session = runner.Session(directory, {'id':'identity-test', 'runner':owner})
        identity = {'pid':17, 'birth':38, 'path':'python.exe'}
        for guardian in ({**identity, 'birth':39}, identity):
            with self.subTest(guardian=guardian):
                session.state.pop('guardianStartup', None)
                child = Mock(pid=17)
                child.poll.return_value = None

                def spawn(argv, **options):
                    nonce = argv[-1] if guardian != identity else 'invalid-nonce'
                    runner.atomic_json(directory / 'guardian-ready.json', {
                        'schemaVersion':1, 'runId':session.state['id'], 'runner':session.state['runner'],
                        'nonce':nonce, 'guardian':guardian})
                    return child

                with patch.object(runner.native, 'identity', return_value=identity), \
                     patch.object(guardian_startup.subprocess, 'Popen', side_effect=spawn):
                    with self.assertRaisesRegex(runner.Blocked, 'does not match'):
                        guardian_startup.start(session)
                    with self.assertRaisesRegex(runner.Blocked, 'already requested'):
                        guardian_startup.start(session)
                self.assertEqual(session.state['guardianStartup']['status'], 'readiness_mismatch')

    def test_early_guardian_exit_is_detected_before_readiness(self):
        session = Mock(state={'id':'case', 'runner':{'pid':42}}, dir=self.runtime)
        child = Mock(pid=17)
        child.poll.return_value = 17
        with patch.object(guardian_startup.subprocess, 'Popen', return_value=child):
            with self.assertRaisesRegex(runner.Blocked, 'exited before readiness'):
                guardian_startup.start(session)
        self.assertEqual(session.state['guardianStartup']['exitCode'], 17)

    def test_temporarily_unreadable_guardian_receipt_keeps_the_original_challenge(self):
        child = Mock(pid=17)
        child.poll.return_value = None
        identity = {'pid': 17, 'birth': 38, 'path': 'python.exe'}
        owner = {'pid': 42, 'birth': 6, 'path': 'python.exe'}
        for valid in (False, True):
            session = Mock(dir=runner.RUNS, state={'id': 'handshake', 'runner': owner})
            def read(path):
                if reader.call_count == 1:
                    raise PermissionError(13, 'being published')
                return dict(schemaVersion=1, runId='handshake', runner=owner, guardian=identity,
                            nonce=session.state['guardianStartup']['nonce'] if valid else 'stale')
            with self.subTest(valid=valid), patch.object(runner.native, 'identity', return_value=identity), \
                 patch.object(guardian_startup.subprocess, 'Popen', return_value=child) as spawn, \
                 patch.object(guardian_startup, 'read_json', side_effect=read) as reader:
                if valid:
                    guardian_startup.start(session)
                    self.assertEqual(session.state['guardianStartup']['status'], 'ready')
                else:
                    with self.assertRaisesRegex(runner.Blocked, 'does not match'):
                        guardian_startup.start(session)
                self.assertEqual(reader.call_count, 2)
                spawn.assert_called_once()

    def test_continued_denial_does_not_extend_guardian_timeout(self):
        child = Mock(pid=17)
        child.poll.return_value = None
        session = Mock(dir=runner.RUNS, state={'id': 'handshake', 'runner': {}})
        with patch.object(guardian_startup.subprocess, 'Popen', return_value=child) as spawn, \
             patch.object(guardian_startup, 'read_json', side_effect=PermissionError(13, 'locked')), \
             patch.object(guardian_startup, 'time') as clock:
            clock.monotonic.side_effect = [0, 0.01, 0.06, 0.11]
            with self.assertRaisesRegex(runner.Blocked, 'access denied'):
                guardian_startup.start(session, timeout=.1)
        self.assertEqual(session.state['guardianStartup']['status'], 'readiness_timeout')
        self.assertEqual(session.state['guardianStartup']['accessDenials'], 2)
        spawn.assert_called_once()

    @unittest.skipUnless(os.name == 'nt', 'native guardian process identity is Windows-only')
    def test_real_guardian_acknowledges_only_this_run_without_a_game(self):
        directory = runner.RUNS / 'handshake-test'
        directory.mkdir(parents=True)
        session = runner.Session(directory, {'id':'handshake-test', 'runner':runner.native.identity(os.getpid()),
            'deadline':time.time()+45, 'heartbeat':time.time(), 'configuration':config.P.snapshot(),
            'done':False, 'setupStarted':False})
        children = []
        popen = subprocess.Popen

        def spawn(*args, **kwargs):
            child = popen(*args, **kwargs)
            children.append(child)
            return child

        try:
            with patch.object(guardian_startup.subprocess, 'Popen', side_effect=spawn):
                guardian_startup.start(session)
            receipt = runner.read_json(directory / 'guardian-ready.json')
            self.assertEqual(receipt['guardian']['pid'], children[0].pid)
            self.assertEqual(session.state['guardianStartup']['status'], 'ready')
            self.assertFalse(session.state['setupStarted'])
        finally:
            session.state['done'] = True
            session.save()
            for child in children:
                self.assertEqual(child.wait(timeout=8), 0)
