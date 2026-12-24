"""Collect one owned DevBench input recording without leaving its source artifact."""
import hashlib
import uuid
from contextlib import contextmanager
import json
import re
from pathlib import Path
from . import runner

def start(session):
    status=session.tool('record', {'action':'status'})
    if status.get('recording') is not False or status.get('state') != 'idle':
        raise AssertionError('Input activity recorder is not idle; foreign recording untouched')
    result=session.tool('record', {'action':'start', 'intervalMs':50,
                                  'correlationId':session.state['id']})
    if result.get('recording') is not True or result.get('correlationId') != session.state['id']:
        raise AssertionError('Owned input activity start unavailable')
    session.log('pickup-input-activity-start', result=result)

def collect(session, result, *, button_token=None):
    if button_token is not None and not re.fullmatch('[0-9a-f]{32}', button_token):
        raise ValueError('Invalid button recording token')
    correlation = session.state['id'] if button_token is None else session.state['id'] + '-' + button_token
    relative=result.get('path','').replace('\\','/')
    if (not re.fullmatch(r'Data/SKSE/Plugins/devbench/recordings/recording_[0-9]+\.json',relative)
            or result.get('meta',{}).get('correlationId') != correlation):
        raise AssertionError('Input activity output identity unavailable; no artifact removed')
    data_relative=Path(relative).relative_to('Data')
    provider_dirs = {Path(name.replace('\\','/')).parts[0]
                     for name in session.state.get('preflight', {}).get('dlls', {})
                     if Path(name.replace('\\','/')).name.casefold() == 'devbench.dll'}
    if len(provider_dirs) != 1:
        raise AssertionError('Pinned DevBench provider directory unavailable')
    roots=[runner.P.game, runner.P.overwrite, runner.P.mods/next(iter(provider_dirs))]
    paths=[roots[0]/relative]+[root/data_relative for root in roots[1:]]
    found=[]
    for path in paths:
        if path.is_file() and path.stat().st_size <= 8*1024*1024:
            blob=path.read_bytes()
            try: value=json.loads(blob)
            except (ValueError,UnicodeDecodeError): continue
            if value.get('meta',{}).get('correlationId') == correlation:
                found.append((path,blob,value))
    if len(found) != 1:
        raise AssertionError('Unique owned input recording unavailable; source artifacts preserved')
    path,blob,value=found[0]
    if value.get('meta',{}).get('format') != 'devbench-recording-3':
        raise AssertionError('Input recording format unavailable; source artifact preserved')
    name = 'pickup-input-recording.json' if button_token is None else f'vive-button-{button_token}.json'
    destination=session.dir/'evidence'/name
    destination.parent.mkdir(exist_ok=True)
    with destination.open('xb') as stream:
        stream.write(blob)
    digest=hashlib.sha256(blob).hexdigest()
    if destination.read_bytes() != blob or path.read_bytes() != blob:
        raise AssertionError('Input recording changed during evidence transfer; source preserved')
    # Remove only this newly generated, correlation-qualified file after copying.
    path.unlink()
    events=[e for e in value.get('activityEvents',[]) if e.get('kind')=='input']
    session.log('pickup-input-activity-collected' if button_token is None else 'vive-button-activity-collected', path=str(destination), sha256=digest,
                source=str(path), sourceRemoved=True, meta=value['meta'], inputEvents=events,
                domain='engine input event bus; not proof of downstream handler consumption')
    return value

def finish(session, *, require_complete=False):
    result = session.tool('record', {'action': 'stop'})
    session.log('pickup-input-activity-stop', result=result)
    recording = collect(session, result)
    if require_complete and result.get('limitReached') is not False:
        raise ValueError('Complete engine input activity was not recorded; original recording retained')
    return recording


@contextmanager
def button_activity(backend):
    session = backend.s
    token = uuid.uuid4().hex
    correlation = session.state['id'] + '-' + token
    status = backend.call('record', {'action': 'status'})
    if status.get('recording') is not False or status.get('state') != 'idle':
        raise ValueError('Recorder is not idle; no Vive button sent')
    start = backend.call('record', {'action': 'start', 'intervalMs': 50, 'correlationId': correlation})
    if start.get('recording') is not True or start.get('correlationId') != correlation:
        raise ValueError('Vive input recording ownership unavailable')
    summary = {}
    try:
        yield summary
    finally:
        # Neutral cleanup runs inside this scope, before any stop or disk read.
        current = session.tool('record', {'action': 'status'}, timeout=3)
        if current.get('recording') is not True or current.get('correlationId') != correlation:
            raise ValueError('Vive recording changed; no stop sent')
        stop = session.tool('record', {'action': 'stop'}, timeout=5)
        recording = collect(session, stop, button_token=token)
        events = recording.get('activityEvents', [])
        summary.update(correlationId=correlation, path=f'evidence/vive-button-{token}.json',
                       limitReached=stop.get('limitReached'),
                       inputEventCount=sum(event.get('kind') == 'input' for event in events))
