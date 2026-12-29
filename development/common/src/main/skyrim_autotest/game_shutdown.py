"""One owned quit request followed by its original bounded observation grace.

The window route posts an ordinary owned WM_CLOSE once; it never terminates a
process. The caller owns any fallback after the original observation grace,
and exit telemetry remains distinct from scenario checks.
"""
from __future__ import annotations

import copy
import math
import time

from . import native
from .exit_projection import first_exit_observation, terminal_exit_observation


def _identity(value):
    from .exit_projection import process_identity
    if not process_identity(value):
        raise ValueError('Graceful game exit requires exact PID/birth/path identity')
    return copy.deepcopy(value)


def _alive(session, game, *, before_request=False):
    if session.state.get('game') != game:
        raise RuntimeError('Owned game identity changed during graceful exit')
    if not any(row.get('role') == 'game' and row.get('identity') == game
               for row in session.state.get('owned', [])):
        raise RuntimeError('Graceful exit requires the exact owned game process')
    # The shutdown barrier protects mutations. Once qqq is requested, observing
    # our retained identity must not be interrupted by an unrelated transient
    # process row. The caller guards every later mutation/restoration separately.
    if before_request:
        session.guard_shutdown()
    if session.state.get('game') != game:
        raise RuntimeError('Owned game identity changed during graceful exit guard')
    current = native.identity(game['pid'])
    if current is not None and current != game:
        raise RuntimeError('Game PID now belongs to a different process; graceful exit refused')
    return native.alive(game)


def _capture_exited(session, game):
    """A failed live identity lookup is not proof that the retained handle exited."""
    session.observe_game_exit('graceful-game-exit-observed')
    observations = session.state.get('gameProcessObservations', [])
    if not isinstance(observations, list):
        return False
    latest = next((row for row in reversed(observations) if isinstance(row, dict)
                   and row.get('identityVerified') is True and row.get('identity') == game
                   and row.get('expectedIdentity', game) == game), None)
    return latest is not None and latest.get('status') == 'exited'


def window_close_receipt(value):
    """A posted owned-window request is separate from actual process exit."""
    return (isinstance(value, dict) and value.get('requested') is True
            and value.get('systemCommand') is False and isinstance(value.get('windows'), list)
            and any(isinstance(row, dict) and type(row.get('hwnd')) is int and row['hwnd'] > 0
                    and type(row.get('message')) is int and row['message'] == 0x10
                    and row.get('accepted') is True and type(row.get('error')) is int and row['error'] == 0
                    for row in value['windows']))


def blocked_vr_startup(session):
    """A failed NEW in a modal must not enqueue console input into it."""
    state = session.state
    if (state.get('configuration', {}).get('game_edition', 'vr') != 'vr'
            or state.get('initialWorldTransition', {}).get('mode') != 'new-game'
            or state.get('initialWorldTransition', {}).get('completed') is True
            or state.get('gracefulGameExit')):
        return False
    from .readiness_state import menus_block_gameplay
    try:
        menus = session.tool('menu', {'action': 'list', 'includeFlags': True}, timeout=3)
        if not menus_block_gameplay(menus):
            return False
        session.log('vr-startup-quit-suppressed', menus=menus, reason='Unfinished New Game has blocking UI')
    except Exception as error:
        session.log('vr-startup-quit-suppressed', reason='Cannot verify startup UI', error=str(error))
    return True


