"""Read an owned nonce using DevBench files (SE/VR) or the pinned VR observer."""

import copy
from pathlib import Path
import re
import time

from .session_guard import Blocked
from .api_contract import supports
from . import inspect_extension
from .scenarios import json_equal


MODE = 'vr-native-nonce/1'
PROTOCOL = 'autotest-vr-save-mapping/1'
PROVIDER = 'autotest_vr_save_mapping'
MODULE = 'AutotestVRSaveMapping.dll'
ALIAS = '__MO_Saves'
FILES = 'devbench-files'
TOKEN = re.compile(r'[0-9a-f]{32}\Z')
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')
INPUT_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['kind', 'action'],
    'properties': {
        'kind': {'const': PROVIDER}, 'action': {'enum': ['capabilities', 'mapping_probe']},
        'marker': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'},
        'nonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'},
    },
}


def staged_pins(value):
    if (type(value) is dict and set(value) == {'mode', 'devbenchSha256'} and value['mode'] == FILES
            and type(value['devbenchSha256']) is str and _SHA256.fullmatch(value['devbenchSha256'])):
        return {'devbench.dll': value['devbenchSha256']}
    if (type(value) is not dict or set(value) != {'devbenchSha256', 'providerSha256'}
            or any(type(pin) is not str or not _SHA256.fullmatch(pin) for pin in value.values())):
        raise ValueError('vr_save_mapping requires exact DevBench and VR save mapping DLL SHA-256 pins or explicit devbench-files mode')
    return {'devbench.dll': value['devbenchSha256'], MODULE.casefold(): value['providerSha256']}


def _check_receipt(receipt, action, game):
    expected = {'protocol': PROTOCOL, 'action': action, 'edition': 'vr', 'alias': ALIAS,
                'readOnly': True, 'ok': True, 'exactBytes': 32, 'pid': game['pid'],
                'createdFileTime100ns': game['birth']}
    if type(receipt) is not dict or not all(json_equal(value, receipt.get(key)) for key, value in expected.items()):
        reason = receipt.get('reason') if type(receipt) is dict and receipt.get('ok') is False else None
        if type(reason) is str and re.fullmatch(r'[a-z0-9_]{1,80}', reason):
            raise ValueError('VR save mapping provider refused the request: ' + reason)
        raise ValueError('VR save mapping receipt has the wrong contract or process identity')


def _se_pin(state):
    from pathlib import PureWindowsPath
    cfg = state['configuration']
    host = PureWindowsPath('SKSE/Plugins/devbench.dll')
    pins = {row['sha256'] for key, path in (('staged_plugins', 'destination'), ('vfs_pins', 'path'))
            for row in cfg.get(key, ()) if PureWindowsPath(row[path]) == host and not row.get('absent')}
    if not pins:
        pins = [digest for path, digest in state.get('preflight', {}).get('dlls', {}).items()
                if PureWindowsPath(path).name.casefold() == 'devbench.dll']
    if len(pins) != 1 or not _SHA256.fullmatch(str(next(iter(pins)))):
        raise ValueError('SE save mapping needs one DevBench.dll SHA-256 pin')
    return {'devbench.dll': next(iter(pins))}


def _read_files(backend, marker, nonce, directory):
    from .owned_saves import save_listing

    stem = 'Autotest_Map_' + marker
    shadow = directory / (stem + '.probe')
    if (directory.is_symlink() or directory.exists() and getattr(directory.lstat(), 'st_file_attributes', 0) & 0x400
            or shadow.is_symlink() or shadow.exists()):
        raise ValueError('MO2 alias redirected or nonce visible outside the owned mapping')
    listing = backend.call('game', {'action': 'list', 'filter': stem, 'limit': 2})
    save_listing(backend.s.state, listing, None, alias_only=True)
    expected = {'root': 'mygames', 'path': ALIAS + '/' + shadow.name, 'encoding': 'text'}
    # Only the unpredictable filename goes to the game. Compare the nonce locally.
    receipt = backend.call('files', {'action': 'read', **expected})
    if (type(receipt) is not dict or any(receipt.get(k) != v for k, v in expected.items())
            or type(receipt.get('bytes')) is not int or receipt['bytes'] != 32 or receipt.get('content') != nonce
            or 'error' in receipt or receipt.get('incomplete', False) is not False
            or receipt.get('truncated', False) is not False or receipt.get('ok', True) is not True):
        raise ValueError('DevBench files did not read the exact owned nonce')
    return {'listing': listing, 'read': receipt}


