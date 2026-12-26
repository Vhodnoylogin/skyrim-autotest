"""Verify the local save mapping using DevBench files or the optional VR observer."""
import copy
import re
from . import inspect_extension
from .api_contract import supports

VR_NONCE_MODE = 'vr-native-nonce/1'
ALIAS = '__MO_Saves'
FILES = 'devbench-files'
TOKEN = re.compile(r'[0-9a-f]{32}\Z')
_SHA256 = re.compile(r'[0-9a-f]{64}\Z')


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
    if edition == 'vr':
        from .vr_save_mapping import staged_pins
        pins = staged_pins(configuration.get('vr_save_mapping'))
    else:
        pins = _se_pin(state)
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
    from .vr_save_mapping import read_native
    return read_native(backend, marker, nonce, expected_directory, game, port, modules)
