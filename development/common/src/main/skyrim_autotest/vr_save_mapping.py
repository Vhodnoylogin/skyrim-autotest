"""Prove a VR process can read a fresh nonce through MO2's local-save alias."""

import copy
from pathlib import Path
import re
import time

from .session_guard import Blocked
from . import inspect_extension
from .scenarios import json_equal


MODE = 'vr-native-nonce/1'
PROTOCOL = 'autotest-vr-save-mapping/1'
PROVIDER = 'autotest_vr_save_mapping'
MODULE = 'AutotestVRSaveMapping.dll'
ALIAS = '__MO_Saves'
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
    if (type(value) is not dict or set(value) != {'devbenchSha256', 'providerSha256'}
            or any(type(pin) is not str or not _SHA256.fullmatch(pin) for pin in value.values())):
        raise ValueError('vr_save_mapping requires exact DevBench and VR save mapping DLL SHA-256 pins')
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


def read_probe(backend, marker, nonce, expected_directory):
    """Recheck the loaded provider and its read-only mapping for each guarded use."""
    state = backend.s.state
    game, port = copy.deepcopy(state.get('game')), state.get('port')
    configuration = state['configuration']
    if (configuration.get('game_edition') != 'vr' or not game or type(port) is not int
            or any(type(token) is not str or TOKEN.fullmatch(token) is None for token in (marker, nonce))):
        raise ValueError('VR save mapping requires an owned VR endpoint and exact nonce tokens')
    pins = staged_pins(configuration.get('vr_save_mapping'))
    modules = {name: inspect_extension._module(backend, game, {'basename': name, 'sha256': digest})
               for name, digest in pins.items()}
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
