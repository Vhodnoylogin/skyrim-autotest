"""Typed, read-only snapshots from pinned DevBench inspect providers."""
import json
import re
import uuid

from . import mapped_images, observer_query
from .initial_world import current_transition_key
from .semantic_companion import canonical_hash as digest
from .semantic_companion import RESULT_TYPES, field, json_equal, result_type


KIND = 'devbench-inspect'
_PROVIDER = re.compile(r'[a-z][a-z0-9_]{0,63}\Z')
_DLL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_. -]{0,123}\.dll\Z', re.I)
_PATH = re.compile(r'[A-Za-z_][A-Za-z0-9_]*(?:\.(?:[A-Za-z_][A-Za-z0-9_]*|0|[1-9][0-9]{0,3}))*\Z')
_SHA256 = re.compile(r'[a-f0-9]{64}\Z')
_NONCE_PATTERN = '^[0-9a-f]{32}$'
_OWNED_V2 = 'owned-snapshot-v2'
_VR_INITIAL_PROVIDERS = frozenset({'autotest_example_player', 'autotest_example_timing'})
_VR_INITIAL_BASIS = 'loaded_player3d_attached_cell_no_startup_menu'
_PATTERNS = {'^0x[0-9a-fA-F]{1,8}$', _NONCE_PATTERN}
_ROUTING = {'kind', 'action', 'timeoutMs'}
_TYPES = RESULT_TYPES - {value for value in RESULT_TYPES if value.endswith('[]')}
_LIMITS = {'integer': ('minimum', 'maximum'), 'number': ('minimum', 'maximum'),
           'string': ('minLength', 'maxLength'), 'array': ('minItems', 'maxItems')}
_OBSERVER_DOMAINS = {'refs': 'references', 'nodes': 'nodes', 'actors': 'actors', 'actorState': 'actorState',
                     'skee': 'skee', 'obody': 'obody', 'cbpc': 'cbpc', 'bodySlots': 'bodySlots'}


def snapshot_export(provider, dll, pin, results, *, version='1.0.0', **inputs):
    """Fresh public descriptor for built-in version 1 snapshot observers."""
    fields = {'kind': {'const': provider}, 'action': {'enum': ['snapshot', 'capabilities']},
              'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
              'requestNonce': {'type': 'string', 'pattern': _NONCE_PATTERN}, **inputs}
    return {'kind': KIND, 'provider': provider, 'providerVersion': version,
            'providerModule': {'basename': dll, 'sha256': pin}, 'responseContract': _OWNED_V2,
            'inputSchema': {'type': 'object', 'additionalProperties': False,
                            'required': ['kind', 'action'], 'properties': fields},
            'inputs': list(inputs), 'resultTypes': results}


def _name(value, pattern, limit=128):
    return type(value) is str and len(value) <= limit and pattern.fullmatch(value) is not None


def _bounded(value, minimum=0, maximum=2**64 - 1):
    return type(value) is int and minimum <= value <= maximum


def _schema(value, depth=0):
    """Validate the bounded JSON Schema subset used by inspect snapshots."""
    if type(value) is not dict or not value or depth > 8:
        raise ValueError('Invalid or over-nested inspect schema')
    kind = value.get('type')
    if 'type' in value and (type(kind) is not str or kind not in _TYPES):
        raise ValueError('Unsupported inspect schema type')
    fields = {'type', 'const', 'enum', 'oneOf', 'description', 'title', 'default'}
    fields.update(_LIMITS.get(kind, ()))
    if kind == 'object':
        fields.update({'properties', 'required', 'additionalProperties'})
        properties = value.get('properties')
        required = value.get('required', [])
        if (type(properties) is not dict or len(properties) > 64
                or value.get('additionalProperties') is not False or type(required) is not list
                or any(type(key) is not str or key not in properties for key in required)
                or len(set(required)) != len(required)):
            raise ValueError('Inspect object schemas require explicit closed properties')
        for child in properties.values():
            _schema(child, depth + 1)
    if kind == 'array':
        fields.add('items')
        _schema(value.get('items'), depth + 1)
    if kind == 'string':
        fields.add('pattern')
        if 'pattern' in value and (type(value['pattern']) is not str or value['pattern'] not in _PATTERNS):
            raise ValueError('Unsupported inspect schema pattern')
    for limit in _LIMITS.get(kind, ()):
        if limit in value:
            bound = value[limit]
            if ((kind in ('integer', 'number') and not result_type(bound, 'number'))
                    or (kind in ('string', 'array') and not _bounded(bound, maximum=16384))):
                raise ValueError('Invalid inspect schema bound')
    if 'oneOf' in value:
        alternatives = value['oneOf']
        if type(alternatives) is not list or not 1 <= len(alternatives) <= 8:
            raise ValueError('Invalid inspect schema alternatives')
        for alternative in alternatives:
            _schema(alternative, depth + 1)
    if 'enum' in value and (type(value['enum']) is not list or not 1 <= len(value['enum']) <= 32):
        raise ValueError('Invalid inspect schema enumeration')
    if set(value) - fields or not set(value) & {'type', 'const', 'enum', 'oneOf'}:
        raise ValueError('Unsupported inspect schema keyword')


