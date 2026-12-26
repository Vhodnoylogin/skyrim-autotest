"""Pinned, declarative mod-test ABI over the executor's owned native calls."""
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import stat
import time

from .session_guard import devbench_endpoint, fence_devbench
from . import actor_domain, fixture_actors, interactive_bindings as bindings, native
from . import effect_witness, inspect_extension, inspect_series, mapped_images, producer_timing
from .native_session import settings
from .platform import Backend
from .semantic_companion import canonical_hash as digest
from .restart_budget import step_identity
from .semantic_companion import json_equal
from .scenarios import VR_PROBE_KINDS


TOOL = 'test-extension'
ABI_VERSION = 1
EXTENSION_ENDPOINT_EVIDENCE = 2
EXTENSION_SERIES_MODULE_EVIDENCE = 1
MAX_MANIFEST = 64 * 1024
IDENTIFIER = re.compile(r'[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)*\Z')
VERSION = re.compile(r'(?:0|[1-9][0-9]{0,3})(?:\.(?:0|[1-9][0-9]{0,3})){2}\Z')
SHA256 = re.compile(r'[0-9a-f]{64}\Z')
REQUIRED_DLL = re.compile(r'[a-z0-9][a-z0-9_. -]{0,91}\.dll\Z')


def _matches(pattern, value):
    return type(value) is str and len(value) <= 96 and pattern.fullmatch(value) is not None


def pin_paths(value, base):
    if type(value) is not list or len(value) > 16:
        raise ValueError('test_extensions must contain at most 16 pinned manifests')
    pins, seen = [], set()
    for row in value:
        if (type(row) is not dict or set(row) != {'path', 'sha256'}
                or type(row['path']) is not str or not row['path'].strip() or '\0' in row['path']
                or not _matches(SHA256, row['sha256'])):
            raise ValueError('Extension pin requires an explicit manifest path and lowercase SHA-256')
        path = Path(row['path'])
        if path.suffix.casefold() != '.json':
            raise ValueError('Extension manifests must be JSON files')
        path = (base / path).resolve()
        key = str(path).casefold()
        if key in seen:
            raise ValueError('Duplicate extension manifest path')
        seen.add(key)
        pins.append({'path': str(path), 'sha256': row['sha256']})
    return pins


def manifest_bytes(path):
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise ValueError('Extension manifest must be a regular file')
        with path.open('rb') as stream:
            data = stream.read(MAX_MANIFEST + 1)
    except OSError as error:
        raise ValueError(f'Extension manifest unavailable: {path}') from error
    if not 0 < len(data) <= MAX_MANIFEST:
        raise ValueError(f'Extension manifest exceeds its bound or is empty: {path}')
    return data


def _read(pin):
    path = Path(pin['path'])
    data = manifest_bytes(path)
    if hashlib.sha256(data).hexdigest() != pin['sha256']:
        raise ValueError(f'Extension manifest exceeds its bound or differs from its pin: {path}')
    return parse_manifest(data), data


def _validate_required_modules(pins):
    if type(pins) is not list or not 1 <= len(pins) <= 16:
        raise ValueError('Extension requiredModules must contain 1..16 exact DLL pins')
    names = set()
    for pin in pins:
        if (type(pin) is not dict or set(pin) != {'basename', 'sha256'}
                or not _matches(REQUIRED_DLL, pin['basename']) or not _matches(SHA256, pin['sha256'])):
            raise ValueError('Extension requiredModules needs a lowercase DLL basename and SHA-256')
        if pin['basename'] in names:
            raise ValueError('Duplicate extension requiredModules basename: ' + pin['basename'])
        names.add(pin['basename'])


