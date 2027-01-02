"""Collect owned game results before Bridge releases the temporary profile."""
from hashlib import sha256
from pathlib import Path, PureWindowsPath
import re
import time

from .semantic_companion import json_equal

CONTRACT = 'client-save-pairs/2'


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


def receipt(evidence, lease, state, *, observation=False):
    profile = evidence.get('profile') if isinstance(evidence, dict) else None
    data = profile.get('ownedSaves') if isinstance(profile, dict) else None
    if not isinstance(data, dict):
        return None
    probe = data.get('mapping')
    # During the two reads a writer may still hold the co-save. The server
    # explicitly withholds probe verification in that transient response.
    incomplete = (observation and data.get('complete') is False and data.get('candidates') == []
                  and data.get('reason') == 'incompleteSaveObservation' and data.get('probeVerified') is False)
    if (not isinstance(probe, dict) or probe.get('preparedBeforeLaunch') is not True
            or (data.get('probeVerified') is not True and not incomplete)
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
    if state == 'restored' and data.get('clientReceiptAccepted') is not bool(lease['pairs']):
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


def return_pairs(state, observed):
    """Salvage one acknowledged save on failed-run recovery, never as a successful test."""
    records = state.get('ownedSaves', {})
    unfinished = [key for key, record in records.items() if record.get('completed') is not True]
    if not unfinished:
        return completed_pairs(state)
    if (not state.get('manualRecovery') or state.get('result') != 'failed' or len(unfinished) != 1
            or not valid_pairs(observed, state['id'])):
        raise ValueError('Unconfirmed in-game save. Preserve the Bridge lease.')
    tag, = unfinished
    record = records[tag]
    stem = 'Autotest_' + state['id'].replace('-', '_') + '_' + tag.replace('-', '_')
    request = dict(action='save', name=stem)
    lease = state['environmentLease']
    launch = (state.get('gameRestartHistory') or [state])[-1]['launchLineage']
    game = launch['certificate']['finalNative']['game']
    if (not game or not lease.get('launchOperationId')
            or launch['operation']['operationId'] != lease['launchOperationId']
            or not json_equal(record.get('sourceGame'), game) or not json_equal(state.get('game'), game)
            or record.get('completed') is not False or record.get('ownedByAttempt') is not True
            or record.get('requestedStem') != stem or not json_equal(record.get('saveRequest'), request)
            or not json_equal(record.get('saveAcknowledgement'), dict(request, queued=True))):
        raise ValueError('Cannot associate an interrupted save with the certified launch and acknowledgement')
    verified = completed_pairs(dict(state, ownedSaves={k:v for k,v in records.items() if k != tag}))
    match = [p for p in observed if p['saveStem'] == stem]
    if len(match) != 1:
        raise ValueError('Recovery requires the exact acknowledged pair')
    return sorted(verified + match, key=lambda row:row['saveStem'])


def _archive_receipt(state, *, prepared=False):
    lease = state['environmentLease']
    pairs = return_pairs(state, lease['pairs']) if prepared else completed_pairs(state)
    if (not pairs or not lease.get('ownedSaves') or lease.get('state') != ('prepared' if prepared else 'restored')
            or not re.fullmatch('[0-9a-f]{32}', lease['leaseId']) or lease.get('runId') != state['id']
            or not lease.get('launchOperationId') or lease.get('pendingCheckpoint') is not None
            or lease.get('checkpointLaunchOperationId') != lease['launchOperationId']
            or not valid_pairs(lease.get('pairs'), state['id'])
            or not json_equal(sorted(lease['pairs'], key=lambda p: p['saveStem']), pairs)
            or not prepared and lease.get('clientReceiptAccepted') is not True):
        raise ValueError('Missing confirmed final Bridge save archive')
    interrupted = any(r.get('completed') is not True for r in state.get('ownedSaves', {}).values())
    return dict(leaseId=lease['leaseId'], checkpointLaunchOperationId=lease['launchOperationId'],
                directory='recovered-saves' if interrupted else 'saves', pairs=pairs)


def collect(session):
    """Persist a verified portable copy before authorizing profile removal."""
    from . import owned_saves, save_custody
    from tempfile import TemporaryDirectory
    from shutil import copyfileobj
    import os

    state = session.state
    lease = state.get('environmentLease', {})
    if not lease.get('ownedSaves') or not (state.get('ownedSaves') or lease.get('pairs')):
        return
    proof = _archive_receipt(state, prepared=True)
    source = Path(state['configuration']['profiles']) / ('Autotest-' + state['id']) / 'saves'
    deadline = time.monotonic() + 60
    if (not source.is_absolute() or source != Path(lease['saveDirectory'])
            or source.resolve() != source or session.dir.resolve() != session.dir
            or session.dir.is_relative_to(Path(state['configuration']['mo2']))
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
                            output.flush()
                            os.fsync(output.fileno())
                if not _matches_files(stage, pair):
                    raise ValueError('Bridge archive bytes differ from the confirmed save pair')
            stage.rename(destination)
    _check_copy(destination, proof, deadline)
    state['bridgeRecoveredSaves' if proof['directory'] == 'recovered-saves' else 'bridgeSaveArchive'] = proof
    session.save()
    return dict(checkpointLaunchOperationId=lease['checkpointLaunchOperationId'], pairs=lease['pairs'])


def _check_copy(destination, proof, deadline):
    from . import save_custody
    if (save_custody._root_info(destination, deadline) is None
            or len(list(destination.iterdir())) != 2 * len(proof['pairs'])
            or not all(_matches_files(destination, p) for p in proof['pairs'])):
        raise ValueError('Incomplete or changed local save evidence')


def confirm(session):
    """Also check the retained copy after an uncertain restore response."""
    lease = session.state['environmentLease']
    if not lease.get('pairs'):
        return
    proof = _archive_receipt(session.state, prepared=True)
    key = 'bridgeRecoveredSaves' if proof['directory'] == 'recovered-saves' else 'bridgeSaveArchive'
    if not json_equal(proof, session.state.get(key)):
        raise ValueError('No verified client copy for this restore')
    _check_copy(session.dir / proof['directory'], proof, time.monotonic() + 60)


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


def verify_checkpoints(state, result):
    """Require a matching checkpoint for every distinct managed game launch."""
    lease = state['environmentLease']
    report = result['bridgeEnvironment']
    proof = _archive_receipt(state)
    launches = [state['launchLineage'], *(r['launchLineage'] for r in state.get('gameRestartHistory', []))]
    history = lease.get('checkpoints')
    if (not json_equal(proof, state.get('bridgeSaveArchive')) or not json_equal(proof, result.get('bridgeSaveArchive'))
            or not isinstance(history, list) or len(history) != len(launches)
            or not all(json_equal(lease[k], report.get(k)) for k in
                       ('leaseId','state','clientReceiptAccepted','checkpointLaunchOperationId'))):
        raise ValueError('Bridge save history differs from the confirmed launch count or final receipt')
    events = {row['stem']:row for row in state['ownedSaves'].values()}
    seen = set()
    expected = []
    for launch, checkpoint in zip(launches, history, strict=True):
        game = launch['certificate']['finalNative']['game']
        operation = launch['operation']['operationId']
        expected.extend(pair for pair in proof['pairs'] if json_equal(events[pair['saveStem']]['sourceGame'], game))
        pairs = checkpoint.get('pairs')
        if (operation in seen or checkpoint.get('launchOperationId') != operation
                or not valid_pairs(pairs, state['id'])
                or not json_equal(sorted(pairs, key=lambda p:p['saveStem']), sorted(expected, key=lambda p:p['saveStem']))):
            raise ValueError('Bridge checkpoint differs from saves completed by the admitted processes')
        seen.add(operation)
    if history[-1]['launchOperationId'] != lease['launchOperationId'] or not json_equal(history[-1]['pairs'], lease['pairs']):
        raise ValueError('Client copy does not match the last checkpoint')
