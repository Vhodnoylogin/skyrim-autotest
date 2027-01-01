"""Bind declared VFS files to one reserved SKSE operation."""

from http.client import HTTPException
from copy import deepcopy
import ntpath
from pathlib import PureWindowsPath
import time

from . import bridge_vfs, plugin_order
from .semantic_companion import canonical_hash as digest
from .numeric import finite


_PLUGIN_DIRECTORY = PureWindowsPath('SKSE/Plugins')


class VfsRefused(ValueError):
    """A non-dispatch observation bound to the reserved SKSE operation."""

    def __init__(self, message, proof):
        super().__init__(message)
        self.proof = proof


def _staged_dll(path):
    return path.parent == _PLUGIN_DIRECTORY and path.suffix.casefold() == '.dll'


def required(configuration):
    if configuration.get('bridge_environment'):
        return True  # A managed lease always pins at least its DevBench provider.
    return ('plugin_order_pins' in configuration or bool(configuration.get('vfs_pins')) or any(
        _staged_dll(PureWindowsPath(entry['destination'])) for entry in configuration.get('staged_plugins', ())))


def _windows(path):
    if (not isinstance(path, str) or not PureWindowsPath(path).is_absolute() or '\0' in path
            or '..' in PureWindowsPath(path).parts):
        raise ValueError('Predispatch VFS evidence needs an explicit absolute Windows path')
    return ntpath.normcase(ntpath.normpath(path))


def normalize_pins(pins):
    if type(pins) is list and not pins:
        return []
    return bridge_vfs.normalize_entries(pins)


def steamvr_pins(pins):
    """Protect the virtual driver even if a mod was renamed or installed in overwrite."""
    checks = {path.casefold(): path for path in
              ('SKSE/Plugins/OpenCompositeInput.dll', 'Root/openvr_api.dll')}
    for pin in pins:
        path = checks.pop(pin['path'].casefold(), None)
        if path and pin.get('absent') is not True:
            raise ValueError('Virtual VR requires this path to be absent: ' + path)
    return normalize_pins(pins + [{'path': path, 'absent': True} for path in checks.values()])


def _plans(configuration):
    explicit = {entry['path'].casefold(): entry for entry in normalize_pins(configuration.get('vfs_pins', []))}
    order = plugin_order.policy(configuration['plugin_order_pins']) if 'plugin_order_pins' in configuration else None
    required_plugins = {name.casefold() for name in order['active']} if order is not None else set()
    staged = []
    for entry in configuration.get('staged_plugins', ()):
        path = PureWindowsPath(entry['destination'])
        pin = explicit.get(path.as_posix().casefold())
        if pin and pin.get('absent') is True:
            raise ValueError('Absent VFS pin conflicts with the staged file: ' + path.as_posix())
        if configuration.get('bridge_environment') or _staged_dll(path) or pin or path.as_posix().casefold() in required_plugins:
            staged.append({'path': path.as_posix(), 'sha256': entry['sha256'],
                           'real': str(PureWindowsPath(_windows(configuration.get('overwrite'))) / path)})
    staged = normalize_pins(staged)
    for entry in staged:
        key = entry['path'].casefold()
        pin = explicit.pop(key, None)
        if pin is not None and (pin['sha256'], pin['real']) != (entry['sha256'], entry['real']):
            raise ValueError('Explicit VFS pin conflicts with the staged file: ' + entry['path'])
    entries = normalize_pins([*staged, *explicit.values()])
    pinned = {entry['path'].casefold() for entry in entries if entry.get('absent') is not True}
    if required_plugins - pinned:
        missing = [name for name in order['active'] if name.casefold() not in pinned]
        raise ValueError('Active plugin order requires a positive VFS pin or staging for: ' + ', '.join(missing))
    return entries, staged


def configured_plan(configuration):
    """Validate combined VFS inputs without checking any local files or the Bridge."""
    return _plans(configuration)[0]


def module_pins(entries):
    return {pin['real']: pin['sha256'] for pin in entries if not pin.get('absent')
            and _staged_dll(PureWindowsPath(pin['path']))}


