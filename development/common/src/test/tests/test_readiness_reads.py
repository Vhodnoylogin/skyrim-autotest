import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from skyrim_autotest.readiness_reads import ReadinessSession
from skyrim_autotest.runner import HTTPResponseError, ToolError


class Clock:
    now = 0
    def monotonic(self): return self.now
    def sleep(self, value): self.now += value


class ReadTests(unittest.TestCase):
    def error(self, text=None, code=504):
        return HTTPResponseError(code,'api/tool/inspect',json.dumps(dict(code=code,error=text or
            'main-thread task did not start within 5000ms; queued task abandoned (170 frames elapsed -- main thread busy)')))

    def invoke(self, session, clock, name='inspect', args=None, deadline=10):
        with patch('skyrim_autotest.readiness_reads.time.monotonic',clock.monotonic), \
             patch('skyrim_autotest.readiness_reads.time.sleep',clock.sleep):
            return ReadinessSession(session,deadline).tool(name,args or {'kind':'state'},timeout=12)

    def test_exact_unstarted_read_waits_for_actual_result_same_deadline(self):
        session=SimpleNamespace(tool=Mock(side_effect=[self.error(),{'actualState':17}]),log=Mock())
        self.assertEqual(self.invoke(session,Clock()),{'actualState':17})
        self.assertEqual(session.tool.call_count,2)
        self.assertEqual([c.kwargs['deadline'] for c in session.tool.call_args_list],[10,10])
        self.assertEqual([c.kwargs['timeout'] for c in session.tool.call_args_list],[10,9.75])
        session.log.assert_called_once()

    def test_started_unknown_transport_and_server_errors_never_retried(self):
        for error in (self.error('main-thread task started but timed out'),self.error(code=500),
                      self.error('gateway timeout'),OSError('connection lost')):
            session=SimpleNamespace(tool=Mock(side_effect=error),log=Mock())
            with self.subTest(error=error),self.assertRaises(type(error)):
                self.invoke(session,Clock())
            self.assertEqual(session.tool.call_count,1)

    def test_upstream_pre_entry_diagnostics_reuse_deadline_for_reads_only(self):
        prefix = 'main-thread task did not start within 5000ms; queued task abandoned before entry; '
        details = (
            'frame progress unavailable; cause and recovery are unknown',
            'no frame advance observed during this wait; startup, loading/compilation, a full pause or a stall can '
            'delay task service; check blockedBy or menu action=list for a known blocker; this observation does not '
            'establish a hang or a need to restart',
            'frame counter changed from 20 to 3 during this wait; task service was delayed, but cause and '
            'readiness are not established',
        )
        for detail in details:
            with self.subTest(detail=detail):
                error = self.error(prefix + detail)
                session = SimpleNamespace(tool=Mock(side_effect=[error, {'actualState': 17}]), log=Mock())
                self.assertEqual(self.invoke(session, Clock()), {'actualState': 17})
                self.assertEqual(session.tool.call_count, 2)
        for route, message in (
            ('game', prefix + details[0]),
            ('inspect', prefix + details[0] + '; extra'),
            ('inspect', 'main-thread task did not finish within 5000ms; it already started and may still '
                        'complete; outcome uncertain, do not automatically replay'),
        ):
            with self.subTest(route=route, message=message):
                error = HTTPResponseError(504, 'api/tool/' + route, json.dumps(dict(code=504, error=message)))
                session = SimpleNamespace(tool=Mock(side_effect=error), log=Mock())
                args = {'action': 'load', 'name': 'owned'} if route == 'game' else {'kind': 'state'}
                with self.assertRaises(HTTPResponseError):
                    self.invoke(session, Clock(), route, args)
                self.assertEqual(session.tool.call_count, 1)

    def test_structured_abandoned_read_allowed_but_mutations_never_replayed(self):
        args={'action':'list','includeFlags':True}
        error=ToolError('menu',args,dict(ok=False,outcome='abandoned_before_start'))
        session=SimpleNamespace(tool=Mock(side_effect=[error,{'actualMenus':[]}]),log=Mock())
        self.assertEqual(self.invoke(session,Clock(),'menu',args),{'actualMenus':[]})
        for name,args in (('menu',{'action':'close','name':'InventoryMenu'}),
                          ('game',{'action':'load','name':'owned'}),
                          ('papyrus',{'action':'call','script':'Game','function':'EnablePlayerControls'})):
            error=ToolError(name,args,dict(ok=False,outcome='abandoned_before_start'))
            session=SimpleNamespace(tool=Mock(side_effect=error),log=Mock())
            with self.subTest(name=name),self.assertRaises(ToolError):self.invoke(session,Clock(),name,args)
            self.assertEqual(session.tool.call_count,1)

    def test_retry_only_a_bounded_read_only_batch_on_proven_abandonment(self):
        for ops in (['get'] * 2, ['get'] * 64, [], ['get', 'call'], ['set'], ['get'] * 65):
            args = {'op': 'batch', 'menu': 'Main Menu', 'ops': [{'op': op, 'path': 'field'} for op in ops]}
            error = ToolError('gfx', args, dict(ok=False, outcome='abandoned_before_start'))
            session = SimpleNamespace(tool=Mock(side_effect=[error, {'ok': True}]), log=Mock())
            if len(ops) in (2, 64) and set(ops) == {'get'}:
                self.assertEqual(self.invoke(session, Clock(), 'gfx', args), {'ok': True})
                self.assertEqual(session.tool.call_count, 2)
            else:
                with self.assertRaises(ToolError):
                    self.invoke(session, Clock(), 'gfx', args)
                self.assertEqual(session.tool.call_count, 1)

    def test_persistent_abandoned_reads_exhaust_original_deadline(self):
        session=SimpleNamespace(tool=Mock(side_effect=self.error()),log=Mock());clock=Clock()
        with self.assertRaises(TimeoutError):self.invoke(session,clock,deadline=1)
        self.assertEqual(clock.now,1)
        self.assertEqual(session.tool.call_count,4)
