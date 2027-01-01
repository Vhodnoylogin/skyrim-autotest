"""Bind native manager receipts to one source profile and one environment lease."""
from copy import deepcopy
from pathlib import Path, PureWindowsPath
import re
from urllib.parse import urlencode

from . import launch_vfs, native, plugin_order, transport
from .bridge_save_receipts import digest
from .semantic_companion import json_equal
from .session_guard import Blocked

_ORDER = ('modOrderSha256', 'pluginOrderSha256')
_PROVIDER = 'SKSE/Plugins/devbench.dll'


def _need(condition, message):
    if not condition:
        raise Blocked('Bridge readiness: ' + message)


def _capability(caps, name, contract):
    _need(caps.get(name) == contract, f'{name}={contract} required. Update MO2 API Bridge before launch.')


def _query(cfg, manager, binding, profile, token, query):
    from .bridge_environment import SCHEMA
    _need(native.identity(manager['pid']) == manager, 'manager process changed')
    query.update(expectedProfile=profile, expectedInstance=binding['instanceId'],
                 expectedServerBootId=binding['serverBootId'])
    row = transport.request(cfg['bridge_port'], 'environment?' + urlencode(query), token=token, timeout=15)
    _need(isinstance(row, dict) and row.get('schema') == SCHEMA and row.get('profile') == profile
          and all(row.get(k) == binding[k] for k in ('instanceId', 'serverBootId'))
          and native.identity(manager['pid']) == manager, 'wrong instance, boot, profile or schema')
    return row


def requirements(cfg):
    request = {'requiredMods': list(cfg['required_mods'])}
    if 'plugin_order_pins' in cfg:
        request['pluginOrder'] = plugin_order.policy(cfg['plugin_order_pins'])
    return request


def source(state, bridge, manager, original, token):
    """Fetch only the source order and provider. The server rechecks both on the copy."""
    from .bridge_environment import DEV_CONFIG, _hashes, _names
    cfg, info = state['configuration'], state['preflight']
    caps = bridge['capabilities']
    _capability(caps, 'environmentRequirements', 'profile-requirements/1')
    _capability(caps, 'environmentConfigProtection', 'source-mod-configs/1')
    _capability(caps, 'environmentSourceOrder', 'profile-order/1')
    _capability(caps, 'environmentSourceDevBench', 'source-devbench/1')
    options = dict(requirements(cfg), protectConfigs=True)
    if state['scenario'].get('requireSaveCustody') or cfg.get('allow_owned_save_load'):
        _capability(caps, 'environmentOriginalSaves', 'original-saves/1')
        options['originalSaves'] = True
    if cfg.get('allow_owned_save_load') and not state['scenario'].get('fixture'):
        _capability(caps, 'environmentProbeCheck', 'physical-alias/1')
    query = dict(sourceProfile=info['profile'], devbench=1)
    explicit = next((p for p in launch_vfs.configured_plan(cfg)
                     if p['path'].casefold() == DEV_CONFIG.casefold()), None)
    _need(not explicit or not explicit.get('absent'), 'DevBench configuration cannot be absent')
    if explicit and not any(p['destination'] == DEV_CONFIG for p in cfg.get('staged_plugins', ())):
        # DevBench may rewrite this file. Only a protected mod or registered staging
        # with a checked preimage can preserve the user's settings.
        real = PureWindowsPath(explicit['real'])
        base = PureWindowsPath(cfg['mods'])
        _need(real.is_relative_to(base) and len(real.relative_to(base).parts) == 1 + len(PureWindowsPath(DEV_CONFIG).parts)
              and real == base / real.relative_to(base).parts[0] / DEV_CONFIG,
              'Use a protected mod for the DevBench config pin or register staging for Overwrite')
    if not explicit or cfg.get('staged_plugins') or cfg.get('vr_virtual_calibration'):
        query['resources'] = 1
    row = _query(cfg, manager, bridge, original, token, query)
    order = row.get('sourceOrder')
    _need(isinstance(order, dict) and order.get('profile') == info['profile']
          and _hashes(order.get('orderSha256')) and _names(order.get('primaryPlugins')),
          'missing source profile order')
    if 'bridge_source_order' in cfg:
        _need(cfg['bridge_source_order'] == order['orderSha256'], 'approved source profile order changed')
    host = order.get('devbench')
    _need(isinstance(host, dict) and digest(host.get('sha256')) and isinstance(host.get('real'), str)
          and 'mod' in host, 'missing source DevBench')
    mod = host['mod']
    _need(mod is None or isinstance(mod, str) and mod and PureWindowsPath(mod).name == mod
          and mod not in ('.', '..'), 'invalid DevBench provider')
    folder = PureWindowsPath(cfg['overwrite']) if mod is None else PureWindowsPath(cfg['mods']) / mod
    _need(PureWindowsPath(host['real']) == folder / _PROVIDER, 'wrong source DevBench path')
    provider, = launch_vfs.normalize_pins([dict(path=_PROVIDER, sha256=host['sha256'], real=host['real'])])
    info['sourceDevBench'] = provider
    for dependency in cfg.get('inspect_dependencies', {}).values():
        for name, pin in dependency['modules'].items():
            if name.casefold() == 'devbench.dll':
                _need(pin == provider['sha256'], 'source DevBench conflicts with the inspect dependency pin')
    if not explicit:
        resources = row.get('resources') or {}
        entries = [r for r in resources.get('entries', []) if isinstance(r, dict)
                   and r.get('kind') == 'stagedPlugin' and r.get('destination') == DEV_CONFIG]
        _need(resources.get('state') == 'loaded' and len(entries) == 1 and digest(entries[0].get('sha256'))
              and isinstance(entries[0].get('resourceId'), str),
              'Register one DevBench config in Bridge environment-resources.json or pin an installed ' + DEV_CONFIG)
        info['registeredDevBenchConfig'] = {k: entries[0][k] for k in ('resourceId','sha256','destination')}
    pins = launch_vfs.plan(state)
    dlls = launch_vfs.module_pins(pins)
    info.update(originalSelectedProfile=original, profileHashes=order['orderSha256'], dlls=dlls)
    state['profileOrderInputs'] = dict(sourceProfile=str(PureWindowsPath(cfg['profiles']) / info['profile']),
                                       files=order['orderSha256'])
    if state.get('qualificationPending'):
        _qualify(state)
    return options, row, pins


