"""Evidence for one ordinary VR activation of a disposable reference."""

import math
import time

from . import hardware
from .reference_state import form


PRESS_LEASE_SECONDS = .45
SAMPLE_WINDOW_SECONDS = .18
MIN_HOLD_SECONDS = .10


def _integer(value):
    return type(value) is int and value > 0


def _reference(row, requested, generation):
    identity = row.get('identity')
    if (row.get('status') != 'available' or type(identity) is not dict
            or form(identity.get('form')) != form(requested)
            or not _integer(identity.get('loadGeneration')) or identity['loadGeneration'] != generation
            or not _integer(identity.get('runtimeHandle'))):
        raise ValueError('Exact VR pickup reference identity unavailable')
    return identity['runtimeHandle']


def read_sample(backend, reference, base, previous=None):
    from .platform_client import owned_world

    world = owned_world(backend)
    raw = backend.call('inspect', {'kind': 'world_observer', 'refs': ['0x00000014', reference]})
    sample = reference_sample(raw, world, reference, base, previous)
    if owned_world(backend) != world:
        raise ValueError('Owned world changed during VR pickup observation')
    return sample


def reference_sample(raw, world, reference, base, previous=None):
    """Describe one Observer player/reference pair without using a live endpoint."""
    if (type(raw) is not dict or raw.get('ok') is not True or raw.get('phase') != 'skse_main_thread_task'
            or raw.get('space') != 'world' or raw.get('units') != 'skyrim_engine_units'
            or type(raw.get('sessionId')) is not str or not raw['sessionId']
            or any(not _integer(raw.get(key)) for key in ('loadGeneration', 'sampleId', 'producerMonotonicNs'))
            or type(raw.get('refs')) is not list or len(raw['refs']) != 2
            or any(type(row) is not dict for row in raw['refs'])):
        raise ValueError('Coherent VR pickup sample unavailable')
    generation = raw['loadGeneration']
    player, item = raw['refs']
    player_handle = _reference(player, '0x00000014', generation)
    cell = form(player.get('cellForm'))
    if (player.get('baseForm') != '0x00000007' or player.get('loaded3D') is not True
            or player.get('deleted') is not False or player.get('disabled') is not False):
        raise ValueError('Exact loaded player unavailable for VR pickup')
    sample = {'world': world, 'sessionId': raw['sessionId'], 'loadGeneration': generation,
              'sampleId': raw['sampleId'], 'producerMonotonicNs': raw['producerMonotonicNs'],
              'playerHandle': player_handle, 'cell': cell,
              'itemHandle': previous['itemHandle'] if previous is not None else None, 'itemInWorld': False,
              'raw': raw}
    if previous is not None:
        if (any(sample[key] != previous[key] for key in ('world', 'sessionId', 'loadGeneration', 'playerHandle', 'cell'))
                or any(sample[key] <= previous[key] for key in ('sampleId', 'producerMonotonicNs'))):
            raise ValueError('VR pickup sample is stale or refers to a different owned world or player')
    if item.get('status') == 'available':
        handle = _reference(item, reference, generation)
        if ((previous is not None and handle != previous['itemHandle']) or form(item.get('baseForm')) != form(base)
                or any(type(item.get(key)) is not bool for key in ('loaded3D', 'deleted', 'disabled'))):
            raise ValueError('The VR pickup fixture changed incarnation or base')
        sample['itemHandle'] = handle
        sample['itemInWorld'] = item['loaded3D'] and not item['deleted'] and not item['disabled']
        if sample['itemInWorld'] and form(item.get('cellForm')) != cell:
            raise ValueError('Loaded VR pickup fixture is outside the owned player cell')
    elif (previous is None or item.get('status') != 'unavailable' or 'identity' in item
          or form(item.get('form')) != form(reference) or item.get('reason') != 'Reference not resolved'):
        raise ValueError('The VR pickup fixture absence is unverified')
    if previous is None and not sample['itemInWorld']:
        raise ValueError('The VR pickup fixture was not loaded and enabled before input')
    return sample


