"""Admission, registered initialization and guardian failures have distinct evidence."""
from contextlib import ExitStack, nullcontext, redirect_stdout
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

from skyrim_autotest import cli, config, guardian_startup, queue, runner


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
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
             patch.object(runner, 'atomic_json', side_effect=publish), redirect_stdout(io.StringIO()) as output:
            rc = cli.main(['--config', str(self.configuration), 'preflight', '--profile', 'Source'])
        self.assertEqual(rc, 2)
        result = json.loads(output.getvalue())
        self.assertEqual(result['admission']['stage'], 'preflight')
        self.assertEqual(result['admission']['failure']['code'], 'missing_mo2')
        self.assertEqual(result['admission']['receipt'], str(self.receipts()[0]))
        self.assertEqual(runner.read_json(self.receipts()[0])['command'], 'preflight')

    def test_http_error_does_not_persist_peer_content_in_receipt_or_queue(self):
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
        with patch.object(runner, 'atomic_json', side_effect=OSError('synthetic write refusal')):
            with self.assertRaises(FileNotFoundError) as raised:
                runner.run('Source', self.root / 'missing.json')
        self.assertEqual(raised.exception.admission['stage'], 'scenario_read')
        self.assertEqual(raised.exception.admission['receiptWriteError'], 'OSError')
        self.assertNotIn('receipt', raised.exception.admission)

    def test_guardian_spawn_failure_finishes_registered_run_without_native_cleanup(self):
        identity = {'pid':17, 'birth':6, 'path':'python.exe'}
        with patch.object(runner.native, 'SessionMutex', return_value=nullcontext()), \
             patch.object(runner.native, 'identity', return_value=identity), \
             patch.object(runner.native, 'alive', return_value=True), \
             patch.object(runner, 'recover'), patch.object(runner, 'preflight', return_value={'profile':'Source'}), \
             patch.object(runner.Session, 'setup') as setup, patch.object(runner.Session, '_cleanup') as cleanup, \
             patch.object(guardian_startup.subprocess, 'Popen', side_effect=OSError('guardian unavailable')) as spawn, \
             redirect_stdout(io.StringIO()):
            self.assertEqual(runner.run('Source', self.scenario), 1)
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
        self.assertEqual(result['outcomes']['subject']['status'], 'not_started')
        self.assertEqual(result['outcomes']['restoration'], 'not_required')
        self.assertEqual(result['outcomes']['stages'][0]['name'], 'initialization')
        self.assertEqual(result['outcomes']['stages'][0]['lastPhase'], 'start-independent-guardian')
        self.assertEqual(result['guardianStartup']['status'], 'spawn_requested')
        self.assertEqual(self.receipts(), [])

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
