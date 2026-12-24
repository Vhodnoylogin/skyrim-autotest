"""Verify bounded, read-only MO2 VFS observations before SKSE dispatch."""
import copy
from http.client import HTTPException
import json
import math
import ntpath
import re
import time


LEGACY_MAX_PATHS = 128
MAX_PATHS = 256
PATH_LIMIT_CAPABILITY = 'vfsBatchPathLimit'
MAX_PATH_BYTES = 1024
MAX_OBSERVATION_BYTES = 1024**2
_SHA = re.compile(r'[0-9a-f]{64}')
_DRIVE = re.compile(r'[a-z]:', re.I)
_DOS_NAMES = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{kind}{i}' for kind in ('COM', 'LPT') for i in range(1, 10)}
_PROFILE_KEYS = {'serverBootId', 'instanceId', 'profile', 'profilePath', 'modCount', 'modOrderSha256',
                 'pluginCount', 'pluginOrderSha256', 'bridgeMutation'}
_FILE_KEYS = {'path', 'status', 'winner', 'origins', 'real', 'archive', 'sha256'}


class UnexpectedFiles(ValueError):
    """A coherent Bridge observation found a path required to be absent."""

    def __init__(self, snapshot, files):
        self.snapshot = copy.deepcopy(snapshot)
        self.files = copy.deepcopy(files)
        super().__init__('Bridge VFS found a path required to be absent: ' + files[0]['path'])


class ByteLimit(ValueError):
    """Only an otherwise matching, incomplete byte-limited response may be split."""


def _part(value):
    return (bool(value) and value not in ('.', '..') and value == value.rstrip(' .')
            and value.split('.')[0].upper() not in _DOS_NAMES
            and all(ord(char) >= 32 and char not in ':<>"|?*' for char in value))


def _data_path(value):
    if type(value) is str and 0 < len(value) <= MAX_PATH_BYTES:
        parts = value.replace('\\', '/').split('/')
        if all(_part(part) for part in parts):
            try:
                path = '/'.join(parts)
                if len(path.encode('utf-8')) <= MAX_PATH_BYTES:
                    return path
            except UnicodeError:
                pass
    raise ValueError('VFS expectation requires a bounded, unambiguous Data-relative path')


def _absolute_path(value):
    if type(value) is not str or not 0 < len(value) < 32767:
        raise ValueError('VFS evidence requires an absolute Windows path')
    path = value.replace('/', '\\')
    if path.casefold().startswith('\\\\?\\unc\\'):
        path = '\\\\' + path[8:]
    elif path.startswith('\\\\?\\'):
        path = path[4:]
    drive, tail = ntpath.splitdrive(path)
    unc = drive[2:].split('\\') if drive.startswith('\\\\') else []
    if (not (_DRIVE.fullmatch(drive) or len(unc) == 2 and all(_part(part) for part in unc))
            or not tail.startswith('\\')
            or tail != '\\' and not all(_part(part) for part in tail[1:].split('\\'))):
        raise ValueError('VFS evidence requires an unambiguous absolute Windows path')
    return ntpath.normcase(path)


def _text(value, limit):
    return type(value) is str and 0 < len(value) <= limit and value.isprintable()


def _sha(value):
    return type(value) is str and _SHA.fullmatch(value) is not None


def _count(value):
    return type(value) is int and 0 <= value < 2**64


def normalize_entries(entries):
    """Validate a frozen one-batch plan without looking up or reading any files."""
    if type(entries) is not list or not 1 <= len(entries) <= MAX_PATHS:
        raise ValueError(f'Bridge VFS requires 1..{MAX_PATHS} explicit path pins')
    normalized, seen = [], set()
    for entry in entries:
        if type(entry) is dict and entry.keys() == {'path', 'absent'} and entry['absent'] is True:
            pin = {'path': _data_path(entry['path']), 'absent': True}
        elif type(entry) is dict and entry.keys() == {'path', 'sha256', 'real'} and _sha(entry['sha256']):
            pin = {'path': _data_path(entry['path']), 'sha256': entry['sha256'],
                   'real': _absolute_path(entry['real'])}
        else:
            raise ValueError('Bridge VFS entry requires an exact path, physical winner and SHA-256, or absent: true')
        path = pin['path']
        if path.casefold() in seen:
            raise ValueError('Duplicate Bridge VFS request path: ' + path)
        seen.add(path.casefold())
        normalized.append(pin)
    return normalized