def read_probe(backend, marker, nonce, expected_directory):
    """Recheck the loaded provider and its read-only mapping for each guarded use."""
    state = backend.s.state
    game, port = copy.deepcopy(state.get('game')), state.get('port')
    configuration = state['configuration']
    edition = configuration.get('game_edition')
    if (edition not in ('se', 'vr') or not game or type(port) is not int
            or any(type(token) is not str or TOKEN.fullmatch(token) is None for token in (marker, nonce))):
        raise ValueError('Save mapping requires an owned endpoint and exact nonce tokens')
    pins = staged_pins(configuration.get('vr_save_mapping')) if edition == 'vr' else _se_pin(state)
    files = len(pins) == 1
    if files and not supports(state, 'saveFiles'):
        raise ValueError('DevBench files.read and game.list required for save mapping')
    modules = {name: inspect_extension._module(backend, game, {'basename': name, 'sha256': digest})
               for name, digest in pins.items()}
    if files:
        receipt = _read_files(backend, marker, nonce, expected_directory)
        backend.remaining()
        if game != state.get('game') or port != state.get('port'):
            raise ValueError('Owned endpoint changed during save mapping')
        return {'mode': FILES, 'game': game, 'port': port, 'modules': modules, **receipt}
    previous = state.get('vrSaveMappingAdmission', {})
    if previous.get('game') != game or previous.get('port') != port:
        registry = backend.call('inspect', {'kind': 'extensions'})
        descriptor = inspect_extension.require_registration(registry, PROVIDER, INPUT_SCHEMA)
        if descriptor.get('version') != '1.0.0':
            raise ValueError('VR save mapping provider returned an unsupported descriptor version')
        capabilities = backend.call('inspect', {'kind': PROVIDER, 'action': 'capabilities'})
        _check_receipt(capabilities, 'capabilities', game)
        previous = {'game': game, 'port': port, 'modules': modules,
                    'descriptor': descriptor, 'capabilities': capabilities}
        backend.s.log('vr-save-mapping-provider-qualified', admission=previous)
    elif previous.get('modules') != modules:
        raise ValueError('VR save mapping modules changed in the owned process')
    receipt = backend.call('inspect', {'kind': PROVIDER, 'action': 'mapping_probe', 'marker': marker, 'nonce': nonce})
    _check_receipt(receipt, 'mapping_probe', game)
    directory = receipt.get('nativeDirectory')
    if (receipt.get('marker') != marker or receipt.get('nonce') != nonce or type(directory) is not str or
            not Path(directory).is_absolute() or Path(directory).resolve() != expected_directory.resolve()):
        raise ValueError('Native VR save alias did not read the exact prelaunch nonce through the default path')
    backend.remaining()
    if state.get('game') != game or state.get('port') != port:
        raise ValueError('Owned VR endpoint changed during save mapping')
    state['vrSaveMappingAdmission'] = previous
    backend.s.save()
    return receipt


def qualify(session):
    """Reject a bad mapping after shared world readiness, before probe gameplay."""
    if session.state.get('ownedSaveMappingProbe', {}).get('kind') != MODE:
        return
    from .owned_saves import directory
    from .platform import Backend

    session.phase('qualify-vr-save-mapping', 20)
    try:
        backend = Backend(session, time.monotonic() + 18)
        directory(backend)
    except (OSError, RuntimeError, ValueError) as error:
        session.log('vr-save-mapping-refused', reason=str(error))
        raise Blocked('VR owned save directory qualification failed: ' + str(error)) from error
