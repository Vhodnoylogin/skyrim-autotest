"""Per-run evidence for original save directories outside the disposable profile."""

import ctypes
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import time
import uuid

from . import save_custody


_DOCUMENTS = uuid.UUID('fdd39ad0-238f-46af-adb4-6c85480369c7')
_GAME_FOLDER = {'se': 'Skyrim Special Edition', 'vr': 'Skyrim VR'}
_BEFORE = 'original-saves-before.json'
_AFTER = 'original-saves-final.json'
_PER_CAPTURE_SECONDS = 80
_MAX_RECEIPT_BYTES = 64 * 1024 * 1024
PROFILE_INI_LIMIT = 2 * 1024 * 1024


def documents_folder():
    if os.name != 'nt':
        raise OSError('Original Skyrim save discovery requires Windows Documents')
    target = ctypes.c_void_p()
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(_DOCUMENTS.bytes_le)
    lookup = ctypes.windll.shell32.SHGetKnownFolderPath
    lookup.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    lookup.restype = ctypes.c_long
    free = ctypes.windll.ole32.CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    try:
        if lookup(ctypes.byref(guid), 0, None, ctypes.byref(target)) != 0 or not target.value:
            raise OSError('Windows could not resolve the current Documents directory')
        path = Path(ctypes.wstring_at(target.value))
        if not path.is_absolute():
            raise OSError('Windows returned a relative Documents directory')
        return path
    finally:
        if target.value:
            free(target)


def _profile_name(value):
    if (type(value) is not str or not value or len(value) > 260 or value[-1] in '. '
            or PureWindowsPath(value).name != value or any(c in value for c in '\\/:*?"<>|')
            or any(ord(c) < 32 for c in value)):
        raise ValueError('MO2 original profile selection is not a safe directory name')
    return value


def selected_profile(ini):
    with Path(ini).open('rb') as stream:
        raw = stream.read(PROFILE_INI_LIMIT + 1)
    return selected_profile_bytes(raw)


def selected_profile_bytes(raw):
    if len(raw) > PROFILE_INI_LIMIT:
        raise ValueError('MO2 configuration exceeds the profile selection read limit')
    section, selections = None, []
    for line in raw.decode('utf-8-sig').splitlines():
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1].casefold()
        elif section == 'general' and line.partition('=')[0].strip().casefold() == 'selected_profile':
            selections.append(line.partition('=')[2].strip())
    if len(selections) != 1:
        raise ValueError('MO2 does not declare one original selected profile')
    value = selections[0]
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    match = re.fullmatch(r'@ByteArray\((.*)\)', value)
    if match:
        encoded = match[1].encode('utf-8')
        escaped = re.sub(rb'\\x([0-9a-fA-F]{2})', lambda m: bytes((int(m[1], 16),)), encoded)
        value = escaped.decode('utf-8')
    return _profile_name(value)


def _roots(state):
    configuration = state['configuration']
    info = state['preflight']
    original = selected_profile(configuration['mo2_ini'])
    if info.get('originalBridgeProfile') not in (None, original):
        raise ValueError('MO2 original profile differs between Bridge and its configuration')
    if info.get('originalSelectedProfile') not in (None, original):
        raise ValueError('MO2 original selected profile changed after qualification preflight')
    profiles = Path(configuration['profiles'])
    source = profiles / _profile_name(info['profile'])
    active = profiles / original
    if not source.is_dir() or not active.is_dir():
        raise ValueError('Original MO2 profile directories are unavailable')
    game = documents_folder() / 'My Games' / _GAME_FOLDER[configuration.get('game_edition', 'vr')]
    roots = {'source-profile': source / 'saves', 'documents-saves': game / 'Saves',
             'documents-mo2-alias': game / '__MO_Saves'}
    if source != active:
        roots['original-profile'] = active / 'saves'
    return roots


