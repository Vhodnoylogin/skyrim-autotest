"""Retry only failed startup, never a subject step. The board itself never runs a game."""
from pathlib import Path
import time


def _cleared_vr_boot(state, stages):
    """Only a fresh process after a fully restored, never-connected virtual boot.

    This consumes the in-memory state of the attempt that just ended. Never
    accept a cause inferred from a log line, sampled stack or wait chain.
    """
    from .exit_projection import first_exit_observation
    from .game_shutdown import vr_exit

    if ([row.get('name') for row in stages] != ['initialization', 'setup', 'launch', 'cleanup']
            or stages[-2].get('lastPhase') != 'wait-devbench' or stages[-2].get('status') != 'blocked'
            or state.get('driverBackend') != 'file' or state.get('guardianRecovery')
            or state.get('forcedGameStop') is not True or state.get('gameProcessObservationError')
            or 'port' in state or 'devbenchStartup' in state or state.get('gracefulGameExit')
            or state.get('collectionComplete') is not True or state.get('collectionErrors')
            or state.get('heartbeatHealth', {}).get('healthy') is not True
            or state.get('heartbeatHealth', {}).get('stopped') is not True
            or state.get('scenario', {}).get('requireSaveCustody') is not True
            or state.get('saveCustody', {}).get('status') != 'unchanged'
            or state.get('backupCleanup', {}).get('phase') != 'complete'
            or state.get('windowsFault', {}).get('status') != 'no-match'):
        return False
    failure = state.get('devbenchStartupFailure') or {}
    counts = failure.get('counts', {})
    keys = ('candidateReads', 'predatesLaunch', 'missing', 'futureTimestamp',
            'coherentFiles', 'healthRequests', 'boundSamples')
    if (any(type(counts.get(k)) is not int or counts[k] < 0 for k in keys)
            or not 0 < counts['candidateReads'] == counts['predatesLaunch'] + counts['missing']
            or any(counts[k] for k in keys[3:])):
        return False
    game, launch = state.get('game'), state.get('launchLineage') or {}
    cert = launch.get('certificate', {})
    if (not game or not state.get('id') or launch.get('status') != 'admitted'
            or launch.get('runId') != state['id'] or cert.get('noRestartOrReplay') is not True
            or cert.get('finalNative', {}).get('game') != game
            or [row.get('identity') for row in state.get('owned', []) if row.get('role') == 'game'] != [game]):
        return False
    observations = state.get('gameProcessObservations') or []
    first = first_exit_observation(observations, game)
    # native.terminate uses 125. A crash racing our shutdown is still terminal.
    return bool(first and first.get('stage') == 'owned-processes-ended' and first['exitCode'] == 125
                and any(row.get('stage') == 'before-cleanup' and row.get('status') == 'running'
                        and row.get('handleRetained') is True and row.get('identityVerified') is True
                        and row.get('expectedIdentity') == row.get('identity') == game for row in observations)
                and state.get('gameTermination') and vr_exit(state) == state['gameTermination'])


def retryable(state, *, vr_boot_only=False):
    if (state.get('done') is not True or state.get('restored') is not True
            or state.get('restoreErrors') or state.get('result') not in ('blocked', 'failed')
            or state.get('checks') or state.get('scenarioResult') or state.get('activeScenarioStep')
            or state.get('ownedGameRestartCount', 0) != 0 or state.get('fault')):
        return False
    stages = state.get('executionStages')
    if not isinstance(stages, list) or len(stages) < 2 or not all(isinstance(row, dict) for row in stages):
        return False
    vr = state.get('configuration', {}).get('game_edition') == 'vr'
    if vr_boot_only:
        # A single MCP dispatch may recover a virtual boot only. It never
        # repeats readiness, a connected API, or the caller's scenario.
        if not vr or not _cleared_vr_boot(state, stages):
            return False
    elif (vr and state.get('game')
          and (state.get('forcedGameStop') or (state.get('gameTermination') or {}).get('kind') != 'normal_close')
          and not _cleared_vr_boot(state, stages)):
        return False
    return (all(row.get('name') in ('initialization', 'setup', 'launch')
                    and row.get('status') == 'completed' for row in stages[:-2])
            and stages[-2].get('name') in ('launch', 'readiness')
            and stages[-2].get('status') in ('blocked', 'failed')
            and stages[-1].get('name') == 'cleanup' and stages[-1].get('status') == 'completed')


