"""The only automatic MO2 exit path for setup, cleanup, guardian and recovery."""
from pathlib import Path
import time
import uuid

from . import launch_lineage, mo2_downloads, native, process_exit, transport
from .session_guard import Blocked

DOWNLOAD_WAIT = 600
EXIT_WAIT = 30


def _require(condition, reason):
    if not condition:
        raise Blocked('MO2 close refused: ' + reason)


def close(session, ident, *, restart=False):
    """Wait once, recheck the actual target, request one graceful close and observe exit."""
    state = session.state
    config = state['configuration']
    info = state.get('preflight', {})
    profile = info.get('originalBridgeProfile') if restart else state.get('testProfileName')
    bound = info.get('bridgeSession') if restart else state.get('mo2DownloadSession')

    def verify_owner():
        _require(not state.get('borrowedMO2') and not config.get('reuse_test_profile'),
                 'borrowed MO2')
        owned = [r['identity'] for r in state['owned'] if r['role'] == 'mo2']
        if restart:
            _require(not owned and info.get('idleMO2') == ident and bound and profile,
                     'missing explicit restart target')
        else:
            _require(owned == [ident], 'missing exact owned manager')
        _require(native.alive(ident) and native.identity(ident['pid']) == ident
                 and Path(ident['path']).resolve() == Path(config['mo2_exe']).resolve(),
                 'process identity changed')

    verify_owner()
    first = mo2_downloads.snapshot(ident)
    waiting = first['state'] in ('busy', 'settling') or first.get('reason') == 'model-reset'
    if waiting:
        # The independent guardian must see this bounded phase instead of killing
        # the runner at its original cleanup deadline during a legitimate wait.
        session.phase('snapshot-downloads' if restart else 'stop-and-restore-downloads', DOWNLOAD_WAIT + 45)
    row = mo2_downloads.observe(ident, DOWNLOAD_WAIT, expected=bound, initial=first,
                                notify=lambda r: session.log('mo2-downloads', **r))
    if row['closeBlocked']:
        reason = row.get('reason', row['state'])
        if row.get('timedOut'):
            reason += ' (download wait expired)'
        raise Blocked('MO2 downloads: ' + reason + '. Process preserved, no close sent.')
    session.guard_shutdown()
    verify_owner()
    port = config['bridge_port']
    token = Path(config['bridge_token']).read_text().strip()
    _require(token and type(port) is int and 0 < port <= 65535, 'missing control endpoint')
    live = transport.request(port, 'session', token=token, timeout=3)
    ping = transport.request(port, 'ping', token=token, timeout=3)
    _require(live.get('mo2Pid') == ident['pid'] and
             all(live.get(k) == row[k] for k in ('instanceId', 'serverBootId')) and
             live.get('capabilities', {}).get('guardedMO2Close') is True and
             Path(live.get('profilesPath', '')).resolve() == Path(config['profiles']).resolve() and
             ping.get('ok') is True and ping.get('busyKnown') is True and ping.get('busy') is None and
             profile and ping.get('profile') == profile, 'Bridge target, capability or idle check failed')
    if not restart:
        launch_lineage.verify_context(state, {'session': live, 'ping': ping}, ident, native=native)
    session.guard_shutdown()
    verify_owner()
    check = mo2_downloads.snapshot(ident)
    _require(not check['closeBlocked'] and all(check[k] == row[k] for k in
             ('instanceId', 'serverBootId', 'seq')), 'download session changed before request')
    body = dict(target='mo2', action='close', expectedPid=ident['pid'], expectedBirth=ident['birth'],
                expectedProfile=profile, expectedInstance=row['instanceId'],
                expectedServerBootId=row['serverBootId'], expectedDownloadSeq=row['seq'],
                expectedTickMs=check['updatedTickMs'], operationId='close-' + uuid.uuid4().hex,
                iUnderstandTheRisk='yes-I-read-the-docs-and-accept-irreversible-changes')
    with process_exit.capture(ident) as retained:
        _require(retained.snapshot()['status'] == 'running', 'cannot retain process identity')
        if restart:
            state['reopenMO2'] = True
            session.save()
        # A lost reply is ambiguous. Only an observed exit on the exact original
        # handle permits restoration. Never replay or answer a prompt.
        try:
            reply = transport.request(port, 'window', body, token=token, timeout=4)
            session.log('mo2-graceful-close', pid=ident['pid'], requested=reply.get('requested') is True)
        except (OSError, ValueError, RuntimeError) as error:
            session.log('mo2-close-uncertain', pid=ident['pid'], error=type(error).__name__)
        end = time.monotonic() + EXIT_WAIT
        while (seen := retained.snapshot()['status']) == 'running' and time.monotonic() < end:
            time.sleep(.25)
        if seen != 'exited':
            if restart and seen == 'running':
                state['reopenMO2'] = False
                session.save()
            raise Blocked('MO2 graceful exit not confirmed. No forced exit or retry.')
    session.log('mo2-graceful-exit', pid=ident['pid'])
    if waiting and not restart:
        # The remaining VR shutdown and file restoration keep the regular
        # cleanup budget even if the download used its full allowance.
        session.phase('stop-and-restore', 150)
