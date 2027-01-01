"""Verify original-save custody and the archived full-cycle checkpoint."""

import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
import time

from . import owned_saves, save_custody, save_protection
from .readiness_state import gameplay_ready
from .world_events import load_complete
from .semantic_companion import json_equal


_REQUIRED_ROOTS = {'source-profile', 'documents-saves', 'documents-mo2-alias'}
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_TAG = 'cycle-checkpoint'
_CELL = {'editorId': 'QASmoke', 'formId': '0x00032AE7'}


def _object(value, label, keys=None):
    if type(value) is not dict or (keys is not None and set(value) != keys):
        raise ValueError(f'Invalid {label} object')
    return value


def _absolute(value):
    if type(value) is str and not any(ord(c) < 32 for c in value):
        for path in (PureWindowsPath(value), PurePosixPath(value)):
            if path.is_absolute() and '..' not in path.parts:
                return path
    raise ValueError('Save evidence requires a recorded absolute path without traversal')


def _relative(value):
    if (type(value) is not str or not value or '\\' in value or ':' in value
            or any(part in ('', '.', '..') for part in value.split('/'))
            or any(ord(c) < 32 for c in value)):
        raise ValueError('Invalid relative entry in original save inventory')
    return value.casefold()


def _snapshot(snapshot):
    block = _object(snapshot, 'original save inventory', {'schemaVersion', 'roots'})
    if type(block['schemaVersion']) is not int or block['schemaVersion'] != save_custody.SCHEMA:
        raise ValueError('Unsupported original save inventory schema')
    roots = _object(block['roots'], 'original save roots')
    if not _REQUIRED_ROOTS <= roots.keys() <= (_REQUIRED_ROOTS | {'original-profile'}):
        raise ValueError('Original save inventory does not cover the required scope')
    paths, count, size = {}, 0, 0
    for label, root in roots.items():
        _object(root, 'original save root', {'path', 'state', 'files', 'directories'})
        paths[label] = _absolute(root['path'])
        files = _object(root['files'], 'original save files')
        directories = root['directories']
        if (type(directories) is not list or root['state'] not in ('absent', 'directory')
                or (root['state'] == 'absent' and (files or directories))):
            raise ValueError('Original save root state contradicts its inventory')
        count += len(files) + len(directories)
        if count > save_custody.MAX_ENTRIES:
            raise ValueError('Original save inventory exceeds its entry limit')
        names = [_relative(name) for name in (*files, *directories)]
        known_directories = set(map(str.casefold, directories))
        if len(names) != len(set(names)) or any(
                '/' in name and name.rsplit('/', 1)[0] not in known_directories for name in names):
            raise ValueError('Original save inventory entries overlap or lack a parent directory')
        for file in files.values():
            _object(file, 'original save file', {'sha256', 'bytes', 'modifiedNs'})
            if (type(file['sha256']) is not str or not _SHA256.fullmatch(file['sha256'])
                    or type(file['bytes']) is not int or not 0 <= file['bytes'] <= save_custody.MAX_FILE_BYTES
                    or type(file['modifiedNs']) is not int):
                raise ValueError('Invalid original save hash, size or timestamp')
            size += file['bytes']
    if len(set(paths.values())) != len(paths) or size > save_custody.MAX_TOTAL_BYTES:
        raise ValueError('Original save inventory exceeds its scope or size limits')
    return paths