def _target(context, profile_dir):
    if (type(context) is not dict or not _text(context.get('serverBootId'), 128)
            or not _text(context.get('instanceId'), 256) or not _text(context.get('profile'), 256)):
        raise ValueError('VFS observation requires an exact owned Bridge boot, instance and profile')
    profile = context['profile']
    directory = _absolute_path(profile_dir)
    if (not _part(profile) or '/' in profile or '\\' in profile
            or directory != _absolute_path(ntpath.join(_absolute_path(context.get('profilesPath')), profile))):
        raise ValueError('VFS observation requires the exact owned Bridge profile directory')
    return {'expectedServerBootId': context['serverBootId'], 'expectedInstance': context['instanceId'],
            'expectedProfile': profile}, directory


def _profile_observation(value, target, profile_dir):
    if (type(value) is not dict or value.keys() != _PROFILE_KEYS
            or value['serverBootId'] != target['expectedServerBootId']
            or value['instanceId'] != target['expectedInstance'] or value['profile'] != target['expectedProfile']
            or _absolute_path(value['profilePath']) != profile_dir
            or not _count(value['modCount']) or not _count(value['pluginCount'])
            or not _sha(value['modOrderSha256']) or not _sha(value['pluginOrderSha256'])):
        raise ValueError('Bridge VFS snapshot differs from the exact owned profile or order schema')
    mutation = value['bridgeMutation']
    if (type(mutation) is not dict or mutation.keys() != {'generation', 'active'}
            or not _count(mutation['generation']) or mutation['active'] is not False):
        raise ValueError('Bridge VFS snapshot lacks an inactive mutation generation')


def _snapshot(value, target, profile_dir):
    if (type(value) is not dict or value.get('state') != 'no-observed-divergence'
            or value.get('mappingRechecked') is not True):
        raise ValueError('Bridge VFS snapshot is incomplete or divergent')
    if (value.keys() != {'state', 'observations', 'nativeAtomic', 'diskAtomic', 'externalWritersTracked',
                         'unobservedIntermediateChangesPossible', 'mappingRechecked'}
            or value['nativeAtomic'] is not False or value['diskAtomic'] is not False
            or value['externalWritersTracked'] is not False or value['unobservedIntermediateChangesPossible'] is not True):
        raise ValueError('Unknown Bridge VFS snapshot consistency contract')
    observations = value['observations']
    if type(observations) is not dict or observations.keys() != {'before', 'after'}:
        raise ValueError('Bridge VFS requires independent before and after observations')
    before, after = observations['before'], observations['after']
    _profile_observation(before, target, profile_dir)
    _profile_observation(after, target, profile_dir)
    if before != after:
        raise ValueError('Bridge VFS profile, order or mutation generation changed during observation')


def _file_row(row, path):
    if type(row) is not dict or row.keys() != _FILE_KEYS or row['path'] != path:
        raise ValueError('Bridge VFS returned a missing, malformed or out-of-order row for ' + path)


def _origins(row, path):
    origins = row['origins']
    if (type(origins) is not list or not 1 <= len(origins) <= 4096
            or not all(_text(name, 1024) for name in origins) or row['winner'] != origins[0]):
        raise ValueError('Bridge VFS winner or origins are unavailable for ' + path)


def _winner(row, expected):
    path = expected['path']
    if row['status'] != 'verified' or row['archive'] is not None:
        raise ValueError('Bridge VFS did not verify a loose file for ' + path)
    _origins(row, path)
    if _absolute_path(row['real']) != expected['real']:
        raise ValueError('Bridge VFS physical winner differs from the pin for ' + path)
    if row['sha256'] != expected['sha256']:
        raise ValueError('Bridge VFS SHA-256 differs from the pin for ' + path)


def _unexpected_file(row):
    path = row['path']
    _origins(row, path)
    if row['status'] == 'verified':
        _absolute_path(row['real'])
        if row['archive'] is None and _sha(row['sha256']):
            return
    if (row['status'] == 'archive-member' and row['real'] is None and row['sha256'] is None
            and _text(row['archive'], MAX_PATH_BYTES)):
        return
    raise ValueError('Bridge VFS found no verified mounted file identity for ' + path)


def _absent(row):
    if (row['status'] != 'not-found' or row['origins'] != []
            or any(row[key] is not None for key in ('winner', 'real', 'archive', 'sha256'))):
        raise ValueError('Bridge VFS did not prove the path unmapped: ' + row['path'])


