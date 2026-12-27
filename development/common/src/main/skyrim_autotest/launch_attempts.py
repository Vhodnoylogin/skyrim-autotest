"""Retry only failed startup, never a subject step. The board itself never runs a game."""
from pathlib import Path
import time


def retryable(state):
    if (state.get('done') is not True or state.get('restored') is not True
            or state.get('restoreErrors') or state.get('result') not in ('blocked', 'failed')
            or state.get('checks') or state.get('scenarioResult') or state.get('activeScenarioStep')
            or state.get('ownedGameRestartCount', 0) != 0 or state.get('fault')):
        return False
    stages = state.get('executionStages')
    if not isinstance(stages, list) or len(stages) < 2:
        return False
    return (all(isinstance(row, dict) for row in stages)
            and all(row.get('name') in ('initialization', 'setup', 'launch')
                    and row.get('status') == 'completed' for row in stages[:-2])
            and stages[-2].get('name') in ('launch', 'readiness')
            and stages[-2].get('status') in ('blocked', 'failed')
            and stages[-1].get('name') == 'cleanup' and stages[-1].get('status') == 'completed')


def await_free_host(edition, requester, build, *, timeout=1800, database=None):
    """Wait behind existing Windows processes without taking over the user's session."""
    import json
    import sys
    from . import dashboard

    end = time.monotonic() + timeout
    notice = dashboard.await_turn(edition, requester, build, timeout=timeout, database=database)
    previous = None
    try:
        while True:
            busy = dashboard._busy_processes()
            remaining = end - time.monotonic()
            if remaining <= 0 and (busy or timeout > 0):
                raise dashboard.QueueWaitExpired(notice[1], 'host', timeout)
            if not busy:
                return notice
            if busy != previous:
                print(json.dumps({'waitingForHost': busy}), file=sys.stderr, flush=True)
                previous = busy
            time.sleep(min(.5, remaining))
            dashboard.require_turn(*notice, edition, claiming=True)
    except BaseException as error:
        dashboard.withdraw_waiter(notice, edition, error)
        raise


def validate_limit(limit):
    if type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError('Launch attempts must be an integer from 1 through 5')


def run_on_board(notice, edition, scenario, once, attempts=3):
    """Caller supplies one complete, independently archived attempt per invocation."""
    from . import dashboard, native
    validate_limit(attempts)
    db, identity, requester = notice
    dashboard.require_turn(*notice, edition)
    history = []
    # SessionMutex is recursive for the owning Windows thread. Recheck after acquiring it.
    with native.SessionMutex(), dashboard.claim(notice, edition):
        try:
            original = Path(scenario).read_bytes()
            for index in range(attempts):
                if index:
                    time.sleep(2)
                    dashboard.require_turn(*notice, edition)
                    if Path(scenario).read_bytes() != original:
                        raise ValueError('Scenario changed between launch attempts')
                terminal, state = once()
                history.append(terminal)
                if not retryable(state):
                    break
        except BaseException as error:
            if not getattr(error, 'run_directory', None):
                dashboard.operate(db, 'close', id=identity, requester=requester)
            raise
        # A second installation must not start while the first still needs recovery.
        closed = history[-1]['restored'] is True
        if closed:
            dashboard.operate(db, 'close', id=identity, requester=requester)
    return dict(history[-1], launchAttempts=history, launchNoticeClosed=closed)
