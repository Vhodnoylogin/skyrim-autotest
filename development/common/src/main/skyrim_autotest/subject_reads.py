"""Operator-approved polling of product-owned global Papyrus reads on one actor.

The digest pins the declaration, not the purity of the native implementation.
Only the frozen operator configuration supplies that trust and the actor scope.
"""
import re

from .actor_domain import form
from .semantic_companion import canonical_hash as digest


_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,95}')
_TYPES = ('bool', 'int', 'float', 'string', 'bool[]', 'int[]', 'float[]', 'string[]')


def _registration(config):
    if config is None:
        return None
    if type(config) is not dict:
        raise ValueError('Expected a frozen configuration object')
    if 'subject_reads' not in config:
        return None
    policy = config['subject_reads']
    if type(policy) is not dict or set(policy) != {'document', 'sha256', 'actors'}:
        raise ValueError('subject_reads requires document, sha256 and actors')
    doc = policy['document']
    if (type(doc) is not dict or set(doc) != {'schemaVersion', 'editions', 'script', 'reads'}
            or type(doc['schemaVersion']) is not int or doc['schemaVersion'] != 1
            or type(doc['script']) is not str or not _NAME.fullmatch(doc['script'])):
        raise ValueError('Invalid subject_reads document or script')
    editions = doc['editions']
    if (type(editions) is not list or not 1 <= len(editions) <= 2
            or any(e not in ('se', 'vr') for e in editions) or len(set(editions)) != len(editions)
            or config.get('game_edition', 'vr') not in editions):
        raise ValueError('subject_reads does not support this game edition')
    reads = doc['reads']
    if (type(reads) is not dict or not 1 <= len(reads) <= 32
            or any(type(k) is not str or not _NAME.fullmatch(k) or v not in _TYPES for k, v in reads.items())
            or len({k.casefold() for k in reads}) != len(reads)):
        raise ValueError('subject_reads requires distinct typed global reads')
    if policy['sha256'] != digest(doc):
        raise ValueError('subject_reads document differs from its SHA-256 pin')
    actors = policy['actors']
    if type(actors) is not list or not 1 <= len(actors) <= 64:
        raise ValueError('subject_reads requires 1..64 explicitly permitted actor forms')
    allowed = frozenset(map(form, actors))
    if len(allowed) != len(actors):
        raise ValueError('Duplicate subject_reads actor form')
    return doc, allowed


def validate_config(config):
    """Reject malformed registrations even if no scenario uses them yet."""
    _registration(config)


def resolve_read(step, config=None):
    """Return a pinned return type only for an exact global read on a permitted actor."""
    if step.get('tool') != 'papyrus' or step.get('poll') is not True:
        return None
    registration = _registration(config)
    if registration is None:
        return None
    doc, allowed = registration
    call = step.get('args')
    if (type(call) is not dict or set(call) - {'action', 'script', 'function', 'args', 'timeoutMs'}
            or call.get('action') != 'call' or call.get('script') != doc['script']
            or type(call.get('function')) is not str):
        return None
    timeout = call.get('timeoutMs', 1000)
    args = call.get('args')
    if (type(timeout) is not int or not 1 <= timeout <= 12000
            or type(args) is not list or len(args) != 1
            or type(args[0]) is not dict or set(args[0]) != {'form'}):
        return None
    try:
        actor = form(args[0]['form'])
    except ValueError:
        return None
    return doc['reads'].get(call['function']) if actor in allowed else None


def missing_reply(step, reply, config=None):
    """Return the first missing evidence field for an admitted subject read."""
    expected = resolve_read(step, config)
    if expected is None:
        return None
    if type(reply) is not dict or reply.get('called') is not True:
        return 'called'
    if type(reply.get('returnedType')) is not str or reply['returnedType'].lower() != expected:
        return 'returnedType'
    # Reuse the native binding ABI's type and size checks, including empty arrays.
    from .interactive_bindings import BindingError, _value
    try:
        _value(reply.get('returned'), expected, returned=True)
    except BindingError:
        return 'returned'
    return None
