"""Validate save receipts and collect verified results after Bridge returns the profile."""
from hashlib import sha256
from pathlib import Path, PureWindowsPath
import re
import time

from .semantic_companion import json_equal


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


def completed_pairs(state):
    """Only completed game events can authorize a Bridge checkpoint."""
    result = []
    for record in state.get('ownedSaves', {}).values():
        if record.get('completed') is not True or record.get('ownedByAttempt') is not True:
            raise ValueError('Unconfirmed in-game save. Preserve the Bridge lease.')
        pair = {'saveStem': record['stem']}
        for ext in ('ess', 'skse'):
            file = record['files'][ext]
            pair.update({ext + 'Bytes': file['bytes'], ext + 'Sha256': file['sha256']})
        result.append(pair)
    if not valid_pairs(result, state['id']):
        raise ValueError('Invalid completed save set')
    return sorted(result, key=lambda row: row['saveStem'])


def _archive_receipt(state):
    lease = state['environmentLease']
    pairs = completed_pairs(state)
    if (not pairs or not lease.get('ownedSaves') or lease.get('state') != 'restored'
            or not re.fullmatch('[0-9a-f]{32}', lease['leaseId']) or lease.get('runId') != state['id']
            or not lease.get('launchOperationId') or lease.get('pendingCheckpoint') is not None
            or lease.get('checkpointLaunchOperationId') != lease['launchOperationId']
            or not valid_pairs(lease.get('pairs'), state['id'])
            or not json_equal(sorted(lease['pairs'], key=lambda p: p['saveStem']), pairs)
            or lease.get('archiveVerified') is not True):
        raise ValueError('Missing confirmed final Bridge save archive')
    return dict(leaseId=lease['leaseId'], checkpointLaunchOperationId=lease['launchOperationId'],
                directory='bridge-saves', pairs=pairs)


def collect(session):
    """Keep a portable copy, never move or remove the server's originals."""
    from . import owned_saves, save_custody
    from tempfile import TemporaryDirectory
    from shutil import copyfileobj
    import os

    state = session.state
    lease = state.get('environmentLease', {})
    if not lease.get('ownedSaves') or not (state.get('ownedSaves') or lease.get('pairs')):
        return
    proof = _archive_receipt(state)
    source = Path(state['configuration']['mo2']) / 'plugins/data/MO2ApIBridge/environment-results' / lease['leaseId']
    deadline = time.monotonic() + 60
    if (not source.is_absolute() or source != Path(lease['archiveDirectory'])
            or save_custody._root_info(source, deadline) is None
            or save_custody._root_info(session.dir, deadline) is None):
        raise ValueError('Bridge archive is unavailable or outside this lease')
    destination = session.dir / proof['directory']
    if not os.path.lexists(destination):
        with TemporaryDirectory(dir=session.dir) as tmp:
            stage = Path(tmp) / 'pairs'
            stage.mkdir()
            for pair in proof['pairs']:
                for ext in ('ess', 'skse'):
                    name = pair['saveStem'] + '.' + ext
                    with owned_saves._open_save(source / name, share_read=True) as stream:
                        if os.fstat(stream.fileno()).st_size != pair[ext + 'Bytes']:
                            raise ValueError('Bridge archive size changed')
                        with (stage / name).open('xb') as output:
                            copyfileobj(stream, output, 1024 * 1024)
                if not _matches_files(stage, pair):
                    raise ValueError('Bridge archive bytes differ from the confirmed save pair')
            stage.rename(destination)
    if (save_custody._root_info(destination, deadline) is None
            or len(list(destination.iterdir())) != 2 * len(proof['pairs'])
            or not all(_matches_files(destination, p) for p in proof['pairs'])):
        raise ValueError('Incomplete or changed local save evidence')
    state['bridgeSaveArchive'] = proof
    session.save()


def _matches_files(folder, pair):
    from .owned_saves import archived_pair
    files = archived_pair(folder, pair['saveStem'])
    return all(files[ext] == dict(sha256=pair[ext + 'Sha256'], bytes=pair[ext + 'Bytes'])
               for ext in ('ess', 'skse'))


def archive_path(directory, state):
    """Serialized absolute paths are provenance only. Read below the run directory."""
    if state.get('configuration', {}).get('bridge_environment'):
        proof = _archive_receipt(state)
        if not json_equal(state.get('bridgeSaveArchive'), proof):
            raise ValueError('Bridge checkpoint differs from the saved archive inventory')
        return directory / proof['directory']
    if PureWindowsPath(state.get('profileArchive', '')).name != 'test-profile':
        raise ValueError('Owned test profile was not archived')
    return directory / 'test-profile' / 'saves'
