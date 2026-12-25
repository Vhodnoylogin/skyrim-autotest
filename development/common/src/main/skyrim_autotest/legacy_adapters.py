"""Compatibility for developer-kit scenarios. Never import code from MO2 mods."""
from importlib import import_module

from .interactive_bindings import BindingError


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
        raise BindingError(f'{name} requires the full Autotest developer kit')
    return adapter
