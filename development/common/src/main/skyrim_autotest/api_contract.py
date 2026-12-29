"""Read live provider contracts before test fixture/input mutations."""
import copy
import re
import time

from .session_guard import Blocked, HTTPResponseError, ToolError


MINIMUM_DEVBENCH = '1.44.0'
_MINIMUM_DEVBENCH_PARTS = tuple(map(int, MINIMUM_DEVBENCH.split('.')))
STOCK_DEVBENCH_SHA256 = '519f1ca476134ab179708095c401da4e1be6498c46b8b327ee1955ac329e0014'
_RELEASE_VERSION = re.compile(r'(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})(?:\+[A-Za-z0-9.-]{1,80})?')

NPC_IDENTITY_FIELDS = {'action': 'string', 'reference': 'string', 'base': 'string', 'timeoutMs': 'integer'}
NPC_IDENTITY_OUTCOMES = frozenset({
    'registry-unavailable', 'endpoint-identity-unverified', 'invalid-registry',
    'tool-not-registered', 'ambiguous-registration', 'incompatible-schema', 'schema-compatible',
})


class CapabilityError(ValueError):
    pass


def devbench_requirement():
    """Static requirements only. Admission also needs an owned live endpoint."""
    return {'minimumVersion': MINIMUM_DEVBENCH, 'verifiedAt': 'wait-task-queue',
            'loadSuccess': {'topic': 'lifecycle', 'event': 'postLoadGame', 'loaded': True}}


def require_devbench_release(observation, *, pid, port, edition):
    """Bind the advertised release to the owned inspect/state response."""
    executable = {'se': 'SkyrimSE.exe', 'vr': 'SkyrimVR.exe'}.get(edition)
    if (executable is None or not isinstance(observation, dict) or observation.get('plugin') != 'devbench'
            or type(observation.get('pid')) is not int or observation['pid'] != pid
            or type(observation.get('port')) is not int or observation['port'] != port
            or observation.get('exe') != executable or observation.get('vr') is not (edition == 'vr')):
        raise CapabilityError('DevBench version observation does not identify the owned game endpoint')
    version = observation.get('version')
    match = _RELEASE_VERSION.fullmatch(version) if isinstance(version, str) else None
    if not match or tuple(map(int, match.groups())) < _MINIMUM_DEVBENCH_PARTS:
        raise CapabilityError(f'DevBench {MINIMUM_DEVBENCH} or later is required; received {str(version)[:128]}')
    return version


def npc_identity_schema(descriptor):
    tools = descriptor.get('tools') if isinstance(descriptor, dict) else None
    if not isinstance(tools, list):
        return 'invalid-registry', []
    matches = [row for row in tools if isinstance(row, dict) and row.get('name') == 'npc_persistence']
    if len(matches) != 1:
        return ('ambiguous-registration' if matches else 'tool-not-registered'), []
    schema = matches[0].get('inputSchema')
    fields = schema.get('properties') if isinstance(schema, dict) else None
    if not isinstance(fields, dict) or schema.get('type') != 'object':
        return 'incompatible-schema', ['inputSchema']
    mismatches = [key for key, kind in NPC_IDENTITY_FIELDS.items()
                  if not isinstance(fields.get(key), dict) or fields[key].get('type') != kind]
    if 'action' not in mismatches:
        action = fields['action']
        choices = action.get('enum', ['identity'])
        if not isinstance(choices, list) or 'identity' not in choices or action.get('const', 'identity') != 'identity':
            mismatches.append('action')
    required = schema.get('required', [])
    if not isinstance(required, list) or any(not isinstance(key, str) or key not in NPC_IDENTITY_FIELDS for key in required):
        mismatches.append('required')
    return ('incompatible-schema' if mismatches else 'schema-compatible'), mismatches