def _scope(paths, state):
    config = _object(state.get('configuration'), 'run configuration')
    info = _object(state.get('preflight'), 'run preflight')
    edition = config.get('game_edition')
    if type(edition) is not str or edition not in save_protection._GAME_FOLDER:
        raise ValueError('Save evidence requires an explicit supported game edition')
    profiles = _absolute(config.get('profiles'))
    source = profiles / save_protection._profile_name(info.get('profile')) / 'saves'
    original = paths.get('original-profile')
    if (paths['source-profile'] != source or
            (original is not None and (original.parent.parent != profiles or original.name.casefold() != 'saves'))):
        raise ValueError('Original save inventory is outside the declared MO2 profile scope')
    if original is not None:
        save_protection._profile_name(original.parent.name)
    persisted = info.get('originalSelectedProfile')
    if persisted is not None:
        selected = profiles / save_protection._profile_name(persisted) / 'saves'
        if original != (None if selected == source else selected):
            raise ValueError('Original save inventory does not match the persisted MO2 profile at preflight')
    if info.get('originalBridgeProfile') is not None:
        bridge = profiles / save_protection._profile_name(info['originalBridgeProfile']) / 'saves'
        if (source if original is None else original) != bridge:
            raise ValueError('Original save inventory does not match the owned Bridge profile receipt')
    documents = paths['documents-saves']
    if (documents.name.casefold() != 'saves'
            or documents.parent.name.casefold() != save_protection._GAME_FOLDER[edition].casefold()
            or documents.parent.parent.name.casefold() != 'my games'
            or paths['documents-mo2-alias'] != documents.parent / '__MO_Saves'):
        raise ValueError('Original save inventory does not match the edition Documents scope')


def _regular_file(path, deadline):
    info = save_custody._entry_info(path, deadline)
    if info is None:
        raise ValueError(f'Missing archive evidence: {path.name}')
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f'Archive evidence must be one regular file: {path.name}')


def _custody_receipt(directory, key, name, summary, run_id, deadline):
    pin = _object(summary.get(key), 'original save receipt pin', {'file', 'sha256'})
    if pin['file'] != name or type(pin['sha256']) is not str or not _SHA256.fullmatch(pin['sha256']):
        raise ValueError('Invalid original save receipt pin')
    path = directory / name
    _regular_file(path, deadline)
    with save_custody._open_regular(path) as stream:
        raw = stream.read(save_protection._MAX_RECEIPT_BYTES + 1)
    if len(raw) > save_protection._MAX_RECEIPT_BYTES or hashlib.sha256(raw).hexdigest() != pin['sha256']:
        raise ValueError('Original save evidence hash changed or exceeds its size limit')
    from .storage import json_checks
    receipt = json.loads(raw, **json_checks('Original save evidence contains duplicate JSON keys', None))
    additional = {'before', 'status', 'difference'} if key == 'after' else set()
    _object(receipt, 'original save receipt', {'schemaVersion', 'runId', 'snapshot'} | additional)
    if type(receipt['schemaVersion']) is not int or receipt['schemaVersion'] != 1 or receipt['runId'] != run_id:
        raise ValueError('Original save receipt has the wrong schema or run ID')
    return receipt


def _original_saves(directory, state, result, deadline):
    if _object(state.get('scenario'), 'run scenario').get('requireSaveCustody') is not True:
        raise ValueError('The run did not require original save custody')
    summary = _object(state.get('saveCustody'), 'run original save summary', {'status', 'before', 'after', 'roots'})
    outcomes = _object(result.get('outcomes'), 'run result outcomes')
    if (summary.get('status') != 'unchanged' or not json_equal(summary, result.get('saveCustody'))
            or outcomes.get('originalSaves') != 'unchanged' or outcomes.get('runId') != state['id']):
        raise ValueError('Original save custody is not jointly verified unchanged')
    if state.get('configuration', {}).get('bridge_environment'):
        from .bridge_readiness import custody
        lease = state.get('environmentLease', {})
        if (lease.get('state') != 'restored' or lease.get('guards', {}).get('originalSaves') is not True
                or not json_equal(custody(lease), summary)):
            raise ValueError('Native Bridge original save evidence differs')
        return summary
    before = _custody_receipt(directory, 'before', save_protection._BEFORE, summary, state['id'], deadline)
    final = _custody_receipt(directory, 'after', save_protection._AFTER, summary, state['id'], deadline)
    _scope(_snapshot(before['snapshot']), state)
    _snapshot(final['snapshot'])
    difference = save_custody.compare(before['snapshot'], final['snapshot'])
    reported = _object(final['difference'], 'original save difference', {'schemaVersion', 'identical', 'roots'})
    if (not json_equal(final['before'], summary['before']) or final['status'] != 'unchanged'
            or difference['identical'] is not True or type(reported['schemaVersion']) is not int
            or not json_equal(difference, reported)
            or not json_equal(save_protection._summary(final), {'roots': summary.get('roots')})):
        raise ValueError('Original save receipts do not demonstrate an unchanged inventory')
    return summary


