"""Provider admission and correlated camera measurements for SE fixture photography."""
import copy
import re
import time

from . import inspect_extension, photography_region
from .restart_budget import digest


_PROVIDER = 'autotest_se_photography'
_DLL = 'AutotestSEPhotographyObserver.dll'
_FLAT_PROJECTION = 'primary-flat-ni-camera-world-to-cam'
_INPUT_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['kind', 'action'],
    'properties': {'kind': {'const': _PROVIDER}, 'action': {'enum': ['snapshot', 'capabilities']},
                   'actor': {'type': 'string', 'pattern': '^0x[0-9a-fA-F]{1,8}$'},
                   'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
                   'requestNonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}},
}
_REGIONAL_SCHEMA = {**_INPUT_SCHEMA, 'properties': {**_INPUT_SCHEMA['properties'],
                                                 'region': photography_region.WIRE_SCHEMA}}


def configuration(value):
    from .photography_pose import configuration as pose_policy

    required = {'readbackSha256', 'devbenchSha256', 'observer', 'pose'}
    if type(value) is not dict or not required <= set(value) <= required | {'capture', 'regionProjection'}:
        raise ValueError('SE photography needs its readback, DevBench, World Observer and pose policies')
    for key in ('readbackSha256', 'devbenchSha256'):
        if type(value[key]) is not str or not re.fullmatch(r'[0-9a-f]{64}', value[key]):
            raise ValueError('SE photography DLL pins require lowercase SHA-256')
    observer = value['observer']
    if (type(observer) is not dict or observer.get('kind') != inspect_extension.KIND
            or observer.get('provider') != 'world_observer'):
        raise ValueError('SE photography requires the pinned World Observer inspect export')
    pose_policy(value['pose'])
    if 'regionProjection' in value and value['regionProjection'] != photography_region.CAPABILITY:
        raise ValueError('Unsupported SE regional photography projection contract')
    inspect_extension.validate_export(observer)
    inspect_extension.validate_request(observer, pose_query(value), 'se', 5)
    if 'capture' in value:
        capture = value['capture']
        if (type(capture) is not dict or set(capture) != {'basename', 'sha256', 'descriptorSha256'}
                or not inspect_extension._name(capture['basename'], inspect_extension._DLL)
                or not inspect_extension._name(capture['sha256'], inspect_extension._SHA256)
                or not inspect_extension._name(capture['descriptorSha256'], inspect_extension._SHA256)):
            raise ValueError('SE photography capture needs a DLL and exact registry descriptor pin')


def pose_query(policy):
    return {'refs': ['0x00000014'], 'nodes': [
        {'ref': '0x00000014', 'name': name, 'firstPerson': False} for name in policy['pose']['bones']]}


def export(sha256, *, regional=False):
    return {'kind': inspect_extension.KIND, 'provider': _PROVIDER,
            'providerVersion': '1.1.0' if regional else '1.0.0',
            'providerModule': {'basename': _DLL, 'sha256': sha256},
            'inputSchema': _REGIONAL_SCHEMA if regional else _INPUT_SCHEMA,
            'inputs': ['actor', 'region'] if regional else ['actor'], 'responseContract': 'owned-snapshot-v2',
            'resultTypes': {'actor.reference': 'string', 'actor.runtimeHandle': 'integer',
                            'camera.worldToCam': 'number[]', 'projectionSource': 'string'}}


def _context(state, policy):
    return {'game': copy.deepcopy(state.get('game')), 'worldGeneration': state.get('ownedWorldGeneration'),
            'port': state.get('port'), 'policySha256': digest(policy)}


def require_capture_registration(registry, provider, pin):
    rows = registry.get('extensions') if type(registry) is dict else None
    if type(rows) is not list or len(rows) > 512:
        raise ValueError('SE photography capture registry is unavailable')
    selected = [row for row in rows if type(row) is dict and type(row.get('kind')) is str
                and row['kind'].casefold() == provider.casefold()]
    descriptor = selected[0].get('descriptor') if len(selected) == 1 and selected[0]['kind'] == provider else None
    if type(descriptor) is not dict or digest(descriptor) != pin['descriptorSha256']:
        raise ValueError('SE photography capture provider is absent or has a different descriptor')


def _capture(backend, game, provider, pin):
    require_capture_registration(backend.call('capture', {'kind': 'extensions'}), provider, pin)
    return inspect_extension._module(backend, game, pin)


