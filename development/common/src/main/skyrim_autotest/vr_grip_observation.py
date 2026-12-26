"""Observe the loaded fixture and physical hand in one World Observer task."""

import math
import time

from . import inspect_extension, vr_pickup
from .api_contract import validate_observer_descriptor
from .platform_client import owned_world
from .initial_world import current_transition_key
from .platform_math import world_translation
from .reference_state import form
from .semantic_companion import canonical_hash as digest
from .semantic_companion import json_equal


PLAYER = '0x00000014'
BASE = '0x0006F993'
HAND = {'ref': PLAYER, 'name': 'NPC R Hand [RHnd]', 'firstPerson': True}
PHASES = ('before-grip', 'grip-held', 'after-release')
REGISTRY = {'kind': 'extensions'}
CAPABILITIES = {'kind': 'world_observer', 'action': 'capabilities'}


def request(reference):
    return {'kind': 'world_observer', 'refs': [PLAYER, reference], 'nodes': [HAND.copy()]}


def capability(registry, capabilities, image):
    descriptor = validate_observer_descriptor(registry)
    schema = descriptor['inputSchema']
    wire = request('0xFF000001')
    inspect_extension.require_registration(registry, 'world_observer', schema)
    if (not inspect_extension._matches(schema, wire) or not inspect_extension._matches(schema, CAPABILITIES)
            or type(capabilities) is not dict or not json_equal(capabilities.get('schemaVersion'), 1)
            or capabilities.get('ok') is not True or capabilities.get('readOnly') is not True
            or capabilities.get('phase') != 'skse_main_thread_task'
            or type(capabilities.get('sessionId')) is not str or not capabilities['sessionId']
            or type(capabilities.get('observerVersion')) is not str or not capabilities['observerVersion']
            or type(capabilities.get('domains')) is not dict
            or any(capabilities['domains'].get(name) is not True for name in ('references', 'nodes'))):
        raise ValueError('VR grip requires a read-only World Observer reference and hand-node schema')
    return {'provider': image, 'inputSchemaSha256': digest(schema),
            'sessionId': capabilities['sessionId'], 'observerVersion': capabilities['observerVersion']}


def admit(session, anchors):
    """Bind the exact staged Observer and registered geometry before entering the probe."""
    from .platform import Backend

    backend = Backend(session, time.monotonic() + 16)
    before = owned_world(backend)
    image = anchors['images']['skyrimworldobserver.dll']
    registry = backend.call('inspect', REGISTRY)
    observed = backend.call('inspect', CAPABILITIES)
    if (owned_world(backend) != before or inspect_extension._module(
            backend, before['game'], {'basename': 'SkyrimWorldObserver.dll', 'sha256': image['sha256']}) != image):
        raise ValueError('VR grip World Observer or the owned world changed during admission')
    proof = {'world': before, **capability(registry, observed, image)}
    session.state['vrGripCapability'] = proof
    session.save()
    session.log('vr-grip-observer-admitted', **proof)


def measure(raw, world, reference, admitted, previous=None):
    """Derive finite world positions from the original typed geometry for the same fixture."""
    sample = vr_pickup.reference_sample(raw, world, reference, BASE, previous)
    if (not sample['itemInWorld'] or not json_equal(raw.get('schemaVersion'), 1)
            or raw.get('observerVersion') != admitted['observerVersion']
            or sample['sessionId'] != admitted['sessionId']):
        raise ValueError('VR grip lost its loaded fixture or admitted World Observer session')
    query = request(reference)
    inspect_extension._observer_rows(query, raw, {})
    hand = world_translation(raw['nodes'][0]['world'])
    item = raw['refs'][1]
    origin = world_translation(item['sceneTransform'])
    position = world_translation({'translation': item.get('position')})
    distance = math.dist(hand, origin)
    if not math.isfinite(distance):
        raise ValueError('VR grip world positions are outside the finite distance domain')
    return {**sample, 'handWorldPosition': hand, 'referenceWorldPosition': position,
            'referenceSceneOrigin': origin, 'handToSceneOriginGameUnits': distance}


def collect(backend, reference, phase):
    """Persist each accepted read beside the original inspect reply."""
    session = backend.s
    admitted = session.state['vrGripCapability']
    samples = session.state.setdefault('vrGripGeometry', {})
    occupied = tuple(samples)
    if phase not in PHASES or occupied != PHASES[:PHASES.index(phase)]:
        raise ValueError('VR grip geometry requires one ordered sample per controller phase')
    previous = samples[occupied[-1]] if occupied else None
    world = owned_world(backend)
    image = admitted['provider']
    pin = {'basename': 'SkyrimWorldObserver.dll', 'sha256': image['sha256']}
    if not json_equal(admitted['world']['game'], world['game']) or inspect_extension._module(backend, world['game'], pin) != image:
        raise ValueError('VR grip World Observer or owned process changed after admission')
    observed = measure(backend.call('inspect', request(reference)), world, reference, admitted, previous)
    if (owned_world(backend) != world
            or observed['cell'] != form(session.state[current_transition_key(session.state)]['scene']['cell']['formId'])):
        raise ValueError('Owned world or fixture cell changed during VR grip geometry observation')
    samples[phase] = observed
    session.save()
    session.log('vr-grip-geometry', stage=phase, sampleId=observed['sampleId'],
                producerMonotonicNs=observed['producerMonotonicNs'], runtimeHandle=observed['itemHandle'],
                worldGeneration=world['worldGeneration'])
    return observed
