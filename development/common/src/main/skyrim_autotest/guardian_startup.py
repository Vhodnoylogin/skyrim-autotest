"""Admission of the independent guardian before the runner mutates the game environment."""
import os
from pathlib import Path
import subprocess
import time
import uuid

from .session_guard import Blocked
from .storage import atomic_json, read_json


def start(session, timeout=12):
    from . import native
    from .runner import guardian_command

    if 'guardianStartup' in session.state:
        raise Blocked('Guardian startup was already requested; no replay')
    nonce = uuid.uuid4().hex
    intent = {'nonce': nonce, 'status': 'spawn_requested', 'requestedAt': time.time()}
    session.state['guardianStartup'] = intent
    session.save()
    child = subprocess.Popen(guardian_command(session.dir, nonce), creationflags=subprocess.CREATE_NO_WINDOW,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    intent.update(pid=child.pid, status='awaiting_readiness')
    session.save()
    deadline = time.monotonic() + timeout
    path = session.dir / 'guardian-ready.json'
    while time.monotonic() < deadline:
        exit_code = child.poll()
        if exit_code is not None:
            intent.update(status='exited_before_ready', exitCode=exit_code)
            raise Blocked(f'Independent guardian exited before readiness (code {exit_code})')
        try:
            receipt = read_json(path)
        except (FileNotFoundError, PermissionError) as error:
            # Windows may briefly deny a read while the child publishes its receipt.
            # Keep the same child, nonce and deadline. Verify the first readable reply.
            if isinstance(error, PermissionError):
                intent['accessDenials'] = intent.get('accessDenials', 0) + 1
            time.sleep(.05)
            continue
        identity = native.identity(child.pid)
        if (not isinstance(receipt, dict) or receipt.get('schemaVersion') != 1
                or receipt.get('runId') != session.state['id'] or receipt.get('nonce') != nonce
                or receipt.get('runner') != session.state['runner'] or not identity
                or receipt.get('guardian') != identity or child.poll() is not None):
            intent.update(status='readiness_mismatch')
            raise Blocked('Independent guardian readiness does not match the launched process and run')
        if time.monotonic() >= deadline:
            break
        intent.update(status='ready', identity=identity, readyAt=time.time())
        session.save()
        session.log('guardian-ready', guardian=identity, runId=session.state['id'])
        return
    intent.update(status='readiness_timeout')
    if denials := intent.get('accessDenials'):
        raise Blocked(f'Independent guardian readiness timed out (receipt access denied {denials} times)')
    raise Blocked('Independent guardian did not prove readiness before the deadline')


def startup_intent(state, nonce):
    intent = state.get('guardianStartup')
    if intent is None and nonce is None:
        return None  # Old sessions use the retained guardian protocol.
    if not isinstance(intent, dict) or not nonce or intent.get('nonce') != nonce:
        raise ValueError('Guardian startup nonce differs from the run intent')
    return intent


def acknowledge(directory, state, intent):
    from . import native

    identity = native.identity(os.getpid())
    if not identity or intent.get('pid') != identity['pid']:
        raise ValueError('Guardian cannot prove its process identity')
    atomic_json(Path(directory) / 'guardian-ready.json', {
        'schemaVersion': 1, 'runId': state['id'], 'nonce': intent['nonce'],
        'runner': state['runner'], 'guardian': identity,
    })
