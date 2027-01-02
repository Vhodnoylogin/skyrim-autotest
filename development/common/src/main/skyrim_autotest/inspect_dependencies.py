"""Admit operator-pinned raw inspect dependencies before scenario actions."""
import copy
import json
import time

from .actor_domain import observer_request
from .component_selection import HAS_SE, HAS_VR
from .session_guard import Blocked, devbench_endpoint, fence_devbench
from .semantic_companion import canonical_hash as digest


INSPECT_ENDPOINT_EVIDENCE = 1
INSPECT_MODULE_EVIDENCE = 1


def policy(value, *, bridge_world=False):
    from .inspect_extension import _DLL, _PATH, _PROVIDER, _SHA256, _name
    from .semantic_companion import result_type

    if type(value) is not dict or not 1 <= len(value) <= 8:
        raise ValueError('inspect_dependencies requires between one and eight named providers')
    for kind, declaration in value.items():
        fields = {'inputSchemaSha256', 'modules', 'probe'}
        deferred = (bridge_world and kind == 'world_observer' and type(declaration) is dict
                    and declaration.get('devbenchSource') == 'bridge')
        if deferred:
            fields.add('devbenchSource')
        if not _name(kind, _PROVIDER) or kind == 'extensions' or type(declaration) is not dict or set(declaration) != fields:
            raise ValueError('Inspect dependency requires a provider, schema pin, module pins and probe')
        if not _name(declaration['inputSchemaSha256'], _SHA256):
            raise ValueError('Inspect dependency requires the canonical input schema SHA-256')
        modules = declaration['modules']
        if (type(modules) is not dict or not 1 <= len(modules) <= 4 or
                any(not _name(name, _DLL) or not _name(hash_value, _SHA256) for name, hash_value in modules.items()) or
                len({name.casefold() for name in modules}) != len(modules) or
                (deferred and set(modules) != {'skyrimworldobserver.dll'}) or
                (not deferred and not any(name.casefold() == 'devbench.dll' for name in modules))):
            raise ValueError('Inspect dependency requires unique DLL pins including DevBench.dll')
        probe = declaration['probe']
        if type(probe) is not dict or set(probe) != {'args', 'equals'}:
            raise ValueError('Inspect dependency probe requires arguments and exact expected fields')
        args, expected = probe['args'], probe['equals']
        if (type(args) is not dict or 'kind' in args or len(json.dumps(args, allow_nan=False)) > 8192 or
                type(expected) is not dict or not 1 <= len(expected) <= 12 or
                any(not _name(path, _PATH) or not (item is None or type(item) in (bool, str)
                        or result_type(item, 'number')) or (type(item) is str and len(item) > 512)
                    for path, item in expected.items())):
            raise ValueError('Inspect dependency probe requires bounded JSON arguments and scalar expected fields')
    return copy.deepcopy(value)


def bound(state, dependencies):
    """Bind the bundled reader to the selected host without changing dispatch fingerprints."""
    if not isinstance(dependencies, dict):
        return dependencies
    world = dependencies.get('world_observer')
    if not isinstance(world, dict) or 'devbenchSource' not in world:
        return dependencies
    from .world_state import HOST
    host = state.get('preflight', {}).get('sourceDevBench')
    if (not state['configuration'].get('bridge_environment') or not isinstance(host, dict)
            or host.get('path', '').casefold() != HOST.casefold() or not host.get('real')
            or host.get('absent') or not host.get('sha256')):
        raise ValueError('World observation requires a resolved Bridge DevBench provider')
    resolved = policy(dependencies, bridge_world=True)
    declaration = resolved['world_observer']
    del declaration['devbenchSource']
    declaration['modules']['devbench.dll'] = host['sha256']
    return policy(resolved)