def _qualify(state):
    from . import qualification_inputs as inputs, run_inputs
    proof = inputs.profile_inputs_from_preflight(state['configuration'], state['gameEdition'],
                                                state.get('testExtensionPlan', {}), state['preflight'])
    if state['qualificationPending'].get('expected'):
        observed = {run_inputs.PROFILE_FIELD: inputs.profile_input_sha256(proof)}
        run_inputs.require(state['qualificationPending']['expected'], observed)
        state['dispatchInputs'].update(observed)
        state['dispatchInputs']['verifiedFields'].append(run_inputs.PROFILE_FIELD)
        state['qualificationProfileInputs'] = proof
    del state['qualificationPending']


def check_probe(state, marker, token):
    lease = state['environmentLease']
    _need(lease.get('guards', {}).get('originalSaves') is True and lease.get('ownedSaves')
          and lease.get('mapping', {}).get('marker') == marker and lease['state'] == 'prepared',
          'unbound save mapping')
    row = _query(state['configuration'], lease['manager'], lease, lease['profile'], token,
                 dict(leaseId=lease['leaseId'], checkProbe=1))
    _need(row.get('leaseId') == lease['leaseId'] and row.get('marker') == marker
          and row.get('physicalProbeAbsent') is True, 'physical save alias check failed')
    return {k:row[k] for k in ('schema','instanceId','serverBootId','profile','leaseId','marker','physicalProbeAbsent')}


def require_fixture(state, fixture):
    lease = state.get('environmentLease', {})
    pair = {k:fixture[k] for k in ('saveStem', 'essSha256', 'skseSha256')}
    if (lease.get('state') != 'prepared' or lease.get('saveFixture') != pair
            or lease.get('profile') != state.get('testProfileName')
            or not lease.get('saveDirectory') or lease['saveDirectory'] != state.get('ownedSaveDirectory')):
        raise ValueError('Missing Bridge verification of the requested save fixture')


def _counts(data, keys):
    return (isinstance(data, dict) and digest(data.get('sha256'))
            and all(type(data.get(k)) is int and data[k] >= 0 for k in keys))


def _version(value):
    # MO2 can omit the last zero component of the Windows file version.
    _need(isinstance(value, str) and re.fullmatch(r'[0-9]{1,5}(?:\.[0-9]{1,5}){2,3}', value),
          'missing or invalid game version')
    parts = tuple(map(int, value.split('.')))
    return parts if len(parts) == 4 else (*parts, 0)