def with_provider(configuration, provider):
    entries = configured_plan(configuration)
    for entry in entries:
        if entry['path'].casefold() == provider['path'].casefold():
            if entry.get('sha256') != provider['sha256'] or entry.get('real') != provider['real']:
                raise ValueError('DevBench source differs from the declared VFS winner')
            return entries
    return normalize_pins([*entries, provider])


def plan(state):
    """Reconstruct the VFS pins and require the retained receipts for staged inputs."""
    if state['configuration'].get('bridge_environment') and 'sourceDevBench' in state.get('preflight', {}):
        cfg = state['configuration']
        auto = state['preflight'].get('registeredDevBenchConfig')
        if auto is not None:
            from .bridge_environment import DEV_CONFIG
            if auto.get('destination') != DEV_CONFIG:
                raise ValueError('Unexpected registered DevBench config destination')
            cfg = dict(cfg, staged_plugins=[*cfg.get('staged_plugins', ()), auto])
        return with_provider(cfg, state['preflight']['sourceDevBench'])
    entries, staged = _plans(state['configuration'])
    if not staged or state.get('bridgeOwnsProfile'):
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
    batched = 'batches' in observed
    snapshot = observed['byteLimitedObservation' if batched else 'observation']['snapshot']
    order = state['configuration'].get('plugin_order_pins')
    if order is not None:
        timeout = min(5, bridge_vfs._remaining(deadline))
        try:
            reply = request(target['bridgePort'], 'plugins', token=token, timeout=timeout)
        except (OSError, ValueError, RuntimeError, HTTPException) as error:
            status = getattr(error, 'status', None)
            suffix = f' (HTTP {status})' if type(status) is int and 100 <= status <= 599 else ''
            raise ValueError('MO2 plugin roster read failed' + suffix) from None
        bridge_vfs._remaining(deadline)
        observed['pluginOrder'] = plugin_order.from_bridge(reply, order, snapshot)
    return {**_scope(target, entries, capabilities, batched=batched), **observed}


def _scope(target, entries, capabilities, *, batched=False):
    proof = {'schemaVersion': 1, **{key: target[key] for key in ('runId', 'operationId', 'bridgePort')},
             'observedAt': time.time(), 'planSha256': digest(entries)}
    if batched or len(entries) > bridge_vfs.LEGACY_MAX_PATHS:
        proof.update(schemaVersion=3 if batched else 2,
                     vfsBatchPathLimit=bridge_vfs.require_capability(capabilities, count=len(entries)))
    return proof


def environment_proof(state, target, row):
    """Retain the single verified /environment sample immediately preceding /run."""
    entries = plan(state)
    evidence = row['evidence']
    proof = dict(schemaVersion=4, observedAt=time.time(), planSha256=digest(entries), entries=entries,
                 leaseId=row['leaseId'], vfs=deepcopy(evidence['vfs']), requirements=deepcopy(evidence['requirements']),
                 **{key:target[key] for key in ('runId','operationId','bridgePort')})
    if 'plugin_order_pins' in state['configuration']:
        proof['pluginOrder'] = deepcopy(proof['requirements']['pluginOrder'])
    require_proof(proof, state=state, target=target)
    return proof