def parse_manifest(data):
    """Decode manifest bytes after the caller checks their size and SHA-256."""
    try:
        from .storage import json_checks
        manifest = json.loads(data.decode('utf-8'), **json_checks(
            'Duplicate extension manifest field {!r}', 'Nonfinite extension manifest value {}'))
    except (UnicodeError, RecursionError) as error:
        raise ValueError('Extension manifest is not bounded UTF-8 JSON') from error
    if (type(manifest) is not dict or set(manifest) != {'abiVersion', 'id', 'version', 'editions', 'exports'}
            or type(manifest['abiVersion']) is not int or manifest['abiVersion'] != ABI_VERSION
            or not _matches(IDENTIFIER, manifest['id']) or not _matches(VERSION, manifest['version'])):
        raise ValueError('Unsupported extension manifest or ABI')
    editions, exports = manifest['editions'], manifest['exports']
    if (type(editions) is not list or not 1 <= len(editions) <= 2
            or any(item not in ('se', 'vr') for item in editions) or len(set(editions)) != len(editions)):
        raise ValueError('Extension must declare supported game editions')
    if type(exports) is not dict or not 1 <= len(exports) <= 32:
        raise ValueError('Extension must contain 1..32 named exports')
    for name, export in exports.items():
        if not _matches(IDENTIFIER, name) or type(export) is not dict:
            raise ValueError('Invalid extension export')
        route = export
        if 'requiredModules' in export:
            _validate_required_modules(export['requiredModules'])
            route = {key: value for key, value in export.items() if key != 'requiredModules'}
        if route.get('kind') == 'native-binding' and set(route) == {'kind', 'binding'} and type(route['binding']) is dict:
            continue
        if route == {'kind': 'fixture-npc'}:
            continue
        if route.get('kind') == inspect_extension.KIND:
            inspect_extension.validate_export(route)
            continue
        raise ValueError(f'Unsupported route for extension export {name}')
    return manifest


def validate_step(step):
    args = step.get('args')
    required = {'extension', 'version', 'operation', 'request'}
    if (type(args) is not dict or not required <= args.keys()
            or args.keys() - required - {'sampling', 'subjectSampling', effect_witness.FIELD}
            or not _matches(IDENTIFIER, args['extension']) or not _matches(VERSION, args['version'])
            or not _matches(IDENTIFIER, args['operation']) or type(args['request']) is not dict):
        raise ValueError('Extension step requires an explicit id, version, operation and request')
    if 'poll' in step and type(step['poll']) is not bool:
        raise ValueError('Extension poll must be boolean')
    if effect_witness.FIELD in args:
        effect_witness.declare(step)
    sampling = inspect_series.sampling_for_step(step)
    if sampling is not None or 'sampling' in args:
        inspect_series.validate(sampling, step.get('timeout'))
        if (step.get('poll') is not True and 'until' in sampling
                and inspect_series.MATCHED_ASSERTION not in step.get('assert', [])):
            raise ValueError('Extension convergence requires an assertion that result.convergence.status equals matched')
    try:
        size = len(json.dumps(args, allow_nan=False, ensure_ascii=True).encode('ascii'))
    except (ValueError, TypeError, RecursionError) as error:
        raise ValueError('Extension request must be finite JSON') from error
    if size > 16 * 1024:
        raise ValueError('Extension request exceeds 16KiB')


