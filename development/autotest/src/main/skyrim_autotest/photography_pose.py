"""One sampled third-person skeleton pose per photo checkpoint."""
import math
import sys

from . import inspect_extension, observer_query
from .actor_domain import form


_TOLERANCES = ('translationTolerance', 'rotationTolerance', 'scaleTolerance')
_ROOT_BASIS = 'sampled_pointer_and_handle_changes_no_object_retention'


def _finite(value):
    # These are native floating-point observations. Test the range before
    # converting a JSON integer that could be larger than a Python float.
    return type(value) in (int, float) and -sys.float_info.max <= value <= sys.float_info.max


def _request(reference, bones):
    return {'refs': [reference], 'nodes': [
        {'ref': reference, 'name': bone, 'firstPerson': False} for bone in bones]}


def configuration(value):
    if type(value) is not dict or set(value) != {'bones', *_TOLERANCES}:
        raise ValueError('Photo pose requires explicit bones and translation, rotation and scale tolerances')
    bones = value['bones']
    if (type(bones) is not list or not 1 <= len(bones) <= 64
            or any(type(name) is not str or not name.strip() or not name.isprintable() for name in bones)
            or len(bones) != len(set(bones))):
        raise ValueError('Photo pose requires 1..64 unique printable bone names')
    request = _request('0xFFFFFFFF', bones)
    observer_query.validate({'kind': 'world_observer', 'action': 'snapshot', 'timeoutMs': 3000, **request}, 4, 'se')
    if any(not _finite(value[key]) or value[key] < 0 for key in _TOLERANCES) or value['rotationTolerance'] > 2:
        raise ValueError('Photo pose tolerances must be finite and nonnegative; rotation entries differ by at most 2')
    return {**value, 'bones': list(bones)}


def _transform(value):
    if type(value) is not dict:
        raise ValueError('Native bone transform unavailable')
    translation, rotation, scale = (value.get(key) for key in ('translation', 'rotationRowMajor', 'scale'))
    if (type(translation) is not list or len(translation) != 3 or type(rotation) is not list or len(rotation) != 9
            or not _finite(scale) or any(not _finite(item) for item in [*translation, *rotation])):
        raise ValueError('Native bone transform must contain a finite 3-vector, 3x3 rotation and scale')
    return {'translation': translation, 'rotationRowMajor': rotation, 'scale': scale}


def _geometry(raw):
    row = raw['refs'][0]
    root = row.get('rootIdentity')
    if (row.get('loaded3D') is not True or row.get('disabled') is not False or row.get('deleted') is not False
            or type(root) is not dict or type(root.get('sampledRootToken')) is not int or root['sampledRootToken'] <= 0
            or root.get('firstPerson') is not False or root.get('identityBasis') != _ROOT_BASIS
            or root.get('unobservedAddressReuseDetectable') is not False):
        raise ValueError('Sampled third-person skeleton root identity unavailable')
    bones = {}
    for node in raw['nodes']:
        if node.get('rootIdentity') != root:
            raise ValueError('Node and reference report different sampled skeleton root identities')
        bones[node['name']] = {space: _transform(node.get(space)) for space in ('local', 'world')}
    return root, bones


def measurement(raw, cursor, reference, incarnation, admission):
    if (raw.get('quality') != 'complete' or 'producerFrame' not in raw or raw['producerFrame'] is not None
            or raw.get('coherence') != {'mode': 'single_main_thread_task', 'physics': 'not_sampled', 'render': 'not_synchronized'}):
        raise ValueError('Complete sampled SE skeleton observation unavailable')
    root, bones = _geometry(raw)
    return {'reference': reference, 'incarnation': dict(incarnation), 'sample': cursor,
            'rootIdentity': root, 'bones': bones, 'observerVersion': raw['observerVersion'],
            'providerModule': admission['module'], 'inputSchemaSha256': admission['inputSchemaSha256'],
            'units': raw['units'], 'renderSynchronized': False}


def sample(b, reference, incarnation, policy, *, export, admission):
    """Use the pinned SE World Observer and retain its shared monotonic cursor."""
    if export.get('responseContract') != 'world-observer-v1' or export.get('provider') != 'world_observer':
        raise ValueError('Photo pose requires the pinned World Observer contract')
    if (type(incarnation) is not dict or type(incarnation.get('sessionId')) is not str or not incarnation['sessionId']
            or any(type(incarnation.get(key)) is not int or incarnation[key] <= 0
                   for key in ('loadGeneration', 'runtimeHandle'))):
        raise ValueError('Photo pose requires the exact native actor incarnation')
    reference = form(reference)
    state = b.s.state
    game, generation = state.get('game'), state.get('ownedWorldGeneration')
    if type(game) is not dict or not game or type(generation) is not int or generation <= 0:
        raise ValueError('Owned world identity unavailable for photo pose')
    game = dict(game)

    def guard():
        batch = b.guard_world()
        if state.get('game') != game or state.get('ownedWorldGeneration') != generation:
            raise ValueError('Owned world changed during photo pose observation')
        if isinstance(batch, list) and inspect_extension.retain_observer_lifecycle(state, game, generation, batch):
            b.s.save()

    guard()
    raw, cursor = inspect_extension.snapshot(b, export, _request(reference, policy['bones']), game, generation,
                                             admission, {int(reference, 16): incarnation})
    pose = measurement(raw, cursor, reference, incarnation, admission)
    guard()
    cursor['observerLifecycleSequence'] = inspect_extension.confirm_observer_epoch(state, cursor)
    b.remaining()
    state.setdefault('testExtensionReadCursors', {})['world_observer'] = cursor
    b.s.save()
    return pose


def matches(previous, current, policy):
    """Compare sampled poses with explicit tolerances, independently of read order."""
    identity_fields = ('reference', 'incarnation', 'rootIdentity', 'observerVersion', 'providerModule',
                       'inputSchemaSha256', 'units')
    if not previous or not current or any(previous.get(key) != current.get(key) for key in identity_fields):
        return False
    if any(previous['sample'][key] != current['sample'][key] for key in ('game', 'worldGeneration')):
        return False
    required = set(policy['bones'])
    if previous['bones'].keys() != required or current['bones'].keys() != required:
        return False
    for name in policy['bones']:
        for space in ('local', 'world'):
            a, b = previous['bones'][name][space], current['bones'][name][space]
            if (math.dist(a['translation'], b['translation']) > policy['translationTolerance']
                    or any(abs(x - y) > policy['rotationTolerance']
                           for x, y in zip(a['rotationRowMajor'], b['rotationRowMajor']))
                    or abs(a['scale'] - b['scale']) > policy['scaleTolerance']):
                return False
    return True