def require_npc_identity(session, deadline, *, stage):
    """Verify the published request schema within the existing owned deadline."""
    from . import native
    from .transport import request
    game = dict(session.state.get('game') or {})
    port = session.state['port']

    def read(route):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('DevBench discovery deadline elapsed')
        return request(port, route, timeout=min(3, remaining))

    def record(outcome, fields=()):
        session.log('devbench-capability', tool='npc_persistence', action='identity', stage=stage,
                    outcome=outcome, mismatchedFields=list(fields))

    try:
        descriptor = read('api/tools')
        health = read('api/health')
    except (HTTPResponseError, OSError, ValueError) as error:
        record('registry-unavailable')
        raise CapabilityError('DevBench npc_persistence identity registry unavailable: ' + str(error)) from error
    if (not isinstance(health, dict) or type(health.get('pid')) is not int or health['pid'] != game.get('pid')
            or game != session.state.get('game') or port != session.state.get('port') or not native.alive(game)):
        record('endpoint-identity-unverified')
        raise CapabilityError('DevBench npc_persistence identity discovery lost the owned endpoint')
    if time.monotonic() >= deadline:
        record('registry-unavailable')
        raise CapabilityError('DevBench npc_persistence identity discovery exceeded the deadline')
    outcome, fields = npc_identity_schema(descriptor)
    record(outcome, fields)
    if outcome != 'schema-compatible':
        suffix = f" ({', '.join(fields)})" if fields else ''
        raise CapabilityError(f'DevBench npc_persistence identity capability: {outcome}{suffix}')


def qualify_declared_capabilities(session):
    from .native_session import settings
    if settings(session.state.get('configuration', {})).get('npcPersistence') is not True:
        return
    session.phase('qualify-declared-capabilities', 8)
    try:
        require_npc_identity(session, time.monotonic() + 7, stage='before-scenario')
    except CapabilityError as error:
        raise Blocked(str(error)) from error


def _inventory_requests(scenario, edition):
    from .inventory_movie import input_action
    from .se_gameplay import INVENTORY_EQUIPMENT_ACTIONS, INVENTORY_TRANSITIONS

    requested, read_fields, common_fields = set(), set(), None
    require_input = False
    for section in ('steps', 'postSteps'):
        for step in scenario.get(section, []):
            if step.get('tool') != 'platform':
                continue
            args = step.get('args', {})
            operation, request = args.get('operation'), args.get('request', {})
            action = input_action(step)
            fields = set()
            if action:
                requested.add(action)
                require_input = True
                if action not in INVENTORY_TRANSITIONS:
                    fields.add('itemFormId')
                if action in INVENTORY_EQUIPMENT_ACTIONS:
                    fields.add('equipment')
                if action == 'inventory-navigate-skyui':
                    fields.add('navigation')
                elif request.get('skyUi') is True:
                    # Activation requests navigation in its before samples only.
                    read_fields.add('navigation')
            elif operation == 'menu.read' and request.get('menu') == 'InventoryMenu':
                if request.get('inventoryEquipment') is True:
                    requested.add('inventory-equipment-read')
                    fields.update(('equipment', 'itemFormId'))
                elif edition == 'se' and request.get('inventorySelection') is True:
                    requested.add('inventory-selection-read')
                else:
                    continue
                if 'itemFormId' in request:
                    fields.add('itemFormId')
                if request.get('navigation') is True:
                    fields.add('navigation')
            else:
                continue
            read_fields.update(fields)
            common_fields = fields if common_fields is None else common_fields & fields
    return requested, read_fields, common_fields, require_input