def _open_shaders_sdr(backend):
    rows = backend.call('openshaders.feature', {'action': 'list'})
    if (type(rows) is not list or len(rows) > 512
            or any(type(row) is not dict or type(row.get('shortName')) is not str for row in rows)):
        raise ValueError('Open Shaders feature state is unavailable')
    features = {row['shortName']: row for row in rows}
    if len(features) != len(rows):
        raise ValueError('Open Shaders feature state is ambiguous')
    for name in ('Screenshot', 'HDRDisplay'):
        feature = features.get(name, {})
        if feature.get('loaded') is not True or type(feature.get('version')) is not str or not feature['version']:
            raise ValueError('Open Shaders SDR capture requires the loaded ' + name + ' feature')
    if features.get('Upscaling', {}).get('loaded', False) is not False:
        raise ValueError('The selected Open Shaders original capture requires disabled Upscaling')
    hdr = backend.call('openshaders.feature', {'action': 'get', 'shortName': 'HDRDisplay'})
    if type(hdr) is not dict or hdr.get('enableHDR') is not False or hdr.get('hdrAutoDetected') is not True:
        raise ValueError('Open Shaders capture requires SDR and settled display detection')
    return {'Screenshot': features['Screenshot']['version'], 'HDRDisplay': features['HDRDisplay']['version'],
            'enableHDR': False, 'hdrAutoDetected': True, 'upscalingLoaded': False}


def qualify(session, policy, capture_provider, deadline):
    """Bind the declared providers to the common gameplay epoch before fixture actions."""
    from .platform import Backend
    from .runner import request
    from .capture_events import validate_descriptor

    backend = Backend(session, deadline)
    state = session.state
    backend.guard_world()
    context = _context(state, policy)
    session.log('se-photography-admission-started', context=context)
    game = context['game']
    devbench_pin = {'basename': 'DevBench.dll', 'sha256': policy['devbenchSha256']}
    devbench = inspect_extension._module(backend, game, devbench_pin)
    registry = backend.call('inspect', {'kind': 'extensions'})
    regional = 'regionProjection' in policy
    camera_export = export(policy['readbackSha256'], regional=regional)
    options = {'required_capabilities': {'regionProjection': photography_region.CAPABILITY}} if regional else {}
    camera = inspect_extension.admit(backend, camera_export, game, registry, [{}], **options)
    observer = inspect_extension.admit(backend, policy['observer'], game, registry, [pose_query(policy)])
    capture = None
    renderer = None
    if capture_provider:
        descriptor = validate_descriptor(request(context['port'], 'api/tools', timeout=min(3, backend.remaining())))
        session.log('photography-capture-descriptor', descriptor=descriptor)
        capture = _capture(backend, game, capture_provider, policy['capture'])
        if capture_provider == 'openshaders':
            renderer = _open_shaders_sdr(backend)
    readback, cursor = inspect_extension.snapshot(backend, camera_export, {}, game, context['worldGeneration'], camera)
    validate_snapshot(readback, '0x00000014')
    validate_camera(backend.call('camera', {'action': 'get'}), False)
    backend.guard_world()
    if (_context(state, policy) != context or inspect_extension._module(backend, game, devbench_pin) != devbench):
        raise ValueError('SE photography world or DevBench image changed during admission')
    result = {'context': context, 'camera': camera, 'observer': observer, 'devbench': devbench,
              'capture': capture, 'captureProvider': capture_provider, 'initialSample': readback['sample']}
    if renderer is not None:
        result['openShaders'] = renderer
    state['sePhotographyAdmission'] = result
    state.setdefault('testExtensionReadCursors', {})[_PROVIDER] = cursor
    session.save()
    session.log('se-photography-admitted', **result)


def _admission(backend, policy):
    state = backend.s.state
    recorded = state.get('sePhotographyAdmission', {})
    if recorded.get('context') != _context(state, policy):
        raise ValueError('SE photography needs provider admission in this exact owned world')
    return recorded