def _fixture_tag(value):
    if (type(value) is not dict or set(value) != {'fixtureTag'} or type(value['fixtureTag']) is not str
            or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', value['fixtureTag'])):
        raise ValueError('Extension actor target requires a prior disposable fixture tag')
    return value['fixtureTag']


def _binding_request(entry, request, policy, actor, *, timing=None, operation_nonce=None):
    fields = {'args', 'self'} if entry['actorSelf'] else {'args'}
    if set(request) != fields or type(request['args']) is not list or len(request['args']) != len(entry['params']):
        raise ValueError('Extension request does not match the frozen native signature')
    result = {'bindingId': entry['id'], 'args': []}
    values = request['args']
    if timing is not None:
        values = producer_timing.bind_arguments(entry, values, timing, operation_nonce)
    if entry['actorSelf']:
        result['self'] = actor(_fixture_tag(request['self']))
    for index, (value, kind) in enumerate(zip(values, entry['params'])):
        if index in entry['actorArgs']:
            value = actor(_fixture_tag(value))
        elif index in entry['raceArgs']:
            value = actor_domain.form(value)
            if value not in policy['allowedRaceForms']:
                raise ValueError('Extension race argument is outside the frozen allowlist')
        else:
            value = bindings._value(value, kind)
        result['args'].append(value)
    return result


def _ordered_steps(scenario):
    return [(section, index, step) for section in ('steps', 'postSteps')
            for index, step in enumerate(scenario.get(section, []))]


def prepare(configuration, scenario):
    """Bind exact manifest bytes and authorized operations before MO2 recovery or setup."""
    from .owned_saves import declares_plain_load
    from .component_selection import HAS_VR
    if HAS_VR:
        from . import vr_melee

    ordered = _ordered_steps(scenario)
    interactive = configuration.get('interactive_session')
    agent_reads = isinstance(interactive, dict) and TOOL in (interactive.get('allowedTools') or ())
    if not any(step.get('tool') == TOOL for _, _, step in ordered):
        if agent_reads:
            raise ValueError('Interactive test-extension needs a prepared read-only snapshot step')
        if HAS_VR and any(vr_melee.planned_request(step) for _, _, step in ordered):
            raise ValueError(vr_melee.FIXTURE_REQUIRED)
        return {}, {}
    if scenario.get('kind') not in VR_PROBE_KINDS and any(section == 'postSteps' for section, _, _ in ordered):
        raise ValueError('Extension postSteps require a VR hand or mobility probe')
    if scenario.get('kind') in VR_PROBE_KINDS and any(
            step.get('tool') == TOOL and section == 'steps' for section, _, step in ordered):
        raise ValueError('The selected VR probe does not execute main scenario steps')

    effect_parts = effect_witness.plan(ordered)
    cfg = settings(configuration)
    policy = cfg.get('nativeBindings')
    authorized = {item['id']: item for item in policy['bindings']} if policy else {}
    by_id = {}
    for pin in configuration.get('test_extensions', []):
        manifest, raw = _read(pin)
        if manifest['id'] in by_id:
            raise ValueError(f'Duplicate extension id {manifest["id"]}')
        by_id[manifest['id']] = manifest, pin, raw

    steps, sources, fixtures, providers, images = {}, {}, {}, {}, {}
    disposable, swung = set(), set()
    world = 0
    edition = configuration.get('game_edition', 'vr')
    last_assertion = max((i for i, (_, _, step) in enumerate(ordered) if step.get('assert')), default=-1)
    def prior_actor(tag):
        if tag not in fixtures:
            raise ValueError(f'Extension actor tag {tag} does not refer to an earlier owned fixture')
        if fixtures[tag] != world:
            raise ValueError(f'Extension actor tag {tag} is from a previous world after an ordinary owned load or restart')

    def offline_fixture(value):
        prior_actor(_fixture_tag(value))
        # A canonical stand-in checks the schema. Actual FormIDs come from the run.
        return '0xFF000001', None

    for ordinal, (section, index, step) in enumerate(ordered):
        if step.get('tool') != TOOL:
            if step.get('tool') == 'platform' and declares_plain_load(step.get('args', {})):
                world += 1
            if HAS_VR and (swing := vr_melee.planned_request(step)):
                tag = swing['actorTag']
                if tag not in disposable or fixtures[tag] != world:
                    raise ValueError(vr_melee.FIXTURE_REQUIRED)
                if tag in swung:
                    raise ValueError('Scenario allows only one virtual Vive swing per exact fixture')
                swung.add(tag)
            continue
        validate_step(step)
        args = step['args']
        slot = f'{section}:{index}'
        effect = effect_parts.get(slot)
        key = args['extension']
        if key not in by_id:
            raise ValueError(f'Extension {key} has no pinned manifest')
        manifest, pin, data = by_id[key]
        if edition not in manifest['editions'] or manifest['version'] != args['version']:
            raise ValueError(f'Extension {key} does not support the requested version or edition')
        export = manifest['exports'].get(args['operation'])
        if export is None:
            raise ValueError(f'Extension {key} does not export {args["operation"]}')
        sampling = inspect_series.sampling_for_step(step)
        subject_witness = None
        if 'sampling' in args or 'subjectSampling' in args:
            if export['kind'] != inspect_extension.KIND or export['responseContract'] != 'owned-snapshot-v2':
                raise ValueError('Extension sampling requires a read-only owned-snapshot-v2 inspect export')
            if sampling is None and 'subjectSampling' in args:
                subject_witness = inspect_series.subject_witness(step)
                inspect_series.validate_witness(subject_witness, export['resultTypes'])
        if sampling is not None or 'sampling' in args:
            inspect_series.validate(sampling, step['timeout'], inspect_series.reserve(export),
                                    result_types=export['resultTypes'])
        if export['kind'] == 'fixture-npc':
            request = fixture_actors.validate_request(args['request'], policy)
            if request['tag'] in fixtures or len(fixtures) >= 16:
                raise ValueError('Duplicate or excessive extension fixture tags')
            if request.get('persistentForOwnedSave') and cfg.get('npcPersistence') is not True:
                raise ValueError('Persistent extension fixture requires the operator npcPersistence opt-in')
            from .npc_persistence import validate_generic_creation
            validate_generic_creation(configuration, request)
            fixtures[request['tag']] = world
            if not request.get('persistentForOwnedSave'):
                disposable.add(request['tag'])
        elif export['kind'] == inspect_extension.KIND:
            request, _ = inspect_extension.bind_observer_targets(export, args['request'], offline_fixture)
            if effect is not None and effect['role'] != 'mutation':
                prior_actor(effect['spec']['fixtureTag'])
                operation_nonce = '0' * 32 if effect['role'] == 'readback' and producer_timing.FIELD in effect['spec'] else None
                request = effect_witness.wire(export, request, effect['spec'], '0xFF000001', operation_nonce=operation_nonce)
            inspect_extension.validate_request(export, request, edition, step.get('timeout', 20))
            # Repeated samples share the same parsed export. Compare contracts
            # only across distinct declarations, still checking every request.
            first = providers.setdefault(export['provider'], export)
            if first is not export and not json_equal(
                    inspect_extension.provider_contract(first), inspect_extension.provider_contract(export)):
                raise ValueError('Conflicting contracts for one inspect provider')
        else:
            binding_id = export['binding'].get('id')
            admitted = authorized.get(binding_id) if type(binding_id) is str else None
            if admitted is None or not json_equal(admitted, export['binding']):
                raise ValueError(f'Extension {key} differs from the operator-approved binding')
            timing = effect['spec'].get(producer_timing.FIELD) if effect is not None and effect['role'] == 'mutation' else None
            _binding_request(admitted, args['request'], policy, prior_actor, timing=timing,
                             operation_nonce='0' * 32 if timing is not None else None)
            if admitted['effect'] == 'mutate' and (step.get('observe') is not True or step.get('assert')
                                                   or ordinal >= last_assertion):
                raise ValueError('Native mutation receipt requires observe:true and a later asserted observation')
        sources[pin['sha256']] = data
        record = {'step': step_identity(section, index, step), 'abiVersion': ABI_VERSION,
                  'extension': key, 'version': manifest['version'], 'operation': args['operation'],
                  'manifestSha256': pin['sha256'], 'export': export}
        if export['kind'] == inspect_extension.KIND:
            record['request'] = args['request']
            if sampling and 'until' in sampling:
                record['convergence'] = sampling
            if sampling and 'witness' in sampling:
                record['sampleWitness'] = sampling['witness']
            if subject_witness is not None:
                record['subjectWitness'] = subject_witness
        if effect is not None:
            record[effect_witness.FIELD] = effect
        # A process can supply only one qualified image under a given DLL name.
        # Check the selected operations together before MO2 or the game starts.
        modules = export.get('requiredModules', ())
        if 'providerModule' in export:
            modules = (*modules, export['providerModule'])
        for image in modules:
            previous = images.setdefault(image['basename'].casefold(), image)
            if previous['sha256'] != image['sha256']:
                raise ValueError('Conflicting test extension provider SHA-256 pins: ' + previous['basename'])
        steps[slot] = record
    for stage in configuration.get('staged_plugins', ()):
        target = PureWindowsPath(stage['destination'])
        if target.parent != PureWindowsPath('SKSE/Plugins'):
            continue
        image = images.get(target.name.casefold())
        if image and image['sha256'] != stage['sha256']:
            raise ValueError('Staged DLL SHA-256 conflicts with the test extension provider pin: ' + image['basename'])
    if agent_reads and not any(_agent_template(record) for record in steps.values()):
        raise ValueError('Interactive test-extension needs a prepared read-only snapshot step')
    effect_witness.check_plan(effect_parts, steps, scenario)
    return steps, sources


def _describe_operation(record):
    export = record['export']
    operation = {key: record[key] for key in ('extension', 'version', 'operation', 'manifestSha256')}
    kind = operation['kind'] = export['kind']
    if kind == inspect_extension.KIND:
        operation.update(effect='read', provider={
            'id': export['provider'], 'version': export['providerVersion'], 'module': export['providerModule'],
            'inputSchemaSha256': digest(export['inputSchema']), 'responseContract': export['responseContract'],
        })
    elif kind == 'native-binding':
        binding = export['binding']
        operation.update(effect=binding['effect'], bindingId=binding['id'], bindingSha256=digest(binding))
    else:
        operation['effect'] = 'mutate'
    if 'requiredModules' in export:
        operation['requiredModules'] = export['requiredModules']
    operation['steps'] = []
    return operation


def describe_plan(plan):
    """Expose the frozen declarations a candidate will admit inside its owned game."""
    operations = {}
    for record in plan.values():
        key = record['extension'], record['operation']
        if key not in operations:
            operations[key] = _describe_operation(record)
        item = operations[key]
        item['steps'].append(record['step'])
        if 'convergence' in record:
            item.setdefault('convergenceSteps', []).append({'step': record['step'], 'sampling': record['convergence']})
        witness = record.get('sampleWitness', record.get('subjectWitness'))
        if witness is not None:
            item.setdefault('sampleWitnessSteps', []).append({'step': record['step'], 'witness': witness})
        if effect_witness.FIELD in record:
            item.setdefault('effectWitnessSteps', []).append({'step': record['step'], **record[effect_witness.FIELD]})
    return {'abiVersion': ABI_VERSION, 'planSha256': digest(plan), 'liveAdmission': 'pending',
            'operations': list(operations.values())}


def preserve(session, plan, sources):
    if not plan:
        return
    directory = session.dir / 'test-extensions'
    directory.mkdir()
    for sha256, raw in sources.items():
        (directory / (sha256 + '.json')).write_bytes(raw)
    session.state['testExtensionPlan'] = plan
    session.state['testExtensionPlanSha256'] = digest(plan)
    session.state['testExtensionEvidenceVersion'] = EXTENSION_ENDPOINT_EVIDENCE
    session.state['testExtensionSeriesModuleEvidenceVersion'] = EXTENSION_SERIES_MODULE_EVIDENCE


def archive_endpoint_evidence(directory, state):
    """Require the archived producer and run state to agree on endpoint evidence."""
    from .qualification_run import archived_evidence_marker

    return archived_evidence_marker(directory, state, 'test_extension.py', 'testExtensionEvidenceVersion',
                                    'EXTENSION_ENDPOINT_EVIDENCE', EXTENSION_ENDPOINT_EVIDENCE)


def archive_series_module_evidence(directory, state):
    from .qualification_run import archived_evidence_marker

    return archived_evidence_marker(directory, state, 'test_extension.py', 'testExtensionSeriesModuleEvidenceVersion',
                                    'EXTENSION_SERIES_MODULE_EVIDENCE', EXTENSION_SERIES_MODULE_EVIDENCE)


def _required_module_images(backend, game, pins, stage, expected=None):
    requested = {pin['basename']: pin['sha256'] for pin in pins}
    if not requested:
        return {}
    try:
        if expected is not None and (missing := requested.keys() - expected.keys()):
            raise ValueError('Extension lacks an admitted required module image: ' + ', '.join(sorted(missing)))
        images = mapped_images.collect(game, requested, backend.end)
        if expected is not None and (changed := [name for name in requested if images[name] != expected[name]]):
            raise ValueError('Extension required module image changed: ' + ', '.join(changed))
    except (OSError, RuntimeError, ValueError) as error:
        backend.s.log('test-extension-required-module-refused', stage=stage, game=game,
                      worldGeneration=backend.s.state.get('ownedWorldGeneration'),
                      planSha256=backend.s.state.get('testExtensionPlanSha256'), pins=requested, reason=str(error))
        raise
    return images


def qualify(session, deadline):
    """Read actual API metadata after verified world readiness, without subject actions."""
    plan = session.state.get('testExtensionPlan')
    if not plan:
        return

    with fence_devbench(session) as port:
        _qualify(session, deadline, plan, port)


def _qualify(session, deadline, plan, port):
    backend = Backend(session, deadline)
    game, generation = _world(backend)
    exports = [record['export'] for record in plan.values()]
    required_modules = {pin['basename']: pin for export in exports for pin in export.get('requiredModules', ())}
    required_images = _required_module_images(backend, game, required_modules.values(), 'before-admission')
    metadata, observations = {}, {}
    needs_observer = any(export['kind'] == 'fixture-npc' or
                         (export['kind'] == 'native-binding' and (export['binding']['actorSelf'] or export['binding']['actorArgs']))
                         for export in exports)
    inspect_providers = {export['provider']: export for export in exports if export['kind'] == inspect_extension.KIND}
    registry = backend.call('inspect', {'kind': 'extensions'}) if needs_observer or inspect_providers else None
    if needs_observer:
        from .api_contract import validate_observer_descriptor
        validate_observer_descriptor(registry)
    for provider, export in inspect_providers.items():
        requests = [record['request'] for record in plan.values()
                    if record['export']['kind'] == inspect_extension.KIND and record['export']['provider'] == provider]
        try:
            observations[provider] = inspect_extension.admit(
                backend, export, game, registry, requests,
                required_capabilities=producer_timing.required_capabilities(plan, provider))
        except ValueError as error:
            raise ValueError(f'Cannot admit inspect provider {provider}: {error}') from error
    if any(export['kind'] == 'fixture-npc' for export in exports):
        fixture_actors._qualify(backend)
    descriptions = {}
    for export in exports:
        if export['kind'] != 'native-binding':
            continue
        entry = export['binding']
        if entry['id'] in metadata:
            continue
        if entry['script'] not in descriptions:
            descriptions[entry['script']] = backend.call('papyrus', {'action': 'describe', 'script': entry['script']})
        metadata[entry['id']] = bindings.validate_metadata(entry, descriptions[entry['script']])
    verified_images = {}
    for provider, export in inspect_providers.items():
        pin = export['providerModule']
        name = pin['basename'].casefold()
        if name not in verified_images:
            verified_images[name] = inspect_extension._module(backend, game, pin)
        if verified_images[name] != observations[provider]['module']:
            raise ValueError(f'Inspect provider {provider} module changed before extension admission')
    _required_module_images(backend, game, required_modules.values(), 'after-admission', expected=required_images)
    if _world(backend) != (game, generation):
        raise ValueError('Owned world changed during extension capability admission')
    admission = {'game': game, 'worldGeneration': generation, 'port': port, 'bindings': metadata, 'observations': observations,
                 'planSha256': session.state['testExtensionPlanSha256']}
    if required_images:
        admission['requiredModuleImages'] = required_images
    session.state['testExtensionAdmission'] = admission
    session.save()
    session.log('test-extension-admitted', **admission)


def _world(backend):
    state = backend.s.state
    if not state.get('testProfile') or state.get('gameplayBootstrap', {}).get('completed') is not True:
        raise ValueError('Test extensions require verified owned gameplay')
    batch = backend.guard_world()
    backend.remaining()
    devbench_endpoint(backend.s)
    game, generation = state.get('game'), state.get('ownedWorldGeneration')
    if not game or not native.alive(game) or type(generation) is not int or generation <= 0:
        raise ValueError('Test extension world identity unavailable')
    if isinstance(batch, list) and any(
            record['export'].get('provider') == 'world_observer' for record in state.get('testExtensionPlan', {}).values()):
        if inspect_extension.retain_observer_lifecycle(state, game, generation, batch):
            backend.s.save()
    return dict(game), generation


def _agent_template(record):
    export = record['export']
    return (record['step']['section'] == 'steps' and export['kind'] == inspect_extension.KIND
            and export['responseContract'] == 'owned-snapshot-v2' and effect_witness.FIELD not in record)


def agent_template(state, args):
    """Only a completed, immutable snapshot in the same game and world may supply a fresh read."""
    if type(args) is not dict or set(args) != {'step'} or type(args['step']) is not int or args['step'] < 0:
        raise ValueError('Use an exact zero-based snapshot step index')
    plan = state.get('testExtensionPlan', {})
    slot = f'steps:{args["step"]}'
    record = plan.get(slot)
    prior = state.get('testExtensionAttempts', {}).get(slot, {})
    evidence = prior.get('evidence', {})
    if (not record or state.get('testExtensionPlanSha256') != digest(plan) or not _agent_template(record)
            or prior.get('status') != 'returned' or evidence.get('step') != record['step']
            or evidence.get('manifestSha256') != record['manifestSha256']
            or evidence.get('runId') != state.get('id') or evidence.get('game') != state.get('game')
            or evidence.get('worldGeneration') != state.get('ownedWorldGeneration')):
        raise ValueError('No completed read-only snapshot step in the current owned world')
    return record


def agent_read(session, args, command_id, deadline):
    state = session.state
    settings = state.get('configuration', {}).get('interactive_session', {})
    if (state.get('phase') != 'interactive-session' or TOOL not in settings.get('allowedTools', ())
            or 'agentInput' in settings or not re.fullmatch('[0-9a-f]{32}', command_id)):
        raise ValueError('Plugin read requires the active unpaired agent route and command identity')
    record = agent_template(state, args)
    with fence_devbench(session) as port:
        return _dispatch(session, record, record['request'], None, deadline, port, command_id=command_id)


def execute(session, step, deadline):
    """Dispatch one frozen extension step and preserve identity and timing with its receipt."""
    with fence_devbench(session) as port:
        return _execute(session, step, deadline, port)


def _execute(session, step, deadline, port):
    state = session.state
    step_id = state['activeScenarioStep']
    plan = state.get('testExtensionPlan', {})
    record = plan.get(f'{step_id["section"]}:{step_id["index"]}')
    plan_hash = state.get('testExtensionPlanSha256')
    if (record is None or plan_hash != digest(plan) or record['step'] != step_id
            or step_identity(step_id['section'], step_id['index'], step) != step_id):
        raise ValueError('Extension dispatch requires the exact prepared scenario step')
    sampling = record['convergence'] if step.get('poll') is True else step['args'].get('sampling')
    return _dispatch(session, record, step['args']['request'], sampling, deadline, port)


def _dispatch(session, record, args, sampling, deadline, port, *, command_id=None):
    state, step_id = session.state, record['step']
    plan, plan_hash = state['testExtensionPlan'], state['testExtensionPlanSha256']
    backend = Backend(session, deadline)
    game, generation = _world(backend)
    if command_id:
        agent_template(state, {'step': step_id['index']})
    current = state.get('testExtensionAdmission', {})
    if (current.get('game'), current.get('worldGeneration'), current.get('port'), current.get('planSha256')) != (
            game, generation, port, plan_hash):
        qualify(session, deadline)
        current = state['testExtensionAdmission']
    export = record['export']
    evidence = {'runId': state['id'], 'scenarioSha256': state['scenarioHash'],
                'phase': state['phase'], 'gameEdition': state['gameEdition'], 'game': game,
                'worldGeneration': generation, 'port': port, 'step': step_id, 'manifestSha256': record['manifestSha256']}
    identity = {key: record[key] for key in ('extension', 'version', 'operation', 'abiVersion')}
    if command_id:
        evidence['interactiveCommandId'] = command_id
        evidence['sourceStep'] = evidence.pop('step')
    prefix = 'interactive-extension' if command_id else 'test-extension'
    attempt = command_id or f'{step_id["section"]}:{step_id["index"]}'
    attempts = state.setdefault('interactiveExtensionAttempts' if command_id else 'testExtensionAttempts', {})
    if attempt in attempts:
        raise ValueError('Extension step already attempted; never replay')
    required = export.get('requiredModules', ())
    if required:
        before = _required_module_images(backend, game, required, 'before-dispatch',
                                         expected=current.get('requiredModuleImages', {}))
        if _world(backend) != (game, generation):
            raise ValueError('Owned world changed before extension dispatch')
        evidence['requiredModuleImages'] = {'before': before}
    child_deadline = bindings.child_deadline(deadline)
    effect = record.get(effect_witness.FIELD)
    proof, baseline_provider = effect_witness.bind(session, effect, evidence) if effect else (None, None)
    timing = effect['spec'].get(producer_timing.FIELD) if effect is not None else None
    if proof is not None:
        evidence[effect_witness.FIELD] = proof
        if effect['role'] == 'mutation':
            observation = plan[f'{step_id["section"]}:{effect["readbackIndex"]}']['export']
            pin = observation['providerModule']
            admitted_image = current['observations'][observation['provider']]['module']
            verified_images = evidence.get('requiredModuleImages', {}).get('before', {})
            observed_image = verified_images.get(pin['basename'].casefold())
            if observed_image is None:
                observed_image = inspect_extension._module(backend, game, pin)
            if observed_image != admitted_image or observed_image != baseline_provider['module']:
                raise ValueError('Effect witness observation provider changed after the baseline; mutation was not dispatched')
    attempts[attempt] = {'status': 'intent', 'extension': identity, 'evidence': evidence}
    session.save()
    session.log(prefix + '-intent', extension=identity, evidence=evidence)
    started = time.monotonic()
    cursor = None
    if export['kind'] == inspect_extension.KIND:
        provider = export['provider']
        admitted = state['testExtensionAdmission']['observations'][provider]
        def resolve_fixture(value):
            verified = fixture_actors.require_fixture_tag(session, _fixture_tag(value))
            incarnation = verified.get('incarnation')
            if type(incarnation) is not dict:
                raise ValueError('Extension fixture has no native incarnation witness')
            return verified['reference'], incarnation
        request, witnesses = inspect_extension.bind_observer_targets(export, args, resolve_fixture)
        evidence['provider'] = {'identifier': provider, 'version': export['providerVersion'],
                                'module': admitted['module'], 'inputSchemaSha256': admitted['inputSchemaSha256']}
        check_sample = None
        if proof is not None:
            spec = effect['spec']
            request = effect_witness.wire(export, request, spec, proof['actor']['reference'],
                                          operation_nonce=proof.get('operationNonce'))
            if baseline_provider is not None and any(not json_equal(v, baseline_provider.get(k))
                                                    for k, v in evidence['provider'].items()):
                raise ValueError('Effect witness provider changed after the baseline')

            def check_sample(raw, sample):
                if baseline_provider is not None:
                    previous = baseline_provider['sample']
                    inspect_extension.require_fresh_snapshot(previous, sample)
                    if (not json_equal(sample['game'], previous['game'])
                            or sample['worldGeneration'] != previous['worldGeneration'] or sample['clock'] <= previous['clock']):
                        raise ValueError('Effect witness readback is not newer in the baseline world')
                return effect_witness.sample_value(spec['paths'], raw, proof['actor'])
        if sampling is not None:
            def check_sample_modules(stage):
                return _required_module_images(backend, game, required, stage, expected=before)

            result = inspect_series.collect(backend, export, request, admitted, sampling,
                                            evidence, attempts[attempt], _world, check_sample=check_sample,
                                            check_modules=check_sample_modules if required else None)
            if check_sample is not None:
                last = result['samples'][-1]
                effect_witness.after_value(proof, check_sample(last['result'], last['sample']))
                sample_raw, sample_cursor = last['result'], last['sample']
        else:
            result, cursor = inspect_extension.snapshot(Backend(session, child_deadline), export, request, game,
                                                        generation, admitted, witnesses)
            evidence['provider']['sample'] = cursor
            if check_sample is not None:
                value = check_sample(result, cursor)
                if effect['role'] == 'baseline':
                    proof['value'] = value
                else:
                    effect_witness.after_value(proof, value)
                sample_raw, sample_cursor = result, cursor
        if timing is not None and effect['role'] == 'readback':
            proof[producer_timing.FIELD] = producer_timing.verify(
                timing, sample_raw, proof['actor'], proof['operationNonce'], baseline_provider['sample'], sample_cursor)
    elif export['kind'] == 'fixture-npc':
        policy = settings(state['configuration'])['nativeBindings']
        result = fixture_actors.create(session, args, child_deadline, policy)
    else:
        policy = settings(state['configuration'])['nativeBindings']
        def actor(tag):
            fixture = fixture_actors.require_fixture_tag(session, tag)
            return {'reference': fixture['reference'], 'base': fixture['base']}
        request = _binding_request(export['binding'], args, policy, actor, timing=timing,
                                   operation_nonce=proof.get('operationNonce') if proof is not None else None)
        if proof is None:
            result = bindings.guarded_call(session, request, child_deadline, policy)
        else:
            result = bindings.guarded_call(session, request, child_deadline, policy, record_invocation=True)
            effect_witness.mutation_actor(result, proof['actor'])
            if timing is not None:
                producer_timing.require_acceptance(result)
    if required:
        after = _required_module_images(backend, game, required, 'after-dispatch', expected=before)
        evidence['requiredModuleImages'] = {'before': before, 'after': after}
    if (required or sampling is None) and _world(backend) != (game, generation):
        raise ValueError('Owned world changed during extension call; never replay')
    if cursor is not None and export['responseContract'] == 'world-observer-v1':
        cursor['observerLifecycleSequence'] = inspect_extension.confirm_observer_epoch(state, cursor)
    if 'subjectWitness' in record:
        evidence['provider']['witness'] = inspect_series.project_witness(result, None, record['subjectWitness'])
    result = {'extension': identity, 'result': result,
              'evidence': {**evidence, 'elapsedMs': int((time.monotonic() - started) * 1000)}}
    if cursor is not None:
        state.setdefault('testExtensionReadCursors', {})[provider] = cursor
    attempts[attempt]['status'] = 'returned'
    session.save()
    session.log(prefix + '-returned', extension=identity, evidence=result['evidence'])
    return result
