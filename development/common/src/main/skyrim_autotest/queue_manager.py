"""Check one portable MO2 and, after acquisition, select only the requested profile."""

from contextlib import closing
import ctypes
import http.client
import json
from pathlib import Path
import socket
import struct

from . import bridge_status, launch_target, mo2_downloads, native


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _peer(sock, pid):
    """Bind this connected loopback socket to the exact server PID before sending X-Token."""
    local, remote = sock.getsockname(), sock.getpeername()
    require(local[0] == remote[0] == '127.0.0.1', 'Bridge endpoint must be local')
    table = ctypes.WinDLL('iphlpapi').GetExtendedTcpTable
    size = ctypes.c_uint32()
    for _ in range(3):
        require(size.value <= 16 * 1024 * 1024, 'TCP owner inventory too large')
        raw = ctypes.create_string_buffer(size.value) if size.value else None
        # AF_INET, TCP_TABLE_OWNER_PID_CONNECTIONS
        error = table(raw, ctypes.byref(size), False, socket.AF_INET, 4, 0)
        if error == 122:  # ERROR_INSUFFICIENT_BUFFER
            continue
        require(not error and raw and 4 <= size.value <= len(raw), 'Cannot verify local Bridge endpoint')
        count, = struct.unpack_from('<I', raw)
        require(count <= (size.value - 4) // 24, 'Truncated TCP owner inventory')
        addresses = (socket.inet_aton(remote[0]), socket.htons(remote[1]),
                     socket.inet_aton(local[0]), socket.htons(local[1]))
        owners = [row[-1] for row in struct.iter_unpack('<I4sI4sII', raw[4:4+count*24])
                  if row[0] == 5 and row[1:5] == addresses]  # MIB_TCP_STATE_ESTAB
        require(owners == [pid], 'Bridge connection does not belong to this MO2')
        return
    raise ValueError('TCP owner inventory changed repeatedly')


def _call(config, ident, route, body=None):
    """Bounded local requests only, without proxies, redirects or response text in errors."""
    port = config['bridge_port']
    require(type(port) is int and 0 < port < 65536, 'Invalid Bridge port')
    with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=3 if body is None else 40)) as conn:
        conn.connect()
        _peer(conn.sock, ident['pid'])
        require(native.alive(ident), 'MO2 changed during the Bridge connection')
        token = Path(config['bridge_token']).read_text(encoding='utf-8-sig').strip()
        require(token and token.isascii() and token.isprintable(), 'Invalid local Bridge credential')
        try:
            conn.request('GET' if body is None else 'POST', '/' + route,
                         body=None if body is None else json.dumps(body).encode('ascii'),
                         headers={'X-Token': token, 'Content-Type': 'application/json'})
            with conn.getresponse() as response:
                require(response.status == 200, 'Bridge refused ' + route)
                raw = response.read(1024 * 1024 + 1)
            require(len(raw) <= 1024 * 1024, 'Bridge observation too large')
            data = json.loads(raw)
        except (http.client.HTTPException, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError('Incomplete Bridge observation') from exc
        require(type(data) is dict, 'Invalid Bridge observation')
        return data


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
