"""Read-only custody checks for a completed Polygon qualification packet."""

import hashlib
import json
import os
from pathlib import Path
import re
import stat


_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
_QUALIFICATION_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
_RUN_ID = re.compile(r'[0-9]{8}-[0-9]{6}-[0-9a-f]{6}\Z')
_JSON_LIMIT = 64 * 1024 * 1024
_FILE_LIMIT = 4 * 1024**3
_ENTRY_LIMIT = 32_768
_CHUNK = 1024 * 1024


def _absolute(value):
    if type(value) is not str or not value or '\0' in value:
        raise ValueError('Qualification evidence path must be a string')
    path = Path(value)
    if (not path.is_absolute() or '..' in path.parts or
            (os.name == 'nt' and (path.anchor.startswith(('\\\\?\\', '\\\\.\\'))
                                  or any(':' in part for part in path.parts[1:])))):
        raise ValueError('Qualification evidence requires an absolute original path')
    return path


def _entry(path, *, directory=False):
    for member in (*reversed(path.parents), path):
        info = member.lstat()
        expect_directory = member != path or directory
        expected = stat.S_ISDIR if expect_directory else stat.S_ISREG
        if (not expected(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
                or (not expect_directory and info.st_nlink != 1)):
            raise ValueError(f'Qualification evidence has a linked or nonordinary entry: {member}')
    return info


def _identity(info):
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns, info.st_nlink


def _verified_file(path, expected, *, retain=False):
    before = _entry(path)
    limit = _JSON_LIMIT if retain else _FILE_LIMIT
    if not 0 <= before.st_size <= limit:
        raise ValueError(f'Qualification evidence exceeds file size limit: {path}')
    signature = _identity(before)
    digest = hashlib.sha256()
    data = bytearray() if retain else None
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        if _identity(opened) != signature:
            raise ValueError(f'Qualification evidence changed while opening: {path}')
        remaining = before.st_size
        while remaining:
            block = stream.read(min(_CHUNK, remaining))
            if not block:
                break
            digest.update(block)
            if data is not None:
                data.extend(block)
            remaining -= len(block)
        ended = os.fstat(stream.fileno())
        if (remaining or stream.read(1) or _identity(ended) != signature
                or ended.st_ctime_ns != opened.st_ctime_ns or ended.st_mode != opened.st_mode):
            raise ValueError(f'Qualification evidence changed while reading: {path}')
    # Windows synthesizes different permission bits and ctime for paths and handles.
    # Compare those fields within each view while matching the same file between views.
    after = _entry(path)
    if (_identity(after) != signature or after.st_ctime_ns != before.st_ctime_ns
            or after.st_mode != before.st_mode
            or digest.hexdigest() != expected):
        raise ValueError(f'Qualification evidence SHA-256 does not match: {path}')
    return data


def _unique_object(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError('Duplicate object key in qualification evidence')
        value[key] = item
    return value


def _nonfinite(_):
    raise ValueError('Nonfinite number in qualification evidence')


def _json(path, expected):
    try:
        value = json.loads(_verified_file(path, expected, retain=True).decode('utf-8-sig'),
                           object_pairs_hook=_unique_object, parse_constant=_nonfinite)
    except (UnicodeError, RecursionError) as error:
        raise ValueError(f'Malformed qualification JSON: {path}') from error
    if not isinstance(value, dict):
        raise ValueError(f'Qualification JSON must contain an object: {path}')
    return value


def _read_pin(row):
    if (not isinstance(row, dict) or set(row) != {'path', 'sha256'}
            or type(row['sha256']) is not str or not _SHA256.fullmatch(row['sha256'])):
        raise ValueError('Invalid qualification evidence pin')
    return _absolute(row['path']), row['sha256']


def _pins(rows, *, allow_identical=False):
    if not isinstance(rows, list) or not 1 <= len(rows) <= _ENTRY_LIMIT:
        raise ValueError('A bounded nonempty qualification file inventory is required')
    pins = {}
    for row in rows:
        path, sha256 = _read_pin(row)
        if path in pins and (pins[path] != sha256 or not allow_identical):
            raise ValueError(f'Duplicate or conflicting qualification evidence pin: {path}')
        pins[path] = sha256
    return pins


def _archive_files(run):
    _entry(run, directory=True)
    pending = [run]
    files = set()
    count = 0
    while pending:
        for path in pending.pop().iterdir():
            count += 1
            if count > _ENTRY_LIMIT:
                raise ValueError('Run archive exceeds entry limit')
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                _entry(path, directory=True)
                pending.append(path)
            else:
                _entry(path)
                files.add(path)
    return files


def _control_pin(packet, key, expected_path, pins):
    path, sha256 = _read_pin(packet.get(key))
    if path != expected_path or pins.get(path) != sha256:
        raise ValueError(f'Qualification packet lacks its pinned original {key} receipt')
    return path, sha256


def read_packet(path: Path, sha256: str) -> dict:
    """Read independently pinned custody evidence. Invoke native replay separately."""
    if type(sha256) is not str or not _SHA256.fullmatch(sha256):
        raise ValueError('An operator-provided packet SHA-256 is required')
    path = _absolute(str(Path(path).absolute()))
    packet = _json(path, sha256)
    projection = packet.get('testResult')
    if (type(packet.get('schemaVersion')) is not int or packet['schemaVersion'] != 1
            or packet.get('kind') != 'tool-qualification-result'
            or packet.get('executionOutcome') != 'passed' or packet.get('restored') is not True
            or packet.get('collectionFinished') is not True or packet.get('collectionFindings') != []
            or type(packet.get('actualGameStarts')) is not int or packet['actualGameStarts'] != 1
            or not isinstance(projection, dict) or projection.get('testingStarted') is not True
            or projection.get('interruptionObserved') is not False
            or projection.get('subjectMismatchObserved') is not False):
        raise ValueError('A factual, passing, fully restored Polygon qualification with one native start is required')
    packet_id, order_id = packet.get('id'), packet.get('orderId')
    if (not all(type(value) is str and _QUALIFICATION_ID.fullmatch(value) for value in (packet_id, order_id))
            or packet.get('attemptId') != 'qualification-' + packet_id
            or path != path.parent.parent / packet_id / 'packet.json'):
        raise ValueError('Original qualification packet, order and attempt identity do not agree')
    run = _absolute(packet.get('runDirectory'))
    if not _RUN_ID.fullmatch(run.name) or run.parent != run.parent.parent / 'runs' or path.is_relative_to(run):
        raise ValueError('The original native run directory is required')
    # Collection repair and accounting may both retain an existing identical pin.
    pins = _pins(packet.get('files'), allow_identical=True)
    review_pin = _control_pin(packet, 'fullCycleVerification', path.with_name('full-cycle-verification.json'), pins)
    input_pin = _control_pin(packet, 'fullCycleInputs', path.with_name('qualification-inputs.json'), pins)
    original_files = {member for member in pins if member.is_relative_to(run)}
    if original_files != _archive_files(run):
        raise ValueError('Qualification packet does not pin the complete original run archive')
    profile = _pins(packet.get('profileArchivePins'))
    if profile != {member: pins[member] for member in original_files if member.is_relative_to(run / 'test-profile')}:
        raise ValueError('Profile archive pins disagree with the original run inventory')

    controls = {review_pin[0], input_pin[0]}
    if path in pins:
        raise ValueError('Qualification packet cannot pin itself')
    for member, member_hash in pins.items():
        if member not in controls:
            _verified_file(member, member_hash)
    review = _json(*review_pin)
    inputs = _json(*input_pin)
    return {'runDirectory': run, 'recordedReview': review, 'inputProof': inputs,
            'packetSha256': sha256, 'runArchiveFiles': len(original_files), 'packetId': packet_id,
            'orderId': order_id, 'attemptId': packet['attemptId']}
