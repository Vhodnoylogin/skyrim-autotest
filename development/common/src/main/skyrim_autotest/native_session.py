"""Frozen native capabilities for finite scenarios, independent of manual holds."""


def validate(settings):
    if (type(settings) is not dict or 'nativeBindings' not in settings or
            set(settings) - {'nativeBindings', 'npcPersistence', 'morphSession', 'matrixLifecycle', 'npcPersistenceRoster'}):
        raise ValueError('native_session requires nativeBindings and only documented persistence/morph/matrix policies')
    return policies(settings, required=True)


def policies(settings, *, required=False, error=ValueError):
    from .interactive_bindings import validate as validate_bindings
    result = {}
    if 'nativeBindings' in settings:
        result['nativeBindings'] = validate_bindings(settings['nativeBindings'])
    if required and not result.get('nativeBindings'):
        raise error('native_session requires an enabled explicit nativeBindings policy')
    if 'npcPersistence' in settings:
        if type(settings['npcPersistence']) is not bool:
            raise error('npcPersistence requires an explicit boolean')
        if settings['npcPersistence'] and not result.get('nativeBindings'):
            raise error('NPC persistence requires frozen native actor bindings')
        result['npcPersistence'] = settings['npcPersistence']
    if 'morphSession' in settings:
        from .legacy_adapters import require
        validate_config = require("morph_session").validate_config
        result['morphSession'] = validate_config(settings['morphSession'], result.get('nativeBindings'))
    if 'matrixLifecycle' in settings:
        if 'morphSession' in settings or settings.get('npcPersistence') is not True:
            raise error('matrixLifecycle requires NPC persistence and a separate policy from morphSession')
        from .legacy_adapters import require
        validate_config = require("matrix_lifecycle").validate_config
        result['matrixLifecycle'] = validate_config(settings['matrixLifecycle'], result.get('nativeBindings'))
    if 'npcPersistenceRoster' in settings:
        from .npc_persistence import validate_roster_config
        result['npcPersistenceRoster'] = validate_roster_config(settings, result.get('nativeBindings'))
    return result


def settings(configuration):
    """Never fall back from a malformed/ambiguous finite policy to manual policy."""
    if 'native_session' in configuration:
        if 'interactive_session' in configuration:
            raise ValueError('native_session and interactive_session are mutually exclusive')
        return validate(configuration['native_session'])
    legacy = configuration.get('interactive_session', {})
    if type(legacy) is not dict:
        raise ValueError('interactive_session must be an explicit settings object')
    return legacy
