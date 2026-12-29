"""Bridge Research client checks. All responses are fixtures, with no live MO2."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skyrim_autotest import cli, research


class ResearchClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.target = dict(port=12345, token='research-local-secret', edition='vr', profiles_path=self.home)
        self.caps = dict(available=True, modes=['compatibility'], manifestSha256='a'*64)
        self.session = dict(instanceId='inst', serverBootId='boot', profilesPath=str(self.home),
                            capabilities={'research': self.caps})
        self.ping = dict(ok=True, busyKnown=True, busy=None, profile='Active', game='SkyrimVR')
        self.job = dict(id='b'*32, timeoutSec=1800, instanceId='inst', serverBootId='boot', activeProfile='Active',
                        manifestSha256='a'*64, mode='compatibility', profile=None, state='running', terminal=False)
        self.row = dict(profile='Saved Ω', counts={'error': 1}, observed={}, generators={},
                        findings=[dict(level='error', rule='active_file_missing', subject='Example.esp')])
        self.result = dict(schema=research.SCHEMA, source='saved', game='Skyrim VR', readComplete=True,
                           liveVerified=False, profiles=[self.row], recommendations={}, projectionIssues=[])
        self.summary = dict(schema=research.SCHEMA, readComplete=True, counts=dict(profiles=1, projectionIssues=0),
                            profiles=[dict(profile=self.row['profile'], counts={'error': 1})])
        self.done = dict(state='done', terminal=True, complete=True)
        self.route = '/research/status?id=' + self.job['id']
        self.poll = self.route + '&select=summary'
        self.calls = []
        stub = patch.object(research.Client, '_request', side_effect=self.request)
        self.fake = stub.start()
        self.addCleanup(stub.stop)

    def request(self, route, body=None):
        self.calls.append((route, body))
        return deepcopy({'/session?include=ping': self.session, '/ping': self.ping, '/research/start': self.job,
                         self.poll: dict(self.job, **self.done, summary=self.summary),
                         self.route: dict(self.job, **self.done, result=self.result),
                         '/research/cancel': dict(self.job, state='cancelling')}[route])

    def test_full_report_retains_errors_and_guards_the_active_profile(self):
        self.job['profile'] = 'Saved Ω'
        report = research.compatibility(**self.target, profile='Saved Ω', saved_id='c'*32,
                                        expected_profile='Active', expected_instance='inst', expected_boot_id='boot')
        self.assertEqual(report, self.result)
        self.assertEqual([p for p, _ in self.calls],
                         ['/session?include=ping', '/ping', '/research/start', self.poll, self.route, '/session?include=ping', '/ping'])
        self.assertEqual(self.calls[2][1], dict(mode='compatibility', expectedInstance='inst',
                                              expectedProfile='Active', expectedServerBootId='boot',
                                              profile='Saved Ω', savedId='c'*32))

    def test_session_ping_reads_active_profile_at_both_boundaries(self):
        self.session['capabilities']['sessionPing'] = True
        self.session['ping'] = self.ping
        self.assertEqual(research.compatibility(**self.target), self.result)
        self.assertEqual([p for p, _ in self.calls],
                         ['/session?include=ping', '/research/start', self.poll, self.route, '/session?include=ping'])

    def test_missing_promised_ping_or_busy_member_never_tries_another_probe(self):
        self.session['capabilities']['sessionPing'] = True
        for value in (None, [], dict(self.ping, busyKnown=False), dict(self.ping, ok=False),
                      {k: v for k, v in self.ping.items() if k != 'busy'}):
            self.session['ping'] = value
            with self.subTest(ping=value), self.assertRaises(research.ResearchError):
                research.compatibility(**self.target)
        self.assertEqual([p for p, _ in self.calls], ['/session?include=ping'] * 5)

    def test_defaults_are_all_profiles_and_no_reused_export(self):
        self.ping['game'], self.target['edition'], self.result['game'] = 'SkyrimSE', 'se', 'Skyrim Special Edition'
        self.assertEqual(research.compatibility(**self.target), self.result)
        self.assertNotIn('profile', self.calls[2][1])
        self.assertNotIn('savedId', self.calls[2][1])

    def test_incomplete_read_retained(self):
        self.done['complete'] = self.result['readComplete'] = self.summary['readComplete'] = False
        self.assertEqual(research.compatibility(**self.target), self.result)

    def test_no_job_on_unavailable_busy_unknown_or_wrong_instance(self):
        for d, key, bad in [(self.caps, 'available', False), (self.caps, 'modes', ['saved']),
                            (self.ping, 'ok', False), (self.ping, 'game', 'SkyrimSE'),
                            (self.ping, 'busyKnown', False), (self.ping, 'busy', {}),
                            (self.session, 'profilesPath', str(self.home.parent)),
                            (self.caps, 'manifestSha256', '')]:
            with self.subTest(key=key), patch.dict(d, {key: bad}), self.assertRaises(research.ResearchError):
                research.compatibility(**self.target)
        for key in ('expected_instance', 'expected_boot_id', 'expected_profile', 'saved_id', 'profile'):
            with self.subTest(field=key), self.assertRaises(research.ResearchError):
                research.compatibility(**self.target, **{key: '../not-a-field'})
        self.assertTrue(all(p in ('/session?include=ping', '/ping') for p, _ in self.calls))

    def test_unknown_job_and_cross_session_cancel_refused(self):
        c = research.Client(**self.target)
        with self.assertRaises(research.ResearchError):
            c.cancel()
        c.start()
        for field in ('id', 'profile', 'mode', 'activeProfile', 'serverBootId', 'instanceId', 'manifestSha256'):
            with self.subTest(field=field), patch.dict(self.job, {field:'other'}), self.assertRaises(research.ResearchError):
                c.cancel()
        self.assertFalse(any(path == '/research/cancel' for path, _ in self.calls))

    def test_cancellation_is_only_for_own_running_job(self):
        c = research.Client(**self.target)
        c.start()
        self.fake.side_effect = [self.job, dict(self.job, state='cancelling'),
                                 dict(self.job, terminal=True, state='cancelled')]
        self.assertEqual(c.cancel()['state'], 'cancelling')
        self.assertEqual(self.fake.call_args.args, ('/research/cancel', {'id': self.job['id']}))
        with self.assertRaisesRegex(research.ResearchError, 'cancelled'):
            c.wait()

    def test_terminal_failures_do_not_become_empty_reports_or_retry(self):
        for state in ('timedOut', 'cancelled', 'failed'):
            self.fake.side_effect = [self.session, self.ping, self.job,
                                     dict(self.job, terminal=True, state=state, error=self.target['token'])]
            with self.assertRaisesRegex(research.ResearchError, state) as raised:
                research.compatibility(**self.target)
            self.assertNotIn(self.target['token'], str(raised.exception))

    def test_rejects_invalid_terminal_report_or_counts(self):
        for d, key, bad in [(self.done, 'complete', False), (self.done, 'terminal', False),
                            (self.result, 'readComplete', False), (self.result, 'liveVerified', True),
                            (self.result, 'game', 'Skyrim Special Edition'), (self.result, 'schema', '?'),
                            (self.result, 'source', 'live'), (self.summary, 'profiles', []),
                            (self.row, 'counts', {'error': True}), (self.row, 'findings', []),
                            (self.row, 'profile', 'Other'), (self.result, 'profiles', [self.row, self.row])]:
            with self.subTest(field=key), patch.dict(d, {key:bad}), self.assertRaises(research.ResearchError):
                research.compatibility(**self.target)

    def test_full_response_cannot_cross_boot_or_active_profile_change(self):
        c = research.Client(**self.target)
        c.start()
        with patch.dict(self.session, serverBootId='restart'), self.assertRaises(research.ResearchError):
            c.wait()
        with patch.dict(self.ping, profile='different'), self.assertRaises(research.ResearchError):
            c.wait()

    def test_running_is_polled_once_per_interval(self):
        with patch.object(research.time, 'sleep') as sleep:
            before = [self.session, self.ping, self.job, self.job]
            self.fake.side_effect = before + [dict(self.job, **self.done, summary=self.summary),
                                              dict(self.job, **self.done, result=self.result), self.session, self.ping]
            self.assertEqual(research.compatibility(**self.target), self.result)
            sleep.assert_called_once_with(1)

    def test_optional_command_leaves_game_runner_unbound_and_separates_gaps(self):
        (self.home/'access').write_text(self.target['token'], encoding='utf-8')
        cfg = self.home/'config.json'
        cfg.write_text(json.dumps(dict(schemaVersion=1, game_edition='vr', profiles='.',
                                       bridge_token='access', bridge_port=12345)), encoding='utf-8')
        for code, complete in [(1, True), (2, False), (0, True)]:
            self.done['complete'] = self.summary['readComplete'] = self.result['readComplete'] = complete
            if code == 0:
                self.row.update(findings=[], counts={})
                self.summary['profiles'][0]['counts'] = {}
            out = StringIO()
            with redirect_stdout(out), patch.object(cli, 'load', side_effect=AssertionError):
                self.assertEqual(cli.main(['--config',str(cfg),'compatibility']), code)
            self.assertEqual(json.loads(out.getvalue()), self.result)
            self.assertNotIn(self.target['token'], out.getvalue())


class TransportTests(unittest.TestCase):
    @patch.object(research.http.client, 'HTTPConnection')
    def test_loopback_and_header_only_with_no_redirect_or_body_leak(self, connect):
        secret = 'research-placeholder'
        request = connect.return_value.request
        response = connect.return_value.getresponse.return_value
        for status, data in [(403, secret.encode()), (302, secret.encode()), (200,b'{"k":1,"k":2}'),
                             (200,b'{"k":NaN}'), (200,b'{"k":1e400}'), (200, b'[]')]:
            response.status, response.read.return_value = status, data
            with self.assertRaises(research.ResearchError) as raised:
                research.Client(port=9999, token=secret, profiles_path=Path.cwd(), edition='vr')
            self.assertNotIn(secret, str(raised.exception))
            connect.assert_called_with('127.0.0.1', 9999, timeout=30)
            self.assertEqual(request.call_args.args[:3], ('GET','/session?include=ping',None))
            self.assertEqual(request.call_args.args[3]['X-Token'], secret)
        self.assertEqual(request.call_count, 6)
        self.assertEqual(connect.return_value.close.call_count, 6)