def _checkpoint_files(directory, state, record, deadline):
    stem = record.get('stem')
    requested = 'Autotest_' + state['id'].replace('-', '_') + '_cycle_checkpoint'
    if (record.get('requestedStem') != requested or type(stem) is not str
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', stem)
            or not (stem == requested or stem.startswith(requested + '_'))):
        raise ValueError('Checkpoint has no exact run-owned filename')
    from .bridge_save_receipts import archive_path
    if not state.get('configuration', {}).get('bridge_environment'):
        _absolute(state.get('profileArchive'))
    saves = archive_path(directory, state)
    if save_custody._root_info(saves, deadline) is None:
        raise ValueError('Archived test-profile saves directory is missing')
    for ext in ('ess', 'skse'):
        _regular_file(saves / f'{stem}.{ext}', deadline)
    files = owned_saves.archived_pair(saves, stem)
    pinned = _object(record.get('files'), 'owned save pair', {'ess', 'skse'})
    if any(type(_object(row, 'save file pin', {'sha256', 'bytes'})['bytes']) is not int for row in pinned.values()):
        raise ValueError('Owned save pair has an invalid file size')
    if not json_equal(files, pinned):
        raise ValueError('Archived checkpoint bytes do not match the saved ESS/SKSE receipt')
    return stem, files


def _load_events(transition, saved_cursor):
    events = transition.get('events')
    cursors = [saved_cursor, transition.get('cursorBefore'), transition.get('cursor')]
    if (any(type(value) is not int for value in cursors) or cursors[0] <= 0
            or type(events) is not list or len(events) != 2
            or any(type(event) is not dict or type(event.get('seq')) is not int for event in events)):
        raise ValueError('Checkpoint load lacks bounded native lifecycle evidence')
    before, first, end = cursors
    pre, post = events
    if not before <= first < pre['seq'] < post['seq'] <= end:
        raise ValueError('Checkpoint load lifecycle is out of order or failed')
    load_complete(events)
    return {'preLoadGame': pre['seq'], 'postLoadGame': post['seq']}


