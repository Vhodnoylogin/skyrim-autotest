"""Dynamic FormIDs must not survive world transitions or unobserved event gaps."""
import json
import tempfile
import time
import unittest
from unittest.mock import patch
from skyrim_autotest import platform, runner

class ReferenceEpochTests(unittest.TestCase):
    def setUp(self):
        live = patch.object(runner.native, 'alive', return_value=True)
        self.alive = live.start()
        self.addCleanup(live.stop)

    def session(self, directory, *, bound=True):
        game = {'pid': 45, 'birth': 500, 'path': r'C:\Synthetic\SkyrimVR.exe'}
        state = {'id': '20261123-121000-abc123', 'port': 1, 'game': game, 'ownedWorldGeneration': 1,
                 'gameplayBootstrap': {'completed': True},
                 'initialWorldTransition': {'completed': True, 'afterGame': dict(game), 'worldGeneration': 1, 'cursor': 10}}
        if bound:
            state.update(probeObject='0xFF001234', probeObjectLive=True, probeEventCursor=10,
                         probeReferenceBinding={'reference': '0xFF001234', 'game': dict(game), 'worldGeneration': 1,
                                                'transitionKey': 'initialWorldTransition', 'bindingId': 'a' * 32,
                                                'creationCursor': 10})
        return runner.Session(directory, state)

    def test_load_between_creation_and_binding_is_not_adopted_as_new_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.session(directory, bound=False)
            responses=[{'headSeq':10,'events':[]},
                       {'headSeq':11,'events':[{'seq':11,'topic':'lifecycle','data':{'event':'newGame'}}]}]
            with patch.object(runner.transport,'request',side_effect=responses) as request:
                cursor=session.prepare_probe_reference()
                with self.assertRaisesRegex(runner.Blocked,'world lifecycle'):
                    session.bind_probe_reference('0xFF001234',cursor)
                self.assertEqual([call.args[1] for call in request.call_args_list], ['api/events?since=10'] * 2)
            self.assertTrue(session.state['initialWorldTransition']['worldInvalidated'])
            self.assertFalse(session.state['probeObjectLive'])
            self.assertEqual(session.state['probeEventCursor'],10)
    def test_world_transition_invalidates_before_reference_can_be_reused(self):
        for field in ('event','type'):
            with self.subTest(field=field),tempfile.TemporaryDirectory() as directory:
                session=self.session(directory)
                response={'headSeq':11,'events':[{'seq':11,'topic':'lifecycle','data':{field:'preLoadGame'}}]}
                with patch.object(runner.transport,'request',return_value=response):
                    with self.assertRaisesRegex(runner.Blocked,'world lifecycle'):
                        session.validate_probe_reference()
                self.assertFalse(session.state['probeObjectLive'])
    def test_ring_gap_fails_closed_even_if_retained_events_show_no_load(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.session(directory)
            response={'headSeq':13,'events':[{'seq':13,'topic':'menu','data':{}}]}
            with patch.object(runner.transport,'request',return_value=response):
                with self.assertRaisesRegex(runner.Blocked,'event gap'):
                    session.validate_probe_reference()
            self.assertFalse(session.state['probeObjectLive'])
    def test_head_leading_batch_is_reconciled_without_skipping_unseen_load(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.session(directory)
            responses=[{'headSeq':11,'events':[]},{'headSeq':11,'events':[{'seq':11,'topic':'lifecycle','data':{'event':'postLoadGame'}}]}]
            with patch.object(runner.transport,'request',side_effect=responses) as request:
                with self.assertRaisesRegex(runner.Blocked,'world lifecycle'):
                    session.validate_probe_reference()
            self.assertEqual(request.call_count,2)
            self.assertTrue(all(call.args[1].endswith('since=10') for call in request.call_args_list))
            self.assertFalse(session.state['probeObjectLive'])
    def test_contiguous_events_and_racing_head_can_be_reconciled(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.session(directory)
            responses=[{'headSeq':12,'events':[{'seq':11,'topic':'menu','data':{}}]},{'headSeq':12,'events':[{'seq':12,'topic':'menu','data':{}}]}]
            with patch.object(runner.transport,'request',side_effect=responses) as request:
                session.validate_probe_reference()
            self.assertEqual(session.state['probeEventCursor'],12)
            self.assertEqual(session.state['initialWorldTransition']['cursor'],12)
            self.assertTrue(session.state['probeObjectLive'])
            self.assertTrue(request.call_args_list[-1].args[1].endswith('since=11'))
    def test_unseen_head_is_bounded_and_never_accepted_as_observed(self):
        with tempfile.TemporaryDirectory() as directory:
            session=self.session(directory)
            with patch.object(runner.transport,'request',return_value={'headSeq':12,'events':[]}) as request:
                with self.assertRaisesRegex(runner.Blocked,'Unseen lifecycle head'):
                    session.validate_probe_reference()
            self.assertEqual(request.call_count,3)
            self.assertEqual(session.state['probeEventCursor'],10)
            self.assertFalse(session.state['probeObjectLive'])

    def test_impossible_event_and_head_rollback_fail_without_fallback(self):
        for replies, reason in (
                ([{'headSeq': 10, 'events': [{'seq': 11, 'topic': 'menu'}]}], 'exceeds producer head'),
                ([{'headSeq': 15, 'events': [{'seq': 11, 'topic': 'menu'}]},
                  {'headSeq': 12, 'events': [{'seq': 12, 'topic': 'menu'}]}], 'stream reset')):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                session = self.session(directory)
                with patch.object(runner.transport, 'request', side_effect=replies), self.assertRaisesRegex(runner.Blocked, reason):
                    session.validate_probe_reference()
                self.assertEqual(session.state['initialWorldTransition']['cursor'], 10)
                self.assertFalse(session.state['probeObjectLive'])
                with patch.object(runner.transport, 'request') as request, self.assertRaisesRegex(ValueError, 'unavailable or invalidated'):
                    platform.Backend(session, time.monotonic() + 5).guard_world()
                request.assert_not_called()

    def test_cell_change_or_malformed_lifecycle_is_evidence_of_an_invalid_probe(self):
        for event, reason in (({'topic': 'scene.cellLoaded', 'data': {'cell': 'Other'}}, 'player cell transition'),
                              ({'topic': 'lifecycle', 'data': {}}, 'malformed lifecycle event')):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                session = self.session(directory)
                with patch.object(runner.transport, 'request', return_value={'headSeq': 11, 'events': [{'seq': 11, **event}]}), \
                     self.assertRaisesRegex(runner.Blocked, reason):
                    session.validate_probe_reference()
                self.assertTrue(session.state['initialWorldTransition']['worldInvalidated'])
                self.assertFalse(session.state['probeObjectLive'])

    def test_retirement_leaves_the_ordinary_guard_at_the_last_validated_cursor(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.session(directory)
            event = {'seq': 11, 'topic': 'menu', 'data': {'name': 'InventoryMenu', 'opening': False}}
            with patch.object(runner.transport, 'request', side_effect=[{'headSeq': 11, 'events': [event]}, {'headSeq': 11, 'events': []}]) as request:
                session.validate_probe_reference()
                session.invalidate_probe_reference('deliberate retirement')
                platform.Backend(session, time.monotonic() + 5).guard_world()
            self.assertEqual([call.args[1] for call in request.call_args_list], ['api/events?since=10', 'api/events?since=11'])
            rows = [json.loads(line) for line in (session.dir / 'steps.jsonl').read_bytes().splitlines()]
            self.assertEqual(rows[0]['envelope']['events'], [event])
            self.assertEqual(rows[0]['probeBinding'], rows[1]['probeBinding'])
            self.assertEqual(rows[1]['cursor'], rows[-1]['cursor'])
            self.assertNotIn('probeBinding', rows[-1])

    def test_probe_refuses_reused_process_before_reading_events(self):
        with tempfile.TemporaryDirectory() as directory:
            session = self.session(directory)
            self.alive.return_value = False
            with patch.object(runner.transport, 'request') as request, self.assertRaisesRegex(runner.Blocked, 'exact owned game'):
                session.validate_probe_reference()
            request.assert_not_called()
            self.assertFalse(session.state['probeObjectLive'])
            self.assertTrue(session.state['initialWorldTransition']['worldInvalidated'])

if __name__=='__main__':unittest.main()