def _inventory_equipment_schema(registry, read_fields, common_fields, require_input):
    """Return bounded evidence and an explicit diagnosis for the exact registry."""
    from .semantic_companion import canonical_hash as digest

    rows = registry.get('tools') if isinstance(registry, dict) else None
    if not isinstance(rows, list):
        return {'outcome': 'invalid-registry'}
    tools = {}
    for name in (('inventory_menu', 'input') if require_input else ('inventory_menu',)):
        found = [row for row in rows if isinstance(row, dict) and isinstance(row.get('name'), str)
                 and row['name'].casefold() == name]
        if len(found) != 1:
            return {'outcome': 'ambiguous-registration' if found else 'tool-not-registered', 'tool': name}
        descriptor = found[0]
        schema = descriptor.get('inputSchema')
        fields = schema.get('properties') if isinstance(schema, dict) and schema.get('type') == 'object' else None
        mismatches = []
        if descriptor['name'] != name:
            mismatches.append('name')
        if not isinstance(fields, dict):
            mismatches.append('inputSchema')
        elif name == 'inventory_menu':
            required = schema.get('required', [])
            if (not isinstance(required, list) or any(type(field) is not str for field in required)
                    or not common_fields.issuperset(required)):
                mismatches.append('required')
            for field in sorted(read_fields):
                definition = fields.get(field)
                kind = 'string' if field == 'itemFormId' else 'boolean'
                if not isinstance(definition, dict) or definition.get('type') != kind:
                    mismatches.append(field)
                elif kind == 'boolean' and (definition.get('const', True) is not True
                        or ('enum' in definition and (not isinstance(definition['enum'], list)
                            or not any(value is True for value in definition['enum'])))):
                    mismatches.append(field)
        else:
            action = fields.get('action')
            if (not isinstance(action, dict) or action.get('type') != 'string'
                    or not isinstance(action.get('enum'), list) or 'tapUi' not in action['enum']
                    or action.get('const', 'tapUi') != 'tapUi'):
                mismatches.append('action.tapUi')
        version = descriptor.get('schemaVersion')
        if name == 'inventory_menu':
            if descriptor.get('readOnly') is not True:
                mismatches.append('readOnly')
            if 'schemaVersion' in descriptor and (type(version) is not int or version != 1):
                mismatches.append('schemaVersion')
        elif descriptor.get('readOnly', False) is not False:
            mismatches.append('readOnly')
        if mismatches:
            return {'outcome': 'incompatible-schema', 'tool': name, 'mismatchedFields': mismatches}
        tools[name] = {'inputSchemaSha256': digest(schema)}
        if name == 'inventory_menu':
            tools[name].update(readOnly=True, advertisedSchemaVersion=version)
        else:
            tools[name]['action'] = 'tapUi'
    return {'outcome': 'schema-compatible', 'tools': tools}


