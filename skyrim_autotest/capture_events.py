"""Bind a strict original PNG to its provider event and the owned request."""
import re
import secrets

from .actor_domain import form
from .scenarios import json_equal


_TOPICS = {'capture.ready', 'capture.saved', 'capture.abandoned'}
VR_PNG_PROVIDER = 'autotest-vr-png'
VR_PNG_SOURCE = 'skyrim-vr-pre-interface-framebuffer'


def validate_descriptor(registry):
    tools = registry.get('tools') if type(registry) is dict else None
    rows = [row for row in tools if type(row) is dict and row.get('name') == 'capture'] if type(tools) is list else []
    schema = rows[0].get('inputSchema') if len(rows) == 1 else None
    props = schema.get('properties') if type(schema) is dict else None
    if (type(props) is not dict or type(props.get('requireProviderEvent')) is not dict
            or props['requireProviderEvent'].get('type') != 'boolean'):
        raise ValueError('DevBench capture does not declare strict provider-event completion')
    return rows[0]


def _cursor(state):
    from .initial_world import current_transition_key
    transition = state.get(current_transition_key(state), {})
    cursor = transition.get('cursor')
    if type(cursor) is not int or cursor < 0:
        raise ValueError('Capture needs the contiguous owned world event cursor')
    return cursor


def begin(backend, checkpoint, cell):
    from .initial_world import current_transition_key

    backend.guard_world()
    state = backend.s.state
    return {'checkpointId': checkpoint, 'runId': secrets.randbelow(2**31 - 1) + 1, 'cursor': _cursor(state),
            'port': state['port'], 'game': dict(state['game']), 'worldGeneration': state['ownedWorldGeneration'],
            'expectedCellFormID': int(form(cell), 16), 'transitionKey': current_transition_key(state)}


def _request_id(value, intent):
    prefix = f'{intent["checkpointId"]}#{intent["runId"]}#'
    if type(value) is not str or not value.startswith(prefix):
        return False
    serial = value[len(prefix):]
    return re.fullmatch(r'(?:0|[1-9][0-9]{0,19})', serial) is not None and int(serial) < 2**64


def finish(backend, intent):
    from .initial_world import current_transition_key

    batch = backend.guard_world()
    state = backend.s.state
    end = _cursor(state)
    if any(state.get(key) != intent[key] for key in ('game', 'port')):
        raise ValueError('Capture lost the owned game or endpoint')
    if (state.get('ownedWorldGeneration') != intent['worldGeneration']
            or current_transition_key(state) != intent['transitionKey']):
        raise ValueError('Capture crossed an owned world transition')
    return event_window(intent, end, batch)


def event_window(intent, end, batch):
    from .owned_saves import lifecycle

    baseline = intent['cursor']
    if (type(batch) is not list or end != baseline + len(batch)
            or any(type(row) is not dict or type(row.get('seq')) is not int or row['seq'] != baseline + index
                   for index, row in enumerate(batch, 1))):
        raise ValueError('Capture event interval is incomplete')
    if any(row.get('topic') == 'scene.cellLoaded' or lifecycle(row) in ('newGame', 'preLoadGame', 'postLoadGame')
           for row in batch):
        raise ValueError('Capture event interval includes a cell or world transition')
    rows = [row for row in batch if row.get('topic') in _TOPICS and type(row.get('data')) is dict
            and _request_id(row['data'].get('requestId'), intent)]
    return {'cursorBefore': baseline, 'cursorAfter': end, 'matchingEvents': rows}


def verify(intent, window, receipt, image):
    """Require one renderer completion followed by its matching DevBench receipt."""
    request = receipt.get('requestId')
    if (not _request_id(request, intent) or type(receipt.get('runId')) is not int
            or receipt['runId'] != intent['runId'] or receipt.get('readyBy') != 'event'
            or type(receipt.get('cellFormID')) is not int or receipt['cellFormID'] != intent['expectedCellFormID']):
        raise ValueError('Capture receipt does not bind the owned request and expected scene')
    rows = window['matchingEvents']
    if [row['topic'] for row in rows] != ['capture.ready', 'capture.saved']:
        raise ValueError('Expected exactly one provider readiness event followed by one saved capture receipt')
    ready, saved = (row['data'] for row in rows)
    if (ready.get('requestId') != request or ready.get('ok') is not True or ready.get('uiExcluded') is not True
            or type(ready.get('renderFrame')) is not int or not 0 < ready['renderFrame'] < 2**64
            or any(type(ready.get(key)) is not int or ready[key] != image[key] for key in ('width', 'height'))
            or not json_equal(saved, receipt)):
        raise ValueError('Renderer frame, HUD state, dimensions or saved event do not match the original capture')
    result = {'renderFrame': ready['renderFrame'], 'readySequence': rows[0]['seq'], 'savedSequence': rows[1]['seq'],
              'source': 'registered provider readiness event and owned DevBench capture receipt'}
    if receipt.get('provider') == VR_PNG_PROVIDER:
        path = ready.get('path')
        if (ready.get('imageSource') != VR_PNG_SOURCE or type(path) is not str
                or not path or path != receipt.get('path')):
            raise ValueError('VR original PNG requires its pre-interface framebuffer source and exact output path')
        result['imageSource'] = ready['imageSource']
    return result


def require_capture_registration(registry, provider, pin):
    from .restart_budget import digest

    rows = registry.get('extensions') if type(registry) is dict else None
    if type(rows) is not list or len(rows) > 512:
        raise ValueError('Original capture registry is unavailable')
    selected = [row for row in rows if type(row) is dict and type(row.get('kind')) is str
                and row['kind'].casefold() == provider.casefold()]
    descriptor = selected[0].get('descriptor') if len(selected) == 1 and selected[0]['kind'] == provider else None
    if type(descriptor) is not dict or digest(descriptor) != pin['descriptorSha256']:
        raise ValueError('Original capture provider is absent or has a different descriptor')


def validate_capture_receipt(receipt, photo_id, size, info):
    request_id = receipt.get('requestId')
    if (receipt.get('kind') != 'screenshot' or receipt.get('checkpointId') != photo_id
            or type(request_id) is not str or not request_id.startswith(photo_id + '#')
            or type(receipt.get('bytes')) is not int or receipt['bytes'] != size
            or any(key in receipt and (type(receipt[key]) is not int or receipt[key] != info[key])
                   for key in ('width', 'height'))):
        raise ValueError('Original PNG does not match the provider capture receipt')
