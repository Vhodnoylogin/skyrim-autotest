"""Provider admission and correlated camera measurements for SE fixture photography."""
import copy
from pathlib import PureWindowsPath
import re
import time

from . import inspect_extension, photography_region
from .restart_budget import digest


_PROVIDER = 'autotest_se_photography'
_DLL = 'AutotestSEPhotographyObserver.dll'
_DEVBENCH_DLL = 'DevBench.dll'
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


def module_pins(policy, *, capture):
    """Collect the DLLs needed by the selected SE photography operations."""
    observer = policy['observer']['providerModule']
    providers = [(_DEVBENCH_DLL, policy['devbenchSha256']), (_DLL, policy['readbackSha256']),
                 (observer['basename'], observer['sha256'])]
    if capture:
        renderer = policy['capture']
        providers.append((renderer['basename'], renderer['sha256']))
    pins = {}
    for name, sha256 in providers:
        if pins.setdefault(name.casefold(), sha256) != sha256:
            raise ValueError('Conflicting SE photography provider SHA-256 pins for ' + name)
    return pins


def validate_module_pins(policy, *, capture, staged_plugins, inspect_dependencies):
    """Refuse conflicting requirements for one loaded DLL before launching Skyrim."""
    pins = module_pins(policy, capture=capture)
    plugin_root = PureWindowsPath('SKSE/Plugins')
    for staged in staged_plugins:
        destination = PureWindowsPath(staged['destination'])
        expected = pins.get(destination.name.casefold())
        if destination.parent == plugin_root and expected is not None and staged['sha256'] != expected:
            raise ValueError('Staged DLL SHA-256 conflicts with the SE photography provider pin: ' + destination.name)
    for provider, dependency in inspect_dependencies.items():
        for name, sha256 in dependency['modules'].items():
            expected = pins.get(name.casefold())
            if expected is not None and sha256 != expected:
                raise ValueError(f'Inspect dependency {provider} conflicts with the SE photography SHA-256 pin for {name}')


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


def qualify(session, policy, capture_provider, deadline, *, owned_load=None):
    """Bind the declared providers to the common gameplay epoch before fixture actions."""
    from .platform import Backend
    from .runner import request
    from .capture_events import validate_descriptor

    backend = Backend(session, deadline)
    state = session.state
    context = _context(state, policy)
    game, generation = context['game'], context['worldGeneration']

    def guard():
        batch = backend.guard_world()
        if _context(state, policy) != context:
            raise ValueError('SE photography world changed during admission')
        if owned_load and inspect_extension.retain_observer_lifecycle(state, game, generation, batch):
            session.save()

    guard()
    session.log('se-photography-admission-started', context=context)
    devbench_pin = {'basename': _DEVBENCH_DLL, 'sha256': policy['devbenchSha256']}
    devbench = inspect_extension._module(backend, game, devbench_pin)
    registry = backend.call('inspect', {'kind': 'extensions'})
    regional = 'regionProjection' in policy
    camera_export = export(policy['readbackSha256'], regional=regional)
    options = {'required_capabilities': {'regionProjection': photography_region.CAPABILITY}} if regional else {}
    camera = inspect_extension.admit(backend, camera_export, game, registry, [{}], **options)
    observer = inspect_extension.admit(backend, policy['observer'], game, registry, [pose_query(policy)])
    previous = state.get('sePhotographyAdmission')
    if owned_load and previous is None:
        raise ValueError('SE photography re-admission lacks the prior native provider binding')
    if owned_load and previous['context']['game'] != game:
        if any(binding['session'] == previous[key]['session']
               for key, binding in (('camera', camera), ('observer', observer))):
            raise ValueError('Replacement Skyrim must report fresh native photography provider sessions')
    capture = None
    renderer = None
    if capture_provider:
        descriptor = validate_descriptor(request(context['port'], 'api/tools', timeout=min(3, backend.remaining())))
        session.log('photography-capture-descriptor', descriptor=descriptor)
        capture = _capture(backend, game, capture_provider, policy['capture'])
        if capture_provider == 'openshaders':
            renderer = _open_shaders_sdr(backend)
    readback, cursor = inspect_extension.snapshot(backend, camera_export, {}, game, generation, camera)
    validate_snapshot(readback, '0x00000014')
    observer_cursor = None
    if owned_load:
        _, observer_cursor = inspect_extension.snapshot(backend, policy['observer'], {}, game, generation, observer)
    validate_camera(backend.call('camera', {'action': 'get'}), False)
    guard()
    if (_context(state, policy) != context or inspect_extension._module(backend, game, devbench_pin) != devbench):
        raise ValueError('SE photography world or DevBench image changed during admission')
    result = {'context': context, 'camera': camera, 'observer': observer, 'devbench': devbench,
              'capture': capture, 'captureProvider': capture_provider, 'initialSample': readback['sample']}
    if renderer is not None:
        result['openShaders'] = renderer
    cursors = state.setdefault('testExtensionReadCursors', {})
    if observer_cursor is not None:
        observer_cursor['observerLifecycleSequence'] = inspect_extension.confirm_observer_epoch(state, observer_cursor)
        result.update(ownedLoad=owned_load, observerSeed=observer_cursor)
        cursors['world_observer'] = observer_cursor
    state['sePhotographyAdmission'] = result
    cursors[_PROVIDER] = cursor
    session.save()
    session.log('se-photography-admitted', **result)


