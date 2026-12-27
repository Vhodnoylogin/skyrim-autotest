"""Developer-only registration checks for trusted Python test kits."""


def validate(names, plugins):
    from . import actor_domain, actor_scene, game_wait, interactive, photography, platform
    from .config import CONFIG_KEYS

    # Use the same selectors as the core. Registration order cannot change dispatch.
    reserved = set(platform.FIELDS).union(*platform.ACTIONS.values(), actor_domain.READS,
        actor_domain.ACTIONS, actor_scene.READS, actor_scene.ACTIONS, photography.READS,
        photography.ACTIONS, (game_wait.ACTION, game_wait.OBSERVATION))
    if platform.HAS_VR:
        from . import grip_exchange, vr_hardware_pickup
        reserved.update((grip_exchange.ACTION, vr_hardware_pickup.ACTION))
    configs = CONFIG_KEYS.copy()
    policies = interactive.SESSION_KEYS.copy()
    for name, plugin in zip(names, plugins, strict=True):
        key = plugin.PLUGIN['id']
        if name != '_test_' + key:
            raise ValueError('Private test plugin identity mismatch: ' + name)
        if hasattr(plugin, 'CONFIG'):
            if plugin.CONFIG in configs:
                raise ValueError('Conflicting test plugin configuration: ' + plugin.CONFIG)
            configs.add(plugin.CONFIG)
        if hasattr(plugin, 'TOOL'):
            if plugin.TOOL != 'test.' + key and (key, plugin.TOOL) != ('vrik', 'native14'):
                raise ValueError('Private tool must be named test.' + key)
            for attr in ('CONFIG', 'policy', 'validate_tool', 'execute', 'module_pins'):
                if not hasattr(plugin, attr):
                    raise ValueError(f'{key} tool lacks {attr}')
        keys = getattr(plugin, 'NATIVE_KEYS', ())
        if not policies.isdisjoint(keys):
            raise ValueError('Conflicting native policy in ' + key)
        policies.update(keys)
        for adapters in getattr(plugin, 'SELECTORS', {}).values():
            for adapter in adapters:
                if not reserved.isdisjoint(adapter.READS) or not reserved.isdisjoint(adapter.ACTIONS):
                    raise ValueError('Private selector overlaps a core operation in ' + key)