def request_and_wait(session, seconds=10, *, route='qqq'):
    """Issue the selected owned quit request once, then observe actual exit.

    A durable matching intent is never dispatched again, even if its callback is
    unknown. Recovery retains the original monotonic deadline. A previous boot's
    dead process returns without creating a fresh grace or sending input.
    """
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 < seconds <= 30:
        raise ValueError('Graceful game exit requires a finite grace in(0,30]seconds')
    if route not in ('qqq', 'window-close'):
        raise ValueError('Unknown owned graceful exit route')
    if not session.state.get('game'):
        return True
    game = _identity(session.state['game'])
    existing = session.state.get('gracefulGameExit')
    if existing is not None and (not isinstance(existing, dict) or existing.get('game') != game
                                 or existing.get('command') != route):
        raise RuntimeError('Previous graceful exit intent belongs to another game identity')
    alive = _alive(session, game, before_request=existing is None)
    if existing is None:
        if not alive:
            # No new quit request/grace is created for an already missing live
            # identity. Report gone only if actual retained telemetry proves it.
            return _capture_exited(session, game)
        started = time.monotonic()
        record = {'game': game, 'command': route, 'status': 'request-intent',
                  'startedMonotonic': started, 'deadlineMonotonic': started + seconds,
                  'graceSeconds': seconds, 'requestAttempted': False}
        session.state['gracefulGameExit'] = record
        session.save()  # Must precede the one potentially uncertain mutation.
        session.log('graceful-game-exit-request', **copy.deepcopy(record))
        if _alive(session, game, before_request=True):
            try:
                remaining = record['deadlineMonotonic'] - time.monotonic()
                if remaining > 0:
                    record['requestAttempted'] = True
                    session.save()  # Record the decision before a potentially uncertain send.
                    if route == 'window-close':
                        response = native.close_game_window(game, expected_class='Skyrim Special Edition')
                        record['windowClose'] = copy.deepcopy(response)
                    else:
                        response = session.tool('console', {'action': 'exec', 'command': 'qqq'},
                                                timeout=min(4, remaining), deadline=record['deadlineMonotonic'])
                    record['requestAcknowledgement'] = copy.deepcopy(response)
            except Exception as error:
                # Transport uncertainty does not authorize replay or a second
                # quit path while the original game grace is still running.
                record['requestError'] = {'type': type(error).__name__, 'message': str(error)}
            record['status'] = 'waiting'
            session.save()
    else:
        record = existing
        deadline = record.get('deadlineMonotonic')
        started = record.get('startedMonotonic')
        if (record.get('command') != route or type(deadline) not in (int, float)
                or type(started) not in (int, float) or not math.isfinite(deadline)
                or not math.isfinite(started) or not 0 < deadline - started <= 30):
            raise RuntimeError('Previous graceful exit deadline is unavailable; never replay its request')
    while True:
        alive = _alive(session, game)
        # Access/identity lookup can become unavailable while the retained
        # process handle still reports running. Keep observing within the same
        # deadline; neither that lookup failure nor a missing snapshot is exit.
        gone = _capture_exited(session, game) if not alive else False
        remaining = record['deadlineMonotonic'] - time.monotonic()
        if gone or remaining <= 0:
            record.update(status='observed-gone' if gone else 'grace-expired',
                          observedGone=gone, waitFinishedMonotonic=time.monotonic())
            session.save()
            session.log('graceful-game-exit-wait-finished', game=game, observedGone=gone,
                        deadlineMonotonic=record['deadlineMonotonic'],
                        waitFinishedMonotonic=record['waitFinishedMonotonic'])
            return gone
        time.sleep(min(.2, remaining))


def classify_exit(session):
    """Classify only a consistent exit code from an exact retained handle."""
    state = session.state
    game = copy.deepcopy(state.get('game'))
    record = state.get('gracefulGameExit', {})
    own_quit = (isinstance(record, dict) and record.get('game') == game
                and record.get('requestAttempted') is True
                and (record.get('command') == 'qqq'
                     or (record.get('command') == 'window-close' and window_close_receipt(record.get('windowClose')))
                     or (record.get('command') == 'menu-main-quit'
                         and isinstance(record.get('desktopQuit'), dict)
                         and record['desktopQuit'].get('game') == game
                         and record['desktopQuit'].get('requestAttempted') is True)))
    forced = bool(state.get('forcedGameStop'))
    result = {'kind': 'forced_stop' if forced else 'unknown', 'game': game,
              'exitCode': None, 'exitCodeHex': None, 'exitCodeAvailable': False,
              'identityVerified': False, 'ownQuitRequest': own_quit, 'forcedGameStop': forced}
    terminal = terminal_exit_observation(state.get('gameProcessObservations'), game)
    if terminal is None:
        result['reason'] = 'No consistent exact retained-handle game exit code'
        return result
    code = terminal['exitCode']
    result.update(identityVerified=True, observationStage=terminal.get('stage'),
                  observedAtUtc=terminal.get('observedAtUtc'), exitCode=code,
                  exitCodeHex=terminal['exitCodeHex'], exitCodeAvailable=True)
    if not forced:
        result['kind'] = 'abnormal_exit' if code else 'normal_close' if own_quit else 'unknown'
    if result['kind'] == 'unknown':
        result['reason'] = 'Exit0 has no recorded owned quit request'
    return result


def _observed_console_quit(state, game):
    record = state.get('gracefulGameExit')
    if (not isinstance(record, dict) or record.get('game') != game or record.get('command') != 'qqq'
            or record.get('requestAttempted') is not True or record.get('observedGone') is not True
            or record.get('status') != 'observed-gone'):
        return False
    ack = record.get('requestAcknowledgement')
    start, deadline, finish = (record.get(key) for key in
                               ('startedMonotonic', 'deadlineMonotonic', 'waitFinishedMonotonic'))
    return (isinstance(ack, dict) and ack.get('command') == 'qqq' and ack.get('queued') is True
            and all(type(value) in (int, float) and 0 <= value < 2**53 for value in (start, deadline, finish))
            and start < deadline <= start + 30 and start <= finish <= deadline)


def _observed_vr_menu_quit(state, game):
    from . import menu_shutdown, startup_ui

    record = state.get('gracefulGameExit')
    if (not isinstance(record, dict) or record.get('game') != game or record.get('command') != 'menu-main-quit'
            or record.get('requestAttempted') is not True or record.get('observedGone') is not True
            or record.get('status') != 'observed-gone' or record.get('mainMenuOpenedObserved') is not True):
        return False
    intent = record.get('desktopQuit')
    if (not isinstance(intent, dict) or intent.get('game') != game or intent.get('requestAttempted') is not True
            or intent.get('arguments') != startup_ui.invocation_packet('confirm-quit')):
        return False
    start, deadline, finish = (record.get(key) for key in
                               ('startedMonotonic', 'deadlineMonotonic', 'waitFinishedMonotonic'))
    if (not all(type(value) in (int, float) and 0 <= value < 2**53 for value in (start, deadline, finish))
            or not start < deadline <= start + 60 or not start <= finish <= deadline):
        return False
    try:
        menu_shutdown.selection(record.get('desktopConfirmationBefore'), 'MainConfirm', selected=True, edition='vr')
    except ValueError:
        return False
    return True


