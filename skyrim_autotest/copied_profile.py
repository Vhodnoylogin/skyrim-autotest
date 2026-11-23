"""Owned SE profile reduction and offline additive profile projection."""
from __future__ import annotations

from collections.abc import Mapping
import copy
import hashlib
import os
from pathlib import Path
import re
import tempfile

from .profile_cache import regular_tree

FILES = ('modlist.txt', 'plugins.txt', 'loadorder.txt')
_IMPLICIT_SE_MASTERS = frozenset({
    'skyrim.esm', 'update.esm', 'dawnguard.esm', 'hearthfires.esm', 'dragonborn.esm',
})


def _name(value, *, plugin=False):
    if (not isinstance(value, str) or not 1 <= len(value) <= 256 or value != value.strip()
            or value in ('.', '..') or value[0] in '+-*#;'
            or any(ord(c) < 32 or c in '<>:"/\\|?*' for c in value)
            or value.casefold().endswith('_separator')
            or plugin and re.search(r'\.(esm|esp|esl)$', value, re.I) is None):
        raise ValueError('Copied-profile policy requires exact names without paths, separators or control characters')
    return value


def validate(value):
    """Return the explicit policy; absent/null preserves the ordinary copied profile."""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {'enabledMods', 'enabledPlugins', 'reason'}:
        raise ValueError('Copied-profile policy requires enabledMods, enabledPlugins and reason')
    if (not isinstance(value['reason'], str) or not value['reason'].strip()
            or len(value['reason']) > 4096 or '\x00' in value['reason']):
        raise ValueError('Copied-profile policy requires a nonempty bounded reason')
    for field, plugin in (('enabledMods', False), ('enabledPlugins', True)):
        names = value[field]
        if not isinstance(names, list) or not 1 <= len(names) <= 256:
            raise ValueError('Copied-profile policy requires between1 and256 exact names per list')
        for name in names:
            _name(name, plugin=plugin)
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError('Copied-profile policy names must be unique ignoring case')
    return copy.deepcopy(value)


def _plain(path, *, directory=False):
    """Inspect lexical ancestors before resolve, so a junction cannot hide itself."""
    path = Path(path)
    if not path.is_absolute():
        raise ValueError('Copied-profile paths must be absolute')
    for current in (path, *path.parents):
        if current.is_symlink() or (current.exists() and getattr(current.lstat(), 'st_file_attributes', 0) & 0x400):
            raise ValueError('Copied-profile path contains a symlink or reparse point')
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError('Copied-profile path is missing or not a regular file/directory')
    return path.resolve()


def _hash(data):
    return hashlib.sha256(data).hexdigest()


def _rows(data, *, mods):
    text = data.decode('utf-8-sig')
    rows = []
    seen = set()
    for line in text.splitlines(keepends=True):
        body = line.rstrip('\r\n')
        if not body.strip() or body.lstrip().startswith(('#', ';')):
            rows.append((line, None, None))
            continue
        if mods:
            if body[:1] not in ('+', '-', '*'):
                raise ValueError('Malformed copied/source modlist row')
            marker, name = body[0], body[1:]
            if marker == '*':
                # MO2's unmanaged game content is informational and cannot be
                # disabled through managed +/- mod rows. Keep it explicit.
                prefixes = ('DLC: ', 'Creation Club: ', 'Unmanaged: ')
                prefix = next((p for p in prefixes if name.startswith(p)), None)
                if prefix is None:
                    raise ValueError('Unknown unmanaged MO2 modlist row')
                _name(name[len(prefix):])
            elif name.casefold().endswith('_separator'):
                if not name or name != name.strip() or any(ord(c) < 32 or c in '/\\:' for c in name):
                    raise ValueError('Malformed mod separator')
            else:
                _name(name)
        else:
            marker, name = ('*', body[1:]) if body.startswith('*') else ('', body)
            _name(name, plugin=True)
        if name.casefold() in seen:
            raise ValueError('Duplicate copied/source profile row ignoring case')
        seen.add(name.casefold())
        rows.append((line, marker, name))
    return rows


def _encode(rows, original, desired, *, mods):
    lines = []
    for line, marker, name in rows:
        if name is None or mods and (marker == '*' or name.casefold().endswith('_separator')):
            lines.append(line)
        elif mods:
            lines.append(('+' if name in desired else '-') + line[1:])
        elif name in desired:
            lines.append(line)
    prefix = b'\xef\xbb\xbf' if original.startswith(b'\xef\xbb\xbf') else b''
    return prefix + ''.join(lines).encode('utf-8')


def _managed_enabled(rows):
    return {name for _, marker, name in rows if marker == '+' and not name.casefold().endswith('_separator')}


