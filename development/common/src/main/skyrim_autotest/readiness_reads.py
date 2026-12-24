"""Startup-only reads abandoned before execution may wait within one deadline."""
import json
import re
import time

from .session_guard import HTTPResponseError, ToolError


_FROZEN_STARTUP_ABANDONED = (
    'main-thread task did not start within 5000ms; queued task abandoned and the game frame counter '
    'has not advanced -- main thread hung or the game is fully paused; if no pause menu is open, '
    'only a process restart recovers')
_MAIN_MENU_CONTEXT = (' [blocked by Main Menu: the game is at the main menu; '
                      'load a save with game action=load or loadLast]')
_UPSTREAM_ABANDONED = re.compile(
    r'main-thread task did not start within [0-9]+ms; queued task abandoned before entry; (?:'
    r'frame progress unavailable; cause and recovery are unknown'
    r'|no frame advance observed during this wait; startup, loading/compilation, a full pause or a stall can '
    r'delay task service; check blockedBy or menu action=list for a known blocker; this observation does not '
    r'establish a hang or a need to restart'
    r'|frame counter changed from [0-9]+ to [0-9]+ during this wait; task service was delayed, but cause and '
    r'readiness are not established)')


def _abandoned_timeout(body, startup_snapshot, main_menu_read):
    if not isinstance(body, dict) or body.get('code') != 504 or not isinstance(body.get('error'), str):
        return False
    message = body['error']
    if main_menu_read:
        message = message.removesuffix(_MAIN_MENU_CONTEXT)
    return (re.fullmatch(r'main-thread task did not start within [0-9]+ms; queued task abandoned'
                         r'(?: \([0-9]+ frames elapsed -- main thread busy\))?', message) is not None
            or (startup_snapshot and message == _FROZEN_STARTUP_ABANDONED)
            or _UPSTREAM_ABANDONED.fullmatch(message) is not None)


class ReadinessSession:
    def __init__(self, session, deadline):
        self.session, self.deadline = session, deadline

    def __getattr__(self, name): return getattr(self.session, name)

    def tool(self, name, args, timeout=12, deadline=None):
        end = min(self.deadline, deadline) if deadline is not None else self.deadline
        startup_snapshot = name == 'menu' and args == {'action':'startup', 'startupOperation':'snapshot'}
        ops = args.get('ops')
        gfx_read = name == 'gfx' and (args.get('op') == 'get' or (
            args.get('op') == 'batch' and isinstance(ops, list) and 1 <= len(ops) <= 64
            and all(isinstance(op, dict) and op.get('op') == 'get' for op in ops)))
        main_menu_read = gfx_read and args.get('menu') == 'Main Menu'
        readonly = ((name == 'inspect' and args in ({'kind':'state'}, {'kind':'scene'})) or
                    startup_snapshot or
                    gfx_read or
                    (name == 'menu' and args.get('action') in ('list','describe')) or
                    (name == 'papyrus' and args.get('action') == 'describe'))
        attempt = 0
        while True:
            remaining = end-time.monotonic()
            if remaining <= 0: raise TimeoutError('Common readiness read deadline exhausted: '+name)
            attempt += 1
            try:
                result = self.session.tool(name,args,timeout=min(timeout,remaining),deadline=end)
            except (HTTPResponseError,ToolError) as error:
                abandoned = False
                if readonly and isinstance(error,ToolError):
                    abandoned = (error.tool == name and error.args_value == args and
                                 error.result.get('ok') is False and
                                 error.result.get('outcome') == 'abandoned_before_start')
                elif readonly and error.status == 504 and error.route == 'api/tool/'+name:
                    try: body = json.loads(error.body)
                    except (ValueError,TypeError): body = {}
                    # Exact pinned DevBench MainThread pre-execution timeout,
                    # not an arbitrary HTTP504, started task or transport loss.
                    # The old compatibility build's frozen-frame message is
                    # admitted only for its startup snapshot.
                    abandoned = _abandoned_timeout(body, startup_snapshot, main_menu_read)
                if not abandoned: raise
                self.session.log('common-readiness-abandoned-read',tool=name,args=args,attempt=attempt,
                                 error=str(error),clientRequestId=error.client_request_id,
                                 remainingSeconds=max(0,end-time.monotonic()),
                                 policy='read only, abandoned before start, original deadline; no mutation replay')
                if time.monotonic() >= end: raise TimeoutError('Common readiness read deadline exhausted: '+name) from error
                time.sleep(max(0,min(.25,end-time.monotonic())))
            else:
                if time.monotonic() >= end: raise TimeoutError('Common readiness response arrived after deadline: '+name)
                return result