def await_free_host(edition, requester, build, *, timeout=1800, database=None, target=None):
    """Wait behind existing Windows processes without taking over the user's session."""
    from . import mo2_downloads
    from .queue_client import require
    dashboard = require()

    end = time.monotonic() + timeout
    details = {'target': target} if target else {}
    notice = dashboard.await_turn(edition, requester, build, timeout=timeout, database=database, **details)
    previous = None
    try:
        while True:
            busy = dashboard._busy_processes()
            remaining = end - time.monotonic()
            if remaining <= 0 and (busy or timeout > 0):
                if not hasattr(dashboard, 'QueueWaitExpired'):
                    raise ValueError('Dashboard host wait expired before launch')
                raise dashboard.QueueWaitExpired(notice[1], 'host', timeout)
            if not busy:
                return notice
            previous = mo2_downloads.wait_host(busy, previous, remaining)
            dashboard.require_turn(*notice, edition, claiming=True)
    except BaseException as error:
        if hasattr(dashboard, 'withdraw_waiter'):
            dashboard.withdraw_waiter(notice, edition, error)
        else:
            dashboard.withdraw(notice, edition)
        raise


def validate_limit(limit):
    if type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError('Launch attempts must be an integer from 1 through 5')


def repeat(scenario, once, attempts, *, before_retry=None, vr_boot_only=False):
    """The same retry boundary applies with or without the optional queue."""
    validate_limit(attempts)
    if vr_boot_only and attempts > 2:
        raise ValueError('Virtual boot recovery permits at most one fresh process')
    original = Path(scenario).read_bytes()
    history = []
    for index in range(attempts):
        if index:
            time.sleep(2)
            if before_retry:
                before_retry()
            if Path(scenario).read_bytes() != original:
                raise ValueError('Scenario changed between launch attempts')
        terminal, state = once()
        history.append(terminal)
        if not retryable(state, vr_boot_only=vr_boot_only):
            break
    return history


def run_on_board(notice, edition, scenario, once, attempts=3, *, vr_boot_only=False):
    """Caller supplies one complete, independently archived attempt per invocation."""
    from . import native
    from .queue_client import require
    dashboard = require()
    validate_limit(attempts)
    db, identity, requester = notice
    head = dashboard.require_turn(*notice, edition)
    if vr_boot_only and head and head.get('target', {}).get('reuseMO2'):
        # An accepted handoff belongs to one managed session.
        attempts = 1
    last = None
    def attempt():
        nonlocal last
        result, last = once()
        return result, last

    # SessionMutex is recursive for the owning Windows thread. Recheck after acquiring it.
    with native.SessionMutex(), dashboard.claim(notice, edition):
        try:
            history = repeat(scenario, attempt, attempts, before_retry=lambda: dashboard.require_turn(*notice, edition),
                             vr_boot_only=vr_boot_only)
        except BaseException as error:
            if not getattr(error, 'run_directory', None):
                dashboard.operate(db, 'close', id=identity, requester=requester)
            raise
        # A second installation must not start while the first still needs recovery.
        closed = history[-1]['restored'] is True
        if closed:
            if head and head.get('target', {}).get('reuseMO2'):
                dashboard.complete(notice, edition, last)
            else:
                dashboard.operate(db, 'close', id=identity, requester=requester)
    return dict(history[-1], launchAttempts=history, launchNoticeClosed=closed, launchMode='queue')