def _matches(schema, value):
    if 'const' in schema and not json_equal(value, schema['const']):
        return False
    if 'enum' in schema and not any(json_equal(value, item) for item in schema['enum']):
        return False
    if 'oneOf' in schema and sum(_matches(alternative, value) for alternative in schema['oneOf']) != 1:
        return False
    kind = schema.get('type')
    if kind is not None and not result_type(value, kind):
        return False
    if kind == 'object':
        props = schema['properties']
        return (set(value) <= set(props) and set(schema.get('required', [])) <= set(value)
                and all(_matches(props[key], item) for key, item in value.items()))
    if kind == 'array':
        return schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 16384) and all(
            _matches(schema['items'], item) for item in value)
    if kind == 'string':
        return (schema.get('minLength', 0) <= len(value) <= schema.get('maxLength', 16384)
                and ('pattern' not in schema or re.fullmatch(schema['pattern'], value) is not None))
    if kind in ('integer', 'number'):
        return schema.get('minimum', float('-inf')) <= value <= schema.get('maximum', float('inf'))
    return True


def validate_export(export):
    keys = {'kind', 'provider', 'providerVersion', 'providerModule', 'inputSchema', 'inputs',
            'responseContract', 'resultTypes'}
    if set(export) != keys or not _name(export['provider'], _PROVIDER):
        raise ValueError('Inspect export requires an exact provider and snapshot contract')
    provider, version = export['provider'], export['providerVersion']
    contract, module = export['responseContract'], export['providerModule']
    if (type(version) is not str or not 1 <= len(version) <= 96 or not version.isascii() or not version.isprintable()
            or contract not in ('owned-snapshot-v1', _OWNED_V2, 'world-observer-v1')
            or ((provider == 'world_observer') != (contract == 'world-observer-v1'))):
        raise ValueError('Unsupported inspect provider version or envelope')
    if (type(module) is not dict or set(module) != {'basename', 'sha256'} or not _name(module['basename'], _DLL)
            or not _name(module['sha256'], _SHA256) or module['basename'].casefold() == 'devbench.dll'):
        raise ValueError('Inspect extension requires a separate pinned provider DLL')
    schema = export['inputSchema']
    _schema(schema)
    if schema.get('type') != 'object':
        raise ValueError('Inspect input schema must be an object')
    props = schema['properties']
    timeout = props.get('timeoutMs', {})
    if (props.get('kind', {}).get('const') != provider
            or not _matches(props.get('action', {}), 'snapshot') or not _matches(props.get('action', {}), 'capabilities')
            or 'snapshot' not in props.get('action', {}).get('enum', [])
            or 'capabilities' not in props.get('action', {}).get('enum', [])
            or timeout.get('type') != 'integer' or not _bounded(timeout.get('minimum'), 1, 3000)
            or not _bounded(timeout.get('maximum'), timeout['minimum'], 3000)
            or not _matches(schema, {'kind': provider, 'action': 'capabilities'})):
        raise ValueError('Inspect descriptor must describe capabilities and a bounded snapshot')
    routing = _ROUTING
    if contract == _OWNED_V2:
        nonce = props.get('requestNonce', {})
        if (nonce.get('type') != 'string' or nonce.get('pattern') != _NONCE_PATTERN
                or set(nonce) - {'type', 'pattern', 'title', 'description'}):
            raise ValueError('Inspect descriptor must declare the executor-owned requestNonce')
        routing = _ROUTING | {'requestNonce'}
    inputs, results = export['inputs'], export['resultTypes']
    if (type(inputs) is not list or any(type(key) is not str or key not in props or key in routing for key in inputs)
            or len(set(inputs)) != len(inputs) or (provider == 'world_observer' and 'physics' in inputs)):
        raise ValueError('Inspect snapshot input allowlist is invalid or state-changing')
    if (type(results) is not dict or not 1 <= len(results) <= 32
            or any(not _name(path, _PATH, 256) or type(kind) is not str or kind not in RESULT_TYPES
                   for path, kind in results.items())):
        raise ValueError('Inspect export requires bounded typed result paths')