def _reduce(source, policy, *, original_copy=None):
    if (not isinstance(source, Mapping) or source.keys() != set(FILES)
            or any(type(data) is not bytes for data in source.values())):
        raise ValueError('Copied-profile preview requires exactly three source byte strings')
    rows = {name: _rows(source[name], mods=name == 'modlist.txt') for name in FILES}
    mods, plugins = set(policy['enabledMods']), set(policy['enabledPlugins'])
    missing_mods = mods - _managed_enabled(rows['modlist.txt'])
    if missing_mods:
        raise ValueError('Requested copied-profile mods are missing or disabled: ' + ', '.join(sorted(missing_mods)))

    plugin_markers = {name.casefold(): (marker, name) for _, marker, name in rows['plugins.txt'] if name}
    load_order = [name for _, marker, name in rows['loadorder.txt'] if marker == '']
    missing_order = plugins - set(load_order)
    if missing_order:
        raise ValueError('Requested copied-profile plugins are missing or marked in loadorder.txt: '
                         + ', '.join(sorted(missing_order)))
    inactive = []
    for name in sorted(plugins):
        marker = plugin_markers.get(name.casefold())
        if marker != ('*', name) and not (marker is None and name.casefold() in _IMPLICIT_SE_MASTERS):
            inactive.append(name)
    if inactive:
        raise ValueError('Requested copied-profile plugins are missing or disabled in plugins.txt: ' + ', '.join(inactive))

    target_bytes, target_rows = source, rows
    if original_copy is not None:
        target_bytes = original_copy
        target_rows = {name: _rows(original_copy[name], mods=name == 'modlist.txt') for name in FILES}
        if not mods <= _managed_enabled(target_rows['modlist.txt']):
            raise ValueError('Every chosen mod must already be enabled by its exact name in source and copy')
        if ([name for _, _, name in target_rows['modlist.txt'] if name]
                != [name for _, _, name in rows['modlist.txt'] if name]):
            raise ValueError('Copied modlist names/order differ from the actual source profile')
        for filename in ('plugins.txt', 'loadorder.txt'):
            if ([(marker, name) for _, marker, name in target_rows[filename] if name]
                    != [(marker, name) for _, marker, name in rows[filename] if name]):
                raise ValueError('Copied plugin names/order/markers differ from the actual source profile')

    outputs = {name: _encode(target_rows[name], target_bytes[name], mods if name == 'modlist.txt' else plugins,
                             mods=name == 'modlist.txt') for name in FILES}
    proof = {'sourceHashes': {name: _hash(source[name]) for name in FILES},
             'projectedHashes': {name: _hash(outputs[name]) for name in FILES},
             'enabledMods': [name for _, _, name in rows['modlist.txt'] if name in mods],
             'enabledPlugins': [name for name in load_order if name in plugins]}
    return outputs, proof


def preview(source_bytes, policy):
    """Validate and fingerprint how an explicit SE policy would reduce a copied profile."""
    policy = validate(policy)
    if policy is None:
        raise ValueError('Copied-profile preview requires an explicit policy')
    _, proof = _reduce(source_bytes, policy)
    return proof


def project_additive(source, *, source_sha256, mods, plugins):
    """Project pinned MO2 bytes to canonical UTF-8/LF, without I/O.

    `mods` names disabled managed rows exactly. `plugins` contains new plugin
    names in the order to append in both order documents. Either may be empty.
    Each SHA-256 pins the raw bytes of the corresponding member of `FILES`.
    """
    if (not isinstance(source, Mapping) or not isinstance(source_sha256, Mapping)
            or source.keys() != set(FILES) or source_sha256.keys() != set(FILES)
            or any(type(source[name]) is not bytes or type(source_sha256[name]) is not str
                   or source_sha256[name] != _hash(source[name]) for name in FILES)):
        raise ValueError('Additive profile projection requires exactly three SHA-256-pinned source byte strings')
    for names, plugin in ((mods, False), (plugins, True)):
        if not isinstance(names, (list, tuple)) or len(names) > 256:
            raise ValueError('Additive profile projection requires an ordered list of at most 256 exact names')
        for name in names:
            _name(name, plugin=plugin)
            if name.splitlines() != [name]:
                raise ValueError('Additive profile names cannot contain line breaks')
        if len({name.casefold() for name in names}) != len(names):
            raise ValueError('Additive profile names must be unique ignoring case')
    if not mods and not plugins:
        raise ValueError('Additive profile projection requires a mod or plugin addition')

    rows = {name: _rows(source[name], mods=name == 'modlist.txt') for name in FILES}
    requested = set(mods)
    disabled = {name for _, marker, name in rows['modlist.txt'] if marker == '-'}
    if not requested <= disabled:
        raise ValueError('Every additive mod must already be disabled under its exact managed name')
    existing = {name.casefold() for filename in FILES[1:] for _, _, name in rows[filename] if name is not None}
    if existing.intersection(name.casefold() for name in plugins):
        raise ValueError('Every appended plugin must be absent from both original order files ignoring case')
    if any(marker == '*' for _, marker, _ in rows['loadorder.txt']):
        raise ValueError('Original loadorder.txt must contain unmarked plugin rows')

    output = {filename: [line.rstrip('\r\n') for line, _, _ in parsed] for filename, parsed in rows.items()}
    for index, (_, _, name) in enumerate(rows['modlist.txt']):
        if name in requested:
            output['modlist.txt'][index] = '+' + name
    output['plugins.txt'].extend('*' + name for name in plugins)
    output['loadorder.txt'].extend(plugins)
    return {name: ''.join(line + '\n' for line in lines).encode('utf-8') for name, lines in output.items()}


