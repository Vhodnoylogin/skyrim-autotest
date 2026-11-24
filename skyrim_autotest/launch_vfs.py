"""Bind declared VFS files to one reserved SKSE operation."""

import math
import ntpath
from pathlib import PureWindowsPath
import time

from . import bridge_vfs
from .restart_budget import digest


_PLUGIN_DIRECTORY = PureWindowsPath('SKSE/Plugins')


class VfsRefused(ValueError):
    """A non-dispatch observation bound to the reserved SKSE operation."""

    def __init__(self, message, proof):
        super().__init__(message)
        self.proof = proof


def _staged_dll(path):
    return path.parent == _PLUGIN_DIRECTORY and path.suffix.casefold() == '.dll'


def required(configuration):
    return bool(configuration.get('vfs_pins')) or any(
        _staged_dll(PureWindowsPath(entry['destination'])) for entry in configuration.get('staged_plugins', ()))


def _windows(path):
    if (not isinstance(path, str) or not PureWindowsPath(path).is_absolute() or '\0' in path
            or '..' in PureWindowsPath(path).parts):
        raise ValueError('Predispatch VFS evidence needs an explicit absolute Windows path')
    return ntpath.normcase(ntpath.normpath(path))


def normalize_pins(pins):
    if type(pins) is list and not pins:
        return []
    return bridge_vfs.normalize_entries(pins)


def _plans(configuration):
    explicit = {entry['path'].casefold(): entry for entry in normalize_pins(configuration.get('vfs_pins', []))}
    staged = []
    for entry in configuration.get('staged_plugins', ()):
        path = PureWindowsPath(entry['destination'])
        pin = explicit.get(path.as_posix().casefold())
        if pin and pin.get('absent') is True:
            raise ValueError('Absent VFS pin conflicts with the staged file: ' + path.as_posix())
        if _staged_dll(path) or pin:
            staged.append({'path': path.as_posix(), 'sha256': entry['sha256'],
                           'real': str(PureWindowsPath(_windows(configuration.get('overwrite'))) / path)})
    staged = normalize_pins(staged)
    for entry in staged:
        key = entry['path'].casefold()
        pin = explicit.pop(key, None)
        if pin is not None and (pin['sha256'], pin['real']) != (entry['sha256'], entry['real']):
            raise ValueError('Explicit VFS pin conflicts with the staged file: ' + entry['path'])
    return normalize_pins([*staged, *explicit.values()]), staged


def configured_plan(configuration):
    """Validate combined VFS inputs without checking any local files or the Bridge."""
    return _plans(configuration)[0]


def plan(state):
    """Reconstruct the VFS pins and require the retained receipts for staged inputs."""
    entries, staged = _plans(state['configuration'])
    if not staged:
        return entries
    written = state.get('stagedPlugins')
    if not isinstance(written, list):
        raise ValueError('Predispatch VFS check lacks the staged file write receipts')
    by_destination = {}
    for row in written:
        if not isinstance(row, dict) or not isinstance(row.get('destination'), str):
            raise ValueError('Predispatch VFS check lacks an exact staged destination')
        by_destination.setdefault(_windows(row['destination']), []).append(row)
    for entry in staged:
        rows = by_destination.get(_windows(entry['real']), [])
        if len(rows) != 1 or rows[0].get('sha256') != entry['sha256']:
            raise ValueError('Predispatch VFS plan differs from the staged file write receipt: ' + entry['path'])
    return entries


def _profile_directory(state, target):
    context = target['context']
    expected = _windows(ntpath.join(context['profilesPath'], context['profile']))
    profile = _windows(state.get('testProfile'))
    if profile != expected:
        raise ValueError('Owned profile directory differs from the Bridge VFS target')
    return profile


def capture(state, target, capabilities, *, token, deadline, request):
    entries = plan(state)
    try:
        observed = bridge_vfs.verify(context=target['context'], profile_dir=_profile_directory(state, target),
                                     entries=entries, capabilities=capabilities, port=target['bridgePort'],
                                     token=token, deadline=deadline, request=request)
    except bridge_vfs.UnexpectedFiles as error:
        proof = {**_scope(target, entries, capabilities), 'snapshot': error.snapshot, 'files': error.files}
        raise VfsRefused(str(error), proof) from error
    return {**_scope(target, entries, capabilities), **observed}


def _scope(target, entries, capabilities):
    proof = {'schemaVersion': 1, **{key: target[key] for key in ('runId', 'operationId', 'bridgePort')},
             'observedAt': time.time(), 'planSha256': digest(entries)}
    if len(entries) > bridge_vfs.LEGACY_MAX_PATHS:
        proof.update(schemaVersion=2, vfsBatchPathLimit=bridge_vfs.require_capability(capabilities, count=len(entries)))
    return proof


def _require_scope(proof, *, state, target, payload):
    entries = plan(state)
    keys = {'schemaVersion', 'runId', 'operationId', 'bridgePort', 'observedAt', 'planSha256'} | payload
    extended = len(entries) > bridge_vfs.LEGACY_MAX_PATHS
    if extended:
        keys.add('vfsBatchPathLimit')
    if (not entries or not isinstance(proof, dict) or proof.keys() != keys
            or type(proof['schemaVersion']) is not int or proof['schemaVersion'] != (2 if extended else 1)
            or proof['runId'] != state['id']
            or any(proof[key] != target[key] for key in ('runId', 'operationId', 'bridgePort'))
            or type(proof['observedAt']) not in (int, float) or not math.isfinite(proof['observedAt'])
            or proof['observedAt'] < target['observedAt']
            or proof['planSha256'] != digest(entries)):
        raise ValueError('Predispatch VFS proof differs from the frozen plan or reserved SKSE operation')
    if extended:
        bridge_vfs.require_capacity(proof['vfsBatchPathLimit'], len(entries))
    return entries


def require_proof(proof, *, state, target):
    """Validate a retained admissible sample without a live Bridge."""
    entries = _require_scope(proof, state=state, target=target, payload={'entries', 'observation'})
    if digest(proof['entries']) != proof['planSha256']:
        raise ValueError('Predispatch VFS proof differs from the frozen plan or reserved SKSE operation')
    bridge_vfs.validate_reply(reply=proof['observation'], context=target['context'],
                              profile_dir=_profile_directory(state, target), entries=entries)


def require_refusal(proof, *, state, target):
    """Validate only the recorded unexpected winners in a refused dispatch."""
    entries = _require_scope(proof, state=state, target=target, payload={'snapshot', 'files'})
    return bridge_vfs.validate_unexpected(context=target['context'], profile_dir=_profile_directory(state, target),
                                          entries=entries, snapshot=proof['snapshot'], files=proof['files'])
