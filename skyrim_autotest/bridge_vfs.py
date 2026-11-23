"""Verify one bounded, read-only MO2 VFS observation before SKSE dispatch."""
import copy
from http.client import HTTPException
import json
import math
import ntpath
import re
import time


MAX_PATHS = 128
MAX_PATH_BYTES = 1024
MAX_OBSERVATION_BYTES = 1024**2
_SHA = re.compile(r'[0-9a-f]{64}')
_DRIVE = re.compile(r'[a-z]:', re.I)
_DOS_NAMES = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{kind}{i}' for kind in ('COM', 'LPT') for i in range(1, 10)}
_PROFILE_KEYS = {'serverBootId', 'instanceId', 'profile', 'profilePath', 'modCount', 'modOrderSha256',
                 'pluginCount', 'pluginOrderSha256', 'bridgeMutation'}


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
        if type(entry) is not dict or entry.keys() != {'path', 'sha256', 'real'} or not _sha(entry['sha256']):
            raise ValueError('Bridge VFS entry requires an exact path, physical winner and SHA-256')
        path = _data_path(entry['path'])
        if path.casefold() in seen:
            raise ValueError('Duplicate Bridge VFS request path: ' + path)
        seen.add(path.casefold())
        normalized.append({'path': path, 'sha256': entry['sha256'], 'real': _absolute_path(entry['real'])})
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


def _winner(row, expected):
    path = expected['path']
    if (type(row) is not dict or row.keys() != {'path', 'status', 'winner', 'origins', 'real', 'archive', 'sha256'}
            or row['path'] != path):
        raise ValueError('Bridge VFS returned a missing, malformed or out-of-order row for ' + path)
    if row['status'] != 'verified' or row['archive'] is not None:
        raise ValueError('Bridge VFS did not verify a loose file for ' + path)
    origins = row['origins']
    if (type(origins) is not list or not 1 <= len(origins) <= 4096
            or not all(_text(name, 1024) for name in origins) or row['winner'] != origins[0]):
        raise ValueError('Bridge VFS winner or origins are unavailable for ' + path)
    if _absolute_path(row['real']) != expected['real']:
        raise ValueError('Bridge VFS physical winner differs from the pin for ' + path)
    if row['sha256'] != expected['sha256']:
        raise ValueError('Bridge VFS SHA-256 differs from the pin for ' + path)


def _validated_reply(reply, expected, target, profile_dir):
    if (type(reply) is not dict or reply.keys() != {'profile', 'count', 'complete', 'snapshot', 'files'}
            or reply['profile'] != target['expectedProfile'] or type(reply['count']) is not int
            or reply['count'] != len(expected) or type(reply['files']) is not list
            or len(reply['files']) != len(expected)):
        raise ValueError('Bridge VFS response has an invalid profile, count or file list')
    _snapshot(reply['snapshot'], target, profile_dir)
    for row, entry in zip(reply['files'], expected, strict=True):
        _winner(row, entry)
    if reply['complete'] is not True:
        raise ValueError('Bridge VFS did not complete the exact requested observation')
    if len(json.dumps(reply, separators=(',', ':'))) > MAX_OBSERVATION_BYTES:
        raise ValueError('Bridge VFS observation exceeds its journal size bound')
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


def require_capability(capabilities):
    """Require the advertised read-only batch contract."""
    if type(capabilities) is not dict or capabilities.get('vfsBatchVerification') is not True:
        raise ValueError('Owned Bridge does not advertise VFS batch verification')


def verify(*, context, profile_dir, entries, capabilities, request, port, token, deadline):
    """Read Bridge VFS once under the original owned launch deadline."""
    require_capability(capabilities)
    if type(port) is not int or not 0 < port <= 65535 or type(token) is not str or not token:
        raise ValueError('Exact owned Bridge VFS endpoint or credential unavailable')
    expected = normalize_entries(entries)
    target, directory = _target(context, profile_dir)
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
    proof = _validated_reply(reply, expected, target, directory)
    _remaining(deadline)
    return proof
