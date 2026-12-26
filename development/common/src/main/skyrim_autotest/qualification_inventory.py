"""Corroborate the native UI pulses used by one archived Inventory action."""

import re

from .platform import _inventory_binding
from .semantic_companion import canonical_hash as digest
from .se_gameplay import INPUT_CONTRACT, _verify_keyboard_tap
from .skyui_navigation import SCANCODES


_TRANSITION_CONTROLS = {
    'inventory-open': ('open', 'Quick Inventory', 'Gameplay'),
    'inventory-close': ('close', 'Cancel', 'MenuMode'),
}
_REQUEST_ID = re.compile(r'[0-9a-f]{32}')


def _requested_pulses(action, request, result):
    if action == 'inventory-navigate-skyui':
        for step in result['inputSteps']:
            direction = step['movement']['direction']
            if direction not in ('left', 'right', 'up', 'down') or type(step.get('input')) is not dict:
                raise ValueError('Inventory navigation contains an unknown movement or input request')
            yield (SCANCODES[direction], step['beforeDispatchObservation'], step['after'],
                   step['inputReceipt'], step['input'])
        return

    before = result['beforeObservation']
    if action in _TRANSITION_CONTROLS:
        direction, event, context = _TRANSITION_CONTROLS[action]
        raw = before['providerObservation']['inventory'].get('transitionControls', {})
        key = _inventory_binding(raw.get(direction), event, context)['scancode']
    elif request.get('skyUi') is True:
        key = SCANCODES['accept']
    else:
        raw = before['providerObservation']['inventory']
        key = _inventory_binding(raw.get('activation'), 'Accept', 'MenuMode')['scancode']
    yield (key, before, result['afterObservation'], result['inputReceipt'], None)


def verify_pulses(slot, run_id):
    """Use original native requests, executor checkpoints and neutral status reads."""
    proof, result = slot['proof'], slot['raw']
    action, request = slot['inventoryAction'], slot['declared']['args']['request']
    returned = proof['journal']['returnedLine']
    sample_lines = {row['result']['sampleId']: line for line, row in slot['inventoryRows']}
    pulses, markers, neutral_lines = [], [], []
    for line, row in slot['inventoryInputRows']:
        if line >= returned:
            raise ValueError('Inventory input evidence occurs after its outer response')
        if row['kind'] == 'se-inventory-input':
            markers.append((line, row))
            continue
        if row['kind'] != 'tool' or type(row.get('args')) is not dict:
            raise ValueError('Inventory contains a failed or malformed native input request')
        wire = row['args']
        if wire.get('action') == 'status':
            status = row.get('result')
            if (wire != {'action': 'status'} or type(status) is not dict or status.get('contract') != INPUT_CONTRACT
                    or status.get('ready') is not True or status.get('held') != []):
                raise ValueError('Inventory has no neutral native keyboard readback')
            neutral_lines.append(line)
        elif wire.get('action') == 'tapUi':
            pulses.append((line, row))
        elif wire != {'action': 'capabilities'}:
            raise ValueError('Inventory contains an undeclared native input request')

    expected = list(_requested_pulses(action, request, result))
    if not len(pulses) == len(markers) == len(expected):
        raise ValueError('Inventory lacks exactly its declared native UI pulses and checkpoints')
    if action == 'inventory-navigate-skyui':
        count = result['inventory']['navigation']['inputCount']
        if type(count) is not int or count != len(pulses):
            raise ValueError('Inventory navigation input count differs from the original pulses')

    owner = 'autotest-' + run_id
    output, seen = [], set()
    previous_generation = 0
    previous_after = 0
    for (line, native), (marker_line, marker), (key, before, after, receipt, recorded_wire) in zip(
            pulses, markers, expected, strict=True):
        dispatch_id = native.get('clientRequestId')
        wire = {'device': 'keyboard', 'action': 'tapUi', 'key': key, 'owner': owner, 'durationMs': 50}
        before_line = sample_lines[before['providerObservation']['sampleId']]
        after_line = sample_lines[after['providerObservation']['sampleId']]
        before_status = [n for n in neutral_lines if previous_after <= n < before_line]
        after_status = [n for n in neutral_lines if marker_line < n < after_line]
        if (type(dispatch_id) is not str or not _REQUEST_ID.fullmatch(dispatch_id) or dispatch_id in seen
                or not before_line < line < marker_line < after_line
                or not before_status or not after_status or marker.get('actionId') != request['actionId']
                or digest(marker.get('before')) != digest(before) or digest(marker.get('receipt')) != digest(receipt)
                or digest(native.get('result')) != digest(receipt) or digest(native['args']) != digest(wire)
                or (recorded_wire is not None and digest(recorded_wire) != digest(wire))):
            raise ValueError('Inventory native pulse differs from its scoped request, samples or checkpoint')
        _verify_keyboard_tap(receipt, key, owner, 'tapUi')
        generation = receipt['down']['generation']
        if generation <= previous_generation:
            raise ValueError('Inventory native pulse generation was reused or reordered')
        seen.add(dispatch_id)
        previous_generation, previous_after = generation, after_line
        output.append({'nativeReplyLine': line, 'checkpointLine': marker_line, 'beforeSampleLine': before_line,
                       'afterSampleLine': after_line, 'neutralBeforeLine': before_status[-1],
                       'neutralAfterLine': after_status[0], 'scancode': key, 'generation': generation})
    return output
