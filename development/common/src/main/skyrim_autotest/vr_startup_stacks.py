"""Optional, non-invasive CDB call sites for one certified VR startup thread.

No second-chance attachment, commands from the configuration, symbols from the
network, raw debugger transcripts or dumps. An observation has no authority
over admission, shutdown, retry or the result of the scenario.
"""
from pathlib import Path
import os
import re
import subprocess
import time

from . import crash_capture, process_exit


def policy(value):
    pins = crash_capture.validate_config(value)
    if not pins:
        raise ValueError('Explicit CDB pins are required for VR startup stacks')
    crash_capture._verify_tools(pins)
    return pins


def _bound(state, game, run, policy):
    launch = state.get('launchLineage') or {}
    cert = launch.get('certificate') or {}
    cfg = state['configuration']
    return (run and state.get('id') == launch.get('runId') == run
            and state.get('phase') == 'wait-devbench' and 'port' not in state and not state.get('done')
            and state.get('driverBackend') == 'file' and cfg.get('game_edition') == 'vr'
            and cfg.get('vr_startup_stacks') == policy and not cfg.get('crash_capture')
            and Path(game['path']) == Path(cfg['game']) / 'SkyrimVR.exe'
            and state.get('game') == cert.get('finalNative', {}).get('game') == game
            and launch.get('status') == 'admitted' and cert.get('noRestartOrReplay') is True
            and [r['identity'] for r in state['owned'] if r['role'] == 'game'] == [game])


_BEGIN, _END = 'AUTOTEST_WAIT_BEGIN', 'AUTOTEST_WAIT_END'
_THREAD = re.compile(r'\.\s+\d+\s+Id:\s*([a-f0-9]+)\.([a-f0-9]+)\s+Suspend:\s*0\b', re.I)
_FRAME = re.compile(r'^([0-9a-f]{2})\s+(?:[0-9a-f]{8}\x60?[0-9a-f]{8}\s+){2}(\S+)', re.I)
_SITE = re.compile(r'[a-zA-Z0-9_.$-]{1,80}(?:![a-zA-Z_?@][a-zA-Z0-9_?@.$-]{0,100})?(?:\+0x[0-9a-fA-F]{1,16})?')


def _sites(data, pid, tid):
    """Reject a wrong selection or partial transcript. Discard paths and raw addresses."""
    if len(data) > 2_097_152:
        return []
    lines = data.decode('ascii', errors='replace').splitlines()
    if lines.count(_BEGIN) != 1 or lines.count(_END) != 1:
        return []
    part = lines[lines.index(_BEGIN) + 1:lines.index(_END)]
    threads = [m.groups() for line in part if (m := _THREAD.match(line))]
    if len(threads) != 1 or tuple(int(x, 16) for x in threads[0]) != (pid, tid):
        return []
    sites = []
    for line in part:
        match = _FRAME.match(line)
        if match:
            if int(match[1], 16) != len(sites) or len(sites) >= 32:
                return []
            site = match[2]
            sites.append(site if ('!' in site or '+0x' in site) and _SITE.fullmatch(site) else '?')
    return sites if any(x != '?' for x in sites) else []


def observe(state, game, run, tid, directory, still_current):
    """Run only while the same thread and game handles bracket the request."""
    if type(tid) is not int or not 0 < tid <= 0xffffffff:
        return {'status': 'thread-unavailable'}
    cfg = policy(state['configuration']['vr_startup_stacks'])
    pid = game['pid']
    directory = Path(directory).resolve(strict=True)
    if directory.name != run or type(pid) is not int or not 0 < pid <= 0xffffffff:
        return {'status': 'outside-scope'}
    with process_exit.capture(game) as retained:
        def eligible():
            return (retained.snapshot()['status'] == 'running' and still_current()
                    and _bound(state, game, run, cfg))

        cmd = f'~~[0x{tid:x}]s;.echo {_BEGIN};~.;kn 0x20;.echo {_END};q'
        args = [cfg['executable'], '-pvr', '-sins', '-netsyms:no', '-noshell', '-nosqm',
                '-y', str(directory), '-i', str(directory), '-p', str(pid), '-c', cmd]
        env = {k: v for k, v in os.environ.items() if k.upper() in {
            'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'PROGRAMFILES', 'PROGRAMFILES(X86)',
            'PROGRAMDATA', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA'}}
        env.update(TEMP=str(directory), TMP=str(directory))
        if not eligible():
            return {'status': 'outside-scope'}
        start = time.monotonic()
        try:
            proc = subprocess.run(args, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  creationflags=subprocess.CREATE_NO_WINDOW, timeout=cfg['maximumAttachSeconds'])
        except subprocess.TimeoutExpired:
            return {'status': 'timeout'}
        if not eligible():
            return {'status': 'binding-changed'}
        frames = _sites(proc.stdout, pid, tid) if proc.returncode == 0 else []
        return {'status': 'observed' if frames else 'unavailable', 'callSites': frames,
                'durationMs': round((time.monotonic() - start) * 1000)}
