"""Validate MO2 activation and order against the owned VFS snapshot."""

import hashlib
import json

from .copied_profile import _name


def policy(value):
    if (type(value) is not dict or 'active' not in value
            or set(value) - {'active', 'inactive', 'lastActive'}):
        raise ValueError('plugin_order_pins requires active and supports inactive and lastActive')
    active, inactive = value['active'], value.get('inactive', [])
    if type(active) is not list or not 1 <= len(active) <= 256 or type(inactive) is not list or len(inactive) > 256:
        raise ValueError('plugin_order_pins needs 1..256 active and at most 256 inactive plugin basenames')
    names = [_name(item, plugin=True) for item in active + inactive]
    if len({name.casefold() for name in names}) != len(names) or not all(name.isprintable() for name in names):
        raise ValueError('plugin_order_pins plugin names must be printable and unique ignoring case')
    result = {'active': list(active), 'inactive': list(inactive)}
    if 'lastActive' in value:
        if _name(value['lastActive'], plugin=True).casefold() != active[-1].casefold():
            raise ValueError('plugin_order_pins lastActive must be the final requested active plugin')
        result['lastActive'] = value['lastActive']
    return result


_FIELDS = ('plugin', 'active', 'priority', 'loadOrder')


def _projection(rows):
    if type(rows) is not list or not 1 <= len(rows) <= 4096:
        raise ValueError('MO2 native plugin roster is unavailable or exceeds its bound')
    result = []
    for row in rows:
        if (type(row) is not dict or not all(field in row for field in _FIELDS)
                or type(row['active']) is not bool
                or any(type(row[field]) is not int or not -1 <= row[field] < 2**31
                       for field in ('priority', 'loadOrder'))):
            raise ValueError('MO2 native plugin roster contains an invalid row')
        name = _name(row['plugin'], plugin=True)
        if not name.isprintable():
            raise ValueError('MO2 native plugin roster contains an invalid name')
        result.append({field: row[field] for field in _FIELDS})
    if len({row['plugin'].casefold() for row in result}) != len(result):
        raise ValueError('MO2 native plugin roster contains duplicate plugin names')
    return sorted(result, key=lambda row: row['plugin'])


def _checked(rows, expected, snapshot):
    # Matches the Bridge vfs/verify profile digest, including case-sensitive sort,
    # UTF-8 names and the producer's JSON separators.
    before = snapshot['observations']['before']
    serialized = json.dumps([[row[field] for field in _FIELDS] for row in rows], ensure_ascii=False)
    digest = hashlib.sha256(serialized.encode('utf-8')).hexdigest()
    if len(rows) != before['pluginCount'] or digest != before['pluginOrderSha256']:
        raise ValueError('MO2 native plugin order differs from the verified VFS snapshot')
    by_name = {row['plugin'].casefold(): row for row in rows}
    active_order = [row['loadOrder'] for row in rows if row['active']]
    if any(order < 0 for order in active_order) or len(set(active_order)) != len(active_order):
        raise ValueError('MO2 native active plugin order is ambiguous')
    requested = []
    for name in expected['active']:
        row = by_name.get(name.casefold())
        if row is None:
            raise ValueError('Required active MO2 plugin is missing: ' + name)
        if not row['active']:
            raise ValueError('Required active MO2 plugin is disabled: ' + name)
        requested.append(row['loadOrder'])
    if requested != sorted(requested):
        raise ValueError('Required active MO2 plugins are out of order: ' + ', '.join(expected['active']))
    if 'lastActive' in expected and requested[-1] != max(active_order):
        raise ValueError('Required MO2 plugin is not last in active load order: ' + expected['lastActive'])
    for name in expected.get('inactive', []):
        row = by_name.get(name.casefold())
        if row is None:
            raise ValueError('Required inactive MO2 plugin is missing: ' + name)
        if row['active']:
            raise ValueError('Required inactive MO2 plugin is enabled: ' + name)


def from_bridge(reply, expected, snapshot):
    if (type(reply) is not dict or type(reply.get('count')) is not int
            or type(reply.get('plugins')) is not list or reply['count'] != len(reply['plugins'])):
        raise ValueError('MO2 native plugin roster did not return an exact plugin count')
    rows = _projection(reply['plugins'])
    _checked(rows, expected, snapshot)
    return rows


def require_proof(rows, expected, snapshot):
    projected = _projection(rows)
    if rows != projected:
        raise ValueError('Retained MO2 plugin roster differs from the original projection')
    _checked(projected, expected, snapshot)

