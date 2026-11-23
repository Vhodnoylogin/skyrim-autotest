"""Bind the staged DLL VFS checks to one reserved SKSE operation."""

import math
import ntpath
from pathlib import PureWindowsPath
import re
import time

from . import bridge_vfs
from .restart_budget import digest


_PLUGIN_DIRECTORY = PureWindowsPath('SKSE/Plugins')


def _staged_dlls(configuration):
    for entry in configuration.get('staged_plugins', ()):
        path = PureWindowsPath(entry['destination'])
        if path.parent == _PLUGIN_DIRECTORY and path.suffix.casefold() == '.dll':
            yield path, entry['sha256']


def required(configuration):
    return next(_staged_dlls(configuration), None) is not None


def _windows(path):
    if (not isinstance(path, str) or not PureWindowsPath(path).is_absolute() or '\0' in path
            or '..' in PureWindowsPath(path).parts):
        raise ValueError('Predispatch VFS evidence needs an explicit absolute Windows path')
    return ntpath.normcase(ntpath.normpath(path))


def plan(state):
    """Reconstruct the VFS pins from configuration and the retained staging receipts."""
    configuration = state['configuration']
    staged = list(_staged_dlls(configuration))
    if not staged:
        return []
    overwrite = PureWindowsPath(_windows(configuration.get('overwrite')))
    written = state.get('stagedPlugins')
    if not isinstance(written, list):
        raise ValueError('Predispatch VFS check lacks the staged DLL write receipts')
    output, seen = [], set()
    by_destination = {}
    for row in written:
        if not isinstance(row, dict) or not isinstance(row.get('destination'), str):
            raise ValueError('Predispatch VFS check lacks an exact staged destination')
        by_destination.setdefault(_windows(row['destination']), []).append(row)
    for path, sha in staged:
        name = path.as_posix()
        real = _windows(str(overwrite / path))
        rows = by_destination.get(real, [])
        if (name.casefold() in seen or len(rows) != 1 or rows[0].get('sha256') != sha
                or not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha)):
            raise ValueError('Predispatch VFS plan differs from the staged DLL write receipt: ' + name)
        seen.add(name.casefold())
        output.append({'path': name, 'sha256': sha, 'real': real})
    return bridge_vfs.normalize_entries(output)


def _profile_directory(state, target):
    context = target['context']
    expected = _windows(ntpath.join(context['profilesPath'], context['profile']))
    profile = _windows(state.get('testProfile'))
    if profile != expected:
        raise ValueError('Owned profile directory differs from the Bridge VFS target')
    return profile


def capture(state, target, capabilities, *, token, deadline, request):
    entries = plan(state)
    observed = bridge_vfs.verify(context=target['context'], profile_dir=_profile_directory(state, target),
                                 entries=entries, capabilities=capabilities, port=target['bridgePort'],
                                 token=token, deadline=deadline, request=request)
    return {'schemaVersion': 1, **{key: target[key] for key in ('runId', 'operationId', 'bridgePort')},
            'observedAt': time.time(), 'planSha256': digest(entries), **observed}


def require_proof(proof, *, state, target):
    """Validate a retained VFS proof without a live Bridge or filesystem reads."""
    entries = plan(state)
    keys = {'schemaVersion', 'runId', 'operationId', 'bridgePort', 'observedAt', 'planSha256', 'entries', 'observation'}
    if (not entries or not isinstance(proof, dict) or proof.keys() != keys
            or type(proof['schemaVersion']) is not int or proof['schemaVersion'] != 1
            or proof['runId'] != state['id']
            or any(proof[key] != target[key] for key in ('runId', 'operationId', 'bridgePort'))
            or type(proof['observedAt']) not in (int, float) or not math.isfinite(proof['observedAt'])
            or proof['observedAt'] < target['observedAt']
            or proof['entries'] != entries or proof['planSha256'] != digest(entries)):
        raise ValueError('Predispatch VFS proof differs from the staged plan or reserved SKSE operation')
    bridge_vfs.validate_reply(reply=proof['observation'], context=target['context'],
                              profile_dir=_profile_directory(state, target), entries=entries)