def _bounded(value):
    if len(json.dumps(value, separators=(',', ':'), allow_nan=False)) > MAX_OBSERVATION_BYTES:
        raise ValueError('Bridge VFS observation exceeds its journal size bound')


def validate_unexpected(*, context, profile_dir, entries, snapshot, files):
    """Recheck a retained conflict against the frozen plan, without admitting launch."""
    target, directory = _target(context, profile_dir)
    _snapshot(snapshot, target, directory)
    absent_paths = [entry['path'] for entry in normalize_entries(entries) if entry.get('absent') is True]
    if type(files) is not list or not 0 < len(files) <= len(absent_paths):
        raise ValueError('Bridge VFS refusal contains no declared unexpected path')
    _bounded({'snapshot': snapshot, 'files': files})
    remaining = iter(absent_paths)
    for row in files:
        path = row.get('path') if type(row) is dict else None
        if not any(expected == path for expected in remaining):
            raise ValueError('Bridge VFS refusal contains a wrong, repeated or out-of-order path')
        _file_row(row, path)
        _unexpected_file(row)
    return files


def _validated_reply(reply, expected, target, profile_dir):
    if (type(reply) is not dict or reply.keys() != {'profile', 'count', 'complete', 'snapshot', 'files'}
            or reply['profile'] != target['expectedProfile'] or type(reply['count']) is not int
            or reply['count'] != len(expected) or type(reply['files']) is not list
            or len(reply['files']) != len(expected) or type(reply['complete']) is not bool):
        raise ValueError('Bridge VFS response has an invalid profile, count or file list')
    _snapshot(reply['snapshot'], target, profile_dir)
    _bounded(reply)
    for row, entry in zip(reply['files'], expected, strict=True):
        _file_row(row, entry['path'])
    conflicts = []
    for row, entry in zip(reply['files'], expected, strict=True):
        if entry.get('absent') is True and row['status'] in ('verified', 'archive-member'):
            _unexpected_file(row)
            conflicts.append(row)
    if conflicts:
        if reply['complete'] != all(row['status'] in ('verified', 'not-found') for row in reply['files']):
            raise ValueError('Bridge VFS response has a contradictory completion flag')
        raise UnexpectedFiles(reply['snapshot'], conflicts)
    limited = None
    for row, entry in zip(reply['files'], expected, strict=True):
        if entry.get('absent') is True:
            _absent(row)
        elif row['status'] == 'byte-limit':
            _origins(row, entry['path'])
            if (row['archive'] is not None or row['sha256'] is not None
                    or _absolute_path(row['real']) != entry['real']):
                raise ValueError('Bridge VFS byte-limit row differs from the pin for ' + entry['path'])
            limited = limited or entry['path']
        else:
            _winner(row, entry)
    if limited is not None and reply['complete'] is False:
        raise ByteLimit('Bridge VFS byte limit prevented verification of ' + limited)
    if reply['complete'] is not True:
        raise ValueError('Bridge VFS did not complete the exact requested observation')
    if limited is not None:
        raise ValueError('Bridge VFS response has a contradictory completion flag')
    return {'entries': expected, 'observation': copy.deepcopy(reply)}


def validate_reply(*, context, profile_dir, entries, reply):
    """Validate a retained Bridge response against the original, exact request."""
    expected = normalize_entries(entries)
    target, directory = _target(context, profile_dir)
    return _validated_reply(reply, expected, target, directory)


def _remaining(deadline):
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError('Bridge VFS observation requires a finite original deadline')
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError('Original Bridge VFS observation deadline expired')
    return left


def require_capacity(path_limit, count):
    if type(path_limit) is not int or not 1 <= path_limit <= MAX_PATHS:
        raise ValueError('Invalid Bridge VFS batch path limit')
    if count > path_limit:
        raise ValueError(f'Bridge VFS batch path limit is {path_limit}; the frozen plan requires {count} paths')
    return path_limit


def require_capability(capabilities, *, count=0):
    """Require the advertised read-only batch contract."""
    if type(capabilities) is not dict or capabilities.get('vfsBatchVerification') is not True:
        raise ValueError('Owned Bridge does not advertise VFS batch verification')
    return require_capacity(capabilities.get(PATH_LIMIT_CAPABILITY, LEGACY_MAX_PATHS), count)