def _owned_checkpoint(directory, state, deadline):
    saves = _object(state.get('ownedSaves'), 'owned saves')
    record = _object(saves.get(_TAG), 'owned checkpoint')
    if (record.get('completed') is not True or record.get('ownedByAttempt') is not True
            or not json_equal(record.get('cell'), _CELL)):
        raise ValueError('Owned checkpoint was not completed in the exact QASmoke cell')
    game = _object(state.get('game'), 'owned game')
    config = state['configuration']
    expected_image = 'SkyrimSE.exe' if config['game_edition'] == 'se' else 'SkyrimVR.exe'
    if (any(type(game.get(key)) is not int or game[key] <= 0 for key in ('pid', 'birth'))
            or _absolute(game.get('path')) != _absolute(config.get('game')) / expected_image):
        raise ValueError('Owned checkpoint lacks the exact game process identity')
    if not json_equal(record.get('sourceGame'), game):
        raise ValueError('Checkpoint was saved by a different process')
    stem, files = _checkpoint_files(directory, state, record, deadline)
    transition = _object(state.get('ownedLoadTransition'), 'owned checkpoint load')
    history = state.get('ownedLoadHistory')
    if type(history) is not list or len(history) != 1:
        raise ValueError('The full cycle must contain exactly one owned load')
    historical = _object(history[0], 'owned checkpoint load history')
    if not json_equal({k: v for k, v in transition.items() if k != 'cursor'},
                      {k: v for k, v in historical.items() if k != 'cursor'}):
        raise ValueError('Archive load history and current transition disagree')
    if (transition.get('saveTag') != _TAG or transition.get('completed') is not True
            or type(transition.get('ordinal')) is not int or transition['ordinal'] != 1
            or transition.get('restartRequested', False) is not False
            or transition.get('worldInvalidated', False) is not False
            or not json_equal(transition.get('beforeGame'), game) or not json_equal(transition.get('afterGame'), game)
            or not json_equal(transition.get('destinationCell'), _CELL)):
        raise ValueError('No completed same-process checkpoint load to the exact QASmoke cell')
    intent = _object(transition.get('loadIntent'), 'owned load intent')
    ack = _object(intent.get('receipt'), 'owned load acknowledgement')
    request = owned_saves.load_request(state, stem)
    if request.get('requirePlugins') or 'requirePlugins' in intent.get('request', {}):
        if not json_equal(request, intent.get('request')):
            raise ValueError('Checkpoint load does not match the admitted plugin check')
        owned_saves.check_ack(request, ack)
    owned_path = _absolute(state.get('ownedSaveDirectory'))
    test_profile = _absolute(state.get('testProfile'))
    if (owned_path != test_profile / 'saves' or test_profile.parent != _absolute(config.get('profiles'))
            or test_profile.name != state.get('testProfileName') or not test_profile.name.startswith('Autotest-')
            or _absolute(intent.get('directory')) != owned_path):
        raise ValueError('Checkpoint receipt has a different original disposable-profile scope')
    if (intent.get('requestAttempted') is not True or intent.get('acknowledged') is not True
            or intent.get('saveTag') != _TAG or intent.get('stem') != stem
            or not json_equal(intent.get('game'), game) or not json_equal(intent.get('files'), files)
            or not json_equal(intent.get('destinationCell'), _CELL)
            or ack.get('queued') is not True or ack.get('name') != stem):
        raise ValueError('Load acknowledgement does not bind the exact archived checkpoint')
    sequence = _load_events(transition, record.get('eventCursor'))
    _load_events(historical, record.get('eventCursor'))
    if transition['cursor'] < historical['cursor']:
        raise ValueError('Checkpoint load lifecycle cursor moved backwards')
    before, after = record.get('sourceWorldGeneration'), transition.get('worldGeneration')
    if (type(before) is not int or before <= 0 or type(after) is not int or after != before + 1
            or type(state.get('ownedWorldGeneration')) is not int or state['ownedWorldGeneration'] != after):
        raise ValueError('Owned checkpoint load does not advance the same process to the next world generation')
    bootstrap = _object(state.get('gameplayBootstrap'), 'loaded world readiness')
    scene = transition.get('scene')
    if (bootstrap.get('completed') is not True or bootstrap.get('loadedOwnedSave') != _TAG
            or not gameplay_ready(scene, bootstrap.get('menus'), _CELL['editorId'])
            or scene['cell'].get('formId') != _CELL['formId']
            or not json_equal(bootstrap.get('scene'), scene)):
        raise ValueError('Owned checkpoint did not reach ready gameplay in the exact saved cell')
    return {'tag': _TAG, 'archive': 'bridge-saves' if state.get('bridgeSaveArchive') else 'test-profile/saves',
            'cell': dict(_CELL), 'files': files,
            'game': {'pid': game['pid'], 'birth': game['birth']},
            'beforeGeneration': before, 'afterGeneration': after, 'loadEvents': sequence}


def verify(directory, state, result):
    """Read the fixed attempt archive; do not reopen any original profile or save path."""
    directory = Path(directory).absolute()
    deadline = time.monotonic() + 30
    if '..' in directory.parts or save_custody._root_info(directory, deadline) is None:
        raise ValueError('Missing or unsafe qualification evidence directory')
    _object(state, 'run state')
    _object(result, 'run result')
    run_id = state.get('id')
    if (type(run_id) is not str or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,95}', run_id)
            or result.get('id') != run_id):
        raise ValueError('Original save qualification requires matching run identities')
    return {'originalSaves': _original_saves(directory, state, result, deadline),
            'ownedCheckpoint': _owned_checkpoint(directory, state, deadline)}