def qualify_inventory_equipment(session, scenario):
    """Check the owned registry before any declared SE native Inventory step."""
    from . import inventory_movie
    from .platform_client import require_owned_world
    from .platform_client import PlatformClient
    from .transport import request

    state = session.state
    configuration = state.get('configuration', {})
    edition = configuration.get('game_edition')
    movie = configuration.get('inventory_movie')
    requested, read_fields, common_fields, require_input = _inventory_requests(scenario, edition)
    if not requested:
        return
    if movie is not None:
        read_fields.add('assetIdentity')
        common_fields = {'assetIdentity'}  # Also checked by a standalone read of the closed movie.

    session.phase('qualify-inventory-equipment', 8)
    backend = PlatformClient(session, time.monotonic() + 7)
    game, port = copy.deepcopy(state.get('game')), state.get('port')
    generation = state.get('ownedWorldGeneration')
    run_id = state.get('id')
    evidence = {'schemaVersion': 1, 'stage': 'before-scenario', 'runId': run_id, 'game': game,
                'port': port, 'worldGeneration': generation, 'requested': sorted(requested)}
    outcome = 'owned-world-unverified'
    try:
        if edition != 'se' or type(port) is not int or not 0 < port <= 65535:
            raise CapabilityError('Inventory equipment qualification requires the owned SE endpoint')
        require_owned_world(backend, game)
        outcome = 'registry-unavailable'
        registry = request(port, 'api/tools', timeout=min(3, backend.remaining()))
        outcome = 'endpoint-identity-unverified'
        health = request(port, 'api/health', timeout=min(3, backend.remaining()))
        if (not isinstance(health, dict) or health.get('ok') is not True or type(health.get('pid')) is not int
                or health['pid'] != game['pid'] or type(health.get('port')) is not int or health['port'] != port
                or health.get('vr') is not False or health.get('exe') != 'SkyrimSE.exe'
                or state.get('port') != port or state.get('ownedWorldGeneration') != generation
                or state.get('id') != run_id):
            raise CapabilityError('Inventory equipment registry lost the exact owned SE endpoint or world')
        outcome = 'owned-world-unverified'
        require_owned_world(backend, game)
        if state.get('port') != port or state.get('ownedWorldGeneration') != generation or state.get('id') != run_id:
            raise CapabilityError('Inventory equipment world changed during discovery')
        outcome = 'invalid-registry'
        evidence.update(_inventory_equipment_schema(registry, read_fields, common_fields, require_input))
        if movie is not None and evidence['outcome'] == 'schema-compatible':
            outcome = 'inventory-movie-unverified'
            raw_asset = backend.call('inventory_menu', {'assetIdentity': True})
            evidence['assetObservation'] = raw_asset
            observed = inventory_movie.validate(raw_asset, movie['sha256'])
            if observed['open'] or raw_asset.get('worldPaused') is not False:
                raise CapabilityError('Inventory must be closed during common readiness qualification')
            require_owned_world(backend, game)
            if state.get('port') != port or state.get('ownedWorldGeneration') != generation or state.get('id') != run_id:
                raise CapabilityError('Inventory movie world changed during observation')
            evidence['inventoryMovie'] = observed
            outcome = evidence['outcome']
        version = health.get('version')
        if isinstance(version, str) and 0 < len(version) <= 128 and version.isprintable():
            evidence['devbenchVersion'] = version
        backend.remaining()
    except (Blocked, HTTPResponseError, ToolError, OSError, ValueError) as error:
        evidence.update(outcome='deadline-exceeded' if isinstance(error, TimeoutError) else outcome,
                        exceptionType=type(error).__name__)
        if outcome == 'inventory-movie-unverified':
            evidence['reason'] = str(error)
        if isinstance(error, HTTPResponseError):
            evidence.update(httpStatus=error.status, route=error.route)
        error_cause = error
    else:
        error_cause = None

    state['inventoryEquipmentCapability'] = evidence
    session.save()
    session.log('inventory-equipment-capability', **evidence)
    if evidence['outcome'] != 'schema-compatible':
        tool = evidence.get('tool', 'registry')
        fields = evidence.get('mismatchedFields', ())
        suffix = f" ({', '.join(fields)})" if fields else ''
        if evidence.get('reason'):
            suffix += f": {evidence['reason']}"
        raise Blocked(f'DevBench inventory equipment {tool}: {evidence["outcome"]}{suffix}') from error_cause


def qualify_action(session, phase, seconds, budget, provider, label, check):
    """Run one planned capability probe within its original phase and call limits."""
    from .platform_client import PlatformClient
    session.phase('qualify-' + phase, seconds)
    backend = PlatformClient(session, time.monotonic() + budget)
    try:
        check(backend)
    except Exception as error:
        session.log(provider + '-capability-refused', errorType=type(error).__name__, reason=str(error))
        raise Blocked(f'{label} unavailable: {error}') from error


def _properties(descriptor, name):
    tools = descriptor.get('tools') if isinstance(descriptor, dict) else None
    if not isinstance(tools, list):
        return {}
    found = [row for row in tools if isinstance(row, dict) and str(row.get('name')).casefold() == name]
    schema = found[0].get('inputSchema') if len(found) == 1 and found[0]['name'] == name else None
    properties = schema.get('properties') if isinstance(schema, dict) and schema.get('type', 'object') == 'object' else None
    return {k: v if isinstance(v, dict) else {} for k, v in properties.items()} if isinstance(properties, dict) else {}


def _choices(field, *items):
    values = field.get('enum') if field else None
    return (isinstance(values, list) and field.get('type', 'string') == 'string'
            and all(item in values and field.get('const', item) == item for item in items))


def gfx_batch(descriptor):
    fields = _properties(descriptor, 'gfx')
    return (_choices(fields.get('op'), 'get', 'batch') and fields.get('ops', {}).get('type') == 'array'
            and all(fields.get(key, {}).get('type') == 'string' for key in ('menu', 'path')))


