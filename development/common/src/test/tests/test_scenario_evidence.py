import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from skyrim_autotest import run_outcomes, runner, scenarios, semantic_companion
from skyrim_autotest.restart_budget import digest, step_identity


class ScenarioEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.session = self.make_session('first')
        self.step = {
            'name': 'Read player evidence',
            'tool': 'inspect',
            'args': {'kind': 'scene'},
            'assert': [{'path': 'value', 'type': 'integer'}],
        }

    def make_session(self, name):
        directory = self.root / name
        directory.mkdir()
        return runner.Session(directory, {'id': 'evidence-run', 'game': {'pid': 42}, 'port': 1909, 'checks': []})

    def execute(self, *responses):
        traffic = [row for response in responses for row in ({'pid': 42}, response)]
        with patch.object(runner.transport, 'request', side_effect=traffic), patch.object(runner.native, 'alive', return_value=True):
            scenarios.execute(self.session, {'schemaVersion': 1, 'steps': [self.step]})

    def receipts(self):
        return [runner.read_json(path) for path in self.session.dir.glob('scenario-step-*.receipt.json')]

    def execute_poll(self, *responses):
        remaining_responses = iter(responses)
        now = 10_000_000_000

        def advance(nanoseconds):
            nonlocal now
            now += nanoseconds

        def transport(port, route, args=None, **options):
            if route == 'api/health':
                return {'pid': 42}
            advance(50_000_000)
            return next(remaining_responses)

        with (patch.object(runner.transport, 'request', side_effect=transport),
              patch.object(runner.native, 'alive', return_value=True),
              patch.object(time, 'monotonic', side_effect=lambda: now / 1_000_000_000),
              patch.object(time, 'monotonic_ns', side_effect=lambda: now),
              patch.object(time, 'sleep', side_effect=lambda seconds: advance(round(seconds * 1_000_000_000)))):
            scenarios.execute(self.session, {'schemaVersion': 1, 'steps': [self.step]})

    def assert_poll_summary(self, count, first, last):
        summary = {'successfulObservations': count,
                   'firstObservationElapsedNs': first, 'lastObservationElapsedNs': last}
        receipt, = self.receipts()
        self.assertEqual(receipt['pollSummary'], summary)
        self.assertEqual(self.session.state['checks'][0]['pollSummary'], summary)
        return receipt

    def journal(self, session):
        return [json.loads(line) for line in (session.dir / 'steps.jsonl').read_text(encoding='utf-8').splitlines()]

    def test_success_receipt_binds_original_response_and_entire_step(self):
        reply = {'value': 4, 'cell': 'Тест'}
        self.execute(reply)

        legacy = self.session.dir / 'step-000.json'
        self.assertEqual(runner.read_json(legacy), reply)
        self.assertEqual(list(self.session.dir.glob('step-*.json')), [legacy])
        receipt, = self.receipts()
        self.assertEqual(receipt['contract'], 'scenario-step-receipt/1')
        self.assertEqual(receipt['runId'], 'evidence-run')
        self.assertEqual(receipt['step'], step_identity('steps', 0, self.step))
        self.assertEqual(receipt['stepSha256'], digest(self.step))
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(receipt['requestAttempts'], 1)
        self.assertEqual(receipt['response'], {'file': legacy.name, 'sha256': runner.sha(legacy)})
        self.assertNotIn('pollSummary', receipt)
        self.assertNotIn('pollSummary', self.session.state['checks'][0])

    def test_mobility_followups_execute_only_after_success_with_post_step_identity(self):
        from skyrim_autotest import mobility_probe

        scenario = {'schemaVersion': 1, 'kind': 'vr-mobility-probe', 'cell': 'RealmLorkhan',
                    'postSteps': [self.step]}
        scenarios.validate(scenario)
        with self.assertRaisesRegex(ValueError, 'Each step needs'):
            scenarios.validate(dict(scenario, postSteps=[{}]))
        with (patch.object(mobility_probe, 'execute', side_effect=AssertionError('Physical check failed')),
              patch.object(runner.transport, 'request') as request):
            with self.assertRaisesRegex(AssertionError, 'Physical check failed'):
                scenarios.execute(self.session, scenario)
            request.assert_not_called()
        self.assertFalse(self.receipts())

        with (patch.object(mobility_probe, 'execute') as probe,
              patch.object(runner.transport, 'request', side_effect=[{'pid': 42}, {'value': 4}]),
              patch.object(runner.native, 'alive', return_value=True)):
            scenarios.execute(self.session, scenario)
        probe.assert_called_once_with(self.session, scenario)
        receipt, = self.receipts()
        self.assertEqual(receipt['step'], step_identity('postSteps', 0, self.step))
        self.assertEqual(receipt['status'], 'passed')
        self.assertFalse(self.session.state['postStepsActive'])

    def test_failed_assertion_retains_a_raw_reply_without_legacy_success_artifact(self):
        self.step['assert'] = [{'path': 'value', 'equals': 5}]
        failing_reply = {'value': 4, 'cell': 'Тест'}
        with self.assertRaisesRegex(AssertionError, 'Assertion failed: Read player evidence'):
            self.execute(failing_reply)

        self.assertFalse((self.session.dir / 'step-000.json').exists())
        receipt, = self.receipts()
        self.assertEqual(receipt['status'], 'failed')
        self.assertEqual(receipt['requestAttempts'], 1)
        self.assertEqual(receipt['lastReply']['result'], failing_reply)
        self.assertEqual(receipt['lastReply']['requestAttempt'], 1)
        self.assertEqual(receipt['failure'], {
            'kind': 'assertion_failed',
            'assertionPath': 'value',
            'diagnostic': 'Returned-state assertion failed',
            'exceptionType': 'AssertionError',
            'reason': 'Assertion failed: Read player evidence',
        })

    def test_reentering_same_slot_preserves_original_response_and_receipt(self):
        self.execute({'value': 1})
        first, = self.receipts()
        original = self.session.dir / first['response']['file']
        original_bytes = original.read_bytes()
        self.execute({'value': 2})

        first_after, later = sorted(self.receipts(), key=lambda row: row['startedMonotonicNs'])
        self.assertEqual(first, first_after)
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertNotEqual(later['receiptId'], first['receiptId'])
        self.assertEqual(later['stepSha256'], first['stepSha256'])
        alternate = self.session.dir / later['response']['file']
        self.assertNotEqual(alternate, original)
        self.assertEqual(runner.read_json(alternate), {'value': 2})
        self.assertEqual(later['response']['sha256'], runner.sha(alternate))

    def test_poll_attempt_context_is_session_local_and_cleared_after_step(self):
        self.step['poll'] = True
        self.step['assert'] = [{'path': 'value', 'equals': 2}]
        other = self.make_session('other')
        replies = iter([{'value': 1}, {'value': 2}])

        def transport(port, route, args=None, **options):
            if route == 'api/health':
                return {'pid': 42}
            other.log('parallel-session')
            return next(replies)

        with (patch.object(runner.transport, 'request', side_effect=transport),
              patch.object(runner.native, 'alive', return_value=True),
              patch.object(scenarios.time, 'sleep')):
            scenarios.execute(self.session, {'schemaVersion': 1, 'steps': [self.step]})
        self.session.log('after-step')

        receipt, = self.receipts()
        self.assertEqual(receipt['requestAttempts'], 2)
        rows = self.journal(self.session)
        contexts = [row['scenarioStep'] for row in rows if row['kind'] == 'tool']
        self.assertEqual(contexts, [
            {'receiptId': receipt['receiptId'], 'section': 'steps', 'index': 0, 'requestAttempt': attempt}
            for attempt in (1, 2)
        ])
        self.assertNotIn('scenarioStep', rows[-1])
        self.assertTrue(all('scenarioStep' not in row for row in self.journal(other)))

    def test_accepted_polls_retain_offsets_apart_from_the_original_reply(self):
        self.step.update(poll=True, timeout=5, **{'assert': [{'path': 'value', 'equals': 2}]})
        reply = {'value': 2}
        self.execute_poll({'value': 1}, reply)

        receipt = self.assert_poll_summary(2, 50_000_000, 1_100_000_000)
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(runner.read_json(self.session.dir / 'step-000.json'), reply)

    def guarded_poll(self, envelopes, replies, pid=42):
        game = {'pid': 42, 'birth': 1234}
        self.session.state.update(game=game, ownedWorldGeneration=1, gameplayBootstrap={'completed': True},
                                  initialWorldTransition={'completed': True, 'afterGame': game,
                                                          'worldGeneration': 1, 'cursor': 73})
        self.step.update(guardWorld=True, poll=True, timeout=5, **{'assert': [{'path': 'value', 'equals': 2}]})
        scenario = {'schemaVersion': 1, 'steps': [self.step]}
        scenarios.validate(scenario)
        def transport(port, route, args=None, **options):
            self.assertGreater(options['timeout'], 0)
            if route == 'api/health':
                return {'pid': pid}
            if route.startswith('api/events?since='):
                return envelopes.pop(0)
            self.assertEqual(route, 'api/tool/inspect')
            return replies.pop(0)
        with (patch.object(runner.transport, 'request', side_effect=transport),
              patch.object(runner.native, 'alive', return_value=True),
              patch.object(scenarios.time, 'sleep')):
            scenarios.execute(self.session, scenario)

    def test_guarded_poll_advances_more_than_one_native_ring(self):
        cursor = 73
        batches = []
        for count in (20, 240, 240, 166):
            head = cursor + count
            batches.append({'headSeq': head, 'events': [
                {'seq': seq, 'topic': 'menu', 'data': {'name': 'WSActivateRollover'}}
                for seq in range(cursor + 1, head + 1)]})
            cursor = head
        replies = [{'value': 1}, {'value': 2}]
        self.guarded_poll(batches, replies)
        self.assertEqual(batches, [])
        self.assertEqual(replies, [])
        self.assertEqual(self.session.state['initialWorldTransition']['cursor'], 739)
        raw = [row for row in self.journal(self.session) if row['kind'] == 'owned-save-lifecycle-envelope']
        self.assertEqual([row['cursorRequested'] for row in raw], [73, 93, 333, 573])
        self.assertEqual([row['scenarioStep']['requestAttempt'] for row in raw], [1, 1, 2, 2])
        receipt, = self.receipts()
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(receipt['pollSummary']['successfulObservations'], 2)

    def test_guarded_poll_refuses_gap_reset_transition_and_foreign_game(self):
        initial = {'headSeq': 73, 'events': []}
        for reason, envelopes, pid, dispatched in [
            ('gap', [{'headSeq': 484, 'events': [{'seq': 484, 'topic': 'menu'}]}], 42, False),
            ('reset', [{'headSeq': 72, 'events': []}], 42, False),
            ('load', [initial, {'headSeq': 74, 'events': [
                {'seq': 74, 'topic': 'lifecycle', 'data': {'event': 'postLoadGame'}}]}], 42, True),
            ('foreign', [], 7, False),
        ]:
            with self.subTest(reason=reason):
                self.session = self.make_session(reason)
                replies = [{'value': 2}]
                with self.assertRaisesRegex(ValueError, ': world'):
                    self.guarded_poll(envelopes, replies, pid)
                self.assertEqual(replies, [] if dispatched else [{'value': 2}])
                receipt, = self.receipts()
                self.assertEqual(receipt['failure']['kind'], 'evidence_unavailable')
                self.assertEqual(receipt['pollSummary']['successfulObservations'], 0)
                self.assertEqual(receipt['status'], 'failed')
                if reason != 'foreign':
                    self.assertTrue(self.session.state['initialWorldTransition']['worldInvalidated'])

    def test_world_guard_requires_a_read_only_poll(self):
        scenario = {'schemaVersion': 1, 'steps': [self.step]}
        self.step['guardWorld'] = True
        with self.assertRaisesRegex(ValueError, 'guardWorld requires'):
            scenarios.validate(scenario)
        self.step.update(poll=True, tool='console')
        with self.assertRaisesRegex(ValueError, 'Polling is limited'):
            scenarios.validate(scenario)

    def test_available_snapshot_with_unobserved_domain_is_inconclusive(self):
        prerequisite = {'path': 'observability.renderedPixelsVerified', 'equals': True}
        self.step.update(requireEvidence=[prerequisite], **{'assert': [{'path': 'value', 'equals': 1}]})
        for available in (False, True):
            with self.subTest(available=available):
                self.session = self.make_session(f'domain-{available}')
                run_outcomes.start(self.session, 'scenario')
                # A successfully collected reply can leave one domain unobserved.
                reply = {'ok': True, 'available': True, 'value': 0,
                         'observability': {'renderedPixelsVerified': available}}
                with self.assertRaises(AssertionError) as error:
                    self.execute(reply)
                run_outcomes.fail(self.session, error.exception, 'failed')
                outcome = run_outcomes.project(self.session.state, None, None, False)
                receipt, = self.receipts()
                self.assertEqual(receipt['lastReply']['result'], reply)
                self.assertEqual(outcome['subject']['verdict'], 'failed' if available else 'inconclusive')
                failure = outcome['stages'][0]['failure']
                self.assertEqual(failure['kind'], 'assertion_failed' if available else 'evidence_unavailable')
                self.assertEqual(failure['assertionPath'], 'value' if available else prerequisite['path'])

    def test_poll_cannot_accept_a_matching_value_from_an_unavailable_domain(self):
        self.step.update(poll=True, timeout=5, requireEvidence=[{'path': 'available', 'equals': True}])
        scenarios.validate({'schemaVersion': 1, 'steps': [self.step]})
        reply = {'available': True, 'value': 4}
        self.execute_poll({'available': False, 'value': 4}, reply)

        receipt = self.assert_poll_summary(2, 50_000_000, 1_100_000_000)
        self.assertEqual(receipt['status'], 'passed')
        self.assertEqual(runner.read_json(self.session.dir / 'step-000.json'), reply)

    def test_poll_deadline_preserves_an_unfulfilled_evidence_prerequisite(self):
        self.step.update(poll=True, timeout=.1, requireEvidence=[{'path': 'available', 'equals': True}])
        reply = {'available': False, 'value': 4}
        with self.assertRaisesRegex(TimeoutError, 'Step deadline exceeded'):
            self.execute_poll(reply)

        receipt = self.assert_poll_summary(1, 50_000_000, 50_000_000)
        self.assertEqual(receipt['failure']['kind'], 'evidence_unavailable')
        self.assertEqual(receipt['failure']['assertionPath'], 'available')
        self.assertEqual(receipt['lastReply']['result'], reply)

    def test_evidence_prerequisites_are_bounded_and_do_not_count_as_assertions(self):
        prerequisite = {'path': 'available', 'equals': True}
        for rules in ([], None, [prerequisite] * 17, [{'path': 'available', 'chosen': True}],
                      [{**prerequisite, 'max': 1}], [{**prerequisite, 'comment': 'ignored'}],
                      [{**prerequisite, 'path': 'a' * 257}]):
            with self.subTest(rules=rules):
                step = dict(self.step, requireEvidence=rules)
                with self.assertRaises(ValueError):
                    scenarios.validate({'schemaVersion': 1, 'steps': [step]})
        observation = {**self.step, 'observe': True, 'assert': [], 'requireEvidence': [prerequisite]}
        with self.assertRaisesRegex(ValueError, 'Observation-only'):
            scenarios.validate({'schemaVersion': 1, 'steps': [observation]})

    def test_contains_uses_json_equality_in_both_interpreters(self):
        cases = [
            ([True], 1, False),
            ([0], False, False),
            ([{'values': [False]}], {'values': [0]}, False),
            ([{'values': [1]}], {'values': [1.0]}, True),
            ([False, True], True, True),
            ('surface readback', 'face', True),
            ({'surface': False}, 'surface', True),
            ({'surface': False}, 'face', False),
        ]
        for actual, expected, passed in cases:
            with self.subTest(actual=actual, expected=expected):
                for interpreter in (scenarios, semantic_companion):
                    self.assertIs(interpreter.check(actual, {'contains': expected}), passed)

    def test_poll_rejects_non_boolean_flags_before_execution(self):
        scenario = {'schemaVersion': 1, 'steps': [self.step]}
        scenarios.validate(scenario)
        for flag in (True, False):
            self.step['poll'] = flag
            scenarios.validate(scenario)
        for bad in (0, 1, 0.0, 'false', 'true', None, [], {}):
            with self.subTest(flag=bad), self.assertRaisesRegex(ValueError, 'poll'):
                self.step['poll'] = bad
                scenarios.validate(scenario)

    def test_poll_skips_numerical_alias_of_required_boolean(self):
        self.step.update(poll=True, timeout=5, requireEvidence=[{'path': 'flags', 'contains': True}])
        self.execute_poll({'flags': [1], 'value': 2}, {'flags': [True], 'value': 3})
        self.assert_poll_summary(2, 50_000_000, 1_100_000_000)
        self.assertEqual(runner.read_json(self.session.dir / 'step-000.json')['value'], 3)

    def test_empty_subject_readbacks_count_as_observations_at_assertion_timeout(self):
        self.step.update({
            'poll': True, 'timeout': 21, 'tool': 'papyrus',
            'args': {'action': 'call', 'script': 'ExampleNative',
                     'function': 'ReadParts', 'args': [{'form': '0xFF000D03'}]},
            'assert': [{'path': 'returned', 'contains': 'surface'}],
        })
        doc = {'schemaVersion': 1, 'script': 'ExampleNative', 'editions': ['vr'], 'reads': {'ReadParts': 'string[]'}}
        config = {'subject_reads': {'document': doc, 'sha256': digest(doc), 'actors': ['0xFF000D03']}}
        self.session.state['configuration'] = config
        scenarios.validate({'schemaVersion': 1, 'steps': [self.step]}, config)
        reply = {'called': True, 'returned': [], 'returnedType': 'string[]'}
        with self.assertRaisesRegex(TimeoutError, 'Step deadline exceeded'):
            self.execute_poll(*[reply] * 20)

        receipt = self.assert_poll_summary(20, 50_000_000, 20_000_000_000)
        self.assertEqual(receipt['failure']['kind'], 'assertion_timeout')
        self.assertEqual(receipt['lastReply']['result'], reply)
        self.assertEqual(receipt['requestAttempts'], 20)
        self.assertFalse((self.session.dir / 'step-000.json').exists())

    def test_registered_actor_read_is_required_at_every_boundary(self):
        from skyrim_autotest.qualification_steps import read_step_receipt

        doc = {'schemaVersion': 1, 'script': 'ExampleNative', 'editions': ['vr'], 'reads': {'Score': 'int'}}
        config = {'subject_reads': {'document': doc, 'sha256': digest(doc), 'actors': ['0x14']}}
        self.step.update(poll=True, tool='papyrus',
                         args={'action': 'call', 'script': 'ExampleNative',
                               'function': 'Score', 'args': [{'form': '0x14'}]},
                         **{'assert': [{'path': 'called', 'equals': True}]})
        scenario = {'schemaVersion': 1, 'steps': [self.step]}
        post = {'schemaVersion': 1, 'kind': 'vr-hand-probe', 'cell': 'QASmoke', 'postSteps': [self.step]}
        for sample in (scenario, post):
            scenarios.validate(sample, config)
            with self.assertRaisesRegex(ValueError, 'read-only'):
                scenarios.validate(dict(sample, **config))
        with patch.object(self.session, 'tool') as dispatch, self.assertRaisesRegex(ValueError, 'registered'):
            scenarios.execute(self.session, scenario)
        dispatch.assert_not_called()
        self.session = self.make_session('authorized')
        self.session.state['configuration'] = config
        reply = {'called': True, 'returnedType': 'Int', 'returned': 1}
        self.execute_poll(reply)
        path, = self.session.dir.glob('scenario-step-*.receipt.json')
        args = (self.session.dir, path, 'steps', 0, self.step, self.session.state['id'])
        self.assertEqual(read_step_receipt(*args, configuration=config)['raw'], reply)
        with self.assertRaisesRegex(ValueError, 'subject_reads'):
            read_step_receipt(*args)
        self.session = self.make_session('bad-return')
        self.session.state['configuration'] = config
        with self.assertRaisesRegex(ValueError, 'Registered Papyrus'):
            self.execute_poll(dict(reply, returned=True))
        self.assertEqual(self.session.state['scenarioStepFailure']['kind'], 'evidence_unavailable')

    def use_stock_papyrus_poll(self, script, function, form, assertion):
        self.step.update(tool='papyrus', poll=True, guardWorld=True, timeout=3,
                         args={'action': 'call', 'script': script, 'function': function,
                               'args': [], 'self': {'form': form}, 'timeoutMs': 1000})
        self.step['assert'] = [assertion]
        return {'schemaVersion': 1, 'steps': [self.step]}

    def test_stock_race_poll_keeps_advisory_menu_and_waits_for_the_typed_race(self):
        scenario = self.use_stock_papyrus_poll('Actor', 'GetRace', '0x00000014',
                                              {'path': 'returned.formId', 'equals': '0x00013746'})
        scenarios.validate(scenario)
        blocked = [{'name': 'Tutorial Menu'}]
        wolf = {'called': True, 'returnedType': 'Race', 'returned': {'formId': '0x000CDD84'}, 'blockedBy': blocked}
        human = {**wolf, 'returned': {'formId': '0x00013746'}}
        with patch.object(scenarios, '_poll_checkpoint', return_value={'cursor': 1}) as guard:
            self.execute_poll(wolf, human)
        self.assertEqual(guard.call_count, 4)
        self.assertEqual(self.assert_poll_summary(2, 50_000_000, 1_100_000_000)['status'], 'passed')
        self.assertEqual(runner.read_json(self.session.dir / 'step-000.json'), human)

    def test_stock_global_poll_rejects_matching_values_without_a_typed_call_receipt(self):
        scenario = self.use_stock_papyrus_poll('GlobalVariable', 'GetValue', '0x0002BA19',
                                              {'path': 'returned', 'equals': 0})
        scenarios.validate(scenario)
        for i, bad in enumerate(({'called': False, 'returnedType': 'float', 'returned': 0},
                                 {'called': True, 'returnedType': 'int', 'returned': 0},
                                 {'called': True, 'returnedType': 'float', 'returned': False})):
            with self.subTest(bad=bad):
                self.session = self.make_session(f'global-{i}')
                with (patch.object(scenarios, '_poll_checkpoint', return_value={'cursor': 1}),
                      self.assertRaisesRegex(ValueError, 'Stock Papyrus')):
                    self.execute_poll(bad)
                receipt = self.assert_poll_summary(0, None, None)
                self.assertEqual(receipt['failure']['kind'], 'evidence_unavailable')
                self.assertEqual(receipt['requestAttempts'], 1)
                self.assertEqual(receipt['lastReply']['result'], bad)

    def test_stock_papyrus_poll_requires_a_guard_and_a_literal_member_target(self):
        scenario = self.use_stock_papyrus_poll('Actor', 'GetRace', '0x14',
                                              {'path': 'returned.formId', 'type': 'string'})
        scenarios.validate(scenario)
        original = self.step['args']
        for change in ({'function': 'SetRace'}, {'args': [1]}, {'self': {'form': '14'}},
                       {'self': {'form': '0x0'}}, {'self': {'form': '0x14', 'ref': '0x15'}}):
            with self.subTest(change=change):
                self.step['args'] = {**original, **change}
                with self.assertRaisesRegex(ValueError, 'Polling is limited'):
                    scenarios.validate(scenario)
        self.step['args'] = original
        self.step['guardWorld'] = False
        with self.assertRaisesRegex(ValueError, 'Polling is limited'):
            scenarios.validate(scenario)

    def test_poll_tool_error_is_retained_without_counting_as_an_observation(self):
        self.step.update(poll=True, timeout=5, **{'assert': [{'path': 'value', 'equals': 2}]})
        response_error = {'isError': True, 'message': 'No transport evidence'}
        with self.assertRaises(runner.ToolError):
            self.execute_poll({'value': 1}, response_error)

        receipt = self.assert_poll_summary(1, 50_000_000, 50_000_000)
        self.assertEqual(receipt['failure']['kind'], 'tool_execution_failed')
        self.assertEqual(receipt['lastReply']['result'], response_error)
        self.assertEqual(receipt['requestAttempts'], 2)

    def test_poll_transport_success_does_not_make_a_missing_field_available(self):
        self.step.update(poll=True, timeout=0.1)
        with self.assertRaisesRegex(TimeoutError, 'Step deadline exceeded'):
            self.execute_poll({})

        receipt = self.assert_poll_summary(1, 50_000_000, 50_000_000)
        self.assertEqual(receipt['failure']['kind'], 'evidence_unavailable')
        self.assertEqual(receipt['failure']['assertionPath'], 'value')

    def test_late_reply_is_retained_without_counting_as_an_observation(self):
        self.step.update(poll=True, timeout=0.01)
        reply = {'value': 2}
        with self.assertRaisesRegex(TimeoutError, 'Step response arrived after deadline'):
            self.execute_poll(reply)

        receipt = self.assert_poll_summary(0, None, None)
        self.assertEqual(receipt['failure']['kind'], 'deadline_exceeded')
        self.assertEqual(receipt['lastReply']['result'], reply)
        self.assertEqual(receipt['requestAttempts'], 1)