def validate_request(export, request, edition, timeout_seconds):
    if set(request) - set(export['inputs']):
        raise ValueError('Inspect snapshot contains undeclared arguments')
    schema = export['inputSchema']
    minimum = schema['properties']['timeoutMs']['minimum']
    native_request = {**request, 'kind': export['provider'], 'action': 'snapshot', 'timeoutMs': minimum}
    if export['responseContract'] == _OWNED_V2:
        native_request['requestNonce'] = '0' * 32
    if not _matches(schema, native_request) or minimum / 1000 >= timeout_seconds:
        raise ValueError('Inspect request violates the pinned schema or deadline')
    if edition == 'se' and export['provider'] == 'world_observer':
        observer_query.validate(native_request, timeout_seconds, edition)


def bind_observer_targets(export, request, resolve):
    """Resolve only World Observer form positions, keeping the native identity witness."""
    if export['provider'] != 'world_observer':
        return request, {}
    request = dict(request)
    witnesses = {}
    def form(value):
        if type(value) is not dict:
            return value
        reference, witness = resolve(value)
        if witness is not None:
            witnesses[_form(reference)] = witness
        return reference
    if type(request.get('refs')) is list:
        request['refs'] = [form(value) for value in request['refs']]
    if type(request.get('nodes')) is list:
        request['nodes'] = [{**node, 'ref': form(node['ref'])} if type(node) is dict and 'ref' in node else node
                            for node in request['nodes']]
    return request, witnesses


def provider_contract(export):
    return {key: export[key] for key in ('provider', 'providerVersion', 'providerModule', 'inputSchema', 'responseContract')}


def _module(backend, game, pin):
    name = pin['basename'].casefold()
    return mapped_images.collect(game, {name: pin['sha256']}, backend.end)[name]


def _envelope(export, reply, game):
    contract = export['responseContract']
    version = 2 if contract == _OWNED_V2 else 1
    if (type(reply) is not dict or type(reply.get('schemaVersion')) is not int or reply['schemaVersion'] != version
            or (contract == _OWNED_V2 and reply.get('contract') != contract)):
        raise ValueError('Unsupported inspect response schema')
    if reply.get('ok') is not True:
        raise ValueError('Inspect provider did not return an available result')
    if contract == 'world-observer-v1':
        token = reply.get('sessionId')
        if (reply.get('observerVersion') != export['providerVersion']
                or type(token) is not str or not 1 <= len(token) <= 128 or not token.isprintable()):
            raise ValueError('World Observer version or process-bound session does not match')
        return token
    process = reply.get('process')
    if (reply.get('provider') != export['provider'] or reply.get('providerVersion') != export['providerVersion']
            or type(process) is not dict or process.get('identityAvailable') is not True
            or type(process.get('pid')) is not int or process['pid'] != game['pid']
            or type(process.get('createdFileTime100ns')) is not int or process['createdFileTime100ns'] != game['birth']
            or reply.get('readOnly') is not True):
        raise ValueError('Inspect provider version or process birth identity does not match')
    return f'{game["pid"]}:{game["birth"]}'


def registry_descriptors(registry, error):
    """A case-insensitive collision invalidates both names, including exact matches."""
    rows = registry.get('extensions') if type(registry) is dict else None
    if type(rows) is not list or len(rows) > 512:
        raise ValueError(error)
    index = {}
    for row in rows:
        if type(row) is dict and type(row.get('kind')) is str:
            key = row['kind'].casefold()
            index[key] = None if key in index else row

    def lookup(name):
        row = index.get(name.casefold())
        return row.get('descriptor') if row and row['kind'] == name else None
    return lookup


def require_registration(registry, provider, input_schema):
    descriptor = registry_descriptors(registry, 'Inspect extension registry unavailable')(provider)
    if (type(descriptor) is not dict
            or descriptor.get('readOnly') is not True
            or not json_equal(descriptor.get('inputSchema'), input_schema)):
        raise ValueError('Inspect provider registration is missing, ambiguous or has a different schema')
    return descriptor


