"""Compatibility for developer-kit scenarios. Never import code from MO2 mods."""
from functools import cache
from importlib import import_module


@cache
def plugins():
    """Only prepare_adapter emits an index. Never discover Python modules through the VFS."""
    from .component_selection import selected
    if selected() is not None:
        return ()
    try:
        from ._adapter_index import PLUGINS
    except ModuleNotFoundError as error:
        if error.name != __package__ + '._adapter_index':
            raise
        return ()
    from .adapter_contract import validate
    installed = tuple(import_module('.' + name, __package__) for name in PLUGINS)
    validate(PLUGINS, installed)
    return installed


def features(name):
    return (getattr(p, name) for p in plugins() if hasattr(p, name))


def _one(name, values):
    matches = list(values)
    if len(matches) > 1:
        raise ValueError('Conflicting private test plugin providers for ' + name)
    return matches[0] if matches else None


@cache
def optional(name):
    return _one(name, features(name))


def require(name):
    adapter = optional(name)
    if adapter is None:
        from .interactive_bindings import BindingError
        raise BindingError(f'{name} requires an explicitly assembled developer test adapter')
    return adapter


@cache
def selectors():
    routes = {}
    for entries in features('SELECTORS'):
        for selector, adapters in entries.items():
            if selector not in ('quantity', 'observation'):
                raise ValueError('Unknown private read selector ' + selector)
            for adapter in adapters:
                for key, values in ((selector, adapter.READS), ('action', adapter.ACTIONS)):
                    for value in values:
                        if (key, value) in routes:
                            raise ValueError('Conflicting test adapter selector ' + value)
                        routes[key, value] = adapter
    return routes


def tool(name):
    # Missing local tools must never fall through to the game transport.
    if isinstance(name, str) and (name == 'native14' or name.startswith('test.')):
        for plugin in plugins():
            if getattr(plugin, 'TOOL', None) == name:
                return plugin
        raise ValueError(name + ' requires a private test plugin')
    return None


def native_keys():
    return set().union(*features('NATIVE_KEYS'))


def native_policy(settings):
    return _one('native policy', (p for p in plugins() if getattr(p, 'NATIVE_KEYS', set()) & settings.keys()))


def route(req):
    for key in ('observation', 'quantity', 'action'):
        if key in req:
            if not isinstance(req[key], str):
                raise ValueError('Malformed test adapter selector')
            return selectors().get((key, req[key]))


def allows_interactive(req):
    adapter = route(req)
    return req.get('action') in getattr(adapter, 'INTERACTIVE_ACTIONS', ())


def check_edition(req, edition):
    adapter = route(req)
    if adapter and edition not in adapter.EDITIONS:
        raise ValueError('The selected test adapter is unavailable for ' + edition)


def startup_notice(body):
    return _one('startup notice', (value for check in features('startup_notice') if (value := check(body))))
