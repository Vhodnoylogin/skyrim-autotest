"""Translate managed scenario requirements to a single native Bridge lease."""
import time
from pathlib import PureWindowsPath

from . import bridge_environment as env, bridge_readiness, capture_artifact, save_mapping, transport
from .session_guard import Blocked


def _resources(cfg, bridge, profile, token, row=None):
    calibration = cfg.get('vr_virtual_calibration')
    staged = cfg.get('staged_plugins', [])
    if not calibration and not staged:
        return None, None
    if row is None:
        row = transport.request(cfg['bridge_port'], 'environment?resources=1', token=token, timeout=15)
    inventory = row.get('resources', {})
    if (row.get('profile') != profile or row.get('instanceId') != bridge['instanceId']
            or row.get('serverBootId') != bridge['serverBootId']
            or inventory.get('schema') != 'mo2-environment-resources/1'):
        raise Blocked('Unexpected Bridge resource registry identity')
    if inventory.get('state') != 'loaded':
        raise Blocked('Register prepared-devbench-config.json and requested resources in Bridge environment-resources.json before launch')

    def select(kind, spec):
        matches = [r for r in inventory['entries'] if r['kind'] == kind and r['sha256'] == spec['sha256']
                   and r.get('destination') == spec.get('destination')
                   and ('resourceId' not in spec or r['resourceId'] == spec['resourceId'])]
        if len(matches) != 1:
            raise Blocked('Expected one registered Bridge resource for ' + kind)
        return matches[0]['resourceId']

    vr = dict(resourceId=select('vrCalibration', calibration), sourceSha256=calibration['sha256']) if calibration else None
    plugins = [dict(resourceId=select('stagedPlugin', p), sha256=p['sha256'], destination=p['destination'])
               for p in staged]
    return vr, plugins or None


def prepare(session, bridge, manager, token, original):
    state = session.state
    cfg, scenario = state['configuration'], state['scenario']
    if not isinstance(original, str) or not original:
        raise Blocked('Missing original Bridge profile')
    guards, row, pins = bridge_readiness.source(state, bridge, manager, original, token)
    fixture = scenario.get('fixture')
    owned = None
    if fixture:
        if cfg.get('fixture_dir'):
            raise Blocked('Native Bridge fixtures must come from the source profile saves directory')
        fixture = {k: fixture[k] for k in ('saveStem', 'essSha256', 'skseSha256')}
    elif cfg.get('allow_owned_save_load'):
        owned = (cfg.get('vr_save_mapping') if cfg['game_edition'] == 'vr' else
                 dict(mode='devbench-files', devbenchSha256=save_mapping._se_pin(state)['devbench.dll']))
        if not owned or owned.get('mode') != 'devbench-files':
            raise Blocked('Native Bridge owned saves require devbench-files')
        if owned['devbenchSha256'] != state['preflight']['sourceDevBench']['sha256']:
            raise Blocked('Owned-save provider differs from Bridge source DevBench')
    resources = cfg
    if 'registeredDevBenchConfig' in state['preflight']:
        resources = dict(cfg, staged_plugins=[*cfg.get('staged_plugins', ()), state['preflight']['registeredDevBenchConfig']])
    calibration, staged = _resources(resources, bridge, original, token, row)
    env.prepare(session, bridge, manager, token, original_profile=original,
                vfs_pins=pins, order_sha256=state['preflight']['profileHashes'], readiness=(guards, row),
                copied_profile_mods=cfg.get('copied_profile_mods'), vr_calibration=calibration,
                staged_plugins=staged, owned_saves=owned, save_fixture=fixture,
                screenshots={'mode':'native'} if capture_artifact.requested(scenario) else None,
                activation_hand_startup_fixture=scenario.get('activationHandStartupFixture', False))
    lease = state['environmentLease']
    state['profileOrderInputs']['verifiedCopyBeforePreparation'] = str(
        PureWindowsPath(cfg['profiles']) / lease['profile'])
    if 'screenshots' in lease:
        state['nativeScreenshotIndex'] = lease['screenshots']['initialIndex']
    if 'handReceipt' in lease:
        state['activationHandStartupFixture'] = lease['handReceipt']
    if fixture:
        state['fixture'] = scenario['fixture']
    if 'saveDirectory' in lease:
        state['ownedSaveDirectory'] = lease['saveDirectory']
    if owned:
        state['ownedSaveMappingProbe'] = dict(lease['mapping'], kind=save_mapping.BRIDGE_NONCE_MODE)
    session.save()


def checkpoint_after_exit(session, token, timeout=30):
    state = session.state
    lease = state.get('environmentLease', {})
    if 'ownedSaves' not in lease or lease.get('refused') or lease['state'] == 'restored':
        return
    launch = lease.get('launchOperationId')
    if not launch or lease.get('checkpointLaunchOperationId') == launch:
        return
    if lease.get('pendingCheckpoint'):
        env.checkpoint(session, token, launch, lease['pendingCheckpoint']['pairs'])
        return
    deadline = time.monotonic() + min(30, timeout)
    row = env._after_exit(state['configuration'], lease, token, transport.request, timeout)
    if not env._bound(row, lease) or row.get('state') != 'awaitingCheckpoint':
        raise Blocked('Bridge has not confirmed exit for owned saves')
    while True:
        try:
            observed = env.save_candidates(session, token, launch, after_exit=True)
            break
        except env.IncompleteSnapshot:
            if time.monotonic() >= deadline:
                raise Blocked('Save pairs did not stabilize before checkpoint')
            time.sleep(.25)
    try:
        expected = env.saves.return_pairs(state, observed)
    except ValueError as error:
        raise Blocked(str(error)) from error
    if sorted(observed, key=lambda r:r['saveStem']) != expected:
        raise Blocked('Bridge save set differs from completed game events')
    env.checkpoint(session, token, launch, observed)