def _accepts_true(field):
    choices = field.get('enum', [True])
    return (field.get('type') == 'boolean' and field.get('const', True) is True
            and isinstance(choices, list) and any(v is True for v in choices))


def discover(session, timeout=3):
    """Read the listener registry even when the SE task queue is not running yet."""
    from .transport import request
    state = session.state
    game, port = copy.deepcopy(state.get('game')), state['port']
    descriptor = request(port, 'api/tools', timeout=timeout)
    game_api, files = _properties(descriptor, 'game'), _properties(descriptor, 'files')
    listing = (_choices(game_api.get('action'), 'list', 'load') and
               all(game_api.get(k, {}).get('type') == t for k, t in
                   (('name', 'string'), ('filter', 'string'), ('limit', 'integer'))))
    plugin_fields = ('checkPlugins', 'requirePlugins')
    plugins = False  # Legacy registry. A partial or incompatible pair must block loads.
    if any(k in game_api for k in plugin_fields):
        plugins = True if listing and all(_accepts_true(game_api.get(k, {})) for k in plugin_fields) else None
    inspect = _properties(descriptor, 'inspect')
    def file_read(root, encoding):
        return (_choices(files.get('action'), 'read') and _choices(files.get('root'), root)
                and _choices(files.get('encoding'), encoding) and files.get('path', {}).get('type') == 'string')

    features = {
        'scriptFiles': file_read('data', 'base64'),
        'refPose': _choices(inspect.get('kind'), 'refs') and inspect.get('formId', {}).get('type') == 'string',
        'game': game, 'port': port, 'gfxBatch': gfx_batch(descriptor),
        'savePlugins': plugins,
        'saveFiles': listing and file_read('mygames', 'text')}
    if ((game, port) != (state.get('game'), state.get('port')) or
            any(v is True and not features.get(k) for k, v in state.get('devbenchFeatures', {}).items())):
        raise Blocked('DevBench endpoint changed or lost an admitted capability')
    state['devbenchFeatures'] = features
    return descriptor


def supports(state, feature):
    features = state.get('devbenchFeatures', {})
    if features and (features.get('game') != state.get('game') or features.get('port') != state.get('port')):
        raise Blocked('DevBench capabilities belong to a different game or listener')
    return features.get(feature) is True


def validate_menu_shutdown_descriptor(descriptor):
    """Require the official UI operations used by the fenced stock-menu adapter."""
    properties = _properties(descriptor, 'gfx')
    if (not _choices(properties.get('op'), 'get', 'set', 'call') or any(
            properties.get(key, {}).get('type') != kind for key, kind in
            (('menu', 'string'), ('path', 'string'), ('args', 'array')))):
        raise ValueError('Official DevBench Scaleform get/set/call interface unavailable')
    return {'transport': 'devbench-gfx-main-menu/1', 'operations': ['snapshot', 'select-quit', 'confirm-quit']}


