"""Select the edition's private native reader for checked world operations."""
from pathlib import Path, PureWindowsPath
import stat

from . import component_selection, launch_vfs, observer_query
from .storage import sha


DLL = 'SkyrimWorldObserver.dll'
KIND = 'world_observer'
DEST = 'SKSE/Plugins/' + DLL
HOST = 'SKSE/Plugins/DevBench.dll'
SNAPSHOT = 'world.snapshot'
# Binary, canonical registered schema and capabilities version are one contract.
BUILDS = {
    'se': ('1f2aa6f40664257352a1af684b0e48350e0abc76bafdc72af5601dd2aaff8dc0',
           'f9258bf9b977b6768e08e5d5047a9bd6f1447a22ebd588f72e8f6f02d939410a', '0.4.0-se'),
    'vr': ('e2054358fe54033d50e26db0d15e062e7fbfb31aee6f97133cf6790a1e9433cc',
           '73f2f28d2e9a9b26a86aa630fcd48b9e2cf743f3adf0d5a275024b9e0df7a787', '0.2.7'),
}


def snapshot_args(req, edition, timeout=3):
    if (req.get('observation') != SNAPSHOT or set(req) - {'observation', 'refs', 'nodes', 'timeoutMs'}
            or not (req.get('refs') or req.get('nodes'))):
        raise ValueError('world.snapshot needs references or named nodes')
    query = {key: value for key, value in req.items() if key != 'observation'}
    return observer_query.validate(dict(query, kind=KIND), timeout, edition)


def uses_snapshot(step):
    return (step.get('tool') == 'platform' and step.get('args', {}).get('operation') == 'world.read'
            and isinstance(step['args'].get('request'), dict) and step['args']['request'].get('observation') == SNAPSHOT)


def needs_binding(steps):
    from .inspect_dependencies import needs_world_observer
    try:
        return any(uses_snapshot(step) for step in steps) or needs_world_observer(steps)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError('Invalid platform request for a world operation') from exc


def uses_world(steps):
    from . import actor_scene
    if needs_binding(steps):
        return True
    for step in steps:
        args = step.get('args', {})
        if step.get('tool') == 'inspect' and args.get('kind') == KIND:
            return True
        if step.get('tool') == 'platform':
            req = args.get('request', {})
            if any(type(req[key]) is not str for key in ('observation', 'action') if key in req):
                raise ValueError('Platform selectors must be nonempty strings')
            if (req.get('observation') in actor_scene.READS
                    or req.get('observation') in ('reference.state', 'reference.physics')
                    or req.get('action') in actor_scene.ACTIONS):
                return True
            if component_selection.HAS_VR and args.get('operation') == 'controller.perform':
                from . import vr_hand_motion, vr_melee
                if vr_hand_motion.planned_observation(step) or vr_melee.planned_request(step):
                    return True
    return False


def _host(configuration):
    from .profile_inputs import plugin_directories
    hosts = []
    for _, root, plugins in plugin_directories(Path(configuration['mods']), configuration['required_mods']):
        candidate = plugins / 'DevBench.dll'
        if candidate.is_file():
            if not candidate.resolve().is_relative_to(root):
                raise ValueError('DevBench DLL is outside its enabled mod')
            hosts.append(candidate)
    if len(hosts) != 1:
        raise ValueError('Enable exactly one DevBench host in the test profile and reconnect Autotest')
    return {'path': HOST, 'real': str(hosts[0]), 'sha256': sha(hosts[0])}


def _private_dll():
    return Path(__file__).resolve().with_name(DLL)


def _pin(configuration, destination):
    return next((row for row in launch_vfs.configured_plan(configuration)
                 if PureWindowsPath(row['path']) == PureWindowsPath(destination)), None)