def _environment_proof(proof, state, target):
    from .bridge_readiness import requirements
    from .bridge_save_receipts import digest as valid_hash
    from .semantic_companion import json_equal
    config, lease = state['configuration'], state.get('environmentLease', {})
    requested = requirements(config)
    expected = plan(state)
    guards = lease.get('requirements', {})
    if (not isinstance(proof, dict) or type(proof.get('schemaVersion')) is not int or proof['schemaVersion'] != 4
            or not expected or 'sourceDevBench' not in state.get('preflight', {})
            or not lease.get('leaseId') or proof.get('leaseId') != lease['leaseId']
            or lease.get('manager') != target.get('manager')
            or any(lease.get(k) != target['context'][k] for k in ('serverBootId','instanceId','profile'))
            or state['id'] != proof.get('runId')
            or any(proof.get(k) != target[k] for k in ('runId','operationId','bridgePort'))
            or not finite(proof.get('observedAt')) or proof['observedAt'] < target['observedAt']
            or proof.get('planSha256') != digest(expected) or not json_equal(expected, proof.get('entries'))
            or not json_equal(guards, proof.get('requirements')) or guards.get('verified') is not True
            or not all(valid_hash(guards.get(k)) for k in ('modOrderSha256', 'pluginOrderSha256'))
            or any(not json_equal(guards.get(k), requested.get(k)) for k in ('requiredMods','pluginOrder'))
            or not json_equal(proof.get('pluginOrder'), requested.get('pluginOrder'))):
        raise ValueError('Environment proof differs from the reserved lease, order or launch')
    data = proof.get('vfs')
    if (not isinstance(data, dict) or type(data.get('checked')) is not int or data['checked'] != len(expected)
            or type(data.get('mismatches')) is not int or data['mismatches'] != 0
            or not isinstance(data.get('items'), list) or len(data['items']) != len(expected)):
        raise ValueError('Incomplete environment VFS check')
    for item, pin in zip(data['items'], expected, strict=True):
        if (not isinstance(item, dict) or item.get('matches') is not True
                or normalize_pins([item.get('expected')]) != [pin]):
            raise ValueError('Environment VFS requirement changed')
        file = {k:v for k,v in item.items() if k not in ('matches','expected')}
        bridge_vfs._file_row(file, pin['path'])
        if pin.get('absent'):
            bridge_vfs._absent(file)
        else:
            bridge_vfs._winner(file, pin)


def _require_scope(proof, *, state, target, payload, batched=False):
    entries = plan(state)
    keys = {'schemaVersion', 'runId', 'operationId', 'bridgePort', 'observedAt', 'planSha256'} | payload
    extended = batched or len(entries) > bridge_vfs.LEGACY_MAX_PATHS
    if extended:
        keys.add('vfsBatchPathLimit')
    if (not entries or not isinstance(proof, dict) or proof.keys() != keys
            or type(proof['schemaVersion']) is not int
            or proof['schemaVersion'] != (3 if batched else 2 if extended else 1)
            or proof['runId'] != state['id']
            or any(proof[key] != target[key] for key in ('runId', 'operationId', 'bridgePort'))
            or not finite(proof['observedAt'])
            or proof['observedAt'] < target['observedAt']
            or proof['planSha256'] != digest(entries)):
        raise ValueError('Predispatch VFS proof differs from the frozen plan or reserved SKSE operation')
    if extended:
        bridge_vfs.require_capacity(proof['vfsBatchPathLimit'], len(entries))
    return entries


def require_proof(proof, *, state, target):
    """Validate a retained admissible sample without a live Bridge."""
    if state['configuration'].get('bridge_environment'):
        return _environment_proof(proof, state, target)
    order = state['configuration'].get('plugin_order_pins')
    batched = isinstance(proof, dict) and proof.get('schemaVersion') == 3
    payload = {'entries', 'byteLimitedObservation', 'batches'} if batched else {'entries', 'observation'}
    if order is not None:
        payload.add('pluginOrder')
    entries = _require_scope(proof, state=state, target=target, payload=payload, batched=batched)
    if digest(proof['entries']) != proof['planSha256']:
        raise ValueError('Predispatch VFS proof differs from the frozen plan or reserved SKSE operation')
    context = {'context': target['context'], 'profile_dir': _profile_directory(state, target), 'entries': entries}
    if batched:
        original = proof['byteLimitedObservation']
        bridge_vfs.validate_batches(**context, origin=original, batches=proof['batches'])
    else:
        original = proof['observation']
        bridge_vfs.validate_reply(**context, reply=original)
    if order is not None:
        plugin_order.require_proof(proof['pluginOrder'], order, original['snapshot'])


def require_refusal(proof, *, state, target):
    """Validate only the recorded unexpected winners in a refused dispatch."""
    entries = _require_scope(proof, state=state, target=target, payload={'snapshot', 'files'})
    return bridge_vfs.validate_unexpected(context=target['context'], profile_dir=_profile_directory(state, target),
                                          entries=entries, snapshot=proof['snapshot'], files=proof['files'])
