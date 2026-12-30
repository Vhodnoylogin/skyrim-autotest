"""Adjacent-ticket handoff. Observations never transfer process termination rights."""

import json
import os
from pathlib import Path
import time

from . import launch_target, native, queue_manager
from .process_names import GAME_NAMES, IMAGES, VR_ACTIVE_NAMES
from .local_endpoint import require


ACTIVE = GAME_NAMES | VR_ACTIVE_NAMES | {'modorganizer.exe', 'bridgeprobe.exe'}
CORE = {'vrmonitor.exe', 'vrserver.exe', 'vrcompositor.exe'}


def ticks():
    return time.time_ns() // 100 + 116444736000000000


def inventory():
    rows = native.processes()
    require(any(row['pid'] == 4 for row in rows),
            'Incomplete Windows process view. Use a host terminal for an external reservation.')
    return [p for p in rows if p['name'].casefold() in ACTIVE]


def labels(rows):
    return [f"{p['name']} ({p['pid']})" for p in rows]


def running():
    """A viewer can report an unbound live process. It cannot grant a turn."""
    if os.name != 'nt':
        return None
    try:
        rows = inventory()
        games, managers, vr = [], [], []
        for row in rows:
            name = row['name'].casefold()
            if name in VR_ACTIVE_NAMES:
                vr.append(name)
            if name in GAME_NAMES or name == 'modorganizer.exe':
                ident = native.identity(row['pid'])
                require(ident and native.alive(ident), 'Process changed')
                path = Path(ident['path'])
                if name == 'modorganizer.exe':
                    managers.append(dict(pid=ident['pid'], mo2=str(path.parent)))
                elif name.startswith('skyrim'):
                    games.append(dict(pid=ident['pid'], game=str(path), gameVersion=launch_target.game_version(path)))
        return dict(complete=True, games=games, managers=managers, steamVR=sorted(vr))
    except (OSError, RuntimeError, ValueError):
        return dict(complete=False)


def _registered():
    registration = Path(os.environ['LOCALAPPDATA']) / 'openvr/openvrpaths.vrpath'
    with registration.open('rb') as handle:
        raw = handle.read(1024 * 1024 + 1)
    require(len(raw) <= 1024 * 1024, 'Unexpected OpenVR registration size')
    paths = json.loads(raw.decode('utf-8-sig'))
    roots = paths.get('runtime') if type(paths) is dict else None
    require(type(roots) is list and roots and type(roots[0]) is str and Path(roots[0]).is_absolute(),
            'Registered SteamVR runtime is unavailable')
    return Path(roots[0]).resolve(strict=True)


def _identity(row):
    ident = native.identity(row['pid'])
    require(ident and ident.get('birth') and ident['pid'] == row['pid'] and native.alive(ident)
            and Path(ident['path']).name.casefold() == row['name'].casefold(), 'Process identity unavailable')
    return ident


def _steam(rows, mode):
    root = _registered()
    producers = {}
    for row in rows:
        name = row['name'].casefold()
        require(name in CORE or IMAGES[name][1] == 'helper', 'SteamVR is starting or changing rooms')
        ident = _identity(row)
        require(Path(ident['path']) == root / IMAGES[name][0], 'Different SteamVR runtime')
        if name in CORE:
            require(name not in producers, 'Duplicate SteamVR process')
            producers[name] = ident
    require(producers.keys() == CORE, 'Incomplete SteamVR session')
    files = [Path(path) for path in native.modules(producers['vrserver.exe'])]
    drivers = sorted({str(p) for p in files if p.match('driver_*.dll')})
    require(drivers, 'No observable SteamVR driver')
    null = [p for p in drivers if Path(p).name.casefold() == 'driver_null.dll']
    if mode == 'virtual':
        require(len(null) == 1 and Path(null[0]) == root / 'drivers/null/bin/win64/driver_null.dll',
                'The requested virtual driver is not running')
    else:
        require(mode == 'hardware' and not null, 'Cannot pass a virtual driver to a physical headset')
    return dict(processes=producers, drivers=drivers, mode=mode)


def _compare(current, previous, granted, *, acquiring):
    """No new arrivals at acceptance. At release only a fresh or inherited identity qualifies."""
    if previous:
        fields = ('identity', 'serverBootId', 'instanceId') if 'identity' in current else ('processes', 'drivers', 'mode')
        require(all(current[k] == previous[k] for k in fields), 'Handoff process or session changed')
        require(not acquiring or current == previous, 'MO2 profile changed during handoff')
    else:
        identities = [current['identity']] if 'identity' in current else current['processes'].values()
        require(not acquiring and granted and all(ident['birth'] >= granted for ident in identities),
                'Process predates this reservation or lacks a handoff')


def capture(row, busy, incoming, granted=None, *, owner_vr=False):
    """Check the whole busy set twice. A cold host never needs an exception."""
    if not busy:
        return {}
    target = row.get('target')
    require(target, 'No reusable launch target')
    acquiring = granted is None
    allow = incoming if acquiring else row.get('handoff') or {}
    live = inventory()
    require(sorted(labels(live)) == sorted(busy), 'Stand changed before handoff')
    vr = [r for r in live if r['name'].casefold() in VR_ACTIVE_NAMES]
    managers = [r for r in live if r['name'].casefold() == 'modorganizer.exe']
    require(len(managers) <= 1 and len(vr) + len(managers) == len(live),
            'Game, loader, probe or second MO2 is still active')
    require(not managers or allow.get('mo2'), 'No compatible MO2 handoff')
    require(not vr or allow.get('steamVR') or owner_vr, 'No compatible SteamVR handoff')
    require(launch_target.game_version(Path(target['game'])) == target['gameVersion'] and target['gameVersion'],
            'Game version changed before handoff')
    receipt = {}
    if vr:
        observed = _steam(vr, target['vrMode'])
        if not owner_vr or incoming.get('steamVR'):
            _compare(observed, incoming.get('steamVR'), granted, acquiring=acquiring)
        receipt['steamVR'] = observed
    if managers:
        observed = queue_manager.inspect(target, _identity(managers[0]))
        _compare(observed, incoming.get('mo2'), granted, acquiring=acquiring)
        receipt['mo2'] = observed
    require(sorted(labels(inventory())) == sorted(busy), 'Stand changed while checking handoff')
    if vr:
        require(_steam(vr, target['vrMode']) == receipt['steamVR'], 'SteamVR changed during handoff')
    return receipt


def accept(row, observed):
    """Switch profiles only after the exclusive grant is durably recorded."""
    if 'mo2' in observed:
        updated = queue_manager.select(row['target'], observed['mo2'])
        observed = dict(observed, mo2=updated)
    return observed