def qualify_readiness(session):
    """Require explicit native menu metadata before any world-changing bootstrap."""
    descriptor = discover(session)
    shutdown_api = None
    config = session.state.get('configuration', {})
    if 'main-menu-v1' in (config.get('se_shutdown'), config.get('vr_shutdown')):
        try:
            shutdown_api = validate_menu_shutdown_descriptor(descriptor)
        except ValueError as error:
            raise Blocked(str(error)) from error
    if _properties(descriptor, 'menu').get('includeFlags', {}).get('type') != 'boolean':
        if not _choices(_properties(descriptor, 'notice').get('action'), 'list'):
            raise Blocked('Official DevBench blocking-menu annotation interface unavailable')
        validate_menu_shutdown_descriptor(descriptor)
        session.state['readinessApi'] = {'nativeMenuFlags': False, 'contract': 'official-menu-blockedBy'}
        observation = session.tool('menu', {'action': 'list'}, timeout=8)
        names = observation.get('openMenus')
        if (type(observation.get('messageBoxOpen')) is not bool or not isinstance(names, list)
                or any(not isinstance(name, str) for name in names) or len(set(names)) != len(names)
                or not isinstance(observation.get('blockedBy', []), list)):
            raise Blocked('Official DevBench menu observation unavailable')
        if shutdown_api is not None:
            session.state['readinessApi']['mainMenuExit'] = shutdown_api
        session.log('readiness-api-contract', nativeMenuFlags=False, contract='official-menu-blockedBy',
                    gameplayReady=False, warning='Raw native menu flags unavailable; all unrecognized menus block actions')
        session.save()
        return
    observation = session.tool('menu', {'action': 'list', 'includeFlags': True}, timeout=8)
    rows = observation.get('menuStates')
    names = observation.get('openMenus')
    fields = ('alwaysOpen', 'pausesGame', 'modal', 'usesCursor', 'usesMenuContext', 'freezeFramePause')
    if (type(observation.get('messageBoxOpen')) is not bool or not isinstance(rows, list)
            or not isinstance(names, list) or any(not isinstance(n, str) for n in names)
            or len(set(names)) != len(names) or len(rows) != len(names)
            or any(not isinstance(r, dict) or not isinstance(r.get('name'), str) for r in rows)
            or {r['name'] for r in rows} != set(names)
            or any(type(r.get('available')) is not bool or (r['available'] and
                       any(type(r.get(k)) is not bool for k in fields)) for r in rows)):
        raise Blocked('DevBench native menu flag response is incomplete; gameplay readiness cannot be established')
    session.log('readiness-api-contract', nativeMenuFlags=True, gameplayReady=False,
                basis='Observed native metadata availability, not a playable-world assertion')
    session.state['readinessApi'] = {'nativeMenuFlags': True}
    if shutdown_api is not None:
        session.state['readinessApi']['mainMenuExit'] = shutdown_api
    session.save()

def validate_observer_descriptor(result):
    entries = [entry for entry in result.get('extensions', []) if entry.get('kind') == 'world_observer']
    if len(entries) != 1:
        raise AssertionError('Unique world_observer extension descriptor unavailable')
    descriptor = entries[0].get('descriptor', {})
    properties = descriptor.get('inputSchema', {}).get('properties', {})
    refs = properties.get('refs', {})
    if (descriptor.get('readOnly') is not True or properties.get('kind', {}).get('const') != 'world_observer'
            or refs.get('type') != 'array' or refs.get('maxItems', 0) < 1):
        raise AssertionError('Observer extension does not declare this read-only refs query')
    return descriptor


MOBILITY = {
    'ObjectReference': ('memberFunctions', {
        'GetItemCount': ['form'], 'PlaceAtMe': ['form', 'int', 'bool', 'bool'],
        'SetPosition': ['float', 'float', 'float'],
        'Is3DLoaded': [], 'SetMotionType': ['int', 'bool'],
    }),
    'Game': ('globalFunctions', {
        'EnablePlayerControls': ['bool'] * 8 + ['int'],
        'IsMovementControlsEnabled': [], 'IsFightingControlsEnabled': [],
        'IsLookingControlsEnabled': [], 'IsActivateControlsEnabled': [],
        'GetCurrentCrosshairRef': [], 'GetPlayerGrabbedRef': [],
    }),
    'Utility': ('globalFunctions', {
        'GetINIBool': ['string'], 'GetINIFloat': ['string'],
        'SetINIBool': ['string', 'bool'],
    }),
}
HAND = {
    'ObjectReference': ('memberFunctions', {
        'PlaceAtMe': ['form', 'int', 'bool', 'bool'],
        'MoveTo': ['objectreference', 'float', 'float', 'float', 'bool'],
        'Enable': ['bool'], 'Is3DLoaded': [], 'GetMass': [], 'Disable': ['bool'], 'Delete': [],
    }),
    'NetImmerse': ('globalFunctions', {
        'HasNode': ['objectreference', 'string', 'bool'],
        'GetNodeWorldPositionX': ['objectreference', 'string', 'bool'],
        'GetNodeWorldPositionY': ['objectreference', 'string', 'bool'],
        'GetNodeWorldPositionZ': ['objectreference', 'string', 'bool'],
    }),
    'HiggsVR': ('globalFunctions', {
        'GetSetting': ['string'], 'SetSetting': ['string', 'float'],
        'CanGrabObject': ['bool'], 'GetGrabbedObject': ['bool'], 'GetGrabbedNodeName': ['bool'],
    }),
}


