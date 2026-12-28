import os
from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import startup_wait as wait


def thread(pid, tid):
    node = wait._Node()
    node.kind, node.status = 8, 3
    node.data.thread.pid, node.data.thread.tid = pid, tid
    return node


class WaitTests(unittest.TestCase):
    def test_chain_scope_and_cycle(self):
        local = thread(41, 99)
        other = thread(41, 100)
        foreign = thread(42, 100)
        mutex = wait._Node()
        mutex.kind, mutex.status = 3, 6
        mutex.data.lock.name = 'private'
        chain = wait._chain([local, mutex, other, mutex, local], 41, 99, True)
        self.assertTrue(chain['cycleReported'])
        self.assertEqual(chain['chain'][1], dict(wait='mutex', status=6))
        self.assertNotIn('private', str(chain))
        self.assertEqual(wait._chain([local, mutex, foreign], 41, 99, True), {'status': 'outside-scope'})
        self.assertEqual(wait._chain([other], 41, 99, False), {'status': 'unavailable'})

    def state(self):
        game = dict(pid=41, birth=17, path='D:/Test/SkyrimVR.exe')
        return dict(id='run', phase='wait-devbench', game=game, owned=[dict(role='game', identity=game)],
                    launchLineage=dict(runId='run', status='admitted',
                                       certificate=dict(finalNative=dict(game=game))))

    def test_failed_wait_query_keeps_verified_thread_for_separate_call_sites(self):
        k, api, retained = Mock(), Mock(), Mock()
        retained.snapshot.return_value = {'status': 'running'}
        api.GetThreadWaitChain.return_value = False
        k.WaitForSingleObject.return_value = 258
        stack = Mock(return_value={'status': 'observed'})
        with patch.object(wait, '_api', return_value=(k, api)), \
                patch.object(wait, '_oldest', return_value=nullcontext(((10, 99, 71), 12))), \
                patch.object(wait.process_exit, 'capture', return_value=nullcontext(retained)), \
                patch.object(wait.C, 'get_last_error', return_value=5, create=True):
            for handle in (0, 19):
                api.OpenThreadWaitChainSession.return_value = handle
                obs = wait._sample(self.state()['game'], stack)
                self.assertEqual((obs['status'], obs['winerror']), ('unavailable', 5))
                self.assertEqual(obs['stack'], {'status': 'observed'})
                self.assertEqual(stack.call_args.args[0], 99)
            api.CloseThreadWaitChainSession.assert_called_once_with(19)
            k.WaitForSingleObject.side_effect = [258, 0]
            self.assertEqual(wait._sample(self.state()['game'], stack), {'status': 'identity-changed'})
            self.assertEqual(stack.call_count, 2)

    def test_requires_certified_only_current_owned_game_and_stall(self):
        with patch.object(wait, 'os', SimpleNamespace(name='nt')), patch.object(wait, '_sample') as get:
            sampler = wait.Sampler()
            sampler.observe(self.state(), 24)
            for update in (dict(phase='scenario'), dict(port=8921), dict(game=None),
                           dict(owned=[]), dict(launchLineage={}), dict(owned=self.state()['owned'] * 2),
                           dict(game=dict(self.state()['game'], birth=18)),
                           dict(launchLineage=dict(self.state()['launchLineage'], runId='other'))):
                sampler.observe(dict(self.state(), **update), 40)
            self.assertEqual(sampler.results(), [])
            get.assert_not_called()

    def test_never_wait_for_a_pending_job_or_issue_a_third(self):
        class Job:
            busy = True

            def __init__(self, *, target, **kwargs):
                self.target = target

            def start(self):
                self.target()

            def is_alive(self):
                return self.busy

        with patch.object(wait, 'os', SimpleNamespace(name='nt')), patch.object(wait.threading, 'Thread', Job), \
                patch.object(wait, '_sample', side_effect=[dict(status='observed'), OSError()]) as get:
            sampler = wait.Sampler()
            sampler.observe(self.state(), 25)
            sampler.observe(self.state(), 76)
            self.assertEqual(sampler.results(), [dict(status='pending')])
            Job.busy = False
            for sec in (50, 75, 80, 90, 149):
                sampler.observe(self.state(), sec)
            self.assertEqual(get.call_count, 2)
            self.assertEqual([r['status'] for r in sampler.results()], ['observed', 'unavailable'])

    @unittest.skipUnless(os.name == 'nt', 'Windows process identity')
    def test_reject_wrong_process_birth_before_thread_inventory(self):
        from skyrim_autotest import native
        identity = native.identity(os.getpid())
        with patch.object(wait, '_api') as api:
            self.assertEqual(wait._sample(dict(identity, birth=identity['birth'] + 1)),
                             {'status': 'identity-unavailable'})
            api.assert_not_called()