def _replacement_ordinal(state, previous, current, committed):
    """Bind the current listener to the original owned restart and its loaded world."""
    from .restart_budget import verify

    history = state.get('gameRestartHistory', [])
    if not history:
        if committed.get('restartRequested') or previous['game'] != current['game']:
            raise ValueError('SE photography replacement lacks a certified owned restart')
        return None
    budget = verify(state)
    count = state.get('ownedGameRestartCount')
    if (type(count) is not int or count != len(history)
            or not 1 <= len(history) <= budget['maximum']
            or history[-1] != state.get('gameRestartTransition')
            or history[-1].get('afterGame') != current['game']):
        raise ValueError('SE photography replacement does not match its reserved restart history')
    prior = state.get('launchLineage', {})
    load_history = state['ownedLoadHistory']
    games = []
    for ordinal, record in enumerate(history, 1):
        lineage = record.get('launchLineage', {})
        load = record.get('loadTransition', {})
        before, after = record.get('beforeGame'), record.get('afterGame')
        load_number = load.get('ordinal')
        baseline = load.get('restartBaseline', {})
        runtime_file = record.get('devbenchStartup', {}).get('runtimeFile', {})
        if (record.get('ordinal') != ordinal or record.get('completed') is not True or record.get('stage') != 'completed'
                or record.get('plannedStep') != budget['slots'][ordinal - 1]
                or prior.get('status') != 'admitted' or lineage.get('status') != 'admitted'
                or prior.get('runId') != state['id'] or lineage.get('runId') != state['id']
                or lineage.get('restartOrdinal') != ordinal or not lineage.get('key') or lineage['key'] == prior.get('key')
                or lineage.get('previousLaunchKey') != prior.get('key') or record.get('previousLaunchKey') != prior.get('key')
                or lineage.get('context') != prior.get('context') or lineage.get('manager') != prior.get('manager')
                or before != prior.get('certificate', {}).get('proof', {}).get('game')
                or after != lineage.get('certificate', {}).get('proof', {}).get('game') or before == after
                or type(load_number) is not int or not 1 <= load_number <= len(load_history)
                or load != load_history[load_number - 1] or load.get('restartRequested') is not True
                or load.get('beforeGame') != before or load.get('afterGame') != after
                or baseline.get('restartOrdinal') != ordinal or baseline.get('game') != after
                or type(baseline.get('port')) is not int or baseline['port'] != runtime_file.get('port')):
            raise ValueError('SE photography replacement certificate or original owned restart load changed')
        games.append(before)
        prior = lineage
    last_load = history[-1]['loadTransition']
    last_port = last_load['restartBaseline']['port']
    if (previous['game'] not in [*games, current['game']] or last_port != current['port']
            or not any(item.get('role') == 'game' and item.get('identity') == current['game']
                       for item in state.get('owned', ()))
            or (committed.get('restartRequested') is True and committed != last_load)
            or (committed.get('restartRequested') is not True and last_load['ordinal'] >= committed['ordinal'])):
        raise ValueError('SE photography replacement game, endpoint or load does not match its certificate')
    return history[-1]['ordinal']