def admit(backend, export, game, registry, requests, *, required_capabilities=None):
    require_registration(registry, export['provider'], export['inputSchema'])
    image = _module(backend, game, export['providerModule'])
    state = backend.s.state
    generation = state.get('ownedWorldGeneration')
    request = {'kind': export['provider'], 'action': 'capabilities'}
    if (_supports_initial_vr(export) and current_transition_key(state) == 'initialWorldTransition'
            and _initial_vr_cell(state, game, generation) is not None):
        request['timeoutMs'] = 1500
    capabilities = backend.call('inspect', request)
    token, epoch = require_capabilities(export, capabilities, game, requests)
    if _module(backend, game, export['providerModule']) != image:
        raise ValueError('Inspect provider module changed during capabilities')
    admission = {'module': image, 'session': token, 'epoch': epoch,
                 'inputSchemaSha256': digest(export['inputSchema'])}
    if 'nativeStartupWitness' in capabilities:
        admission['nativeStartupWitness'] = require_plugin_startup(state, export, game, generation, epoch, capabilities)
    if 'initialWorld' in capabilities:
        if current_transition_key(state) == 'ownedLoadTransition':
            raise ValueError('Initial VR observation cannot establish a loaded save')
        admission['initialWorld'] = require_initial_vr_evidence(state, export, game, generation, epoch, capabilities)
    if required_capabilities:
        if not all(json_equal(capabilities.get(key), value) for key, value in required_capabilities.items()):
            raise ValueError('Inspect provider lacks its required capability values')
        admission['capabilities'] = {key: capabilities[key] for key in required_capabilities}
    if export['responseContract'] == 'world-observer-v1':
        state = backend.s.state
        scenario = state.get('scenario', {})
        if (state.get('gameEdition') == 'vr' and scenario.get('kind') == 'vr-mobility-probe'
                and scenario.get('physicalGrab') is True and not scenario.get('fixture')
                and scenario.get('cell') != 'QASmoke' and current_transition_key(state) == 'initialWorldTransition'):
            _seed_observer_epoch(backend, export, game, admission)
    return admission


def require_capabilities(export, capabilities, game, requests):
    token = _envelope(export, capabilities, game)
    epoch = capabilities.get('lifecycleEpoch')
    if (capabilities.get('readOnly') is not True or
            (export['responseContract'] != 'world-observer-v1' and
             (type(capabilities.get('actions')) is not list or 'snapshot' not in capabilities['actions']
              or not _bounded(epoch)))):
        raise ValueError('Inspect capabilities do not declare the expected read-only snapshot')
    if export['responseContract'] == 'world-observer-v1' and capabilities.get('phase') != 'skse_main_thread_task':
        raise ValueError('World Observer does not declare the main-thread observation phase')
    if export['responseContract'] == 'world-observer-v1':
        domains = capabilities.get('domains')
        required = {domain for request in requests for key, domain in _OBSERVER_DOMAINS.items() if request.get(key)}
        if type(domains) is not dict or any(domains.get(domain) is not True for domain in required):
            raise ValueError('World Observer does not advertise all requested observation domains')
    return token, epoch


def _form(value):
    if _bounded(value, 1, 2**32 - 1):
        return value
    if type(value) is str and re.fullmatch(r'0x[0-9A-Fa-f]{1,8}', value):
        return int(value, 16)
    raise ValueError('World Observer returned an invalid form identity')


def _observer_vector(value, length, name):
    if type(value) is not list or len(value) != length or any(not result_type(v, 'number') for v in value):
        raise ValueError('World Observer requires a finite native ' + name)


def _observer_scale(value, name):
    if not result_type(value, 'number'):
        raise ValueError('World Observer requires a finite native ' + name)


def _observer_transform(value, name):
    if type(value) is not dict or not {'translation', 'rotationRowMajor', 'scale'} <= set(value):
        raise ValueError('World Observer omitted the native ' + name + ' transform')
    _observer_vector(value['translation'], 3, name + ' translation[3]')
    _observer_vector(value['rotationRowMajor'], 9, name + ' rotationRowMajor[9]')
    _observer_scale(value['scale'], name + ' scale')


def _observer_root(row, loaded, first_person):
    # Sampled root tokens were added after the original VR wire contract.
    if 'rootIdentity' not in row:
        return
    root = row['rootIdentity']
    if (type(root) is not dict or root.get('firstPerson') is not first_person
            or (not _bounded(root.get('sampledRootToken'), 1) if loaded
                else root.get('sampledRootToken', False) is not None)):
        raise ValueError('World Observer root availability or tree identity is incoherent')


