"""Check one portable MO2 and, after acquisition, select only the requested profile."""

from pathlib import Path

from . import bridge_status, launch_target, local_endpoint, mo2_downloads, native
from .local_endpoint import require


def _call(config, ident, route, body=None):
    return local_endpoint.request(ident, config['bridge_port'], route, body,
                                  token_file=config['bridge_token'], timeout=3 if body is None else 40)


def selection(profile, previous, session):
    return dict(profile=profile, expectedProfile=previous, expectedInstance=session['instanceId'],
                expectedServerBootId=session['serverBootId'],
                iUnderstandTheRisk='yes-I-read-the-docs-and-accept-irreversible-changes')


def _idle(ident):
    row = mo2_downloads.snapshot(ident)
    require(row.get('closeBlocked') is False and row.get('state') == 'idle' and row.get('seq')
            and row.get('instanceId') and row.get('serverBootId'), 'MO2 transfers pending or unknown')
    return row


def _config(target, ident):
    root = Path(target['mo2'])
    require(Path(ident['path']) == root / 'ModOrganizer.exe' and native.alive(ident),
            'MO2 process is from a different installation')
    config, _ = launch_target.layout(root)
    require(Path(config['game']).resolve() == Path(target['game']).parent and
            all(Path(config[k]) == Path(target[k]) for k in ('profiles', 'mods')),
            'MO2 paths changed')
    return config


def inspect(target, ident):
    """Record a stable idle Bridge, not the credential used to query it."""
    config = _config(target, ident)
    def get(route):
        return _call(config, ident, route)
    before = _idle(ident)
    session = get(bridge_status.SESSION)
    caps = session.get('capabilities')
    require(type(caps) is dict and caps.get('guardedMO2Close') is True and
            type(caps.get('profiles')) is dict and caps['profiles'].get('profileSelect') == 'nativeQt' and
            session.get('mo2Pid') == ident['pid'] and session.get('mutation', True) is None and
            session.get('mo2ClosePending', False) is False and
            type(session.get('profilesPath')) is str and Path(session['profilesPath']) == Path(target['profiles']) and
            all(session.get(k) == before[k] for k in ('serverBootId', 'instanceId')),
            'Bridge identity changed, active or missing native profile selection')
    ping = bridge_status.ping(session, lambda: get('ping'))
    require(bridge_status.idle(ping) and ping.get('game') == Path(target['game']).stem
            and type(ping.get('modsPath')) is str and Path(ping['modsPath']) == Path(target['mods']),
            'MO2 game or idle check failed')
    profile = launch_target.profile_name(ping.get('profile'))
    procs = get('procs')
    require(procs.get('serverBootId') == session['serverBootId'] and procs.get('busy', True) is None
            and type(procs.get('running')) is int and procs['running'] == 0
            and procs.get('launchedByMO2') == [], 'MO2 has a pending launch or tool')
    research = caps.get('research', {})
    require(type(research) is dict, 'Unknown Research capability')
    if research.get('available'):
        job = get('research/status?select=summary')
        require(job.get('terminal') is True, 'Research is still active')
    after = _idle(ident)
    require(all(before[k] == after[k] for k in ('seq', 'serverBootId', 'instanceId')) and native.alive(ident),
            'MO2 changed during idle verification')
    return dict(identity=ident, instanceId=before['instanceId'], serverBootId=before['serverBootId'],
                profile=profile)


def select(target, receipt):
    """One guarded Bridge selection. Never repeat a POST after ambiguous delivery."""
    desired, previous = target['profile'], receipt['profile']
    if not desired or previous == desired:
        return receipt
    profile = Path(target['profiles']) / launch_target.profile_name(desired)
    require(profile.resolve() == profile and profile.is_dir(), 'New profile is missing or redirected')
    ident = receipt['identity']
    require(inspect(target, ident) == receipt, 'MO2 changed before profile selection')
    result = _call(_config(target, ident), ident, 'profiles/select', selection(desired, previous, receipt))
    require(result.get('applied') is True and result.get('before') == previous and result.get('current') == desired,
            'MO2 did not confirm the selected profile')
    observed = inspect(target, ident)
    require(observed == dict(receipt, profile=desired), 'MO2 changed after profile selection')
    return observed