def _write_once(path, value):
    from .runner import atomic_json
    if path.exists() or path.is_symlink():
        raise ValueError('Original save evidence already exists')
    atomic_json(path, value)
    return {'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def _read(path, pin=None):
    if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
        raise ValueError('Original save evidence is a link')
    with path.open('rb') as stream:
        raw = stream.read(_MAX_RECEIPT_BYTES + 1)
    if len(raw) > _MAX_RECEIPT_BYTES:
        raise ValueError('Original save evidence exceeds its size limit')
    identity = {'file': path.name, 'sha256': hashlib.sha256(raw).hexdigest()}
    if pin is not None and identity != pin:
        raise ValueError('Original save evidence hash changed')
    return json.loads(raw), identity


def begin(session):
    if session.state.get('scenario', {}).get('requireSaveCustody') is not True:
        return
    from .runner import Blocked

    state = session.state
    session.phase('snapshot-original-saves', _PER_CAPTURE_SECONDS + 15)
    try:
        roots = _roots(state)
        before = save_custody.snapshot(roots, deadline=time.monotonic() + _PER_CAPTURE_SECONDS)
        receipt = _write_once(session.dir / _BEFORE, {'schemaVersion': 1, 'runId': state['id'], 'snapshot': before})
    except (OSError, ValueError, RuntimeError) as error:
        state['saveCustody'] = {'status': 'baseline-unavailable', 'error': type(error).__name__}
        session.save()
        session.log('original-save-baseline-unavailable', error=str(error))
        raise Blocked('Original save baseline unavailable: ' + str(error)) from error
    state['saveCustody'] = {'status': 'baseline-recorded', 'before': receipt}
    session.save()
    session.log('original-save-baseline-recorded', receipt=receipt, roots=sorted(roots))


def _capture_final(session, before, before_pin):
    roots = {label: Path(row['path']) for label, row in before['roots'].items()}
    try:
        after = save_custody.snapshot(roots, deadline=time.monotonic() + _PER_CAPTURE_SECONDS)
    except (OSError, ValueError, RuntimeError) as error:
        return {'schemaVersion': 1, 'runId': session.state['id'], 'before': before_pin,
                'status': 'unavailable', 'error': type(error).__name__, 'reason': str(error)}
    difference = save_custody.compare(before, after)
    return {'schemaVersion': 1, 'runId': session.state['id'], 'before': before_pin,
            'status': 'unchanged' if difference['identical'] else 'changed',
            'snapshot': after, 'difference': difference}


def _summary(final):
    if final['status'] == 'unavailable':
        return {'error': final['error']}
    return {'roots': {label: {key: len(row[key]) for key in (
        'added', 'removed', 'changed', 'addedDirectories', 'removedDirectories')}
        | {'beforeState': row['beforeState'], 'afterState': row['afterState'], 'identical': row['identical']}
        for label, row in final['difference']['roots'].items()}}


def finish(session):
    """Compare after shutdown/cleanup. Never repair or modify original saves."""
    state = session.state
    if state.get('scenario', {}).get('requireSaveCustody') is not True:
        return
    prior = state.get('saveCustody', {})
    if not prior.get('before') and not (state.get('game') or state.get('launchIntents', {}).get('game')):
        return
    session.phase('stop-and-restore: verify-original-saves', _PER_CAPTURE_SECONDS + 15)
    final_path = session.dir / _AFTER
    before_pin = prior.get('before')
    try:
        if before_pin is None:
            raise ValueError('Original save baseline receipt unavailable')
        baseline, actual_pin = _read(session.dir / _BEFORE, before_pin)
        if baseline.get('schemaVersion') != 1 or baseline.get('runId') != state['id']:
            raise ValueError('Original save baseline belongs to a different run')
        if final_path.exists() or prior.get('after'):
            final, after_pin = _read(final_path, prior.get('after'))
            if (final.get('schemaVersion') != 1 or final.get('runId') != state['id'] or
                    final.get('before') != actual_pin or final.get('status') not in ('unchanged', 'changed', 'unavailable')):
                raise ValueError('Stored original save comparison does not belong to this run')
            if final['status'] != 'unavailable':
                difference = save_custody.compare(baseline['snapshot'], final['snapshot'])
                if difference != final['difference'] or (final['status'] == 'unchanged') != difference['identical']:
                    raise ValueError('Stored original save comparison is inconsistent')
        else:
            final = _capture_final(session, baseline['snapshot'], actual_pin)
            after_pin = _write_once(final_path, final)
        status = final['status']
        state['saveCustody'] = {'status': status, 'before': before_pin, 'after': after_pin, **_summary(final)}
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        status = 'unavailable'
        state['saveCustody'] = {**prior, 'status': status, 'error': type(error).__name__}
        session.log('original-save-comparison-unavailable', error=str(error))
    if status != 'unchanged':
        state['result'] = 'failed'
        reason = 'Original saves changed' if status == 'changed' else 'Original save integrity unverified'
        existing = state.get('reason') or ''
        if reason not in existing.split('; '):
            state['reason'] = '; '.join(part for part in (existing, reason) if part)
    session.save()
    session.log('original-save-comparison', **state['saveCustody'])