def _observer_geometry(row, kind):
    """Validate native scene fields, without claiming reach, contacts or visibility."""
    if kind == 'refs':
        if any(type(row.get(key)) is not bool for key in ('loaded3D', 'disabled', 'deleted')):
            raise ValueError('World Observer reference availability flags must be native booleans')
        _observer_vector(row.get('position'), 3, 'reference position[3]')
        _observer_vector(row.get('anglesRadians'), 3, 'reference anglesRadians[3]')
        _observer_scale(row.get('scale'), 'reference scale')
        if row['loaded3D']:
            _observer_transform(row.get('sceneTransform'), 'reference scene')
        elif 'sceneTransform' not in row or row['sceneTransform'] is not None:
            raise ValueError('World Observer unloaded reference must have a null sceneTransform')
        _observer_root(row, row['loaded3D'], False)
        return
    _observer_transform(row.get('world'), 'node world')
    _observer_transform(row.get('local'), 'node local')
    bound = row.get('worldBound')
    if type(bound) is not dict:
        raise ValueError('World Observer omitted the native node worldBound')
    _observer_vector(bound.get('center'), 3, 'worldBound center[3]')
    if not result_type(bound.get('radius'), 'number') or bound['radius'] < 0:
        raise ValueError('World Observer worldBound radius must be finite and nonnegative')
    if type(row.get('sceneCollisionObjectPresent')) is not bool:
        raise ValueError('World Observer scene collision-object presence must be a native boolean')
    _observer_root(row, True, row['firstPerson'])


def _observer_rows(request, result, witnesses):
    handles = {}
    roots = {}
    for key in ('refs', 'nodes'):
        submitted, rows = request.get(key, []), result.get(key)
        if type(rows) is not list or len(rows) != len(submitted):
            raise ValueError('World Observer omitted requested reference or node rows')
        for query, row in zip(submitted, rows):
            source = query if key == 'refs' else query['ref']
            if type(row) is not dict or row.get('status') != 'available':
                raise ValueError('World Observer requested reference or node unavailable')
            if key == 'nodes' and (_form(row.get('form')) != _form(source) or row.get('name') != query['name']
                                   or row.get('firstPerson') is not query.get('firstPerson', False)):
                raise ValueError('World Observer node name or tree does not match the request')
            identity = row.get('identity')
            if (type(identity) is not dict or not _bounded(identity.get('loadGeneration'), 1)
                    or identity['loadGeneration'] != result['loadGeneration']
                    or _form(identity.get('form')) != _form(source) or not _bounded(identity.get('runtimeHandle'), 1)):
                raise ValueError('World Observer runtime reference identity unavailable')
            if 'form' in row and _form(row['form']) != _form(source):
                raise ValueError('World Observer result form disagrees with its native identity')
            form = _form(source)
            handle = identity['runtimeHandle']
            if handles.setdefault(form, handle) != handle:
                raise ValueError('World Observer rows disagree on the same runtime reference')
            witness = witnesses.get(form)
            if witness is not None and (witness.get('sessionId') != result['sessionId']
                                        or witness.get('loadGeneration') != identity['loadGeneration']
                                        or witness.get('runtimeHandle') != handle):
                raise ValueError('World Observer snapshot refers to a different disposable actor incarnation')
            _observer_geometry(row, key)
            if 'rootIdentity' in row:
                root = row['rootIdentity']
                scope = (form, root['firstPerson'])
                token = root['sampledRootToken']
                if roots.setdefault(scope, token) != token:
                    raise ValueError('World Observer rows disagree on the same sampled scene root')


def _completed_observer_transition(transition, game, generation):
    return (type(transition) is dict and transition.get('completed') is True
            and transition.get('worldInvalidated', False) is False
            and json_equal(transition.get('afterGame'), game)
            and json_equal(transition.get('worldGeneration'), generation))


def _observer_transition(state, game, generation):
    key = current_transition_key(state)
    transition = state.get(key, {})
    if (not game or not json_equal(state.get('game'), game) or not _bounded(generation, 1)
            or not json_equal(state.get('ownedWorldGeneration'), generation)
            or not _completed_observer_transition(transition, game, generation)):
        raise ValueError('World Observer requires the exact completed owned world transition')
    return key, transition


def _probe_cell_origin(state, transition, game, generation):
    from .owned_saves import lifecycle
    from .readiness_state import gameplay_ready

    origin = state.get('initialWorldTransition', {})
    request = transition.get('cellRequest')
    if type(request) is not dict:
        raise ValueError('World Observer requires a fresh load-free VR probe cell transition')
    cell, since = request.get('cell'), request.get('cursorBefore')
    start, head = transition.get('cursorBefore'), transition.get('cursor')
    events = transition.get('events')
    if (state.get('gameEdition') != 'vr' or not _completed_observer_transition(origin, game, generation - 1)
            or not json_equal(transition.get('beforeGame'), game)
            or not _bounded(start) or not _bounded(head, start) or not _bounded(since, start, head)
            or not _bounded(origin.get('cursor'), maximum=start)
            or not isinstance(cell, str) or not gameplay_ready(transition.get('scene'), transition.get('menus'), cell)
            or type(events) is not list or len(events) > head - start
            or any(type(row) is not dict or not _bounded(row.get('seq'), start + index, start + index)
                   or lifecycle(row) in ('preLoadGame', 'postLoadGame', 'newGame')
                   for index, row in enumerate(events, 1))
            or not any(row['seq'] > since and row.get('topic') == 'scene.cellLoaded'
                       and type(row.get('data')) is dict and row['data'].get('cell') == cell for row in events)):
        raise ValueError('World Observer requires a fresh load-free VR probe cell transition')
    return origin


