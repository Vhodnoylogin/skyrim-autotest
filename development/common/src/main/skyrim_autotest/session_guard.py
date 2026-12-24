"""Shared session errors and ownership checks, independent of launch and recovery."""
from contextlib import contextmanager
from contextvars import ContextVar
import copy
import json


class Blocked(RuntimeError):
    def __init__(self, message, *, admission_code=None):
        super().__init__(message)
        self.admission_code = admission_code


_devbench_fence = ContextVar('devbench_fence', default=None)


def devbench_endpoint(session):
    """Return the request port and whether the current operation froze that endpoint."""
    state = session.state
    port = state.get('port')
    fence = _devbench_fence.get()
    scoped = fence is not None and fence[0] is session
    if scoped and (type(port) is not int or
                   (state.get('game'), state.get('ownedWorldGeneration'), port) != fence[1]):
        raise Blocked('DevBench endpoint or owned world changed during an extension operation')
    return port, scoped


@contextmanager
def fence_devbench(session):
    """Keep a compound operation on one owned game, world and listener port."""
    port, scoped = devbench_endpoint(session)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Test extension requires a valid owned DevBench port')
    if scoped:
        yield port
        return
    state = session.state
    owner = copy.deepcopy(state.get('game')), state.get('ownedWorldGeneration'), port
    token = _devbench_fence.set((session, owner))
    try:
        yield port
    finally:
        _devbench_fence.reset(token)


class HTTPResponseError(RuntimeError):
    """Retain status/route/body without inferring the server's failure cause."""
    def __init__(self, status, route, body, diagnostics=None):
        self.status, self.route, self.body = status, route, body
        self.client_request_id = None
        self.diagnostics = diagnostics or {}
        detail = ' ' + json.dumps(self.diagnostics) if self.diagnostics else ''
        super().__init__(f'HTTP {status} {route}: {body}' + detail)


class ToolError(RuntimeError):
    """A structured error returned by an identity-checked owned tool endpoint."""
    def __init__(self, tool, args, result, *, client_request_id=None):
        self.tool = tool
        self.args_value = copy.deepcopy(args)
        self.result = copy.deepcopy(result)
        self.client_request_id = client_request_id
        super().__init__(f'{tool}: {result}')


def changes_reference_world(name, args):
    if name == 'game':
        return args.get('action') not in ('status', 'capabilities', 'save', 'list')
    if name == 'console':
        # Arbitrary console commands/batch files may perform a load. Invalidate
        # conservatively rather than attempting to parse an unsafe command text.
        return args.get('action') == 'exec'
    if name == 'papyrus' and args.get('action') == 'call':
        script, function = args.get('script'), args.get('function')
        return (script == 'Game' and function in ('LoadGame', 'StartNewGame', 'QuitToMainMenu')) or (script == 'ObjectReference' and function in ('MoveTo', 'MoveToNode', 'Delete', 'DeleteWhenAble'))
    return False
