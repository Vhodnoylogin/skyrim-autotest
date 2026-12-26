"""Session-bound virtual driver input, leases, focus pause and exact VR server acknowledgements."""
import copy
import math
from pathlib import Path
import time
import uuid

from . import native
from .session_guard import Blocked
from .storage import atomic_json


def pause_focus_input(session):
    from . import hardware
    with session.lock:
        frame = session.state.get('hardwareFrame')
        active = bool(frame and hardware.active(frame))
        session.state['focusInputPaused'] = True
        if frame:
            hardware.release(frame)
            session.publish_hardware(frame, new_command=True)
            session.state['hardwareHoldUntil'] = time.time()
            session.state['hardwareHoldUntilTickMs'] = hardware.tick_ms()
        session.save()
        session.log('focus-input-paused', activeInputReleased=active)
        return active


def resume_focus_input(session):
    with session.lock:
        session.state['focusInputPaused'] = False
        session.save()
        session.log('focus-input-resumed', replayedInput=False)


def driver_tool(session, args, *, deadline=None):
    if session.state.get('inputBackend') != 'driver' or session.state.get('driverBackend') != 'file':
        raise Blocked('Local driver tools require the qualified file-adapter backend')
    from . import hardware
    from .scenarios import validate_driver
    validate_driver(args)
    action = args.get('action')
    with session.lock:
        time_left = None if deadline is None else deadline - time.monotonic()
        if time_left is not None and time_left <= 0:
            raise TimeoutError('VR driver action deadline expired under the input lock')
        if action == 'status':
            result = {'backend': 'physical-driver', 'published': bool(session.state.get('hardwareFrame')), 'holdUntil': session.state.get('hardwareHoldUntil')}
        elif action == 'release':
            frame = copy.deepcopy(session.state['hardwareFrame'])
            hardware.release(frame)
            session.publish_hardware(frame, new_command=True)
            session.state['hardwareFrame'] = frame
            session.state['hardwareHoldUntil'] = time.time()
            session.state['hardwareHoldUntilTickMs'] = hardware.tick_ms()
            result = {'published': True, 'released': True}
        elif action == 'publish':
            if session.state.get('focusInputPaused'):
                raise Blocked('Input publication paused while waiting for owned game focus')
            frame = copy.deepcopy(args['frame'])
            duration = args['holdSeconds']
            tick = hardware.tick_ms()
            lease = math.ceil(duration * 1000)
            if time_left is not None:
                lease = min(lease, math.floor(time_left * 1000))
                if lease <= 0:
                    raise TimeoutError('VR driver publication has no remaining boot-clock lease')
            until = tick + lease
            wall_until = time.time() + lease / 1000
            session.publish_hardware(frame, new_command=True,
                                  hold_until_tick_ms=until if hardware.active(frame) else None)
            session.state['hardwareFrame'] = frame
            session.state['hardwareHoldUntil'] = wall_until
            session.state['hardwareHoldUntilTickMs'] = until
            result = {'published': True, 'holdSeconds': duration}
        else:
            raise ValueError('Unknown driver action')
        if action != 'status':
            # Recovery needs the latest leased input, not another copy of
            # every accumulated subject check on each centimetre of motion.
            # Keep the independently monitored heartbeat separate: input
            # traffic must not hide a failed/stalled heartbeat.
            from . import runner_monitor
            atomic_json(session.dir / 'input-state.json',
                        runner_monitor.snapshot(session.state, session.heartbeat_error))
        result.update(session.driver_acknowledgement())
        current_frame = session.state.get('hardwareFrame')
        result['publication'] = copy.deepcopy((current_frame or {}).get('_publication'))
        result['controlsNeutral'] = not hardware.active(current_frame) if current_frame else None
        session.log('driver', action=action, result=result,
                 frame=session.state.get('hardwareFrame') if action != 'status' else None)
        return result


def publish_hardware(session, frame, new_command=False, *, hold_until_tick_ms=None):
    from . import hardware
    frame['_owner']=session.state.setdefault('hardwareOwner',uuid.uuid4().hex)
    if new_command:frame['_command']=uuid.uuid4().hex
    if hold_until_tick_ms is not None:
        return hardware.publish(frame, hold_until_tick_ms=hold_until_tick_ms)
    return hardware.publish(frame)


def driver_acknowledgement(session):
    from . import hardware
    result=hardware.acknowledgement(session.state.get('hardwareFrame') or {})
    if result.get('driverInstance'):
        pid,birth=map(int,result['driverInstance'].split('-'))
        actual=native.identity(pid)
        from .vr_process_custody import active_owned
        owned = [p['identity'] for p in active_owned(session) if p['role'] == 'vr']
        if (actual is None or actual not in owned or actual['birth'] != birth
                or Path(actual['path']).name.casefold() != 'vrserver.exe'):
            result.update(acknowledgedByDriver=False,unavailableReason='Acknowledging driver is not the exact active owned VR server')
    return result