def _supports_initial_vr(export):
    return export['responseContract'] == _OWNED_V2 and export['provider'] in _VR_INITIAL_PROVIDERS


def require_plugin_startup(state, export, game, generation, epoch, capabilities):
    """Bind a plugin's native startup observation to an independently settled world."""
    cell = _initial_cell(state, game, generation, allow_desktop=True, explain=True)
    witness = capabilities['nativeStartupWitness']
    if (export['responseContract'] != _OWNED_V2 or 'initialWorld' in capabilities
            or current_transition_key(state) != 'initialWorldTransition' or epoch != 1):
        raise ValueError('Plugin startup cell cannot be admitted outside the owned initial epoch')
    if cell is None:
        raise ValueError('Plugin startup cell lacks verified initial world evidence')
    if not json_equal(witness, {'basis': _VR_INITIAL_BASIS, 'cellFormId': cell}):
        raise ValueError(f'Plugin startup cell witness does not match the owned initial world (0x{cell:08X})')
    return witness


def _initial_vr_cell(state, game, generation):
    return _initial_cell(state, game, generation, allow_desktop=False)


def _initial_cell(state, game, generation, *, allow_desktop, explain=False):
    from .owned_saves import lifecycle
    from .readiness_state import gameplay_ready

    origin = state.get('initialWorldTransition', {})
    desktop = allow_desktop and state.get('gameEdition') == 'se'
    if ((not desktop and state.get('gameEdition') != 'vr') or not state.get('testProfile')
            or not _bounded(generation, 1) or type(origin) is not dict
            or origin.get('mode') != ('cell' if desktop else 'new-game') or not json_equal(origin.get('beforeGame'), game)):
        return None
    origin_generation = origin.get('worldGeneration')
    if generation != origin_generation:
        probe = state.get('probeFixtureTransition', {})
        if (generation <= 1 or not _completed_observer_transition(probe, game, generation)
                or probe.get('mode') != 'cell'
                or not json_equal(probe.get('fromWorld'), {
                    'transitionKey': 'initialWorldTransition', 'worldGeneration': origin_generation,
                    'cursor': probe.get('cursorBefore')})):
            return None
        try:
            _probe_cell_origin(state, probe, game, generation)
        except ValueError:
            return None
    if (not _bounded(origin_generation, 1) or not _completed_observer_transition(origin, game, origin_generation)
            or not gameplay_ready(origin.get('scene'), origin.get('menus'))):
        return None
    events = origin.get('events')
    start, head = origin.get('cursorBefore'), origin.get('cursor')
    if (type(events) is not list or not _bounded(start) or not _bounded(head, start)
            or len(events) > head - start
            or any(type(row) is not dict or not json_equal(row.get('seq'), start + i)
                   or lifecycle(row) in ('preLoadGame', 'postLoadGame', 'newGame')
                   for i, row in enumerate(events, 1))):
        return None
    scene = origin['scene']['cell']
    try:
        cell = _form(scene.get('formId'))
    except ValueError:
        return None
    if not any(row.get('topic') == 'scene.cellLoaded' and type(row.get('data')) is dict
               and row['data'].get('cell') == scene['editorId'] and json_equal(row['data'].get('formID'), cell)
               for row in events):
        if explain:
            reason = ('no matching' if any(row.get('topic') == 'scene.cellLoaded' for row in events)
                      else 'missing')
            raise ValueError(f"Plugin startup cell evidence: {reason} scene.cellLoaded for "
                             f"{scene['editorId']} (0x{cell:08X}) in events ({start}, {head}]")
        return None
    return cell


def require_initial_vr_evidence(state, export, game, generation, epoch, capabilities):
    """Tie native epoch one to the independent owned startup (or its load-free transfer)."""
    cell = _initial_vr_cell(state, game, generation) if _supports_initial_vr(export) else None
    witness = capabilities.get('initialWorld')
    if (epoch != 1 or cell is None
            or not json_equal(witness, {'basis': _VR_INITIAL_BASIS, 'cellFormId': cell})):
        raise ValueError('Initial VR observation does not match the owned first gameplay world')
    return witness


