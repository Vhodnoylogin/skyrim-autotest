"""Offline tool protocol, pinning, single dispatch and terminal verification."""
import io
import json
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import agent_api as api, run_inputs, run_outcomes
from skyrim_autotest.command_bus import BusError
from skyrim_autotest.command_bus_mcp import serve_bridge


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.args = dict(work=self.base, profile='Test agent', edition='se')
        self.host = api.Agent(**self.args)
        self.bridge = api.AgentBridge(self.host)
        self.scenario = dict(schemaVersion=1, cell='QASmoke', steps=[])
        self.pins = dict(schemaVersion=1, **{name: 'a'*64 for name in run_inputs.FIELDS})
        self.read = self.enterContext(patch.object(api, '_read', side_effect=self.offline))

    def offline(self, *args):
        if args[0] == 'guide':
            return dict(version=api.__version__)
        if args[0] == 'connect':
            folder = Path(args[args.index('--directory')+1])
            folder.mkdir()
            path = folder/'config.json'
            path.write_bytes(b'{}')
            return dict(configuration=str(path), profile='Test agent', edition=self.host.edition, mode=self.host.mode)
        self.assertIn('config-check', args)
        self.pins['scenarioBytesSha256'] = run_inputs.scenario_bytes_sha256(Path(args[-1]).read_bytes())
        return dict(runInputPins=self.pins, configurationValid=True, scenarioValid=True, runtime=str(self.base))

    def prepare(self):
        return self.host.check(self.scenario)['checkId']

    def test_world_step_has_its_own_json_depth_budget_inside_mcp(self):
        step = dict(name='Player', tool='platform', args=dict(operation='world.read',
                    request=dict(observation='world.snapshot', refs=['0x14'])))
        self.scenario['steps'] = [step]
        request = dict(jsonrpc='2.0', id=1, method='tools/call',
                       params=dict(name='autotest_check', arguments=dict(scenario=self.scenario)))
        original = json.dumps(request)
        self.bridge.initialized = True
        def response(line):
            output = io.StringIO()
            serve_bridge(self.bridge, io.StringIO(line + '\n'), output)
            return json.loads(output.getvalue())
        self.assertNotIn('error', response(original))
        self.assertTrue(self.host.job)
        self.assertEqual(self.read.call_count, 2)
        bad = [[[[[[[[[1]]]]]]]]]
        for line in (original.replace('"refs":', '"refs": [], "refs":'),
                     original.replace('"0x14"', 'NaN'),
                     original.replace('"0x14"', json.dumps(bad)),
                     json.dumps(dict(request, extra=bad)),
                     original.replace('autotest_check', 'autotest_status')):
            self.assertEqual(response(line)['error']['code'], -32700)
        self.assertEqual(self.read.call_count, 2)

    def terminal(self, *, changed=False, queued=False, closed=True, errors=None, exit_observed=True):
        run = self.base/'runs/20261229-115733-02cafe'
        run.mkdir(parents=True)
        raw = dict(run=str(run), admissionId='a', restored=True, result='passed',
                   launchMode='queue' if queued else 'direct')
        if queued:
            raw['launchNoticeClosed'] = closed
        value = dict(raw, id=run.name, dispatchInputs=run_inputs.recorded(self.pins, self.pins),
                     checks=[dict(name='read', result='passed', observation='private')], scenarioResult='passed',
                     restoreErrors=errors or [], game=dict(pid=12, birth=1234),
                     saveCustody=dict(status='unchanged'), collectionComplete=True)
        value['gameTermination'] = dict(game=value['game'], kind='normal_close', identityVerified=True, exitCode=0)
        terminal = dict(identity=value['game'], exitCode=0, exitCodeHex='0x00000000') if exit_observed else None
        value['outcomes'] = run_outcomes.project(value, terminal, None, [])
        if changed:
            value['dispatchInputs']['scenarioPlanSha256'] = 'c'*64
        (run/'result.json').write_text(json.dumps(value))
        return raw

    def process(self, **options):
        key = self.prepare()
        host = self.host
        with patch.object(api.subprocess, 'Popen') as create, patch.object(api.threading, 'Thread') as thread:
            proc = create.return_value
            proc.returncode = 0
            first = host.start(key)
            self.assertEqual(host.start(key), first)
            thread.return_value.start.assert_called_once()
            create.assert_called_once()
            args = create.call_args.args[0]
            self.assertEqual(json.loads(args[args.index('--expected-inputs-json')+1]), self.pins)
            self.assertEqual(args[args.index('--launch-attempts')+1], '1')
            self.assertNotIn('shell', create.call_args.kwargs)
            proc.communicate.return_value = json.dumps(self.terminal(**options)).encode(), b''
            host._collect()
            result = host.status(key)
            self.assertTrue(result['terminal'])
            self.assertEqual(result, host.start(key))
            create.assert_called_once()
            return result

    def test_vr_mcp_uses_only_unconnected_boot_recovery_and_honors_single_boot(self):
        for single in (False, True):
            with self.subTest(single=single), patch.object(api.subprocess, 'Popen') as start, \
                    patch.object(api.threading, 'Thread'):
                self.host = api.Agent(**dict(self.args, edition='vr', single_boot=single))
                report = self.host.check(self.scenario)
                self.assertEqual(report['recoverUnconnectedVRBoot'], not single)
                self.host.start(report['checkId'])
                self.host.start(report['checkId'])
                start.assert_called_once()
                args = start.call_args.args[0]
                self.assertEqual('--recover-vr-boot' in args, not single)
                self.assertEqual('--launch-attempts' in args, single)
                if single:
                    self.assertEqual(args[args.index('--launch-attempts')+1], '1')

    def test_api_never_dispatches_during_discovery_or_check(self):
        with patch.object(api.subprocess, 'Popen') as start:
            self.host.guide()
            old = self.prepare()
            current = self.prepare()
            with self.assertRaises(ValueError):
                self.host.start(old)
            with self.assertRaises(ValueError):
                self.host.action(current, 'abc', {})
            self.assertFalse(self.host.status(current)['started'])
            start.assert_not_called()

    def test_script_result_via_api_is_bound_to_run_and_omits_private_observations(self):
        result = self.process()
        self.assertTrue(result['readyForNext'])
        self.assertEqual(result['evidence']['gameExit'], 'normal_close')
        self.assertEqual(result['evidence']['counts'], {'passed': 1})
        self.assertNotIn('private', json.dumps(result))
        self.assertNotIn('launchNoticeClosed', result['result'])

    def test_exit_summary_requires_an_observed_exit_even_after_a_successful_request(self):
        result = self.process(exit_observed=False)
        self.assertEqual(result['evidence']['gameExit'], 'exit_unverified')

    def test_disagreeing_archive_cannot_certify_terminal_state(self):
        result = self.process(changed=True)
        self.assertIn('error', result)
        self.assertNotIn('evidence', result)
        self.assertFalse(result['readyForNext'])

    def test_unclosed_queue_and_restore_failures_require_attention(self):
        self.assertFalse(self.process(queued=True, closed=False)['readyForNext'])
        with self.assertRaises(ValueError):
            self.prepare()

    def test_restore_error_not_ready(self):
        self.assertFalse(self.process(errors=['cleanup'])['readyForNext'])

    def test_same_interactive_job_requires_process_and_pins(self):
        self.host = api.Agent(**self.args, mode='agent')
        key = self.prepare()
        self.host.process = Mock()
        self.host.process.poll.return_value = None
        self.host.identity = {'pid': 7, 'birth': 195}
        self.host.before = set()
        path = self.base/'runs/20261229-115733-02cafe'
        path.mkdir(parents=True)
        state = dict(id=path.name, runner={'pid': 7, 'birth': 192}, done=False,
                     configuration={'runtime': str(self.base)}, interactiveSession={'ready': True},
                     phase='interactive-session', dispatchInputs=run_inputs.recorded(self.pins, self.pins))
        def publish():
            (path/'state.json').write_text(json.dumps(state))
            return self.host.status(key)['interactive']
        self.assertFalse(publish())
        state['runner'] = self.host.identity
        self.assertTrue(publish())
        state['dispatchInputs']['executorSourceSha256'] = 'f'*64
        self.assertFalse(publish())
        with self.assertRaises(ValueError):
            self.host.finish(key)

    def test_fixed_scenario_cannot_be_replaced(self):
        path = self.base/'fixture.json'
        path.write_bytes(json.dumps(self.scenario).encode())
        self.host = api.Agent(**self.args, scenario=path)
        bridge = api.AgentBridge(self.host)
        with self.assertRaises(BusError):
            bridge.call('autotest_check', {'scenario': self.scenario})
        self.assertTrue(bridge.call('autotest_check', {})['checkId'])
        with self.assertRaises(BusError):
            bridge.call('autotest_guide', {'profile': 'another'})
        with self.assertRaises(BusError):
            bridge.call('autotest_start', {'checkId': False})
        self.assertNotIn('autotest_action', [t['name'] for t in bridge.tools()])

    def test_discovery_is_not_repeated_on_each_call_and_cannot_edit_permissions(self):
        tools = {t['name']: t['inputSchema'] for t in self.bridge.tools()}
        self.assertEqual(tools['autotest_status']['required'], ['checkId'])
        self.assertEqual(tools['autotest_status']['properties']['waitMs']['default'], 0)
        self.assertEqual(tools['autotest_guide']['required'], [])
        tools['autotest_guide']['properties']['section']['enum'].append('secrets')
        with self.assertRaises(BusError):
            self.bridge.call('autotest_guide', {'section': 'secrets'})
        with patch.object(self.bridge, 'tools', side_effect=AssertionError('rebuilt schemas')):
            self.bridge.initialized = True
            request = dict(jsonrpc='2.0', id=1, method='tools/call',
                           params=dict(name='autotest_guide', arguments={'section': 'platform'}))
            self.assertNotIn('error', self.bridge.handle(request))
            self.read.assert_called_once_with('guide', '--json', '--edition', 'se', '--section', 'platform')
            request['params']['name'] = 'autotest_finish'
            self.assertEqual(self.bridge.handle(request)['error']['code'], -32602)

    def test_wait_does_not_dispatch_or_delay_an_unstarted_check(self):
        key = self.prepare()
        with (patch.object(api.subprocess, 'Popen', side_effect=AssertionError('launch')),
              patch.object(self.host._lock, 'wait', side_effect=AssertionError('unstarted wait'))):
            immediate = self.host.status(key)
            for value in (0, 1, 5000):
                self.assertEqual(self.bridge.call('autotest_status', {'checkId': key, 'waitMs': value}), immediate)
            for invalid in (-1, True, 0.5, '3', None, 5001):
                with self.subTest(invalid=invalid), self.assertRaises(BusError):
                    self.bridge.call('autotest_status', {'checkId': key, 'waitMs': invalid})
                with self.assertRaises(ValueError):
                    self.host.status(key, waitMs=invalid)

    def test_spurious_wakeup_keeps_original_budget_and_returns_pending(self):
        key = self.prepare()
        self.host.process = Mock()
        with (patch.object(api.time, 'monotonic', side_effect=[1, 1, 1.125, 1.5]),
              patch.object(self.host._lock, 'wait', return_value=True) as wait):
            reply = self.bridge.call('autotest_status', {'checkId': key, 'waitMs': 500})
        self.assertEqual([c.args[0] for c in wait.call_args_list], [.5, .375])
        self.assertEqual(reply, dict(checkId=key, terminal=False, started=True, interactive=False))
        self.assertIsNone(self.host.terminal)

    def test_wait_releases_lock_until_collector_confirms_the_same_job(self):
        key = self.prepare()
        host = self.host
        host.before = set()
        host.process = Mock(returncode=0)
        host.process.communicate.return_value = json.dumps(self.terminal()).encode(), b''
        started = threading.Event()
        actual_wait = host._lock.wait

        def observed_wait(timeout):
            started.set()
            return actual_wait(timeout)

        def collect():
            if started.wait(2):
                host._collect()

        worker = threading.Thread(target=collect)
        worker.start()
        with patch.object(host._lock, 'wait', side_effect=observed_wait) as wait:
            result = self.bridge.call('autotest_status', {'checkId': key, 'waitMs': 3000})
        worker.join(2)
        self.assertFalse(worker.is_alive())
        wait.assert_called_once()
        self.assertTrue(result['terminal'])
        result['evidence']['counts']['passed'] = 99
        self.assertEqual(host.status(key)['evidence']['counts'], {'passed': 1})

    def test_agent_wait_returns_on_readiness_and_never_switches_jobs(self):
        self.host = api.Agent(**self.args, mode='agent')
        key = self.prepare()
        self.host.process = Mock()
        state = dict(id='20261229-115733-02cafe', phase='interactive-session', interactiveSession={'ready': True})
        with patch.object(self.host, '_live', side_effect=[None, state]), patch.object(
                self.host._lock, 'wait', return_value=False) as wait:
            self.assertTrue(self.host.status(key, waitMs=5000)['interactive'])
            wait.assert_called_once_with(.25)
        with patch.object(self.host, '_live', return_value=None), patch.object(
                self.host._lock, 'wait', side_effect=lambda _: setattr(self.host, 'job', 'new')):
            with self.assertRaisesRegex(ValueError, 'current checkId'):
                self.host.status(key, waitMs=5000)

    def test_agent_does_not_bind_actions_to_an_unconnected_vr_attempt(self):
        self.host = api.Agent(**dict(self.args, mode='agent', edition='vr'))
        key = self.prepare()
        self.host.process = Mock()
        self.host.process.poll.return_value = None
        self.host.identity = {'pid': 12, 'birth': 22}
        self.host.before = set()
        def run(name, done, **extra):
            path = self.host.run_root / name
            path.mkdir(parents=True, exist_ok=True)
            state = dict(id=name, done=done, runner=self.host.identity, configuration={'runtime': str(self.base)},
                         dispatchInputs=run_inputs.recorded(self.pins, self.pins), **extra)
            (path/'state.json').write_text(json.dumps(state))
            return path
        first = '20261229-115733-02cafe'
        second = '20261229-120617-02cafe'
        run(first, False, phase='wait-devbench')
        self.assertEqual(self.host.status(key)['runId'], first)
        self.assertIsNone(self.host.directory)
        run(first, True)
        live = run(second, False, phase='interactive-session', port=123, interactiveSession={'ready': True})
        self.assertEqual(self.host._hold(key), live)
        run(second, True)
        run('20261229-120817-02cafe', False, phase='interactive-session', interactiveSession={'ready': True})
        self.assertFalse(self.host.status(key)['interactive'])

    def test_bad_pins_or_profile_never_launch(self):
        with self.assertRaises(ValueError):
            api.Agent(work=self.base, profile='../Other')
        del self.pins['executorSourceSha256']
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertIsNone(self.host.job)

    def test_notifications_null_ids_and_metadata(self):
        call = dict(jsonrpc='2.0', method='tools/call', params=dict(name='autotest_start',
                    arguments={'checkId':'unchecked'}))
        init = dict(jsonrpc='2.0', method='initialize', id=1, params=dict(
            clientInfo={}, capabilities={}, protocolVersion='2024-11-05'))
        rows = [init, call, dict(call, id=None), dict(call, id=2, method='tools/list', params={'_meta':{}})]
        output = io.StringIO()
        with patch.object(self.host, 'start') as dispatch:
            serve_bridge(self.bridge, io.StringIO(''.join(json.dumps(r)+'\n' for r in rows)), output)
            dispatch.assert_not_called()
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(len(replies), 3)
        self.assertEqual(replies[1]['error']['code'], -32600)
        self.assertEqual(len(replies[2]['result']['tools']), 5)
