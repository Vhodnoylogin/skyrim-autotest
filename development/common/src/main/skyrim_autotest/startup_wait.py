"""Bounded Windows wait diagnostics for a certified game still awaiting DevBench.

The oldest observable thread is a candidate, not proof of the main thread.
A single node may be an unsupported wait. Do not follow foreign processes,
request debug privileges, log object names or use a sample to control a run.
"""
import ctypes as C
from ctypes import wintypes as W
from contextlib import contextmanager
import os
import threading

from . import process_exit


class _Entry(C.Structure):
    _fields_ = [(key, W.DWORD) for key in
                ('size', 'usage', 'tid', 'pid', 'priority', 'delta', 'flags')]


class _Thread(C.Structure):
    _fields_ = [(key, W.DWORD) for key in ('pid', 'tid', 'wait', 'switches')]


class _Lock(C.Structure):
    _fields_ = [('name', W.WCHAR * 128), ('timeout', C.c_longlong), ('alertable', W.BOOL)]


class _Details(C.Union):
    _fields_ = [('thread', _Thread), ('lock', _Lock)]


class _Node(C.Structure):
    _fields_ = [('kind', W.DWORD), ('status', W.DWORD), ('data', _Details)]


_KINDS = ('unknown', 'critical-section', 'send-message', 'mutex', 'alpc', 'com',
          'thread-wait', 'process-wait', 'thread', 'com-activation', 'unknown', 'socket', 'smb')


def _chain(nodes, pid, tid, cycle):
    if not nodes or nodes[0].kind != 8 or nodes[0].data.thread.tid != tid:
        return {'status': 'unavailable'}
    chain = []
    for node in nodes:
        if node.kind == 8:
            thread = node.data.thread
            if thread.pid != pid:
                return {'status': 'outside-scope'}
            chain.append({'threadId': thread.tid, 'status': node.status})
        else:
            kind = _KINDS[node.kind] if node.kind < len(_KINDS) else 'unknown'
            chain.append({'wait': kind, 'status': node.status})
    return {'status': 'observed', 'chain': chain, 'cycleReported': bool(cycle)}


def _api():
    k = C.WinDLL('kernel32', use_last_error=True)
    a = C.WinDLL('advapi32', use_last_error=True)
    for lib, name, result, args in (
        (k, 'CreateToolhelp32Snapshot', W.HANDLE, [W.DWORD, W.DWORD]),
        (k, 'Thread32First', W.BOOL, [W.HANDLE, C.POINTER(_Entry)]),
        (k, 'Thread32Next', W.BOOL, [W.HANDLE, C.POINTER(_Entry)]),
        (k, 'OpenThread', W.HANDLE, [W.DWORD, W.BOOL, W.DWORD]),
        (k, 'GetProcessIdOfThread', W.DWORD, [W.HANDLE]),
        (k, 'GetThreadTimes', W.BOOL, [W.HANDLE] + [C.POINTER(W.FILETIME)] * 4),
        (k, 'WaitForSingleObject', W.DWORD, [W.HANDLE, W.DWORD]),
        (k, 'CloseHandle', W.BOOL, [W.HANDLE]),
        (a, 'OpenThreadWaitChainSession', W.HANDLE, [W.DWORD, C.c_void_p]),
        (a, 'CloseThreadWaitChainSession', None, [W.HANDLE]),
        (a, 'GetThreadWaitChain', W.BOOL, [W.HANDLE, C.c_size_t, W.DWORD, W.DWORD,
                                          C.POINTER(W.DWORD), C.POINTER(_Node), C.POINTER(W.BOOL)]),
    ):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
    return k, a


