"""Check declarations that must resolve to one DLL per loaded basename."""

from pathlib import PureWindowsPath

from .mapped_images import MAX_PINNED_MODULES
from .semantic_companion import canonical_hash as digest


_PLUGIN_ROOT = PureWindowsPath('SKSE/Plugins')


def prepare(configuration, scenario):
    """Derive native inputs before both scenario validation and run fingerprinting."""
    from . import game_wait, world_state
    return world_state.prepare(game_wait.prepare(configuration, scenario), scenario)


def validate(configuration, scenario, extension_plan):
    """Cross-check the staged DLLs and the providers of the selected steps."""
    from . import world_state
    from .component_selection import HAS_VR
    from .owned_saves import uses_owned_saves

    steps = [*scenario.get('steps', ()), *scenario.get('postSteps', ())]
    images = {}
    vfs_dlls = {target.name.casefold(): pin for pin in configuration.get('vfs_pins', ())
                if (target := PureWindowsPath(pin['path'])).parent == _PLUGIN_ROOT
                and target.suffix.casefold() == '.dll'}

    def add(source, pins):
        for name, sha in pins.items():
            basename = name.casefold()
            if vfs_dlls.get(basename, {}).get('absent') is True:
                raise ValueError(f'VFS requires {basename} to be absent, but {source} requires it')
            previous_pin, previous_source = images.setdefault(basename, (sha, source))
            if previous_pin != sha:
                raise ValueError(f'Conflicting DLL SHA-256 pins for {basename}: {previous_source} and {source}')

    for stage in configuration.get('staged_plugins', ()):
        target = PureWindowsPath(stage['destination'])
        if target.parent == _PLUGIN_ROOT and target.suffix.casefold() == '.dll':
            add(f'staged {stage["destination"]}', {target.name: stage['sha256']})
    for name, pin in vfs_dlls.items():
        if pin.get('absent') is not True:
            add(f'VFS pin {pin["path"]}', {name: pin['sha256']})

    inspect_kinds = {args['kind'] for step in steps if step['tool'] == 'inspect'
                     and type((args := step.get('args', {})).get('kind')) is str}
    if world_state.uses_world(steps) or configuration.get('interactive_session'):
        inspect_kinds.add('world_observer')
        if (world_state.needs_binding(steps) and 'world_observer' not in configuration.get('inspect_dependencies', {})
                and 'skyrimworldobserver.dll' not in images):
            raise ValueError('Actor or handle identity requires the Autotest world reader. '
                             'Reconnect the matching core. Geometry does not supply actor identity.')
    active_inspect = {kind: dependency for kind, dependency in configuration.get('inspect_dependencies', {}).items()
                      if kind in inspect_kinds}
    for kind, dependency in active_inspect.items():
        add(f'inspect dependency {kind}', dependency['modules'])

    required_modules = set()
    for record in extension_plan.values():
        export = record['export']
        source = f'test extension {record["extension"]}/{record["operation"]}'
        for requirement in export.get('requiredModules', ()):
            add(source, {requirement['basename']: requirement['sha256']})
            required_modules.add(requirement['basename'])
        provider = export.get('providerModule')
        if provider:
            add(source, {provider['basename']: provider['sha256']})
            kind = export.get('provider')
            dependency = active_inspect.get(kind)
            if dependency and digest(export['inputSchema']) != dependency['inputSchemaSha256']:
                raise ValueError(f'Conflicting inspect registry schema pins for {kind}: inspect dependency {kind} and {source}')
    if len(required_modules) > MAX_PINNED_MODULES:
        raise ValueError(f'Selected extension operations require more than {MAX_PINNED_MODULES} distinct DLLs')

    scene = configuration.get('interactive_session', {}).get('ownerScene')
    if scene is not None:
        from .owner_scene import module_pins

        add('Owner original PNG capture', module_pins(scene))

    if HAS_VR:
        from . import vr_hardware_pickup
        add('Physical VR owner pickup', vr_hardware_pickup.planned(configuration, scenario))
    edition = configuration.get('game_edition', 'vr')
    if edition == 'se':
        from . import engine_hit_witness, photography, se_look, se_motion
        if engine_hit_witness.planned(scenario, configuration):
            add('SE engine hit witness', {'DevBench.dll': configuration['engine_hit_witness']['devbenchSha256']})
        if se_motion.planned(scenario, configuration) or configuration.get('interactive_session', {}).get('seMoveHold'):
            add('SE movement hold', se_motion.staged_pins(configuration['se_motion']))
        if se_look.planned(scenario, configuration):
            add('SE gameplay aim', se_look.staged_pins(configuration['se_look']))
        operations = photography.readback_steps(steps)
        if operations:
            from .se_photography import module_pins

            add('SE photography', module_pins(configuration['photography']['seReadback'],
                                              capture='capture_fixture_photo' in operations))
    else:
        from .native_session import settings

        vr_move = configuration.get('interactive_session', {}).get('vrMoveHold')
        if vr_move is not None:
            from .vr_motion import module_pins

            add('VR movement hold', module_pins(vr_move))
        if ('vr_save_mapping' in configuration and not scenario.get('fixture')
                and (uses_owned_saves(scenario) or settings(configuration).get('npcPersistence') is True)):
            from .vr_save_mapping import staged_pins

            add('VR save mapping', staged_pins(configuration['vr_save_mapping']))
    from .legacy_adapters import tool
    forbidden = {}
    for name in dict.fromkeys(step['tool'] for step in steps):
        if plugin := tool(name):
            source, needed, excluded = plugin.module_pins(configuration)
            add(source, needed)
            forbidden.update((entry.casefold(), reason) for entry, reason in excluded.items())
    for name, source in forbidden.items():
        if name in images:
            raise ValueError(f'{source} requires {name} to be absent, but {images[name][1]} requires it')
