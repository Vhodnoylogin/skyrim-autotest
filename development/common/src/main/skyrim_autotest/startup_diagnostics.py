"""Failure-only observations. Never use log text for startup or process ownership."""
import hashlib
import math
import os
import re
import stat
import time


_LIMIT = 2 * 1024 * 1024
_CHECK = re.compile(rb'checking plugin (.*[\\/]([a-zA-Z0-9_ +().-]{1,120}\.dll))', re.I)
_LOG = re.compile(rb'^\[[\d:. -]+\] \[[Ii]\] devbench (?:[0-9]+\.){2}[0-9]+ loaded$')


def _lines(dest, row, lower, upper):
    """Only the verified bounded copy. Neither the live path nor a name from a log."""
    size = row['bytes']
    snap = row.get('snapshot') or {}
    if (row.get('fresh') is not True or not lower <= row['mtime'] <= upper
            or not 0 < size <= _LIMIT or snap.get('mode') != 'two-pass-verified-prefix'
            or snap.get('tailOutsideSnapshot') is not False
            or snap.get('byteStart') != 0 or snap.get('byteEndExclusive') != size
            or snap.get('prefixSha256') != row['sha256']):
        return None
    path = dest / row['name']
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size != size
            or getattr(info, 'st_file_attributes', 0) & 0x400):
        return None
    with path.open('rb') as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            return None
        raw = stream.read(size + 1)
    if len(raw) != size or hashlib.sha256(raw).hexdigest() != row['sha256']:
        return None
    # A forced shutdown may have left an incomplete last line.
    return raw[:raw.rfind(b'\n') + 1].splitlines()


def _skse(lines):
    result = {'dispatchZeroSeen': False, 'devbenchLoadedSeen': False}
    pending = None
    for line in lines:
        if line.startswith(b'checking plugin '):
            pending = _CHECK.fullmatch(line)
        elif line == b'dispatch message (0) to plugin listeners':
            result['dispatchZeroSeen'] = True
            pending = None
            break
        elif pending:
            path = pending[1]
            if line.startswith(b'plugin ' + path + b' '):
                if (pending[2].lower() == b'devbench.dll'
                        and b') loaded correctly (handle ' in line):
                    result['devbenchLoadedSeen'] = True
                pending = None
            elif line.startswith(b"couldn't load plugin " + path + b' '):
                pending = None
    if pending:
        result['unpairedCheck'] = pending[2].decode('ascii')
    return result


def log_markers(dest, manifest, state):
    """Report positive markers from this launch window. No PID attribution by mtime."""
    markers = {}
    try:
        launch = state['launchIntents']['game']['at']
        lower = max(launch, state['game']['birth'] / 10_000_000 - 11644473600)
        upper = time.time()
        if not math.isfinite(lower) or not 0 < lower <= upper:
            return markers
        vr = state['configuration']['game_edition'] == 'vr'
        skse = 'sksevr.log' if vr else 'skse64.log'
        names = [skse, 'devbench.log']
        if vr:
            names.append('sksevr_steam_loader.log')
        for name in names:
            matches = [r for r in manifest if r.get('kind') == 'skse-log'
                       and r['name'].lower() == name]
            if len(matches) != 1:
                continue
            lines = _lines(dest, matches[0], lower, upper)
            if not lines:
                continue
            if name == skse:
                markers['skse'] = _skse(lines)
            elif name == 'sksevr_steam_loader.log':
                ids = [int(m[1]) for line in lines if (m := re.fullmatch(
                    rb'HookMain: thread = ([0-9]{1,10}) retaddr = [A-Fa-f0-9]{16}', line))]
                if len(ids) == 1 and 0 < ids[0] <= 0xffffffff:
                    markers['loaderThreadId'] = ids[0]
            else:
                markers['devbench'] = {
                    'loadedSeen': any(_LOG.fullmatch(line) for line in lines),
                    'serverSeen': any(b'] devbench: server on ' in line and b'listening' in line
                                      for line in lines)}
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        pass  # No diagnostic can authorize an action or interrupt restoration.
    return markers


def describe(failure):
    lines = ['', '## DevBench startup', '', f"Last admission boundary {failure['boundary']}"]
    counts = failure.get('counts', {})
    if counts:
        lines.append(f"Runtime candidates read {counts['candidateReads']}, "
                     f"missing at lookup {counts.get('missing', 0)}, "
                     f"older than launch {counts['predatesLaunch']}, "
                     f"health requests {counts['healthRequests']}, "
                     f"bound samples {counts['boundSamples']}.")
    pending = failure.get('logs', {}).get('skse', {}).get('unpairedCheck')
    if pending:
        lines.append(f"The collected SKSE log ends with an unmatched check for {pending}. "
                     "This identifies a loading interval. It does not identify a faulty plugin.")
    for sample in failure.get('threadWaits', []):
        if sample.get('status') == 'observed':
            chain = ' -> '.join(str(n.get('threadId', n.get('wait'))) for n in sample['chain'])
            lines.append(f"At {sample['elapsedSeconds']} s the oldest observed thread used "
                         f"{sample['cpu100ns'] / 10_000:.2f} ms of CPU since creation. "
                         f"Windows wait chain {chain}. Cycle reported {sample['cycleReported']}.")
        stack = sample.get('stack', {})
        if stack.get('status') == 'observed':
            frames = ' → '.join(stack['callSites'][:12])
            lines.append(f"Thread {sample['threadId']} sampled call sites (nearest symbols) {frames}.")
    return lines
