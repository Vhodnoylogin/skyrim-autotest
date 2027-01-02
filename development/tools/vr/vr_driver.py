"""Validate the pinned sources, build receipt and two packaged OpenVR settings."""
import hashlib
import json
from pathlib import Path
import stat

from .storage import json_checks


class Blocked(ValueError):
    """An expected build input could not be verified."""


PACKAGE = Path(__file__).resolve().parents[2] / 'products/autotest/adapters/vr'
DIRECTORY = 'virtual-vr'
REPOSITORY = 'DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit'
SOURCE = 'https://github.com/' + REPOSITORY
SDK_HEADER = 'https://raw.githubusercontent.com/ValveSoftware/openvr/v1.26.7/headers/openvr_driver.h'
EXTERNAL = 'dependencies/driver-build/'
DLL = 'bin/win64/driver_null.dll'
RESOURCES = {
    'driver.vrdrivermanifest': '6f1b77fe8c8a8a606fe5c7ade3ce1bf2333346509f68aef2c90a556115b3112f',
    'resources/settings/default.vrsettings': '0a721082c0a29dff2eacf1556c93f9dc5ed6ad47f439e7206545046e8f0631d4',
}
# These pins are part of the executor source proof. Never trust an adjacent
# manifest or a cache override to select the binary in an installed core.
BUILD = {
    'dllSha256': '111b19e74d370f23945316fc650b06f1e60d77252001b0a084b2e3bf7d0d6201',
    'protocolVersion': 2,
    'commit': '0ce091e25dc908c62867c9f27f12d623a9485f4b',
    'sdkHeaderSha256': '2d0f91ea9bfe0ef1a60d0010f7a8fb8b4ce8bed759803c135ce4f185bdf4a9ab',
    'ownProtocolSha256': 'b6230e0f6bcd93cfaa6b8048dbddb6a874d887c033425cd69733e5545d931218',
    'protocolV2Sha256': 'd7fe73422fb3930c7b241933b1cf08132732fbcf7bdb04851cc75e7345496a13',
    'sourceCatalogueSha256': '4d0aefcf0f046048865343064080317b41c8871a22e3af6dc9c3ba43995acd08',
    'buildScriptSha256': '0912c1d0ab3cb45eb7157b9db4a854cf91b0256494abcae11ffdd8331c2efd4b',
}
INPUTS = {'autotest_protocol.h': 'ownProtocolSha256', 'driver_protocol_v2.h': 'protocolV2Sha256',
          'driver_sources.json': 'sourceCatalogueSha256', 'build_driver.py': 'buildScriptSha256'}

ARCHIVE = 'dependencies/driver-0ce091e.zip'
ARCHIVE_SHA256 = '6945d28eabb4b25c2a42fde7abb9e52ecf6b76923d2f35965e0e06922e91b889'
ARCHIVE_LIMIT = 64 * 1024 * 1024


def _read_member(base, name, limit, *, allow_missing=False):
    """Check fixed members without following junctions or accepting extra bytes."""
    if Path(name).anchor or '..' in Path(name).parts or ':' in name:
        raise Blocked('Invalid VR driver member: ' + name)
    path = Path(base) / name
    try:
        for part in reversed(path.relative_to(base).parents):
            entry = (Path(base) / part).lstat()
            if not stat.S_ISDIR(entry.st_mode) or getattr(entry, 'st_file_attributes', 0) & 0x400:
                raise Blocked('Redirected VR driver directory: ' + name)
        entry = path.lstat()
        if (not stat.S_ISREG(entry.st_mode) or getattr(entry, 'st_file_attributes', 0) & 0x400
                or not 0 < entry.st_size <= limit):
            raise Blocked('Invalid VR driver member: ' + name)
        with path.open('rb') as stream:
            raw = stream.read(limit + 1)
    except OSError as exc:
        if allow_missing and isinstance(exc, FileNotFoundError):
            raise
        raise Blocked('Missing or unreadable VR driver member: ' + name) from exc
    if len(raw) != entry.st_size:
        raise Blocked('VR driver member changed while reading: ' + name)
    return raw


def read_pinned(base, name, digest, limit=1024 * 1024):
    raw = _read_member(base, name, limit)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise Blocked('VR driver SHA-256 mismatch: ' + name)
    return raw


def stock_archive(runtime):
    return read_pinned(runtime, ARCHIVE, ARCHIVE_SHA256, ARCHIVE_LIMIT)


def settings(archive):
    """Only these two upstream resources accompany our file adapter."""
    files = {}
    for name, pin in RESOURCES.items():
        key = 'null/' + name
        if archive.namelist().count(key) != 1:
            raise Blocked('Missing or duplicate virtual driver resource: ' + name)
        data = archive.read(key)
        if hashlib.sha256(data).hexdigest() != pin:
            raise Blocked('Unexpected virtual driver resource: ' + name)
        files[name] = data
    return files


def source_inputs():
    """Pin both protocol headers, the build recipe and every upstream source."""
    recipe = Path(__file__).resolve().parent
    inputs = {name: read_pinned(recipe if name == 'build_driver.py' else PACKAGE, name, BUILD[key])
              for name, key in INPUTS.items()}
    catalogue = json.loads(inputs['driver_sources.json'], **json_checks())
    if catalogue['schemaVersion'] != 1 or catalogue['commit'] != BUILD['commit']:
        raise Blocked('VR driver source catalogue differs from the pinned commit')
    return inputs, catalogue


def external_payload(runtime):
    """Return the bytes just verified, avoiding a second open between check and use."""
    raw = _read_member(runtime, EXTERNAL + 'manifest.json', 256 * 1024, allow_missing=True)
    receipt = json.loads(raw, **json_checks(error=Blocked))
    _, catalogue = source_inputs()
    if (type(receipt) is not dict or 'distribution' in receipt
            or type(receipt.get('protocolVersion')) is not int
            or any(receipt.get(k) != v for k, v in BUILD.items() if k != 'dllSha256')
            or receipt.get('source') != SOURCE + '.git' or receipt.get('sdkHeader') != SDK_HEADER
            or receipt.get('sourceFileHashes') != catalogue['files']
            or receipt.get('compilationSources') != translation_units(catalogue)):
        raise Blocked('External driver adapter is stale or source catalogue differs. Run tools.vr.build_driver')
    try:
        adapter = read_pinned(runtime, EXTERNAL + 'driver_null.dll', receipt.get('dllSha256'))
    except Blocked as exc:
        raise Blocked('External driver adapter is stale. Run tools.vr.build_driver') from exc
    return receipt, adapter


def translation_units(catalogue):
    names = catalogue['files']
    if not names or any(Path(name).name != name or '/' in name or '\\' in name or ':' in name
                        or name in ('.', '..') for name in names):
        raise ValueError('Driver catalogue must contain flat file names')
    return sorted(name for name in names if name.endswith('.cpp'))