def vr_exit(state):
    """Classify a retained nonzero exit or an observed opt-in VR quit."""
    config = state.get('configuration', {})
    if config.get('game_edition', 'vr') != 'vr':
        return None
    game = state.get('game')
    if not any(row.get('role') == 'game' and row.get('identity') == game
               for row in state.get('owned', [])):
        return None
    observations = state.get('gameProcessObservations')
    terminal = terminal_exit_observation(observations, game)
    if terminal is None:
        return None
    forced = state.get('forcedGameStop') is True
    if terminal['exitCode'] == 0:
        policy = config.get('vr_shutdown')
        if forced or not (
            policy == 'console-qqq-grace-v1' and _observed_console_quit(state, game)
            or policy == 'main-menu-v1' and _observed_vr_menu_quit(state, game)
        ):
            return None
        first = first_exit_observation(observations, game)
        if first is None or first.get('stage') != 'graceful-game-exit-observed':
            return None
        kind = 'normal_close'
    else:
        kind = 'forced_stop' if forced else 'abnormal_exit'
    return {'kind': kind, 'game': terminal['identity'],
            'exitCode': terminal['exitCode'], 'exitCodeHex': terminal['exitCodeHex'],
            'exitCodeAvailable': True, 'identityVerified': True, 'forcedGameStop': forced,
            'observationStage': terminal.get('stage'), 'observedAtUtc': terminal.get('observedAtUtc')}


def stop_owned_processes(session):
    """Exit the owned game, launchers and VR before restoring any files."""
    if session.state.get('game') and native.alive(session.state['game']):
        configuration = session.state.get('configuration', {})
        se = configuration.get('game_edition') == 'se'
        if se and configuration.get('se_shutdown') == 'window-close-v1':
            request_and_wait(session, seconds=30, route='window-close')
        elif not session.state.get('port'):
            session.log('devbench-quit-unavailable', reason='Startup had no admitted DevBench endpoint')
        elif blocked_vr_startup(session):
            # Let the existing owned-window fallback handle this failed session.
            pass
        elif 'main-menu-v1' in (configuration.get('se_shutdown'), configuration.get('vr_shutdown')):
            from . import menu_shutdown
            menu_shutdown.request_and_wait(session)
        elif se or configuration.get('vr_shutdown') == 'console-qqq-grace-v1':
            request_and_wait(session)
        else:
            try:
                session.tool('console', {'action': 'exec', 'command': 'qqq'}, timeout=4)
            except Exception as e:
                session.log('exit-request', error=str(e))
    roles = ('game', 'loader', 'mo2', 'vr')
    for role in roles:
        session.discover()
        session.guard_shutdown()
        if role == 'vr' and session.state.get('configuration', {}).get('vr_process_custody'):
            from . import vr_process_custody
            process_api = native
            if session.state.get('driverBackend') == 'hardware':
                from .vr_hardware import CloseGuard
                process_api = CloseGuard(session, native)
            vr_process_custody.shutdown(session, process_api, time)
            continue
        owned = [p['identity'] for p in session.state['owned'] if p['role'] == role and native.alive(p['identity'])]
        if role == 'mo2':
            from . import mo2_shutdown
            for ident in owned:
                mo2_shutdown.close(session, ident)
            # A manager never reaches the generic window or termination fallback.
            continue
        for ident in owned:
            session.guard_shutdown()
            prior_exit = session.state.get('gracefulGameExit', {})
            if (role == 'game' and prior_exit.get('game') == ident
                    and prior_exit.get('command') == 'window-close' and prior_exit.get('requestAttempted') is True):
                session.log('owned-window-close-not-replayed', game=ident)
            else:
                receipt = native.close(ident)
                if role == 'game' and isinstance(receipt, dict):
                    session.log('owned-game-window-close', requested=receipt['requested'],
                             accepted=any(row['accepted'] for row in receipt['windows']))
        end = time.monotonic() + (12 if owned else 0)
        while time.monotonic() < end and any(native.alive(i) for i in owned):
            time.sleep(.5)
        for ident in owned:
            if native.alive(ident):
                session.guard_shutdown()
                session.log('forced-stop', role=role, pid=ident['pid'])
                if role == 'game':
                    session.state['forcedGameStop'] = True
                    session.save()
                native.terminate(ident)
        end = time.monotonic() + 4
        while time.monotonic() < end and any(native.alive(i) for i in owned):
            time.sleep(.2)
        if any(native.alive(i) for i in owned):
            raise RuntimeError(f'Owned {role} process did not exit; refusing file restoration')