def prepare(configuration, scenario):
    """Derive identical inputs at config-check and run. Never change a caller's pin."""
    from . import config, inspect_dependencies
    if not isinstance(scenario, dict) or not isinstance(scenario.get('steps'), list):
        return configuration
    extended = scenario.get('postSteps', [])
    if not isinstance(extended, list):
        return configuration
    steps = [*scenario['steps'], *extended]
    if not all(isinstance(step, dict) and isinstance(step.get('args', {}), dict)
               and (step.get('tool') != 'platform' or isinstance(step.get('args', {}).get('request', {}), dict))
               for step in steps):
        return configuration  # The ordinary scenario validator reports the malformed step.
    components = component_selection.selected()
    edition = configuration.get('game_edition', 'vr')
    explicit = any(uses_snapshot(step) for step in steps)
    if not explicit and (components is None or len(components) != 1):
        return configuration  # Full source and SDK callers retain their explicit test inputs.
    if not (explicit or configuration.get('interactive_session') or uses_world(steps)):
        return configuration
    if edition not in BUILDS or (components is not None and edition not in components):
        raise ValueError('The installed Autotest edition does not match this configuration')
    dependencies = configuration.get('inspect_dependencies', {})
    managed = bool(configuration.get('bridge_environment'))
    if 'inspect_dependencies' in configuration:
        dependencies = inspect_dependencies.policy(dependencies, bridge_world=managed)
    declared = dependencies.get(KIND)
    target = _pin(configuration, DEST)
    if target and not explicit and declared and 'devbenchSource' not in declared:
        return configuration  # Already managed by an explicitly pinned, checked setup.
    image, schema, version = BUILDS[edition]
    result = dict(configuration)
    if target:
        if target.get('sha256') != image or target.get('absent'):
            raise ValueError('Conflicting VFS pin for the Autotest world reader')
    else:
        source = _private_dll()
        try:
            info = source.lstat()
        except FileNotFoundError:
            raise ValueError('The Autotest world reader is missing. Reinstall the matching core.') from None
        if (not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                or not 0 < info.st_size <= 4 * 1024 * 1024 or sha(source) != image):
            raise ValueError('Changed or mismatched Autotest world reader')
        row = dict(destination=DEST, source=str(source), sha256=image)
        result['staged_plugins'] = config.validate_staged_rows(
            [*configuration.get('staged_plugins', ()), row], managed=managed)
        config.check_staging_limits(result)
    host = _pin(result, HOST)
    if not host and not managed:
        host = _host(configuration)
        result['vfs_pins'] = launch_vfs.normalize_pins([*configuration.get('vfs_pins', ()), host])
    if (host and host.get('absent')) or not _pin(result, DEST):
        raise ValueError('World checks need the active DevBench host and Autotest core')
    pins = {DLL.lower(): image}
    if host:
        pins['devbench.dll'] = host['sha256']
    if declared:
        modules = {name.lower(): digest for name, digest in declared['modules'].items()}
        if declared['inputSchemaSha256'] != schema or not pins.items() <= modules.items():
            raise ValueError('World checks conflict with the declared module or schema pins')
    else:
        probe = {'args': {'action': 'capabilities'},
                 'equals': {'schemaVersion': 1, 'ok': True, 'observerVersion': version, 'readOnly': True,
                            'phase': 'skse_main_thread_task', 'domains.references': True, 'domains.nodes': True}}
        declaration = dict(inputSchemaSha256=schema, modules=pins, probe=probe)
        if not host:
            declaration['devbenchSource'] = 'bridge'
        result['inspect_dependencies'] = inspect_dependencies.policy({**dependencies, KIND: declaration},
                                                                     bridge_world=managed)
    return result


def snapshot(session, req, deadline):
    """Reuse the admitted module, owned-world and native identity checks of inspect."""
    from . import inspect_dependencies, inspect_extension
    state = session.state
    edition = state['configuration'].get('game_edition', 'vr')
    query = snapshot_args(req, edition)
    inspect_dependencies.require(session, deadline)
    admission = state.get('inspectDependencyAdmission', {}).get('providers', {}).get(KIND, {})
    if not admission.get('session'):
        raise ValueError('The current world has no verified snapshot source')
    raw = inspect_dependencies.observe(session, query, deadline)
    export = dict(provider=KIND, responseContract='world-observer-v1', providerVersion=BUILDS[edition][2], resultTypes={})
    cursor = inspect_extension.snapshot_cursor(export, query, raw, state['game'],
                                              state.get('ownedWorldGeneration'), admission, None)
    inspect_extension.check_snapshot_order(state, export, cursor)
    cursor['observerLifecycleSequence'] = inspect_extension.confirm_observer_epoch(state, cursor)
    state.setdefault('testExtensionReadCursors', {})[KIND] = cursor
    session.save()
    return raw