def controller_dependencies(steps, configuration):
    kinds = set()
    controller_actions = [step['args'].get('request', {}).get('action') for step in steps
                          if step.get('tool') == 'platform'
                          and step.get('args', {}).get('operation') == 'controller.perform']
    if not controller_actions:
        return kinds
    if not HAS_VR:
        raise ValueError('Physical VR controller operations cannot run against Skyrim SE')
    from . import vr_hand_motion, vr_hand_world, vr_inventory, vr_melee, vr_tween, vr_weapon
    if any(action in vr_inventory.ACTIONS for action in controller_actions):
        vr_inventory.require_configuration(configuration, equip=vr_inventory.EQUIP_ACTION in controller_actions)
        kinds.add(vr_inventory.KIND)
    if vr_weapon.ACTION in controller_actions:
        vr_weapon.require_configuration(configuration)
        kinds.add(vr_inventory.KIND)
    if any(action in vr_tween.ACTIONS for action in controller_actions):
        vr_tween.require_configuration(configuration)
    if any(vr_hand_motion.planned_observation(step) for step in steps):
        vr_hand_world.require_configuration(configuration)
        kinds.add(vr_hand_world.KIND)
    if vr_melee.ACTION in controller_actions:
        vr_melee.require_configuration(configuration)
        kinds.update((vr_hand_world.KIND, vr_inventory.KIND))
    return kinds


def needs_world_observer(steps):
    for step in steps:
        if step.get('tool') != 'platform':
            continue
        req = step.get('args', {}).get('request', {})
        if observer_request(step) or req.get('requireHandle') is True or req.get('action') == 'tag_held_reference':
            return True
    return False


def planned(scenario, configuration):
    from . import world_state
    dependencies = configuration.get('inspect_dependencies', {})
    steps = [*scenario.get('steps', []), *scenario.get('postSteps', [])]
    kinds = {args.get('kind') for step in steps
             if step.get('tool') == 'inspect' and isinstance(args := step.get('args'), dict)
             and type(args.get('kind')) is str}
    kinds.update(controller_dependencies(steps, configuration))
    if world_state.uses_world(steps) or configuration.get('interactive_session'):
        kinds.add('world_observer')
    if not dependencies:
        return
    if unused := sorted(set(dependencies) - kinds):
        raise ValueError('Unused inspect dependencies in this scenario: ' + ', '.join(unused))
    if HAS_SE:
        from .engine_hit_witness import planned as planned_hits
        if planned_hits(scenario, configuration):
            hit_pin = configuration['engine_hit_witness']['devbenchSha256']
            if any(sha != hit_pin for item in dependencies.values() for name, sha in item['modules'].items()
                   if name.casefold() == 'devbench.dll'):
                raise ValueError('Inspect dependencies and engine hit witness require the same DevBench.dll pin')
    pins = {}
    for item in dependencies.values():
        for name, sha in item['modules'].items():
            if pins.setdefault(name.casefold(), sha) != sha:
                raise ValueError('Conflicting inspect dependency pins for ' + name)
    if 'se_motion' in configuration:
        from .se_motion import staged_pins
        for name, sha in staged_pins(configuration['se_motion']).items():
            if name in pins and pins[name] != sha:
                raise ValueError('Inspect dependency pin conflicts with the SE movement hold pin: ' + name)
    if 'se_look' in configuration:
        from .se_look import staged_pins
        for name, sha in staged_pins(configuration['se_look']).items():
            if name in pins and pins[name] != sha:
                raise ValueError('Inspect dependency pin conflicts with the SE gameplay aim pin: ' + name)


def _context(state, dependencies):
    return {'game': copy.deepcopy(state.get('game')), 'port': state.get('port'),
            'worldGeneration': state.get('ownedWorldGeneration'), 'policySha256': digest(dependencies)}


