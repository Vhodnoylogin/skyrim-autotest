"""Review the declared local files of an automatic Polygon draft without dispatch."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import stat

from .save_protection import PROFILE_INI_LIMIT, _profile_name, selected_profile_bytes


_JSON_LIMIT = 16 * 1024**2
_FILE_LIMIT = 512 * 1024**2
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')


class FileObservationError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _reserved_windows_part(part):
    if hasattr(os.path, 'isreserved'):
        return os.path.isreserved(part)
    return (part.endswith(('.', ' ')) or PureWindowsPath(part).is_reserved()
            or any(character in part for character in '*?"<>|'))


def _local_path(value):
    raw = os.fspath(value) if isinstance(value, Path) else value
    if type(raw) is not str or not raw or raw.startswith(('//', '\\')):
        raise ValueError('Draft evidence requires an explicit absolute local path')
    path = Path(raw)
    parts = path.parts[1:]
    if (not path.is_absolute() or '..' in parts or any(':' in part for part in parts)
            or any(ord(character) < 32 for character in raw)
            or (os.name == 'nt' and any(_reserved_windows_part(part) for part in parts))):
        raise ValueError('Draft evidence requires an explicit absolute local path')
    return path


def _path_key(path):
    return os.path.normcase(str(path))


def _checked_info(path, *, directory):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise FileObservationError('unsafe', 'Expected an ordinary local file or directory')
    return info


def _directory_chain(directory):
    chain = []
    for item in (*reversed(directory.parents), directory):
        info = _checked_info(item, directory=True)
        chain.append((info.st_dev, info.st_ino))
    return chain


def _file_identity(info):
    return info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode), info.st_size, info.st_mtime_ns


def _signature(info):
    return _file_identity(info), info.st_mode, info.st_ctime_ns, getattr(info, 'st_birthtime_ns', None)


def _snapshot(path, capture_limit=None):
    ancestors = _directory_chain(path.parent)
    initial = _checked_info(path, directory=False)
    limit = _FILE_LIMIT if capture_limit is None else capture_limit
    if initial.st_size > limit:
        raise FileObservationError('unreadable', 'File exceeds the draft review size limit')
    signature = _signature(initial)
    digest, capture, count = hashlib.sha256(), bytearray(), 0
    try:
        with path.open('rb') as stream:
            opened = os.fstat(stream.fileno())
            # Windows path and handle views may report different permissions and ctime.
            if (_file_identity(opened) != _file_identity(initial)
                    or _directory_chain(path.parent) != ancestors):
                raise FileObservationError('unstable', 'Path was replaced before reading')
            for block in iter(lambda: stream.read(1024**2), b''):
                count += len(block)
                if count > limit:
                    raise FileObservationError('unstable', 'File grew during reading')
                digest.update(block)
                if capture_limit is not None:
                    capture.extend(block)
            if (count != initial.st_size or _signature(os.fstat(stream.fileno())) != _signature(opened)
                    or _signature(_checked_info(path, directory=False)) != signature
                    or _directory_chain(path.parent) != ancestors):
                raise FileObservationError('unstable', 'File or directory changed during reading')
    except FileNotFoundError as error:
        raise FileObservationError('unstable', 'Path disappeared during reading') from error
    return digest.hexdigest(), bytes(capture)


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('Duplicate key in draft evidence JSON')
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError('Non-finite value in draft evidence JSON')


def _object(raw, role):
    try:
        value = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as error:
        raise ValueError(f'Invalid {role} JSON') from error
    if type(value) is not dict or type(value.get('schemaVersion')) is not int or value['schemaVersion'] != 1:
        raise ValueError(f'Invalid {role} schema')
    return value


def _sha(value):
    if type(value) is not str or not _SHA256.fullmatch(value):
        raise ValueError('Expected a lowercase SHA-256 for draft evidence')
    return value


def _pin(value):
    if type(value) is not dict or set(value) != {'path', 'sha256'}:
        raise ValueError('Invalid draft evidence pin')
    return _local_path(value['path']), _sha(value['sha256'])


def _recorded(path, expected, draft, draft_digest, profile, primary):
    if path is None and expected is None:
        return None
    if path is None or expected is None:
        raise ValueError('Provide both installation path and installation SHA-256')
    path, expected = _local_path(path), _sha(expected)
    digest, raw = _snapshot(path, _JSON_LIMIT)
    if digest != expected:
        raise ValueError('Installation receipt SHA-256 differs')
    checks = _object(raw, 'installation receipt').get('profileChecks')
    if type(checks) is not dict:
        raise ValueError('Installation receipt lacks profile checks')
    matches = []
    for key, row in checks.items():
        if type(row) is not dict or row.get('profile') != profile:
            continue
        for field in ('draft', 'previousDraft'):
            if field in row:
                order_path, order_sha = _pin(row[field])
                if _path_key(order_path) == _path_key(draft) and order_sha == draft_digest:
                    matches.append((key, field, row))
    if len(matches) != 1:
        raise ValueError('Installation receipt does not bind exactly one check to these draft bytes')
    key, field, row = matches[0]
    status = row.get('draftAdmission')
    if type(status) is not str or re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', status) is None:
        raise ValueError('Installation receipt lacks a valid recorded draft status')
    for role, source in (('configuration', 'config'), ('scenario', 'scenario')):
        if role in row:
            pinned, digest = _pin(row[role])
            declared, _ = primary[source]
            if _path_key(pinned) == _path_key(declared):
                primary[source] = (declared, digest)
    return {'status': status, 'installation': {'path': str(path), 'sha256': expected},
            'draft': {'path': str(draft), 'sha256': draft_digest}, 'profileCheck': key, 'binding': field}


def _file_row(path, expected, role, status):
    row = {'path': str(path), 'role': role, 'status': status}
    if expected is not None:
        row['expectedSha256'] = expected
    return row


def _observe(path, expected, role, capture_limit=None):
    row = _file_row(path, expected, role, 'missing')
    try:
        observed, raw = _snapshot(path, capture_limit)
    except FileNotFoundError:
        return row, None
    except FileObservationError as error:
        return {**row, 'status': error.status, 'reason': str(error)}, None
    except OSError as error:
        return {**row, 'status': 'unreadable', 'osError': getattr(error, 'winerror', None) or error.errno}, None
    status = 'observed' if expected is None else 'matched' if expected == observed else 'changed'
    return {**row, 'status': status, 'observedSha256': observed}, raw


def _configuration(raw, edition):
    value = _object(raw, 'configuration')
    if value.get('game_edition') != edition:
        raise ValueError('Configuration game edition differs from the draft')
    mo2 = _local_path(value.get('mo2'))
    return (_local_path(value.get('mo2_ini', mo2 / 'ModOrganizer.ini')),
            _local_path(value.get('profiles')), value.get('root_builder_data'), value.get('bridge_token'))


def _root_builder(directory):
    if directory is None:
        return {'status': 'not-configured'}
    try:
        directory = _local_path(directory)
        _directory_chain(directory)
        try:
            (directory / 'BuildData.json').lstat()
        except FileNotFoundError:
            try:
                _checked_info(directory / 'Backup', directory=True)
            except FileNotFoundError:
                return {'status': 'backup-missing', 'path': str(directory)}
            return {'status': 'clear', 'path': str(directory)}
        return {'status': 'active-build-marker', 'path': str(directory)}
    except (ValueError, OSError):
        return {'status': 'unavailable'}


def review(draft, installation=None, installation_sha256=None):
    draft = _local_path(draft)
    digest, raw = _snapshot(draft, _JSON_LIMIT)
    value = _object(raw, 'draft')
    identifier, edition = value.get('id'), value.get('gameEdition')
    if (value.get('mode') != 'automatic' or edition not in ('se', 'vr') or type(identifier) is not str
            or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', identifier) is None):
        raise ValueError('Expected an automatic SE or VR draft with a valid order ID')
    profile = _profile_name(value.get('profile'))
    primary = {role: (_local_path(value.get(role)), None) for role in ('config', 'scenario')}
    roles = {_path_key(path): role for role, (path, _) in primary.items()}
    if len(roles) != len(primary) or _path_key(draft) in roles:
        raise ValueError('Configuration, scenario and draft must have distinct paths')
    recorded = _recorded(installation, installation_sha256, draft, digest, profile, primary)
    pins = value.get('inputs')
    if type(pins) is not list or not 1 <= len(pins) <= 512:
        raise ValueError('Draft must declare between 1 and 512 input pins')
    inputs = {}
    for pin in pins:
        path, expected = _pin(pin)
        key = _path_key(path)
        if key in inputs or key == _path_key(draft):
            raise ValueError('Duplicate draft input path or self-pin')
        inputs[key] = path, expected
        if key in roles:
            role = roles[key]
            declared, earlier = primary[role]
            if earlier is not None and earlier != expected:
                raise ValueError(f'Draft {role} pin conflicts with the installation receipt')
            primary[role] = declared, expected

    config, config_raw = _observe(*primary['config'], 'config', _JSON_LIMIT)
    current = {'files': [config], 'profile': {'status': 'unavailable', 'requested': profile},
               'rootBuilder': {'status': 'unavailable'}}
    ini, profiles, root_data, token = None, None, None, None
    if config['status'] in ('matched', 'observed'):
        try:
            ini, profiles, root_data, token = _configuration(config_raw, edition)
        except ValueError as error:
            config.update(status='invalid', reason=str(error))
    if isinstance(token, str) and token:
        token_path = primary['config'][0].parent / Path(token)
        secret = _path_key(Path(os.path.normpath(token_path)))
        if secret in roles or secret in inputs or secret == _path_key(ini) or secret == _path_key(draft):
            raise ValueError('A private configuration credential cannot be reviewed as a draft input')
    if ini is not None:
        key = _path_key(ini)
        if key in roles or key == _path_key(draft):
            config.update(status='invalid', reason='MO2 INI conflicts with another evidence role')

    files = current['files']
    declarations = [(*primary['scenario'], 'scenario')]
    declarations.extend((path, expected, 'input') for key, (path, expected) in inputs.items()
                        if key not in roles and (ini is None or key != _path_key(ini)))
    if config['status'] not in ('matched', 'observed'):
        files.extend(_file_row(*entry, 'not-inspected') for entry in declarations)
    else:
        files.extend(_observe(*entry)[0] for entry in declarations)
        current['rootBuilder'] = _root_builder(root_data)
        ini_row, ini_raw = _observe(ini, inputs.get(_path_key(ini), (ini, None))[1], 'mo2-ini', PROFILE_INI_LIMIT)
        files.append(ini_row)
        if ini_raw is not None:
            try:
                persisted = selected_profile_bytes(ini_raw)
                current['profile']['persisted'] = persisted
                _directory_chain(profiles / profile)
                current['profile']['status'] = 'matches' if persisted == profile else 'mismatch'
            except (ValueError, OSError) as error:
                current['profile']['reason'] = (str(error) if isinstance(error, ValueError)
                                                else 'Requested profile directory cannot be read')

    consistent = (all(item['status'] in ('matched', 'observed') for item in current['files'])
                  and current['profile']['status'] == 'matches'
                  and current['rootBuilder']['status'] in ('clear', 'not-configured'))
    return {'schemaVersion': 1, 'orderId': identifier, 'gameEdition': edition,
            'status': 'checks-passed' if consistent else 'blocked', 'authorizesRun': False,
            'draft': {'path': str(draft), 'sha256': digest}, 'current': current, 'recordedAdmission': recorded}


def main(argv):
    parser = argparse.ArgumentParser(prog='skyrim-autotest review-draft')
    parser.add_argument('--draft', type=Path, required=True)
    parser.add_argument('--installation', type=Path)
    parser.add_argument('--installation-sha256')
    args = parser.parse_args(argv)
    result = review(args.draft, args.installation, args.installation_sha256)
    print(json.dumps(result, indent=2))
    return 0 if result['status'] == 'checks-passed' else 2
