"""Read MO2 Bridge's volatile download state. No database, network or launch rights."""
import ctypes as C
from ctypes import wintypes as W
import json
import os
from pathlib import PureWindowsPath
import re
import struct
import sys
import time
import zlib

from . import native

SCHEMA = 'mo2-download-state/1'
PAGE = 2048
COUNTS = ('active', 'pending', 'paused', 'failed', 'unknown')
STALE_MS = 5000

if os.name == 'nt':
    K = native.K
    K.OpenFileMappingW.argtypes = K.OpenEventW.argtypes = [W.DWORD, W.BOOL, W.LPCWSTR]
    K.OpenFileMappingW.restype = K.OpenEventW.restype = W.HANDLE
    K.MapViewOfFile.argtypes = [W.HANDLE, W.DWORD, W.DWORD, W.DWORD, C.c_size_t]
    K.MapViewOfFile.restype = C.c_void_p
    K.UnmapViewOfFile.argtypes = [C.c_void_p]
    K.GetTickCount64.restype = C.c_ulonglong


def _name(ident):
    return f"Local\\MO2Bridge.Downloads.1.{ident['pid']}.{ident['birth']}"


def _unknown(pid, reason):
    return dict(schema=SCHEMA, pid=pid, state='unknown', closeBlocked=True, reason=reason)


def _frame(name):
    """Open an existing read-only view. Never create or keep a dead producer alive."""
    handle = K.OpenFileMappingW(4, False, name)  # FILE_MAP_READ
    if not handle:
        return None
    try:
        view = K.MapViewOfFile(handle, 4, 0, 0, PAGE)
        if not view:
            return None
        try:
            return C.string_at(view, PAGE)
        finally:
            K.UnmapViewOfFile(view)
    finally:
        K.CloseHandle(handle)


def _decode(raw, ident, now):
    size, crc = struct.unpack_from('<II', raw)
    data = raw[8:8 + size]
    if not 0 < size <= PAGE - 8 or len(data) != size or zlib.crc32(data) != crc:
        raise ValueError('torn')
    row = json.loads(data.decode('ascii'))
    if (not isinstance(row, dict) or row.get('schema') != SCHEMA
            or any(type(row.get(k)) is not int or row[k] < 0
                   for k in ('pid', 'birth', 'seq', 'updatedTickMs', *COUNTS))
            or any(row[k] != ident[k] for k in ('pid', 'birth'))
            or not row['seq']
            or not re.fullmatch('[0-9a-f]{32}', row.get('serverBootId', ''))
            or not re.fullmatch('[0-9a-f]{64}', row.get('instanceId', ''))):
        raise ValueError('identity')
    if not 0 <= now - row['updatedTickMs'] <= STALE_MS:
        return _unknown(ident['pid'], 'stale')
    expected = ('busy' if row['active'] or row['pending'] else
                'unknown' if row['unknown'] else 'failed' if row['failed'] else
                'paused' if row['paused'] else None)
    if (row.get('state') not in ((expected,) if expected else ('settling', 'idle'))
            or row.get('closeBlocked') is not (row['state'] != 'idle')):
        raise ValueError('inconsistent')
    return {k: row[k] for k in ('schema', 'pid', 'birth', 'seq', 'updatedTickMs',
                                'serverBootId', 'instanceId', 'state', 'closeBlocked', *COUNTS)}


def snapshot(ident):
    """A current snapshot is evidence about transfers, never an ownership proof."""
    pid = ident['pid']
    if (os.name != 'nt' or not ident.get('birth')
            or PureWindowsPath(ident.get('path', '')).name.casefold() != 'modorganizer.exe'
            or not native.alive(ident)):
        return _unknown(pid, 'identity')
    try:
        raw = _frame(_name(ident))
        if raw is None:
            return _unknown(pid, 'unavailable')
        row = _decode(raw, ident, K.GetTickCount64())
        return row if native.alive(ident) else _unknown(pid, 'identity')
    except (ValueError, OSError, TypeError, struct.error, RecursionError):
        return _unknown(pid, 'invalid')


def _pid_state(pid):
    ident = native.identity(pid)
    return snapshot(ident) if ident else _unknown(pid, 'identity')


def current(busy=None):
    """Optional diagnostics, independent of the authoritative process admission scan."""
    if os.name != 'nt':
        return []
    try:
        if busy is None:
            pids = [p['pid'] for p in native.processes() if p['name'].casefold() == 'modorganizer.exe']
        else:
            pids = [int(m[1]) for item in busy if isinstance(item, str)
                    and (m := re.fullmatch(r'modorganizer\.exe \(([0-9]+)\)', item, re.I))]
        return [_pid_state(pid) for pid in pids]
    except (OSError, ValueError):
        return [_unknown(None, 'scan')]


def changed_key(rows):
    """Heartbeats refresh freshness, not the console or the launch deadline."""
    return [(r['pid'], r.get('birth'), r.get('serverBootId'), r.get('seq'),
             r['state'], r.get('reason')) for r in rows]


def wait(rows, seconds):
    """The auto-reset event is a hint. Every waiter also rechecks on a bounded timeout."""
    seconds = max(0, min(1, seconds))
    for row in rows:
        if 'birth' not in row or os.name != 'nt':
            continue
        handle = K.OpenEventW(native.SYNCHRONIZE, False, _name(row) + '.changed')
        if not handle:
            continue
        try:
            if K.WaitForSingleObject(handle, int(seconds * 1000)) in (0, native.WAIT_TIMEOUT):
                return
        finally:
            K.CloseHandle(handle)
    time.sleep(seconds)


def wait_host(busy, previous, remaining):
    """Show each transition once, even if the same MO2 process remains open."""
    rows = current(busy)
    key = busy, changed_key(rows)
    if key != previous:
        print(json.dumps(dict(waitingForHost=busy, mo2Downloads=rows)), file=sys.stderr, flush=True)
    wait(rows, min(.5, remaining))
    return key


def for_pid(pid, timeout):
    if os.name != 'nt' or not 0 < pid <= 0xffffffff or not 0 <= timeout <= 3600:
        raise ValueError('Expected a Windows PID and a download timeout from 0 to 3600 seconds')
    ident = native.identity(pid)
    return observe(ident, timeout) if ident else _unknown(pid, 'identity')


def observe(ident, timeout=0, *, expected=None, notify=None, initial=None):
    """Wait only through progress, rechecking boot, lifetime and deadline on every signal."""
    if type(timeout) is not int or not 0 <= timeout <= 3600:
        raise ValueError('Download timeout must be 0 to 3600 seconds')
    end = time.monotonic() + timeout
    previous = None
    while True:
        row = initial if initial is not None else snapshot(ident)
        initial = None
        if 'birth' in row:
            if expected and (any(row[k] != expected.get(k) for k in ('instanceId', 'serverBootId'))
                             or row['seq'] < expected.get('seq', 0)):
                return _unknown(ident['pid'], 'session-changed')
            expected = row
        if notify and changed_key([row]) != previous:
            notify(row)
            previous = changed_key([row])
        if not timeout:
            return row
        remaining = end - time.monotonic()
        if remaining <= 0:
            return dict(_unknown(ident['pid'], 'timeout') if not row['closeBlocked'] else row, timedOut=True)
        if row['state'] not in ('busy', 'settling'):
            return row
        wait([row], remaining)