def _owned_load_source(state, previous, current):
    from .initial_world import completed_transition

    key, transition = completed_transition(state)
    history = state.get('ownedLoadHistory', [])
    ordinal = transition.get('ordinal')
    if key != 'ownedLoadTransition' or type(ordinal) is not int or not 1 <= ordinal == len(history):
        raise ValueError('SE photography re-admission requires an exact completed owned load')
    committed = history[-1]
    original = ('saveTag', 'ordinal', 'completed', 'beforeGame', 'afterGame',
                'beforeWorld', 'worldGeneration', 'loadIntent', 'cursorBefore', 'destinationCell',
                'restartRequested', 'restartBaseline')
    source, intent = transition.get('beforeWorld'), transition.get('loadIntent')
    if type(source) is not dict or type(intent) is not dict:
        raise ValueError('SE photography re-admission lacks a recorded load source or intent')
    tag, game = transition['saveTag'], current['game']
    saved = state.get('ownedSaves', {}).get(tag, {})
    restarted = committed.get('restartRequested') is True
    cursor_before = committed.get('restartBaseline', {}).get('cursor') if restarted else source['cursor']
    restart_ordinal = _replacement_ordinal(state, previous, current, committed)
    if (any(transition.get(name) != committed.get(name) for name in original)
            or transition['beforeGame'] != source['game'] or transition['afterGame'] != game or intent['game'] != game
            or (source['game'] != game) is not restarted
            or (not restarted and source['port'] != current['port'])
            or (previous['game'] == game and previous['port'] != current['port'])
            or previous['policySha256'] != current['policySha256']
            or not previous['worldGeneration'] <= source['worldGeneration'] == current['worldGeneration'] - 1
            or type(cursor_before) is not int or type(committed.get('cursor')) is not int
            or committed['cursor'] < cursor_before or transition['cursorBefore'] != cursor_before
            or state['gameplayBootstrap'].get('loadedOwnedSave') != tag
            or saved.get('completed') is not True or saved.get('ownedByAttempt') is not True
            or intent.get('saveTag') != tag or intent.get('files') != saved['files'] or intent.get('stem') != saved['stem']
            or intent.get('requestAttempted') is not True or intent.get('acknowledged') is not True
            or intent.get('receipt', {}).get('queued') is not True):
        raise ValueError('SE photography re-admission needs an acknowledged owned load in the same '
                         'process and endpoint or a certified replacement')
    bound = {'ordinal': ordinal, 'saveTag': tag, 'beforeWorldGeneration': source['worldGeneration'],
             'worldGeneration': current['worldGeneration'], 'completionCursor': committed['cursor']}
    if restart_ordinal is not None:
        bound['restartOrdinal'] = restart_ordinal
    return bound


def ensure_world(backend, policy):
    """Admit a new photography group only after the executor verified an owned load."""
    from . import photography

    state = backend.s.state
    previous = state.get('sePhotographyAdmission')
    context = _context(state, policy)
    if not previous or previous.get('context') == context:
        return
    old_context = previous['context']
    bound = _owned_load_source(state, old_context, context)
    try:
        qualify(backend.s, policy, previous['captureProvider'], min(backend.end, time.monotonic() + 20),
                owned_load=bound)
    except (OSError, RuntimeError, ValueError) as error:
        backend.s.log('se-photography-admission-refused', context=context, ownedLoad=bound, reason=str(error))
        raise
    photography.enter_owned_world(backend, old_context, context)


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
    pin = {'basename': _DEVBENCH_DLL, 'sha256': policy['devbenchSha256']}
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