def exact_selection(sample, reference, role):
    picking = sample['raw'].get('vrPicking')
    if (type(picking) is not dict or picking.get('status') != 'available'
            or picking.get('phase') != 'skse_main_thread_task'
            or picking.get('space') != 'world' or picking.get('units') != 'skyrim_engine_units'):
        return False
    devices = picking.get('devices')
    device = devices.get(role) if type(devices) is dict else None
    if type(device) is not dict or device.get('targetStatus') != 'available' or not sample['itemInWorld']:
        return False
    target = device.get('target')
    try:
        return (type(target) is dict and form(target.get('form')) == form(reference)
                and _integer(target.get('runtimeHandle')) and target['runtimeHandle'] == sample['itemHandle']
                and _integer(target.get('loadGeneration')) and target['loadGeneration'] == sample['loadGeneration'])
    except ValueError:
        return False


def binding_identity(binding):
    return {key: binding[key] for key in ('role', 'primaryRole', 'key', 'event', 'device', 'mapping')}


def input_matches(observed, expected, role):
    if role not in ('left', 'right'):
        return False
    for hand in ('left', 'right'):
        device = observed.get(hand) if type(observed) is dict else None
        actual = device.get('controller') if type(device) is dict and device.get('valid') is True else None
        command = expected[hand]['controller']
        if (type(actual) is not dict or type(actual.get('pressed')) is not int
                or actual['pressed'] != command['pressed'] or type(actual.get('touched')) is not int
                or actual['touched'] != command['touched']):
            return False
        axes = actual.get('axes')
        wanted_axes = command['axes']
        if (type(axes) is not list or len(axes) != len(wanted_axes)
                or any(type(pair) is not list or len(pair) != 2
                       or any(type(value) not in (float, int) or not math.isfinite(value) for value in pair)
                       or math.dist(pair, wanted) > .04
                       for pair, wanted in zip(axes, wanted_axes, strict=True))):
            return False
    return True


def tap(session, controller, frame, role):
    """Hold using the driver's own deadline. Never run diagnostics during the press."""
    observed = None
    request = {'device': 'vrTrackedSet', 'action': 'observe'}
    with controller.scope():
        active = controller.publish(frame, PRESS_LEASE_SECONDS)
        remaining = (active['initialPublication']['expiresTickMs'] - hardware.tick_ms()) / 1000
        if remaining <= .025:
            raise TimeoutError('VR pickup press expired before it could be observed')
        start = time.monotonic()
        end = start + min(remaining, SAMPLE_WINDOW_SECONDS)
        observed = session.tool('input', request, timeout=end-start, deadline=end)['frame']
        time.sleep(max(0., min(MIN_HOLD_SECONDS, remaining) - (time.monotonic() - start)))
    expected_neutral = hardware.neutral()
    release_deadline = time.monotonic() + .5
    while True:
        released = session.tool('input', request, timeout=.5, deadline=release_deadline)['frame']
        neutral = input_matches(released, expected_neutral, role)
        if neutral or time.monotonic() + .04 >= release_deadline:
            break
        time.sleep(.03)
    return {'driverInput': active, 'driverNeutral': controller.release_receipt,
            'observedPress': observed, 'observedRelease': released,
            'physicalPressObserved': input_matches(observed, frame, role),
            'physicalReleaseObserved': neutral}


def input_edges(recording, binding):
    rows = recording.get('activityEvents')
    if type(rows) is not list:
        rows = []
    matching = [row for row in rows
                if type(row) is dict and row.get('kind') == 'input' and row.get('eventType') == 'button'
                and row.get('userEvent') == binding['event'] and row.get('device') == binding['device']
                and type(row.get('idCode')) is int and row['idCode'] == binding['key']]
    names = [row.get('state') for row in matching]
    complete = (len(names) >= 2 and names[0] == 'down' and names[-1] == 'up'
                and all(name == 'held' for name in names[1:-1])
                and all(_integer(row.get('seq')) and type(row.get('tMs')) is int and row['tMs'] >= 0
                        for row in matching)
                and all(previous['seq'] < current['seq'] and previous['tMs'] <= current['tMs']
                        for previous, current in zip(matching, matching[1:]))
                and matching[0]['tMs'] < matching[-1]['tMs'])
    return {'complete': complete, 'events': matching,
            'basis': 'observed engine input-bus down and up for the loaded binding'}