@contextmanager
def _oldest(k, pid):
    snap = k.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
    if snap == W.HANDLE(-1).value:
        raise C.WinError(C.get_last_error())
    oldest, retained = None, None
    try:
        row = _Entry(C.sizeof(_Entry))
        more = k.Thread32First(snap, C.byref(row))
        while more:
            if row.size >= 16 and row.pid == pid:
                h = k.OpenThread(0x100800, False, row.tid)  # synchronize + query limited
                if h:
                    try:
                        times = [W.FILETIME() for _ in range(4)]
                        if (k.GetProcessIdOfThread(h) == pid and
                                k.GetThreadTimes(h, *(C.byref(t) for t in times)) and
                                k.WaitForSingleObject(h, 0) == 258):
                            birth, _, kernel, user = [(t.dwHighDateTime << 32) | t.dwLowDateTime for t in times]
                            current = (birth, row.tid, kernel + user)
                            if oldest is None or current < oldest:
                                oldest = current
                                retained, h = h, retained
                    finally:
                        if h:
                            k.CloseHandle(h)
            row.size = C.sizeof(row)
            more = k.Thread32Next(snap, C.byref(row))
        yield oldest, retained
    finally:
        if retained:
            k.CloseHandle(retained)
        k.CloseHandle(snap)


def _wait_chain(a, pid, tid):
    handle = a.OpenThreadWaitChainSession(0, None)
    if not handle:
        return {'status': 'unavailable', 'winerror': C.get_last_error()}
    try:
        n, cycle, data = W.DWORD(16), W.BOOL(), (_Node * 16)()
        if not a.GetThreadWaitChain(handle, 0, 0, tid, C.byref(n), data, C.byref(cycle)):
            return {'status': 'unavailable', 'winerror': C.get_last_error()}
        return _chain(data[:n.value], pid, tid, cycle.value)
    finally:
        a.CloseThreadWaitChainSession(handle)


def _sample(game, stack=None):
    pid = game['pid']
    with process_exit.capture(game) as retained:
        if retained.snapshot()['status'] != 'running':
            return {'status': 'identity-unavailable'}
        k, a = _api()
        with _oldest(k, pid) as (thread, h):
            if not thread or k.WaitForSingleObject(h, 0) != 258 or retained.snapshot()['status'] != 'running':
                return {'status': 'thread-unavailable'}
            birth, tid, cpu = thread
            # Wait Chain Traversal may not support the wait. It supplies no
            # identity evidence for the independent optional call-site read.
            observation = _wait_chain(a, pid, tid)
            if k.WaitForSingleObject(h, 0) != 258 or retained.snapshot()['status'] != 'running':
                return {'status': 'identity-changed'}
            result = dict(observation, threadBirth=birth, threadId=tid, cpu100ns=cpu)
            if stack is not None:
                def current():
                    return k.WaitForSingleObject(h, 0) == 258 and retained.snapshot()['status'] == 'running'
                try:
                    result['stack'] = stack(tid, current)
                except Exception as error:
                    result['stack'] = {'status': 'unavailable', 'winerror': getattr(error, 'winerror', None)}
            return result


class Sampler:
    """Two optional non-blocking samples, without holding a session or a queue lock."""
    def __init__(self, directory=None):
        self._jobs = []
        self._directory = directory

    def observe(self, state, elapsed):
        count = len(self._jobs)
        if (os.name != 'nt' or count >= 2 or elapsed < (25, 75)[count]
                or (count and self._jobs[-1][0].is_alive())):
            return
        game, launch = state.get('game'), state.get('launchLineage') or {}
        if (not game or state.get('phase') != 'wait-devbench' or state.get('port')
                or launch.get('status') != 'admitted' or launch.get('runId') != state.get('id')
                or launch.get('certificate', {}).get('finalNative', {}).get('game') != game
                or [x['identity'] for x in state.get('owned', []) if x['role'] == 'game'] != [game]):
            return
        identity = dict(game)
        row = {'elapsedSeconds': round(elapsed, 3), 'pid': game['pid'], 'birth': game['birth']}
        run = state.get('id')
        stack = None
        if self._directory and elapsed <= 125 and state.get('configuration', {}).get('vr_startup_stacks'):
            def stack(tid, current):
                from . import vr_startup_stacks
                return vr_startup_stacks.observe(state, identity, run, tid, self._directory, current)

        def sample():
            try:
                row.update(_sample(identity, stack))
            except Exception as error:
                row.update(status='unavailable', winerror=getattr(error, 'winerror', None))

        job = threading.Thread(target=sample, name='startup-wait-observation', daemon=True)
        try:
            job.start()
        except RuntimeError:
            row.update(status='unavailable')
        self._jobs.append((job, row))

    def results(self):
        return [dict(row) if not job.is_alive() else {'status': 'pending'} for job, row in self._jobs]