def _latest_observer_lifecycle(transition):
    return max((row for row in [*transition.get('events', []), *transition.get('observerLifecycleEvents', [])]
                if row.get('topic') == 'world_observer.lifecycle' and _bounded(row.get('seq'), 1)),
               key=lambda row: row['seq'], default={})


def _require_observer_lifecycle(event, cursor, from_save):
    payload = event.get('data')
    if (type(payload) is not dict or type(payload.get('schemaVersion')) is not int or payload['schemaVersion'] != 1
            or payload.get('sessionId') != cursor['session'] or payload.get('loading') is not False
            or (from_save and payload.get('loadSucceeded') is not True)
            or not _bounded(payload.get('loadGeneration'), 1) or payload['loadGeneration'] != cursor['epoch']
            or not _bounded(payload.get('producerMonotonicNs'), 1, cursor['clock'])):
        raise ValueError('World Observer snapshot does not match the current native lifecycle epoch')
    return event['seq']


def retain_observer_lifecycle(state, game, generation, batch):
    rows = [event for event in batch if event.get('topic') == 'world_observer.lifecycle']
    if rows:
        _, transition = _observer_transition(state, game, generation)
        retained = transition.setdefault('observerLifecycleEvents', [])
        seen = {event['seq'] for event in retained}
        retained.extend(event for event in rows if event['seq'] not in seen)
        return True
    return False


def confirm_observer_epoch(state, cursor):
    """Bind even the first snapshot to a native event in the current owned transition."""
    game, generation = cursor['game'], cursor['worldGeneration']
    key, transition = _observer_transition(state, game, generation)
    latest = _latest_observer_lifecycle(transition)
    if key == 'probeFixtureTransition' and transition.get('mode') == 'cell':
        origin = _probe_cell_origin(state, transition, game, generation)
        initial = _latest_observer_lifecycle(origin)
        if latest:
            raise ValueError('Unexpected native World Observer lifecycle during a load-free probe cell transition')
        if not _bounded(initial.get('seq'), 1, origin['cursor']):
            raise ValueError('World Observer requires a retained event from the current native lifecycle epoch')
        return _require_observer_lifecycle(initial, cursor, origin.get('mode') == 'fixture')
    return _require_observer_lifecycle(latest, cursor, key == 'ownedLoadTransition' or transition.get('mode') == 'fixture')


def _seed_observer_epoch(backend, export, game, admission):
    """Retain the VR provider's initial epoch before the probe can drain the stream."""
    state = backend.s.state
    generation = state['ownedWorldGeneration']
    _, transition = _observer_transition(state, game, generation)
    if 'observerSeedCursor' in transition:
        return
    wire = _snapshot_wire(backend, export, {})
    raw = backend.call('inspect', wire)
    cursor = snapshot_cursor({**export, 'resultTypes': {}}, {}, raw, game, generation, admission, None)
    batch = backend.guard_world()
    retain_observer_lifecycle(state, game, generation, batch)
    confirm_observer_epoch(state, cursor)
    if _module(backend, game, export['providerModule']) != admission['module']:
        raise ValueError('Inspect provider module changed during the initial World Observer observation')
    backend.remaining()
    transition['observerSeedCursor'] = cursor
    backend.s.save()


