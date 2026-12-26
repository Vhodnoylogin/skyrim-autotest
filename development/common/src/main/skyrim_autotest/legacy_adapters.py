"""Compatibility for developer-kit scenarios. Never import code from MO2 mods."""
from functools import cache
from importlib import import_module


@cache
def optional(name):
    try:
        return import_module('.' + name, __package__)
    except ModuleNotFoundError as error:
        if error.name != __package__ + '.' + name:
            raise
        return None


def require(name):
    adapter = optional(name)
    if adapter is None:
        from .interactive_bindings import BindingError
        raise BindingError(f'{name} requires an explicitly assembled developer test adapter')
    return adapter


@cache
def selectors():
    """Only fixed, reviewed test modules staged next to this private executor."""
    routes = {}
    for name in ('preset_domain', 'speech_domain', 'subject_state', 'potion_fixture', 'body_scene'):
        adapter = optional(name)
        if adapter is None:
            continue
        for key, values in (('quantity' if name == 'preset_domain' else 'observation', adapter.READS),
                            ('action', adapter.ACTIONS)):
            for value in values:
                if (key, value) in routes:
                    raise ValueError('Conflicting test adapter selector ' + value)
                routes[key, value] = adapter
    return routes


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
    if edition == 'se' and (req.get('action') == 'create_fixture_reference' and req.get('placement') != 'settled reachable surface'
                             or req.get('action') == 'release_reference'):
        raise ValueError('This fixture requires Skyrim VR')
    if adapter and edition not in adapter.EDITIONS:
        raise ValueError('The selected test adapter is unavailable for ' + edition)


def startup_notice(body):
    adapter = optional('speech_domain')
    return adapter.startup_notice(body) if adapter else None
