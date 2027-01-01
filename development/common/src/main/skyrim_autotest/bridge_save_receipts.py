"""Validate Bridge save receipts without opening profile or save files."""
from hashlib import sha256
from pathlib import PureWindowsPath
import re


def digest(value):
    return isinstance(value, str) and bool(re.fullmatch('[0-9a-f]{64}', value))


def valid_pairs(pairs, run_id):
    if not isinstance(pairs, list) or len(pairs) > 8:
        return False
    prefix = 'Autotest_' + run_id.replace('-', '_') + '_'
    seen = set()
    for pair in pairs:
        if not isinstance(pair, dict) or set(pair) != {'saveStem','essSha256','skseSha256','essBytes','skseBytes'}:
            return False
        stem = pair['saveStem']
        if (not isinstance(stem, str) or not stem.startswith(prefix) or not stem[len(prefix):]
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', stem) or stem.casefold() in seen):
            return False
        seen.add(stem.casefold())
        for ext in ('ess', 'skse'):
            size = pair[ext + 'Bytes']
            if type(size) is not int or not 0 < size <= 256 * 1024**2 or not digest(pair[ext + 'Sha256']):
                return False
    return True


def receipt(evidence, lease, state):
    profile = evidence.get('profile') if isinstance(evidence, dict) else None
    data = profile.get('ownedSaves') if isinstance(profile, dict) else None
    if not isinstance(data, dict):
        return None
    probe = data.get('mapping')
    if (not isinstance(probe, dict) or probe.get('preparedBeforeLaunch') is not True
            or data.get('probeVerified') is not True
            or any(not isinstance(probe.get(k), str) or not re.fullmatch('[0-9a-f]{32}', probe[k])
                   for k in ('nonce','marker'))
            or probe.get('sha256') != sha256(probe['nonce'].encode('ascii')).hexdigest()
            or ('mapping' in lease and probe != lease['mapping'])
            or any(data.get(k) != v for k,v in lease['ownedSaves'].items())
            or not isinstance(data.get('localDirectory'), str)
            or PureWindowsPath(data['localDirectory']) != PureWindowsPath(lease['saveDirectory'])
            or 'checkpointLaunchOperationId' not in data
            or data['checkpointLaunchOperationId'] != lease.get('checkpointLaunchOperationId')
            or not valid_pairs(data.get('pairs'), lease['runId']) or data['pairs'] != lease['pairs']):
        return None
    if state == 'restored':
        directory = data.get('archiveDirectory')
        if data.get('archiveVerified') is not True or 'archiveDirectory' not in data:
            return None
        if data['pairs']:
            if not isinstance(directory, str) or not PureWindowsPath(directory).is_absolute():
                return None
        elif directory is not None:
            return None
    return data