def _atomic(path, data):
    # Replace the directory entry: even a hard-linked copy cannot alter its source.
    descriptor, temporary = tempfile.mkstemp(prefix='.autotest-composition-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def apply(session, configuration, *, source_order=None):
    policy = validate(configuration.get('copied_profile_mods'))
    if policy is None:
        return None
    state = session.state
    if (configuration.get('game_edition') != 'se' or configuration.get('reuse_test_profile')
            or state.get('borrowedMO2') or state.get('reusableProfile')
            or state.get('game') or 'game' in state.get('launchIntents', {})
            or any(row.get('role') == 'game' for row in state.get('owned', []))
            or state.get('done') or state.get('restored') or state.get('copiedProfileMods')):
        raise ValueError('Copied-profile policy requires fresh owned SE preparation before game launch')
    profiles = _plain(configuration['profiles'], directory=True)
    target = _plain(state['testProfile'], directory=True)
    source_name = _name(state.get('preflight', {}).get('profile'))
    source = _plain(profiles / source_name, directory=True)
    expected = 'Autotest-' + str(state.get('id', ''))
    if (not state.get('id') or target.parent != profiles or source.parent != profiles
            or target == source or target.name != expected or state.get('testProfileName') != expected
            or target.name.startswith('Autotest-Reuse-')):
        raise ValueError('Copied-profile target must be this attempt\'s fresh Autotest profile, distinct from source')
    regular_tree(source)
    regular_tree(target)
    originals, source_bytes = {}, {}
    for filename in FILES:
        original_path = _plain(source / filename)
        target_path = _plain(target / filename)
        source_bytes[filename] = original_path.read_bytes()
        originals[filename] = target_path.read_bytes()
    if source_order is not None and source_bytes != source_order:
        raise ValueError('Original source profile differs from preflight before composition')
    outputs, composition = _reduce(source_bytes, policy, original_copy=originals)
    record = {'status': 'preparing', 'policy': policy, 'profile': str(target), 'sourceProfile': str(source),
              'unmanagedEntries': [name for _, marker, name in _rows(outputs['modlist.txt'], mods=True) if marker == '*'],
              'scope': 'owned temporary copy only; original source profile and lifecycle inventory unchanged',
              'files': [{'path': str(target / name), 'beforeSha256': _hash(originals[name]),
                         'afterSha256': composition['projectedHashes'][name], 'sourcePath': str(source / name),
                         'sourceBeforeSha256': composition['sourceHashes'][name]} for name in FILES]}
    state['copiedProfileMods'] = record
    session.save()
    session.log('copied-profile-mods-intent', **copy.deepcopy(record))
    for filename in FILES:
        _plain(target / filename)
        if (target / filename).read_bytes() != originals[filename]:
            raise ValueError('Copied profile changed during composition preparation')
        _atomic(target / filename, outputs[filename])
    for entry, filename in zip(record['files'], FILES):
        if _plain(source / filename).read_bytes() != source_bytes[filename]:
            raise ValueError('Original source profile changed during copied-profile preparation')
        if _plain(target / filename).read_bytes() != outputs[filename]:
            raise ValueError('Copied-profile composition readback differs')
        entry['sourceAfterSha256'] = composition['sourceHashes'][filename]
    enabled = _managed_enabled(_rows(outputs['modlist.txt'], mods=True))
    if enabled != set(policy['enabledMods']):
        raise ValueError('Copied profile enabled-mod set does not equal the explicit policy')
    record['status'] = 'completed'
    record['sourceProfileUnchanged'] = True
    record['enabledMods'] = sorted(enabled)
    record['retainedPluginRows'] = {name: [plugin for _, _, plugin in _rows(outputs[name], mods=False) if plugin]
                                    for name in ('plugins.txt', 'loadorder.txt')}
    session.save()
    session.log('copied-profile-mods-prepared', **copy.deepcopy(record))
    return copy.deepcopy(record)