def snapshot_cursor(export, request, raw, game, world_generation, admission, nonce, witnesses=None):
    """Verify the native envelope and derive the cursor from the original response."""
    if _envelope(export, raw, game) != admission['session']:
        raise ValueError('Inspect provider session changed after admission')
    if export['responseContract'] == 'world-observer-v1':
        sequence, epoch, clock = raw.get('sampleId'), raw.get('loadGeneration'), raw.get('producerMonotonicNs')
        clock_id = 'world observer producer nanoseconds'
        if (raw.get('phase') != 'skse_main_thread_task' or raw.get('units') != 'skyrim_engine_units'
                or raw.get('space') != 'world' or not _bounded(epoch, 1)):
            raise ValueError('World Observer snapshot lacks phase, world epoch or units')
        _observer_rows(request, raw, witnesses or {})
    else:
        if not json_equal(raw.get('nativeStartupWitness'), admission.get('nativeStartupWitness')):
            raise ValueError('Plugin startup cell changed after admission')
        if not json_equal(raw.get('initialWorld'), admission.get('initialWorld')):
            raise ValueError('Inspect snapshot initial world source changed after admission')
        sample = raw.get('sample')
        if (raw.get('available') is not True or type(sample) is not dict or
                sample.get('phase') != 'skse_main_thread_task' or
                not _bounded(sample.get('lifecycleEpoch')) or
                not _bounded(raw.get('lifecycleEpoch')) or sample['lifecycleEpoch'] != raw['lifecycleEpoch']
                or sample['lifecycleEpoch'] != admission['epoch']):
            raise ValueError('Inspect snapshot is unavailable or from a different native lifecycle epoch')
        if nonce is not None and sample.get('requestNonce') != nonce:
            raise ValueError('Inspect snapshot requestNonce does not match the current invocation')
        sequence, epoch, clock = sample.get('sequence'), sample['lifecycleEpoch'], sample.get('producerMonotonicNs')
        clock_id = sample.get('clock')
    if (not _bounded(sequence, 1) or not _bounded(clock, 1) or type(clock_id) is not str
            or not 1 <= len(clock_id) <= 128 or not clock_id.isprintable()):
        raise ValueError('Inspect snapshot sequence or monotonic time unavailable')
    for path, kind in export['resultTypes'].items():
        try:
            valid = result_type(field(raw, path), kind)
        except (KeyError, IndexError, TypeError, ValueError):
            valid = False
        if not valid:
            raise ValueError('Inspect snapshot result type mismatch at ' + path)
    if len(json.dumps(raw, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')) > 1024 * 1024:
        raise ValueError('Inspect snapshot exceeds the 1MiB evidence bound')
    return {'game': game, 'session': admission['session'], 'worldGeneration': world_generation,
            'sequence': sequence, 'epoch': epoch, 'clock': clock, 'clockId': clock_id}


def require_fresh_snapshot(previous, cursor, *, cell_transition=False):
    if previous and previous['game'] == cursor['game']:
        same_world = cursor['worldGeneration'] == previous['worldGeneration']
        if (previous['session'] != cursor['session'] or previous['clockId'] != cursor['clockId']
                or cursor['sequence'] <= previous['sequence'] or cursor['clock'] < previous['clock']
                or ((same_world or cell_transition) and cursor['epoch'] != previous['epoch'])
                or (not same_world and not cell_transition and cursor['epoch'] <= previous['epoch'])
                or (cell_transition and cursor['clock'] <= previous['clock'])):
            raise ValueError('Inspect snapshot replay or unexpected native world transition')


def _snapshot_wire(backend, export, request):
    timeout = export['inputSchema']['properties']['timeoutMs']
    limit = min(timeout['maximum'], int((backend.remaining() - .05) * 1000))
    if limit < timeout['minimum']:
        raise TimeoutError('Insufficient time for the bounded inspect snapshot')
    wire = {**request, 'kind': export['provider'], 'action': 'snapshot', 'timeoutMs': limit}
    if export['responseContract'] == _OWNED_V2:
        wire['requestNonce'] = uuid.uuid4().hex
    if not _matches(export['inputSchema'], wire):
        raise ValueError('Bounded inspect invocation violates the pinned schema')
    return wire


def snapshot(backend, export, request, game, world_generation, admission, witnesses=None):
    state = backend.s.state
    if _module(backend, game, export['providerModule']) != admission['module']:
        raise ValueError('Inspect provider module changed after admission')
    wire = _snapshot_wire(backend, export, request)
    raw = backend.call('inspect', wire)
    cursor = snapshot_cursor(export, request, raw, game, world_generation, admission, wire.get('requestNonce'), witnesses)
    check_snapshot_order(state, export, cursor)
    if _module(backend, game, export['providerModule']) != admission['module']:
        raise ValueError('Inspect provider module changed during observation')
    backend.remaining()
    return raw, cursor


def check_snapshot_order(state, export, cursor):
    """Share replay protection across platform and SDK reads."""
    game, world_generation = cursor['game'], cursor['worldGeneration']
    previous = state.get('testExtensionReadCursors', {}).get(export['provider'])
    cell_transition = False
    if export['responseContract'] == 'world-observer-v1':
        key, transition = _observer_transition(state, game, world_generation)
        if key == 'probeFixtureTransition' and transition.get('mode') == 'cell':
            origin = _probe_cell_origin(state, transition, game, world_generation)
            previous = previous or origin.get('observerSeedCursor')
            if previous is not None and not json_equal(previous['game'], game):
                raise ValueError('World Observer retained sample belongs to a different process')
            cell_transition = previous is not None and previous['worldGeneration'] == origin['worldGeneration']
    require_fresh_snapshot(previous, cursor, cell_transition=cell_transition)