def game_target(state, game=None):
    """Bind a native launch to the queued game without a list of supported builds."""
    from . import launch_target
    cfg, lease = state['configuration'], state['environmentLease']
    edition = cfg['game_edition']
    image = PureWindowsPath(cfg['game']) / launch_target.GAME[edition]
    version = _version(lease.get('gameVersion'))
    pin = lease.get('game')
    _need(_counts(pin, ('size',)) and pin['size'] > 0, 'missing executable receipt')
    proof = dict(preparedGameVersion=lease['gameVersion'], image=deepcopy(pin))
    if 'launchNotice' in state:
        target = state['launchNotice'].get('target')
        _need(isinstance(target, dict) and target.get('edition') == edition and
              isinstance(target.get('game'), str) and PureWindowsPath(target['game']) == image and
              _version(target.get('gameVersion')) == version, 'queued game and prepared game differ')
        proof['queuedGameVersion'] = target['gameVersion']
    if game is not None:
        _need(PureWindowsPath(game['path']) == image, 'running executable differs from prepared game')
        observed = launch_target.game_version(Path(game['path']))
        _need(_version(observed) == version, 'running game file version differs from prepared game')
        proof.update(fileVersion=observed, pid=game['pid'], birth=game['birth'])
    return proof


def _originals(data, lease):
    labels = {'source-profile', 'documents-saves', 'documents-mo2-alias'}
    if lease['sourceProfile'] != lease['originalProfile']:
        labels.add('original-profile')
    return (isinstance(data, dict) and data.get('verified') is True and digest(data.get('sha256'))
            and ('ownedSaves' not in lease or data.get('physicalProbeAbsent') is True)
            and isinstance(data.get('roots'), dict) and set(data['roots']) == labels
            and all(_counts(r, ('files', 'directories', 'bytes')) and r.get('state') in ('absent', 'directory')
                    for r in data['roots'].values()))


def matches(evidence, lease, state):
    if 'guards' not in lease:
        return True
    options = lease['guards']
    prepared = state == 'prepared'
    if prepared:
        if any(key in lease and not json_equal(lease[key], evidence.get(key)) for key in ('game', 'gameVersion')):
            return False
        requirements = evidence.get('requirements')
        order = evidence.get('observedOrder')
        if not (isinstance(requirements, dict) and requirements.get('verified') is True
                and isinstance(order, dict) and all(digest(order.get(k)) and requirements.get(k) == order[k]
                                                     for k in _ORDER)
                and all(json_equal(options.get(k), requirements.get(k)) for k in ('requiredMods', 'pluginOrder'))
                and json_equal(lease.get('requirements', requirements), requirements)):
            return False
    current = evidence.get('configProtection')
    if not (_counts(current, ('files', 'bytes')) and current.get('verified') is True
            and current.get('protectionActive') is prepared
            and json_equal(dict(current, protectionActive=True), lease.get('configProtection', current))):
        return False
    if options.get('originalSaves'):
        data = evidence.get('originalSaves')
        return _originals(data, lease) and json_equal(data, lease.get('originalSaves', data))
    return True


def remember(state, lease, evidence, prepared):
    if 'guards' not in lease:
        return
    if prepared:
        lease['requirements'] = deepcopy(evidence['requirements'])
        lease['configProtection'] = deepcopy(evidence['configProtection'])
        for key in ('launcher', 'loader', 'game', 'gameVersion', 'profileOrder'):
            if key in evidence:
                lease[key] = deepcopy(evidence[key])
        state['preflight']['loaderContract'] = lease.get('launcher')
    else:
        lease['returnedConfigProtection'] = deepcopy(evidence['configProtection'])
    if lease['guards'].get('originalSaves'):
        data = deepcopy(evidence['originalSaves'])
        if prepared:
            lease['originalSaves'] = data
            state['saveCustody'] = dict(status='baseline-recorded', before=data['sha256'])
        elif 'originalSaves' in lease:
            lease['returnedOriginalSaves'] = data
            state['saveCustody'] = custody(lease)


def custody(lease):
    data = lease['originalSaves']
    if not _originals(data, lease) or not json_equal(data, lease.get('returnedOriginalSaves')):
        raise ValueError('Native Bridge did not verify the original save trees')
    return dict(status='unchanged', before=data['sha256'], after=data['sha256'], roots=deepcopy(data['roots']))