def _read(expected, target, request, port, token, deadline):
    body = {'paths': [entry['path'] for entry in expected], **target}
    timeout = _remaining(deadline)
    try:
        reply = request(port, 'vfs/verify', body, token=token, timeout=timeout)
    except TimeoutError:
        raise TimeoutError('Bridge VFS request timed out within its original deadline') from None
    except (OSError, ValueError, RuntimeError, HTTPException) as error:
        status = getattr(error, 'status', None)
        suffix = f' (HTTP {status})' if type(status) is int and 100 <= status <= 599 else ''
        raise OSError('Bridge VFS read-only request failed' + suffix) from None
    _remaining(deadline)
    return reply


def _same_mapping(reply, origin, offset):
    if reply['snapshot'] != origin['snapshot']:
        raise ValueError('Bridge VFS profile, order or mutation generation changed between batches')
    rows = origin['files'][offset:offset + reply['count']]
    for row, original in zip(reply['files'], rows, strict=True):
        mapping = ('winner', 'origins', 'real', 'archive')
        if any(row[key] != original[key] for key in mapping):
            raise ValueError('Bridge VFS winner changed between batches for ' + row['path'])


def _require_limit(reply, expected, target, directory):
    try:
        _validated_reply(reply, expected, target, directory)
    except ByteLimit:
        return
    raise ValueError('Bridge VFS split proof lacks an original byte-limited response')


def validate_batches(*, context, profile_dir, entries, origin, batches):
    """Recheck complete, consecutive coverage and the exact second pass."""
    expected = normalize_entries(entries)
    target, directory = _target(context, profile_dir)
    _require_limit(origin, expected, target, directory)
    if type(batches) is not list or not 2 <= len(batches) <= len(expected):
        raise ValueError('Bridge VFS split proof needs two or more bounded batches')
    _bounded({'byteLimitedObservation': origin, 'batches': batches})
    offset = 0
    for batch in batches:
        if (type(batch) is not dict or batch.keys() != {'observation', 'recheck'}
                or type(batch['observation']) is not dict
                or type(batch['observation'].get('count')) is not int
                or not 0 < batch['observation']['count'] <= len(expected) - offset):
            raise ValueError('Bridge VFS split proof has invalid batch coverage')
        before, after = batch['observation'], batch['recheck']
        count = before['count']
        pins = expected[offset:offset + count]
        for reply in (before, after):
            _validated_reply(reply, pins, target, directory)
            _same_mapping(reply, origin, offset)
        if before != after:
            raise ValueError('Bridge VFS second pass differs from the first batch')
        offset += count
    if offset != len(expected):
        raise ValueError('Bridge VFS split proof omitted requested paths')


def verify(*, context, profile_dir, entries, capabilities, request, port, token, deadline):
    """Split a verified byte-budget refusal into smaller read-only requests."""
    if type(port) is not int or not 0 < port <= 65535 or type(token) is not str or not token:
        raise ValueError('Exact owned Bridge VFS endpoint or credential unavailable')
    expected = normalize_entries(entries)
    require_capability(capabilities, count=len(expected))
    target, directory = _target(context, profile_dir)

    def read(pins):
        return _read(pins, target, request, port, token, deadline)

    origin = read(expected)
    try:
        proof = _validated_reply(origin, expected, target, directory)
    except ByteLimit:
        if len(expected) == 1:
            raise
    else:
        _remaining(deadline)
        return proof

    accepted = []

    def split(start, stop):
        midpoint = (start + stop) // 2
        for first, last in ((start, midpoint), (midpoint, stop)):
            pins = expected[first:last]
            reply = read(pins)
            try:
                _validated_reply(reply, pins, target, directory)
            except ByteLimit:
                _same_mapping(reply, origin, first)
                if len(pins) == 1:
                    raise
                split(first, last)
            else:
                _same_mapping(reply, origin, first)
                accepted.append((first, pins, copy.deepcopy(reply)))

    origin = copy.deepcopy(origin)
    split(0, len(expected))
    batches = []
    for offset, pins, original in accepted:
        reply = read(pins)
        _validated_reply(reply, pins, target, directory)
        _same_mapping(reply, origin, offset)
        if reply != original:
            raise ValueError('Bridge VFS second pass differs from the first batch')
        batches.append({'observation': original, 'recheck': copy.deepcopy(reply)})
    _bounded({'byteLimitedObservation': origin, 'batches': batches})
    _remaining(deadline)
    return {'entries': expected, 'byteLimitedObservation': origin, 'batches': batches}