def read(backend, policy, reference, region=None):
    backend.guard_world()
    admitted = _admission(backend, policy)
    context = admitted['context']
    request = {'actor': reference}
    if region is not None:
        photography_region.require_policy(region, policy)
        if admitted['camera'].get('capabilities', {}).get('regionProjection') != photography_region.CAPABILITY:
            raise ValueError('SE regional projection was not admitted in the owned world')
        request['region'] = photography_region.wire(region)
    definition = export(policy['readbackSha256'], regional='regionProjection' in policy)
    readback, cursor = inspect_extension.snapshot(backend, definition, request,
                                                  context['game'], context['worldGeneration'], admitted['camera'])
    validate_snapshot(readback, reference)
    if region is not None:
        photography_region.snapshot(readback, request['region'])
    backend.guard_world()
    _admission(backend, policy)
    backend.s.state.setdefault('testExtensionReadCursors', {})[_PROVIDER] = cursor
    backend.s.save()
    return readback


def pose(backend, policy, entry):
    from .photography_pose import sample

    admitted = _admission(backend, policy)
    return sample(backend, entry['reference'], entry['incarnation'], policy['pose'],
                  export=policy['observer'], admission=admitted['observer'])


def validate_snapshot(value, reference):
    from .actor_domain import form
    from .scenarios import result_type

    camera, actor, ui = (value.get(name, {}) for name in ('camera', 'actor', 'ui'))
    matrix = camera.get('worldToCam')
    if (value.get('protocol') != 'photography-readback/2' or value.get('edition') != 'se'
            or value.get('runtimeVersion') != '1.7.104.0' or value.get('phase') != 'skse_main_thread_task'
            or value.get('projectionSource') != _FLAT_PROJECTION or value.get('atomicRenderSnapshot') is not False
            or camera.get('eyeFrustums') != [] or not result_type(matrix, 'number[]') or len(matrix) != 16
            or form(actor.get('reference')) != reference or type(actor.get('runtimeHandle')) is not int
            or actor['runtimeHandle'] <= 0 or value.get('freezeTime') is not False
            or ui.get('blockingMenu') is not False or ui.get('paused') is not False
            or type(ui.get('menusVisible')) is not bool):
        raise ValueError('SE photography did not observe exact flat projection and actor in an active world')


def validate_camera(camera, active):
    if (type(camera) is not dict or type(camera.get('orbit')) is not dict
            or camera.get('freeCamBackend') != 'engine' or camera.get('freeCam') is not active
            or camera.get('freeCamOwned') is not active or type(camera.get('stateId')) is not int
            or camera['orbit'].get('on') is not False
            or (not active and camera.get('pov') not in ('first', 'third'))):
        raise ValueError('SE photography requires the expected engine free camera and an inactive orbit')


def validate_owned_camera(backend, policy, prior_context):
    backend.guard_world()
    admitted = _admission(backend, policy)
    if admitted['context'] != prior_context:
        raise ValueError('Owned SE camera operation requires the original world and endpoint')
    pin = {'basename': 'DevBench.dll', 'sha256': policy['devbenchSha256']}
    if inspect_extension._module(backend, admitted['context']['game'], pin) != admitted['devbench']:
        raise ValueError('Owned SE camera operation requires the original DevBench image')


def validate_capture_receipt(receipt, photo_id, size, info):
    request_id = receipt.get('requestId')
    if (receipt.get('kind') != 'screenshot' or receipt.get('checkpointId') != photo_id
            or type(request_id) is not str or not request_id.startswith(photo_id + '#')
            or type(receipt.get('bytes')) is not int or receipt['bytes'] != size
            or any(key in receipt and (type(receipt[key]) is not int or receipt[key] != info[key])
                   for key in ('width', 'height'))):
        raise ValueError('SE original PNG does not match the provider capture receipt')


def capture_binding(backend, policy, provider):
    admitted = _admission(backend, policy)
    if admitted['captureProvider'] != provider:
        raise ValueError('SE photography capture was not admitted for this provider')
    if _capture(backend, admitted['context']['game'], provider, policy['capture']) != admitted['capture']:
        raise ValueError('SE photography capture provider changed after admission')


def require(session, policy, capture_provider):
    """Expose a named executor phase and a blocked outcome for unavailable providers."""
    from .runner import Blocked

    session.phase('qualify-se-photography', 25)
    try:
        qualify(session, policy, capture_provider, time.monotonic() + 20)
    except (OSError, RuntimeError, ValueError) as error:
        session.log('se-photography-admission-refused', reason=str(error))
        raise Blocked('SE photography capability admission failed: ' + str(error)) from error
