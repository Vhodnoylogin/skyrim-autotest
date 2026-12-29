"""Offline tool protocol, pinning, single dispatch and terminal verification."""
import io
import json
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
            return dict(configuration=str(path), profile='Test agent', edition='se', mode=self.host.mode)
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
