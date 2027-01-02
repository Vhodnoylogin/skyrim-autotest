"""Delegate deployment to the exact MO2 process used for the managed run."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path, PureWindowsPath
import re
import time
from urllib.parse import urlencode
from uuid import uuid4

from . import bridge_readiness as readiness_checks, bridge_save_receipts as saves, native, transport
from .session_guard import Blocked

SCHEMA = 'mo2-environment/1'
SCOPE = 'profile-vfs-deployment/1'
ENVIRONMENT_TIMEOUT = 15


def installed(mo2):
    plugins = Path(mo2) / 'plugins'
    return (plugins / 'mo2aibridge').is_dir() and (plugins / 'mo2aibridge-native.dll').is_file()


def runtime(mo2):
    """Use the installed marker, even before the first start creates a token."""
    from .storage import read_json
    plugin = Path(mo2) / 'plugins/mo2aibridge'
    marker = plugin / 'runtime-layout.json'
    if not installed(mo2) or not (marker.exists() or marker.is_symlink()):
        return plugin
    if (marker.resolve() != marker or not marker.is_file() or marker.stat().st_size > 4096
            or read_json(marker) != {'schema': 'mo2-bridge/runtime/1', 'directory': 'runtime/MO2ApIBridge'}):
        raise ValueError('Unrecognized Bridge runtime layout')
    return Path(mo2) / 'runtime/MO2ApIBridge'


def connection_paths(mo2, paths, port):
    from .storage import read_json
    directory = runtime(mo2)
    wanted = paths['bridge_port']
    if not wanted:
        config = directory / 'mo2aibridge-config.json'
        if not config.exists():
            config = Path(mo2) / 'plugins/mo2aibridge/mo2aibridge-config.json'
        wanted = read_json(config).get('port', 8930) if config.exists() else 8930
    actual = wanted if port is None else port
    if any(type(number) is not int or not 1 <= number <= 65535 for number in (wanted, actual)):
        raise ValueError('Invalid Bridge port')
    suffix = '' if actual == wanted else '-' + str(actual)
    paths.update(bridge_port=actual, bridge_token=str(directory / ('mo2aibridge-token' + suffix + '.txt')))


def _require(ok, reason):
    if not ok:
        raise Blocked('MO2 environment: ' + reason)


def _unavailable(row):
    reason = row.get('reason')
    code = reason if isinstance(reason, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,95}', reason) else 'blocked'
    return f'Bridge refused preparation ({code}). Coordinate environment restoration with the owner before retrying.'


def _read(cfg, lease, token, request, timeout=ENVIRONMENT_TIMEOUT, *, source=None, launch=None):
    _require(native.identity(lease['manager']['pid']) == lease['manager'], 'manager process changed')
    route = 'environment' if source is None else 'environment?' + urlencode({'sourceProfile': source})
    if launch is not None:
        route = 'environment?' + urlencode(dict(saves=lease['leaseId'], launchOperationId=launch))
    row = request(cfg['bridge_port'], route, token=token, timeout=timeout)
    _require(isinstance(row, dict) and row.get('schema') == SCHEMA and all(
        row.get(k) == lease[k] for k in ('instanceId', 'serverBootId'))
        and row.get('profile') in (lease['profile'], lease.get('originalProfile', lease['profile'])),
        'wrong instance, boot, profile or schema')
    return row


def _bound(row, lease):
    return (isinstance(row, dict) and row.get('schema') == SCHEMA and all(
        row.get(k) == lease[k] for k in ('leaseId', 'instanceId', 'serverBootId', 'runtime', 'sourceProfile'))
        and ('originalProfile' not in lease or (row.get('originalProfile') == lease['originalProfile']
             and row.get('testProfile') == lease['profile'])))


def _pair_matches(evidence, lease):
    profile = evidence.get('profile')
    pair = profile.get('saveFixture') if isinstance(profile, dict) else None
    return (isinstance(pair, dict) and pair.get('sourceVerified') is True
            and pair.get('copyVerified') is True and isinstance(pair.get('localDirectory'), str)
            and PureWindowsPath(pair['localDirectory']) == PureWindowsPath(lease['saveDirectory'])
            and all(pair.get(k) == v for k, v in lease['saveFixture'].items()))


def _hashes(value):
    return (isinstance(value, dict) and set(value) == {'modlist.txt', 'plugins.txt', 'loadorder.txt'}
            and all(isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) for v in value.values()))


def _names(value):
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value) and len(set(value)) == len(value)


def _selection_matches(evidence, lease):
    profile = evidence.get('profile')
    if not isinstance(profile, dict) or profile.get('activationVerified') is not True:
        return False
    extra = profile.get('additionalPrimaryPlugins')
    actual = profile.get('copiedProfileMods')
    requested = lease['copiedProfileMods']
    return (_names(extra) and set(extra) <= set(lease['primaryPlugins'])
            and not set(extra).intersection(requested['enabledPlugins'])
            and isinstance(actual, dict) and actual.get('sourceHashes') == lease['orderSha256']
            and _hashes(actual.get('projectedHashes'))
            and all(_names(actual.get(k)) and set(actual[k]) == set(requested[k])
                    for k in ('enabledMods', 'enabledPlugins')))


DEV_CONFIG = 'SKSE/Plugins/devbench/config.json'


def _resource(item, plugin=False):
    fields = {'resourceId', 'sha256', 'destination'} if plugin else {'resourceId', 'sourceSha256'}
    _require(isinstance(item, dict) and set(item) == fields and all(isinstance(v, str) for v in item.values())
             and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}', item['resourceId'])
             and not item['resourceId'].endswith('.') and saves.digest(item['sha256' if plugin else 'sourceSha256']),
             'invalid registered resource')
    if plugin:
        _require(item['destination'] == DEV_CONFIG or re.fullmatch(r'SKSE/Plugins/[^/\\:\x00-\x1f]+[.](?i:dll)', item['destination']),
                 'invalid registered plugin destination')
    return dict(item)


def _confirmed(actual, expected, flags):
    return (isinstance(actual, dict) and all(actual.get(k) == v for k, v in expected.items())
            and all(actual.get(k) is True for k in flags))


def _resources_match(evidence, lease, state):
    profile = evidence.get('profile')
    if 'screenshots' in lease:
        row = profile.get('screenshots') if isinstance(profile, dict) else None
        if not (_confirmed(row, lease['screenshots'], ('preferencesVerified', 'defaultBaseNameVerified', 'originalsVerified'))
                and type(row.get('initialIndex')) is int and type(row.get('protectedFiles')) is int
                and row['protectedFiles'] >= 0 and row.get('protectionActive') is (state != 'restored')):
            return False
    if 'activationHandStartupFixture' in lease:
        row = profile.get('activationHandStartupFixture') if isinstance(profile, dict) else None
        if not (_confirmed(row, {'setting':'bActivateWithBothWands:VRInput'},
                           ('value','preferencesVerified','sourceVerified'))
                and isinstance(row.get('files'), list) and len(row['files']) == 2):
            return False
        for item, name in zip(row['files'], ('skyrim.ini', 'skyrimprefs.ini')):
            if not (isinstance(item, dict) and item.get('name') == name
                    and type(item.get('sourcePresent')) is bool and saves.digest(item.get('sourceSha256'))
                    and saves.digest(item.get('preparedSha256'))
                    and (item['sourcePresent'] or item['sourceSha256'] == sha256(b'').hexdigest())):
                return False
        if 'handReceipt' in lease and lease['handReceipt'] != row:
            return False
    if 'vrCalibration' in lease:
        profile = evidence.get('profile')
        row = profile.get('vrCalibration') if isinstance(profile, dict) else None
        if not (_confirmed(row, lease['vrCalibration'], ('sourceVerified', 'preferencesVerified'))
                and isinstance(row.get('heightOffset'), str)
                and re.fullmatch(r'[+-]?[0-9]{1,3}(?:\.[0-9]{1,8})?', row['heightOffset'])
                and type(row.get('beforePresent')) is bool and saves.digest(row.get('preparedSha256'))
                and saves.digest(row.get('beforeSha256'))
                and (row['beforePresent'] or row['beforeSha256'] == sha256(b'').hexdigest())):
            return False
    if 'stagedPlugins' not in lease:
        return True
    rows = evidence.get('stagedPlugins')
    pins = lease['stagedPlugins']
    flags = (('removed', 'vfsRestored') if state == 'restored'
             else ('sourceVerified', 'copyVerified', 'vfsVerified'))
    return (isinstance(rows, list) and len(rows) == len(pins)
            and all(_confirmed(row, pin, flags) and ('beforeSha256' not in row or
                     (pin['destination'] == DEV_CONFIG and saves.digest(row['beforeSha256'])))
                    for row, pin in zip(rows, pins))
            and ('stagedBefore' not in lease or lease['stagedBefore'] == [row.get('beforeSha256') for row in rows]))


def _matches(row, lease, state):
    profile = lease.get('originalProfile', lease['profile']) if state == 'restored' else lease['profile']
    if not (_bound(row, lease) and row.get('state') == state and row.get('ready') is True
            and row.get('profile') == profile and row.get('recoveryRequired', False) is False):
        return False
    if 'originalProfile' not in lease:
        return True
    evidence = row.get('evidence')
    if state == 'prepared':
        vfs = evidence.get('vfs') if isinstance(evidence, dict) else None
        if not isinstance(vfs, dict) or type(vfs.get('mismatches')) is not int or vfs['mismatches'] != 0:
            return False
    keys = ('profileRestored',) if state == 'restored' else ('profileReady', 'vfsReady')
    return (isinstance(evidence, dict) and all(evidence.get(k) is True for k in keys)
            and readiness_checks.matches(evidence, lease, state)
            and _resources_match(evidence, lease, state)
            and ('ownedSaves' not in lease or saves.receipt(evidence, lease, state) is not None)
            and ('copiedProfileMods' not in lease or _selection_matches(evidence, lease))
            and ('saveFixture' not in lease or _pair_matches(evidence, lease)))


def _change(session, lease, token, action, target, expected_profile, options=None):
    cfg = session.state['configuration']
    port = cfg['bridge_port']
    route = 'environment/' + action
    key = action + 'Operation'
    _require(key not in lease, 'unconfirmed previous ' + action + ', refusing replay')
    lease[key] = uuid4().hex
    # Checkpoint validates a projected lease. Save the transport receipt on
    # the actual lease without committing that projection ahead of the GET.
    durable = session.state['environmentLease']
    durable[key] = lease[key]
    body = dict(operationId=lease[key], expectedInstance=lease['instanceId'],
                expectedServerBootId=lease['serverBootId'], expectedProfile=expected_profile,
                leaseId=lease['leaseId'], iUnderstandTheRisk='yes-I-read-the-docs-and-accept-irreversible-changes')
    if action == 'prepare':
        body.update(runtime=lease['runtime'], sourceProfile=lease['sourceProfile'])
    if options:
        body.update(options)
    session.save()  # Persist intent before transport, never store the credential.
    response = transport.request(port, route, body, token=token, timeout=ENVIRONMENT_TIMEOUT)
    op = response.get('operation') if isinstance(response, dict) else None
    deadline = time.monotonic() + 20
    identifier = op.get('id') if isinstance(op, dict) else None
    while True:
        _require(isinstance(op, dict) and isinstance(identifier, str) and re.fullmatch(
                     re.escape(lease['serverBootId']) + r':[0-9a-f]{32}', identifier)
                 and op.get('id') == identifier and op.get('operationId') == lease[key]
                 and op.get('route') == '/' + route and response.get('serverBootId') == lease['serverBootId'],
                 'unrelated operation receipt')
        if op.get('terminal') is True:
            break
        _require(op.get('terminal') is False and time.monotonic() < deadline, 'operation still uncertain')
        if durable.get('pendingOperation', {}).get('id') != identifier:
            durable['pendingOperation'] = dict(action=action, operationId=lease[key], id=identifier)
            session.save()
        time.sleep(.2)
        response = op = transport.request(port, 'operations?' + urlencode({'id': identifier}),
                                          token=token, timeout=3)
    result = op.get('result')
    if durable.get('pendingOperation', {}).get('operationId') == lease[key]:
        durable.pop('pendingOperation')
    if op.get('state') in ('refused', 'failed') and isinstance(result, dict):
        detail = str(result.get('error', ''))[:400].replace(token, '[redacted]')
        failure = dict(action=action, operationId=op['operationId'], id=identifier, state=op['state'],
                       terminal=True, error=' '.join(detail.splitlines()))
        for field in ('applied', 'ready', 'recoveryRequired'):
            if type(result.get(field)) is bool:
                failure[field] = result[field]
        durable['lastFailure'] = failure
        session.save()
    if action == 'prepare' and op.get('state') == 'refused' and isinstance(result, dict) and result.get('applied') is False:
        if ('originalProfile' not in lease and 'recoveryRequired' not in result) or (result.get('recoveryRequired') is False
                and result.get('ready') is False and result.get('state') == 'blocked'):
            lease['refused'] = True
            session.save()
        raise Blocked('MO2 environment: ' + _unavailable(result) + ' ' + failure['error'])
    if op.get('state') in ('refused', 'failed') and isinstance(result, dict):
        raise Blocked(action + ' not confirmed: ' + failure['error'])
    _require(op.get('state') == 'succeeded' and op.get('httpStatus') == 200
             and _matches(result, lease, target) and result.get('applied') is True, action + ' not confirmed')
    if action == 'prepare':
        readiness_checks.remember(session.state, lease, result.get('evidence'), True)
        session.save()
    if action == 'prepare' and 'screenshots' in lease:
        lease['screenshots']['protectedFiles'] = result['evidence']['profile']['screenshots']['protectedFiles']
    if action == 'prepare' and 'stagedPlugins' in lease:
        lease['stagedBefore'] = [row.get('beforeSha256') for row in result['evidence']['stagedPlugins']]
    if action == 'prepare' and 'activationHandStartupFixture' in lease:
        lease['handReceipt'] = deepcopy(result['evidence']['profile']['activationHandStartupFixture'])
    if 'ownedSaves' in lease and action == 'prepare':
        lease['mapping'] = deepcopy(result['evidence']['profile']['ownedSaves']['mapping'])
    row = _read(cfg, lease, token, transport.request)
    _require(_matches(row, lease, target), action + ' readback mismatch')
    if target == 'restored':
        readiness_checks.remember(session.state, lease, row.get('evidence'), False)
    if 'ownedSaves' in lease and target == 'restored':
        saves.confirm(session)
        lease['clientReceiptAccepted'] = bool(lease['pairs'])
    lease['state'] = target
    session.save()


def prepare(session, bridge, manager, token, *, original_profile=None, vfs_pins=(), order_sha256=None,
            save_fixture=None, copied_profile_mods=None, vr_calibration=None, staged_plugins=None, owned_saves=None,
            screenshots=None, activation_hand_startup_fixture=False, readiness=None):
    state = session.state
    cfg = state['configuration']
    _require(bridge.get('capabilities', {}).get('environment') == SCHEMA
             and bridge.get('mo2Pid') == manager['pid'], 'required native capability unavailable')
    _require('environmentLease' not in state, 'duplicate prepare')
    runtime = 'se' if cfg['game_edition'] == 'se' else (
        'vr-hardware' if 'vr_hardware' in cfg else 'vr-virtual')
    lease = dict(serverBootId=bridge['serverBootId'], instanceId=bridge['instanceId'],
                 manager=manager, profile=state['testProfileName'], sourceProfile=state['preflight']['profile'],
                 leaseId=uuid4().hex, runtime=runtime, state='pending')
    options = {}
    if original_profile is not None:
        _require(bridge['capabilities'].get('environmentScope') == SCOPE and
                 isinstance(original_profile, str) and original_profile and original_profile != lease['profile'],
                 'profile and VFS delegation unavailable')
        lease['originalProfile'] = original_profile
        options.update(testProfile=lease['profile'], vfsPins=list(vfs_pins))
        if order_sha256 is not None:
            options['orderSha256'] = order_sha256
    else:
        _require(not vfs_pins and order_sha256 is None, 'pins require profile delegation')
    if owned_saves is not None:
        _require(original_profile is not None and save_fixture is None
                 and bridge['capabilities'].get('environmentOwnedSaves') == saves.CONTRACT
                 and isinstance(owned_saves, dict) and set(owned_saves) == {'mode','devbenchSha256'}
                 and owned_saves['mode'] == 'devbench-files' and saves.digest(owned_saves['devbenchSha256'])
                 and isinstance(state.get('id'), str) and lease['profile'] == 'Autotest-' + state['id'],
                 'owned save contract unavailable')
        lease.update(runId=state['id'], pairs=[], ownedSaves=dict(owned_saves))
        options['ownedSaves'] = dict(owned_saves)
    if save_fixture is not None or owned_saves is not None:
        root = bridge.get('profilesPath')
        _require(isinstance(root, str) and PureWindowsPath(root).is_absolute()
                 and PureWindowsPath(lease['profile']).name == lease['profile']
                 and lease['profile'] not in ('', '..'), 'invalid profile directory')
        lease['saveDirectory'] = str(PureWindowsPath(root) / lease['profile'] / 'saves')
    if save_fixture is not None:
        _require(original_profile is not None and
                 bridge['capabilities'].get('environmentSaveFixture') == 'source-profile-pair/1',
                 'source profile save pair unavailable')
        _require(isinstance(save_fixture, dict) and set(save_fixture) == {'saveStem', 'essSha256', 'skseSha256'}
                 and all(isinstance(v, str) for v in save_fixture.values())
                 and re.fullmatch('[A-Za-z0-9_-]+', save_fixture['saveStem'])
                 and all(re.fullmatch('[0-9a-f]{64}', save_fixture[k]) for k in ('essSha256', 'skseSha256')),
                 'invalid save pair request')
        lease['saveFixture'] = dict(save_fixture)
        options['saveFixture'] = dict(save_fixture)
    caps = bridge['capabilities']
    if screenshots is not None:
        _require(original_profile is not None and screenshots == {'mode':'native'}
                 and caps.get('environmentScreenshots') == 'profile-counter/1', 'native screenshots unavailable')
        options['screenshots'] = dict(screenshots)
        lease['screenshots'] = dict(screenshots, initialIndex=100000 + int(sha256(
            lease['profile'].removeprefix('Autotest-').encode()).hexdigest()[:6], 16))
    if activation_hand_startup_fixture is not False:
        _require(original_profile is not None and activation_hand_startup_fixture is True
                 and runtime == 'vr-virtual' and caps.get('environmentActivationHand') == 'virtual-vr-wands/1',
                 'virtual activation hand unavailable')
        options['activationHandStartupFixture'] = lease['activationHandStartupFixture'] = True
    if vr_calibration is not None:
        _require(original_profile is not None and runtime == 'vr-virtual'
                 and caps.get('environmentVrCalibration') == 'registered-preferences/1',
                 'registered virtual calibration unavailable')
        options['vrCalibration'] = lease['vrCalibration'] = _resource(vr_calibration)
    if staged_plugins is not None:
        _require(original_profile is not None and isinstance(staged_plugins, list) and staged_plugins
                 and caps.get('environmentStagedPlugins') == 'registered-overwrite/1',
                 'registered plugin staging unavailable')
        plugins = [_resource(item, True) for item in staged_plugins]
        if any(p['destination'] == DEV_CONFIG for p in plugins):
            _require(caps.get('environmentDevBenchConfig') == 'registered-json/1',
                     'registered DevBench configuration unavailable')
        _require(len({p['destination'].casefold() for p in plugins}) == len(plugins),
                 'duplicate registered plugin destination')
        options['stagedPlugins'] = lease['stagedPlugins'] = plugins
    source = None
    if readiness is not None:
        guards, row = readiness
        _require(original_profile is not None and _hashes(order_sha256)
                 and set(guards) <= {'requiredMods','pluginOrder','protectConfigs','originalSaves'}
                 and guards.get('protectConfigs') is True, 'invalid readiness scope')
        lease.update(guards=deepcopy(guards), orderSha256=order_sha256)
        options.update(guards)
    if copied_profile_mods is not None:
        from .copied_profile import validate
        _require(original_profile is not None and runtime == 'se'
                 and caps.get('environmentSourceOrder') == 'profile-order/1'
                 and caps.get('environmentCopiedProfileMods') == 'se-reduction/1',
                 'profile reduction unavailable')
        source = lease['sourceProfile']
        options['copiedProfileMods'] = validate(copied_profile_mods)
    if readiness is None:
        row = _read(cfg, lease, token, transport.request, source=source)
    _require(row['profile'] == lease.get('originalProfile', lease['profile']), 'initial profile changed')
    _require((row.get('state') == 'idle' and row.get('leaseId') is None)
             or (row.get('state') == 'restored' and row.get('ready') is True),
             _unavailable(row) if row.get('state') == 'blocked' else 'deployment unavailable')
    if source is not None:
        order = row.get('sourceOrder')
        _require(isinstance(order, dict) and order.get('profile') == source
                 and _hashes(order.get('orderSha256')) and _names(order.get('primaryPlugins'))
                 and (order_sha256 is None or order_sha256 == order['orderSha256']),
                 'source order missing or changed')
        options['orderSha256'] = order['orderSha256']
        lease.update(copiedProfileMods=options['copiedProfileMods'], orderSha256=order['orderSha256'],
                     primaryPlugins=order['primaryPlugins'])
    state['environmentLease'] = lease
    _change(session, lease, token, 'prepare', 'prepared', row['profile'], options)


def _after_exit(cfg, lease, token, request, timeout):
    deadline = time.monotonic() + min(timeout, 30.)
    while True:
        remaining = deadline - time.monotonic()
        _require(remaining > 0, 'deployment return timed out')
        row = _read(cfg, lease, token, request, min(remaining, ENVIRONMENT_TIMEOUT))
        remaining = deadline - time.monotonic()
        _require(remaining > 0, 'deployment return timed out')
        if row.get('state') != 'restoring':
            return row
        _require(_bound(row, lease) and row['profile'] == lease['profile']
                 and row.get('reason') == 'deploymentReturnPending'
                 and row.get('ready') is False and row.get('recoveryRequired') is False,
                 'unconfirmed deployment return')
        time.sleep(min(.5, remaining))


def verify(state, token, request, timeout):
    lease = state.get('environmentLease')
    _require(lease and lease['state'] == 'prepared' and lease['profile'] == state['testProfileName'],
             'no prepared lease')
    row = _after_exit(state['configuration'], lease, token, request, timeout)
    _require(_matches(row, lease, 'prepared'), 'deployment changed before launch')
    return row


def restore(session):
    state = session.state
    lease = state['environmentLease']
    if lease['state'] == 'restored' or lease.get('refused'):
        return
    _require(not any(native.alive(p['identity']) for p in state['owned'] if p['role'] in ('game', 'loader')),
             'game or loader still active')
    cfg = state['configuration']
    token = Path(cfg['bridge_token']).read_text().strip()
    _require(token, 'missing token')
    if lease.get('ownedSaves') and lease.get('launchOperationId'):
        from .bridge_run import checkpoint_after_exit
        checkpoint_after_exit(session, token)
    row = _after_exit(cfg, lease, token, transport.request, 30.)
    if _matches(row, lease, 'restored'):
        readiness_checks.remember(session.state, lease, row.get('evidence'), False)
        if 'ownedSaves' in lease:
            saves.confirm(session)
            lease['clientReceiptAccepted'] = bool(lease['pairs'])
        lease['state'] = 'restored'
        session.save()
        return
    partial = (_bound(row, lease) and row.get('state') == 'blocked'
               and row.get('ready') is False and row.get('recoveryRequired') is True)
    _require(partial or _matches(row, lease, 'prepared'), 'cannot confirm deployment ownership for recovery')
    options = {}
    if lease.get('pairs'):
        _require(_matches(row, lease, 'prepared'), 'missing verified source for client save receipt')
        options['saveReceipt'] = saves.collect(session)
        _require(options['saveReceipt'], 'missing client save receipt')
    _change(session, lease, token, 'restore', 'restored', row['profile'], options)


class IncompleteSnapshot(Blocked):
    """An identified save snapshot is not yet stable."""


def save_candidates(session, token, launch_operation_id, *, after_exit=False):
    """Return only a complete snapshot. The caller must associate candidates with game events."""
    state = session.state
    lease = state['environmentLease']
    _require('ownedSaves' in lease and lease['state'] == 'prepared' and lease['runId'] == state['id']
             and isinstance(launch_operation_id, str) and launch_operation_id, 'invalid save launch')
    row = _read(state['configuration'], lease, token, transport.request, launch=launch_operation_id)
    phases = ('awaitingCheckpoint',) if after_exit else ('running','restoring','awaitingCheckpoint')
    _require(_bound(row, lease) and row['profile'] == lease['profile'] and row.get('state') in phases
             and row.get('ready') is False and row.get('recoveryRequired') is False,
             'save snapshot outside expected launch')
    data = saves.receipt(row.get('evidence'), lease, row['state'], observation=True)
    if data and data.get('launchOperationId') == launch_operation_id and data.get('complete') is False:
        raise IncompleteSnapshot('Save snapshot not stable')
    _require(data and data.get('launchOperationId') == launch_operation_id and data.get('complete') is True
             and saves.valid_pairs(data.get('candidates'), lease['runId']), 'incomplete or unrelated save snapshot')
    return deepcopy(data['candidates'])


def checkpoint(session, token, launch_operation_id, pairs):
    """Checkpoint only confirmed pairs. Reconcile uncertain delivery by GET alone."""
    state = session.state
    lease = state['environmentLease']
    cfg = state['configuration']
    _require('ownedSaves' in lease and lease['state'] == 'prepared' and state['id'] == lease['runId']
             and saves.valid_pairs(pairs, lease['runId']) and isinstance(launch_operation_id, str)
             and launch_operation_id, 'invalid checkpoint')
    options = dict(launchOperationId=launch_operation_id, pairs=deepcopy(pairs))
    pending = lease.get('pendingCheckpoint')
    expected = dict(lease, checkpointLaunchOperationId=launch_operation_id, pairs=options['pairs'])
    expected.pop('checkpointOperation', None)
    if pending is not None:
        _require(pending == options, 'different checkpoint pending')
    elif lease.get('checkpointLaunchOperationId') == launch_operation_id:
        _require(lease['pairs'] == pairs, 'checkpoint already committed with different pairs')
    else:
        observed = save_candidates(session, token, launch_operation_id, after_exit=True)
        _require(observed == pairs, 'game and Bridge save lists differ')
        lease['pendingCheckpoint'] = options
        session.save()
        try:
            _change(session, expected, token, 'checkpoint', 'prepared', lease['profile'], options)
        except OSError:
            pass
    row = _read(cfg, lease, token, transport.request)
    _require(_matches(row, expected, 'prepared'), 'checkpoint not confirmed')
    if lease.get('checkpointLaunchOperationId') != launch_operation_id:
        lease.setdefault('checkpoints', []).append(dict(operationId=lease['checkpointOperation'], **options))
    lease.update(checkpointLaunchOperationId=launch_operation_id, pairs=options['pairs'])
    lease.pop('pendingCheckpoint', None)
    session.save()
