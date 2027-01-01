"""Translate managed scenario requirements to a single native Bridge lease."""
import time
from pathlib import PureWindowsPath

from . import bridge_environment as env, capture_artifact, launch_vfs, save_mapping, transport
from .session_guard import Blocked


def _resources(cfg, bridge, profile, token):
    calibration = cfg.get('vr_virtual_calibration')
    staged = cfg.get('staged_plugins', [])
    if not calibration and not staged:
        return None, None
    row = transport.request(cfg['bridge_port'], 'environment?resources=1', token=token, timeout=15)
    inventory = row.get('resources', {})
    if (row.get('profile') != profile or row.get('instanceId') != bridge['instanceId']
            or row.get('serverBootId') != bridge['serverBootId']
            or inventory.get('schema') != 'mo2-environment-resources/1'):
        raise Blocked('Unexpected Bridge resource registry identity')
    if (inventory.get('state') == 'absent' and not calibration and len(staged) == 1
            and staged[0]['destination'] == env.DEV_CONFIG):
        # No staging authority. Bridge must verify the existing provider instead.
        return None, None
    if inventory.get('state') != 'loaded':
        raise Blocked('Bridge resource registry unavailable for selected profile')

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
    calibration, staged = _resources(cfg, bridge, original, token)
    hashes = state['preflight'].get('profileHashes')
    if hashes and not env._hashes(hashes):
        raise Blocked('Bridge requires the complete three-file profile order')
    pins = launch_vfs.configured_plan(cfg)
    for item in cfg.get('staged_plugins', []):
        if item['destination'] == env.DEV_CONFIG and not any(
                pin['path'].casefold() == env.DEV_CONFIG.casefold() for pin in pins):
            pins.append(dict(path=env.DEV_CONFIG, sha256=item['sha256'],
                             real=str(PureWindowsPath(cfg['overwrite']) / env.DEV_CONFIG)))
    env.prepare(session, bridge, manager, token, original_profile=original,
                vfs_pins=pins, order_sha256=hashes or None,
                copied_profile_mods=cfg.get('copied_profile_mods'), vr_calibration=calibration,
                staged_plugins=staged, owned_saves=owned, save_fixture=fixture,
                screenshots={'mode':'native'} if capture_artifact.requested(scenario) else None,
                activation_hand_startup_fixture=scenario.get('activationHandStartupFixture', False))
    lease = state['environmentLease']
    if 'screenshots' in lease:
        state['nativeScreenshotIndex'] = lease['screenshots']['initialIndex']
    if 'handReceipt' in lease:
        state['activationHandStartupFixture'] = lease['handReceipt']
    if fixture:
        state['fixture'] = scenario['fixture']
    if 'saveDirectory' in lease:
        state['ownedSaveDirectory'] = lease['saveDirectory']
    if owned:
        state['ownedSaveMappingProbe'] = dict(lease['mapping'], kind=save_mapping.VR_NONCE_MODE)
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
    expected = []
    for record in state.get('ownedSaves', {}).values():
        if record.get('completed') is not True:
            raise Blocked('Unconfirmed in-game save; preserve the Bridge lease')
        pair = {'saveStem':record['stem']}
        for ext in ('ess','skse'):
            file = record['files'][ext]
            pair.update({ext+'Bytes':file['bytes'], ext+'Sha256':file['sha256']})
        expected.append(pair)
    while True:
        try:
            observed = env.save_candidates(session, token, launch, after_exit=True)
            break
        except env.IncompleteSnapshot:
            if time.monotonic() >= deadline:
                raise Blocked('Save pairs did not stabilize before checkpoint')
            time.sleep(.25)
    if sorted(observed, key=lambda r:r['saveStem']) != sorted(expected, key=lambda r:r['saveStem']):
        raise Blocked('Bridge save set differs from completed game events')
    env.checkpoint(session, token, launch, observed)
