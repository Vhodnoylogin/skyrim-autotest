"""Read native wand and headset geometry independently of injected OpenVR poses."""
import math

from . import inspect_dependencies, vr_pickup
from .platform_math import world_translation
from .reference_state import form


KIND = 'world_observer'
PLAYER = '0x00000014'
QUERY = {'kind': KIND, 'refs': [PLAYER], 'timeoutMs': 100}
_ROLES = {'left': 'leftWand', 'right': 'rightWand', 'head': 'uprightHmd'}


def target_query(reference):
    return {**QUERY, 'refs': [PLAYER, reference]}


def require_configuration(configuration):
    declaration = configuration.get('inspect_dependencies', {}).get(KIND)
    modules = {name.casefold() for name in declaration['modules']} if declaration else set()
    if declaration and configuration.get('bridge_environment') and declaration.get('devbenchSource') == 'bridge':
        modules.add('devbench.dll')
    if not {'devbench.dll', 'skyrimworldobserver.dll'} <= modules:
        raise ValueError('Virtual Vive world observation requires a pinned World Observer inspect dependency')


def _target(raw, fixture, player):
    row = raw['refs'][1]
    handle = vr_pickup._reference(row, fixture['reference'], raw['loadGeneration'])
    incarnation = {'sessionId': raw['sessionId'], 'loadGeneration': raw['loadGeneration'], 'runtimeHandle': handle}
    if (incarnation != fixture['incarnation'] or form(row.get('baseForm')) != form(fixture['base'])
            or form(row.get('cellForm')) != form(player['cellFormId']) or row.get('loaded3D') is not True
            or row.get('deleted') is not False or row.get('disabled') is not False):
        raise ValueError('Native VR motion target lost its created actor identity, cell or loaded scene')
    return {'reference': fixture['reference'], 'base': fixture['base'], 'runtimeHandle': handle,
            'cellFormId': player['cellFormId'],
            'positionGameUnits': world_translation({'translation': row.get('position')})}


def sample(raw, previous=None, *, fixture=None):
    """Normalize a fresh main-thread snapshot of the same player and VR rig."""
    if (type(raw) is not dict or type(raw.get('schemaVersion')) is not int or raw['schemaVersion'] != 1
            or raw.get('ok') is not True or raw.get('phase') != 'skse_main_thread_task'
            or raw.get('space') != 'world' or raw.get('units') != 'skyrim_engine_units'
            or any(type(raw.get(key)) is not str or not raw[key] for key in ('sessionId', 'observerVersion'))
            or any(type(raw.get(key)) is not int or raw[key] <= 0
                   for key in ('loadGeneration', 'sampleId', 'producerMonotonicNs'))
            or type(raw.get('refs')) is not list or len(raw['refs']) != (1 if fixture is None else 2)
            or any(type(row) is not dict for row in raw['refs'])):
        raise ValueError('Native VR hand world sample is unavailable')
    player = raw['refs'][0]
    handle = vr_pickup._reference(player, PLAYER, raw['loadGeneration'])
    if (form(player.get('baseForm')) != 7 or player.get('loaded3D') is not True
            or player.get('deleted') is not False or player.get('disabled') is not False):
        raise ValueError('The loaded Skyrim VR player is unavailable for hand observation')
    actor = {'formId': PLAYER, 'runtimeHandle': handle, 'cellFormId': f'0x{form(player.get("cellForm")):08X}'}
    picking = raw.get('vrPicking')
    if (type(picking) is not dict or picking.get('status') != 'available'
            or any(picking.get(key) != raw[key] for key in ('phase', 'space', 'units'))
            or type(picking.get('nodes')) is not dict):
        raise ValueError('Native Skyrim VR wand and HMD transforms are unavailable')
    nodes = {}
    for role, native_role in _ROLES.items():
        row = picking['nodes'].get(native_role)
        if (type(row) is not dict or row.get('status') != 'available'
                or type(row.get('name')) is not str or not row['name'] or type(row.get('world')) is not dict):
            raise ValueError('VR world observation is missing the ' + role + ' node')
        nodes[role] = {'name': row['name'], 'positionGameUnits': world_translation(row['world'])}
    current = {key: raw[key] for key in ('observerVersion', 'sessionId', 'loadGeneration',
                                         'sampleId', 'producerMonotonicNs')}
    current.update(player=actor, nodes=nodes, raw=raw)
    if fixture is not None:
        current['target'] = _target(raw, fixture, actor)
    if previous is not None and (
            any(current[key] != previous[key] for key in ('observerVersion', 'sessionId', 'loadGeneration', 'player'))
            or any(current[key] <= previous[key] for key in ('sampleId', 'producerMonotonicNs'))
            or any(nodes[role]['name'] != previous['nodes'][role]['name'] for role in _ROLES)):
        raise ValueError('Native VR hand sample is stale or uses a different player, rig or world')
    return current


def observe(backend, previous=None, *, deadline=None, fixture=None):
    query = QUERY if fixture is None else target_query(fixture['reference'])
    raw = inspect_dependencies.observe(backend.s, query, backend.end if deadline is None else deadline)
    return sample(raw, previous, fixture=fixture)


def displacement(before, after):
    distances = {role: math.dist(before['nodes'][role]['positionGameUnits'], after['nodes'][role]['positionGameUnits'])
                 for role in _ROLES}
    if any(not math.isfinite(distance) for distance in distances.values()):
        raise ValueError('Native VR hand displacement is outside the finite domain')
    return distances