def registry_proof(dependencies, registry):
    from .inspect_extension import _matches, _schema

    from .inspect_extension import registry_descriptors
    lookup = registry_descriptors(registry, 'Inspect dependency registry unavailable')

    providers, modules = {}, {}
    for kind, declaration in dependencies.items():
        descriptor = lookup(kind)
        if type(descriptor) is not dict or descriptor.get('readOnly') is not True:
            raise ValueError('Inspect dependency registration missing, ambiguous or mutable: ' + kind)
        schema = descriptor.get('inputSchema')
        _schema(schema)
        expected_hash = declaration['inputSchemaSha256']
        if digest(schema) != expected_hash:
            raise ValueError('Inspect dependency schema differs from its pin: ' + kind)
        request = probe_request(kind, declaration)
        if not _matches(schema, request):
            raise ValueError('Inspect dependency probe arguments violate the schema: ' + kind)
        providers[kind] = {'inputSchemaSha256': expected_hash, 'inputSchema': schema,
                           'probeFields': sorted(declaration['probe']['equals'])}
        for name, sha in declaration['modules'].items():
            if modules.setdefault(name.casefold(), sha) != sha:
                raise ValueError('Conflicting inspect dependency pins for ' + name)
    return providers, modules


def probe_request(kind, declaration):
    return {'kind': kind, **declaration['probe']['args']}


def _check_scenario_requests(state, providers):
    from . import world_state
    if HAS_VR:
        from . import vr_hand_motion, vr_hand_world, vr_inventory, vr_melee
    from .inspect_extension import _matches
    from .scenarios import resolve_args, uses_probe_reference

    scenario = state.get('scenario', {})
    for section in ('steps', 'postSteps'):
        for index, step in enumerate(scenario.get(section, ())):
            if HAS_VR and vr_melee.planned_request(step):
                requests = (vr_hand_world.target_query('0xFF000001'), {'kind': vr_inventory.KIND})
            elif HAS_VR and vr_hand_motion.planned_observation(step):
                requests = (vr_hand_world.QUERY,)
            elif step.get('tool') == 'inspect':
                requests = (step.get('args', {}),)
            elif world_state.uses_snapshot(step):
                requests = (world_state.snapshot_args(step['args']['request'],
                            state['configuration']['game_edition'], step.get('timeout', 20)),)
            elif anchor := observer_request(step):
                requests = (anchor,)
            else:
                continue
            for args in requests:
                kind = args.get('kind')
                if type(kind) is not str or kind not in providers or uses_probe_reference(args):
                    continue
                if not _matches(providers[kind]['inputSchema'], resolve_args(args, state)):
                    raise ValueError(f'Inspect dependency {kind} request violates its pinned schema '
                                     f'at {section}[{index}] ({step["name"]})')


def require_probe(kind, declaration, observed):
    from .semantic_companion import field, json_equal

    try:
        matches = all(json_equal(field(observed, path), value) for path, value in declaration['probe']['equals'].items())
    except (IndexError, KeyError, TypeError, ValueError):
        matches = False
    if not matches:
        raise ValueError('Inspect dependency probe did not return its pinned fields: ' + kind)


def _images(backend, game, pins):
    from .inspect_extension import _module

    return {name: _module(backend, game, {'basename': name, 'sha256': sha})
            for name, sha in pins.items()}


def ensure(session, deadline):
    """Admit one provider set in the current owned world without executing a subject step."""
    state = session.state
    dependencies = state.get('configuration', {}).get('inspect_dependencies')
    if not dependencies:
        return

    with fence_devbench(session):
        _ensure(session, deadline, bound(state, dependencies))


