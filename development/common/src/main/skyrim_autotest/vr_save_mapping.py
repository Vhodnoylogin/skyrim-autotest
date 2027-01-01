"""Check the pinned native VR save observer and qualify the VR save directory."""

from pathlib import Path
import re
import time

from .session_guard import Blocked
from .save_mapping import ALIAS, FILES, NATIVE_ALIASES, VR_NONCE_MODE as MODE, _SHA256
from . import inspect_extension
from .semantic_companion import json_equal


PROTOCOL = 'autotest-vr-save-mapping/1'
PROVIDER = 'autotest_vr_save_mapping'
MODULE = 'AutotestVRSaveMapping.dll'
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


def read_native(backend, marker, nonce, expected_directory, game, port, modules):
    state = backend.s.state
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
    if session.state.get('ownedSaveMappingProbe', {}).get('kind') not in NATIVE_ALIASES:
        return
    from .owned_saves import directory
    from .platform_client import PlatformClient

    session.phase('qualify-vr-save-mapping', 20)
    try:
        backend = PlatformClient(session, time.monotonic() + 18)
        directory(backend)
    except (OSError, RuntimeError, ValueError) as error:
        session.log('vr-save-mapping-refused', reason=str(error))
        raise Blocked('VR owned save directory qualification failed: ' + str(error)) from error
