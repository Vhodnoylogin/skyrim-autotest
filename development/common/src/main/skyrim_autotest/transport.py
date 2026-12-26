"""Local JSON transport and evidence for one owned, identity-checked game request."""
import json
import time
import urllib.error
import urllib.request
import uuid

from . import native, pex
from .session_guard import Blocked, HTTPResponseError, ToolError, devbench_endpoint


def request(port, route, body=None, token=None, timeout=12):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['X-Token'] = token
    req = urllib.request.Request(f'http://127.0.0.1:{int(port)}/{route.lstrip("/")}',
        data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', errors='replace')
        diagnostics = {key: str(e.headers.get(key))[:2048]
                       for key in ('EXCEPTION_WHAT', 'Content-Type', 'X-Request-ID')
                       if e.headers and e.headers.get(key)}
        raise HTTPResponseError(e.code, route, detail, diagnostics) from None


def start_capture_interval():
    try:
        return native.qpc_frequency(), native.qpc_ticks()
    except OSError:
        return None


def finish_capture_interval(start):
    unavailable = {'schemaVersion': 1, 'status': 'unavailable'}
    if start is None:
        return unavailable
    frequency, request_qpc = start
    try:
        response_qpc = native.qpc_ticks()
    except OSError:
        return unavailable
    if not 0 <= request_qpc <= response_qpc:
        return unavailable
    return {'schemaVersion': 1, 'status': 'measured', 'clock': 'windows-qpc',
            'qpcFrequency': frequency, 'requestQpc': request_qpc, 'responseQpc': response_qpc}


def exchange(session, name, args, timeout, deadline):
    def bounded_timeout(limit):
        if deadline is None:
            return limit
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Tool readiness deadline exceeded: ' + name)
        return min(limit, remaining)
    port, fenced = devbench_endpoint(session)
    health = request(port, 'api/health', timeout=bounded_timeout(3))
    if health.get('pid') != session.state['game']['pid'] or not native.alive(session.state['game']):
        raise Blocked('DevBench identity no longer matches the owned game')
    if fenced:
        devbench_endpoint(session)
    official_menu = (name == 'menu' and args.get('action') == 'list' and
                     session.state.get('readinessApi', {}).get('contract') == 'official-menu-blockedBy')
    omitted_flags = official_menu and 'includeFlags' in args
    if omitted_flags:
        args = {key: value for key, value in args.items() if key != 'includeFlags'}
    measure_capture = (name == 'capture' and isinstance(args, dict)
                       and args.get('kind') not in ('providers', 'extensions')
                       and args.get('action') != 'status')
    diagnostics = {'port': port} if fenced else {}
    started = time.monotonic()
    request_id = uuid.uuid4().hex
    try:
        request_timeout = bounded_timeout(timeout)
        capture_start = start_capture_interval() if measure_capture else None
        try:
            if name == 'papyrus' and (script := pex.routed_script(session.state, args)):
                diagnostics['metadataTransport'] = 'files.read'
                result = pex.describe(script, lambda query: request(port, 'api/tool/files', query, timeout=request_timeout))
            else:
                result = request(port, f'api/tool/{name}', args, timeout=request_timeout)
        finally:
            if measure_capture:
                diagnostics['captureOperationInterval'] = finish_capture_interval(capture_start)
    except Exception as error:
        if isinstance(error, HTTPResponseError):
            error.client_request_id = request_id
        session.log('tool-error', tool=name, args=args, clientRequestId=request_id,
                 error=str(error), elapsedMs=int((time.monotonic() - started) * 1000), **diagnostics)
        raise
    if official_menu and isinstance(result, dict):
        result = dict(result, menuObservationContract='official-menu-blockedBy')
        if omitted_flags:
            result['adapterWarnings'] = ['includeFlags unavailable in official DevBench; conservative menu names and blockedBy are used']
    session.log('tool', tool=name, args=args, result=result, clientRequestId=request_id, **diagnostics)
    if fenced:
        devbench_endpoint(session)
    if isinstance(result, dict) and (result.get('isError') or result.get('error')):
        raise ToolError(name, args, result, client_request_id=request_id)
    return result