def validate_papyrus_numbers(call, name):
    """DevBench packs JSON integers as Papyrus Int even in a Float slot."""
    if call.get('action') != 'call' or not isinstance(call.get('args'), list):
        return
    script, function = call.get('script'), call.get('function')
    if not isinstance(script, str) or not isinstance(function, str):
        return
    for table in (MOBILITY, HAND):
        params = table.get(script, (None, {}))[1].get(function)
        if params is None:
            continue
        for i, (value, expected) in enumerate(zip(call['args'], params)):
            if expected == 'float' and type(value) is int:
                raise ValueError(f'{name}: {script}.{function} args[{i}] needs Papyrus Float, '
                                 f'got JSON Int {value}. Write {value}.0 to preserve the Float type.')
        return


def validate_description(script, description, scope, methods):
    if str(description.get('name', '')).casefold() != script.casefold():
        raise AssertionError('Live Papyrus script identity mismatch: ' + script)
    values = description.get(scope)
    if not isinstance(values, list):
        raise AssertionError('Live Papyrus function metadata unavailable: ' + script)
    found = {}
    wanted = {key.casefold() for key in methods}
    for value in values:
        if isinstance(value, dict) and (key := str(value.get('name', '')).casefold()) in wanted:
            if key in found:
                raise AssertionError('Ambiguous live API method: ' + script + '.' + key)
            found[key] = value
    checked = []
    for name, types in methods.items():
        value = found.get(name.casefold())
        if not value:
            raise AssertionError('Live API missing ' + script + '.' + name)
        params = value.get('params')
        if not isinstance(params, list) or [str(p.get('type', '')).casefold() for p in params] != types:
            raise AssertionError('Live API parameter mismatch: ' + script + '.' + name)
        checked.append({'script': script, 'function': name, 'scope': scope,
                        'params': params, 'returnType': value.get('returnType'), 'native': value.get('native')})
        if description.get('metadataSource') == 'devbench-files':
            checked[-1].update(metadataSource='devbench-files', pexSha256=description['pexSha256'])
    return checked


def read_description(session, script):
    """Bounded metadata reads only; failures are retained, mutations never retried."""
    import time
    end = time.monotonic() + 15
    attempt = 0
    while True:
        attempt += 1
        try:
            return session.tool('papyrus', {'action': 'describe', 'script': script},
                                timeout=5, deadline=end)
        except HTTPResponseError as error:
            if error.route != 'api/tool/papyrus' or error.status not in (500, 502, 503, 504):
                raise
            session.log('papyrus-metadata-read-retry', script=script, attempt=attempt,
                        status=error.status, body=error.body, diagnostics=error.diagnostics,
                        remainingSeconds=max(0, end-time.monotonic()),
                        domain='read-only API metadata; server cause unqualified')
            if time.monotonic() >= end:
                raise
            time.sleep(min(.5, max(0, end-time.monotonic())))


def qualify(session, mobility=False, hand=False):
    required = {}
    for table, enabled in ((MOBILITY, mobility), (HAND, hand)):
        if enabled:
            for script, (scope, methods) in table.items():
                required.setdefault(script, (scope, {}))[1].update(methods)
    if required and not supports(session.state, 'refPose'):
        required['ObjectReference'][1].update({'GetPosition' + axis: [] for axis in 'XYZ'})
    session.phase('qualify-live-papyrus-api', 90)
    checked = []
    for script, (scope, methods) in required.items():
        value = read_description(session, script)
        checked.extend(validate_description(script, value, scope, methods))
    session.log('live-papyrus-api-qualified', methods=checked)
    session.state['livePapyrusApi'] = checked
    session.state['checks'].append({'name': 'live Papyrus API signatures qualified',
                                    'result': 'passed', 'observation': checked})
    session.save()