def _ensure(session, deadline, dependencies):
    state = session.state
    context = _context(state, dependencies)
    if (state.get('inspectDependencyEndpointEvidenceVersion') == INSPECT_ENDPOINT_EVIDENCE
            and state.get('inspectDependencyModuleEvidenceVersion') == INSPECT_MODULE_EVIDENCE
            and state.get('inspectDependencyAdmission', {}).get('context') == context):
        return
    from . import native
    from .platform_client import PlatformClient

    backend = PlatformClient(session, min(deadline, time.monotonic() + 20))
    game = context['game']
    if not state.get('testProfile') or not game or not context['port'] or not native.alive(game):
        raise ValueError('Inspect dependencies require a live owned game and endpoint')
    backend.guard_world()
    session.log('inspect-dependency-admission-started', context=context)
    registry = backend.call('inspect', {'kind': 'extensions'})
    providers, modules = registry_proof(dependencies, registry)
    _check_scenario_requests(state, providers)

    pinned_images = _images(backend, game, modules)
    for kind, declaration in dependencies.items():
        observed = backend.call('inspect', probe_request(kind, declaration))
        require_probe(kind, declaration, observed)
        if kind == 'world_observer' and isinstance(observed, dict) and isinstance(observed.get('sessionId'), str):
            providers[kind]['session'] = observed['sessionId']

    if _images(backend, game, modules) != pinned_images:
        raise ValueError('Inspect dependency module binding changed during its probe')
    backend.guard_world()
    backend.remaining()
    # The original plan deliberately leaves the host digest to Bridge. Resolve
    # the current declaration again so a changed binding still fails admission.
    current = bound(state, state.get('configuration', {}).get('inspect_dependencies'))
    if context != _context(state, current) or not native.alive(game):
        raise ValueError('Owned inspect dependency world changed during admission')
    result = {'context': context, 'providers': providers, 'modules': pinned_images}
    state['inspectDependencyAdmission'] = result
    state['inspectDependencyEndpointEvidenceVersion'] = INSPECT_ENDPOINT_EVIDENCE
    state['inspectDependencyModuleEvidenceVersion'] = INSPECT_MODULE_EVIDENCE
    session.save()
    session.log('inspect-dependencies-admitted', **result)


def validate_request(session, args):
    from .inspect_extension import _matches
    state = session.state
    dependencies = state.get('configuration', {}).get('inspect_dependencies', {})
    kind = args.get('kind')
    if type(kind) is not str or kind not in dependencies:
        return
    dependencies = bound(state, dependencies)
    admission = state.get('inspectDependencyAdmission', {})
    descriptor = admission.get('providers', {}).get(kind)
    if admission.get('context') != _context(state, dependencies) or not descriptor or not _matches(descriptor['inputSchema'], args):
        raise ValueError('Inspect request does not match its admitted dependency: ' + kind)
    return admission


def observe(session, args, deadline):
    """Read a configured provider between live guards in the same owned world."""
    with fence_devbench(session):
        return _observe(session, args, deadline)


def _observe(session, args, deadline):
    from .initial_world import guard_checkpoint
    from .platform_client import PlatformClient

    admission = validate_request(session, args)
    backend = PlatformClient(session, deadline)
    before = guard_checkpoint(backend)
    keys = ('game', 'port', 'worldGeneration')
    if any(before[key] != admission['context'][key] for key in keys):
        raise ValueError('Owned inspect dependency world changed before reading: ' + args['kind'])
    kind = args['kind']
    dependencies = bound(session.state, session.state['configuration']['inspect_dependencies'])
    pins = {name.casefold(): sha for name, sha in dependencies[kind]['modules'].items()}
    expected = {name: admission['modules'][name] for name in pins}
    modules_before = _images(backend, before['game'], pins)
    if modules_before != expected:
        raise ValueError(f'Inspect dependency {kind} module binding changed before reading')
    observed = backend.call('inspect', args)
    modules_after = _images(backend, before['game'], pins)
    if modules_after != expected:
        raise ValueError(f'Inspect dependency {kind} module binding changed while reading')
    after = guard_checkpoint(backend)
    devbench_endpoint(session)
    if (admission is not validate_request(session, args) or
            any(after[key] != before[key] for key in (*keys, 'transitionKey'))):
        raise ValueError('Owned inspect dependency world changed while reading: ' + args['kind'])
    backend.remaining()
    session.log('inspect-dependency-observed', kindName=kind, admissionSha256=digest(admission),
                before=before, after=after, modulesBefore=modules_before, modulesAfter=modules_after,
                requestSha256=digest(args), replySha256=digest(observed))
    return observed


def require(session, deadline):
    try:
        ensure(session, deadline)
    except (OSError, RuntimeError, ValueError) as error:
        failure = {'phase': session.state.get('phase'), 'reason': str(error)}
        session.state['inspectDependencyFailure'] = failure
        session.save()
        session.log('inspect-dependencies-refused', **failure)
        raise Blocked('Inspect dependency admission failed: ' + str(error)) from error
