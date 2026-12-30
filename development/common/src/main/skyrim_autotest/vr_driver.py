"""Pinned OpenVR adapter, upstream inputs and settings for VR sessions."""
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import urllib.request
import zipfile

from .storage import atomic_write, json_checks

from . import installation
from .session_guard import Blocked


PACKAGE = Path(__file__).resolve().parent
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
    'dllSha256': '21b2b49dd137ccdc9bed2631bde0243a64e47f29cddc5d322b4e701457fe9413',
    'protocolVersion': 2,
    'commit': 'dedb8ab33fc46b25ecee191f882951c064422505',
    'sdkHeaderSha256': '2d0f91ea9bfe0ef1a60d0010f7a8fb8b4ce8bed759803c135ce4f185bdf4a9ab',
    'ownProtocolSha256': 'b6230e0f6bcd93cfaa6b8048dbddb6a874d887c033425cd69733e5545d931218',
    'protocolV2Sha256': 'd7fe73422fb3930c7b241933b1cf08132732fbcf7bdb04851cc75e7345496a13',
    'sourceCatalogueSha256': '0693f0a69a1b072ccd427127eaa855b9aa4c18677f5156d4456a96cb67ea30df',
    'buildScriptSha256': '2edc59f2c1f69ce5eba82f3c1701e17bf8826ca79aa70a2889b7beb41d6e3af8',
}
INPUTS = {'autotest_protocol.h': 'ownProtocolSha256', 'driver_protocol_v2.h': 'protocolV2Sha256',
          'driver_sources.json': 'sourceCatalogueSha256', 'build_driver.py': 'buildScriptSha256'}

ARCHIVE = 'dependencies/driver-dedb8ab.zip'
ARCHIVE_URL = f"https://raw.githubusercontent.com/{REPOSITORY}/{BUILD['commit']}/null%20driver.zip"
ARCHIVE_SHA256 = '4a4015b710e0b764f4d61ad642e3e3dbba59e5100749e43e7853e1f4e6fe41bd'
STOCK_DLL_SHA256 = '798a148e3579bb790070d1800b0c753d814acdf46c010984f6c81969fd71b939'
ARCHIVE_LIMIT = 64 * 1024 * 1024


def bundled():
    # Deleting even the entire driver directory from an MO2 installation
    # must not switch it to the external build or to a network download.
    return installation.application() is not None or os.path.lexists(PACKAGE / DIRECTORY)


def manifest():
    return dict(BUILD, distribution='bundled', resources=dict(RESOURCES))


def bundle_sha256():
    data = json.dumps(manifest(), sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(data).hexdigest()


def qualification_proof(state):
    """Replay either input set from its own evidence, never substitute one for the other."""
    driver = state.get('driverManifest') or {}
    if 'qualificationBundledDriverSha256' in state or 'distribution' in driver:
        if ('qualificationDriverArchiveSha256' in state or driver != manifest()
                or state.get('driverBackend') != 'file'
                or state.get('qualificationBundledDriverSha256') != bundle_sha256()):
            raise ValueError('VR qualification lacks the verified bundled driver and settings')
        return dict(bundledDriverSha256=bundle_sha256(), fileAdapterSha256=BUILD['dllSha256'])
    if state.get('qualificationDriverArchiveSha256') != ARCHIVE_SHA256:
        raise ValueError('VR qualification lacks the verified stock driver archive pin')
    return dict(stockDriverArchiveSha256=ARCHIVE_SHA256)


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


def stock_archive(runtime, *, download=False):
    """Use the same bounded, pinned bytes for packaging, staging and recovery."""
    path = Path(runtime) / ARCHIVE
    try:
        raw = _read_member(runtime, ARCHIVE, ARCHIVE_LIMIT, allow_missing=True)
        acquired = False
    except FileNotFoundError as error:
        if not download:
            raise Blocked('Pinned stock VR driver archive is not prepared: ' + str(path)) from error
        with urllib.request.urlopen(ARCHIVE_URL, timeout=30) as stream:
            raw = stream.read(ARCHIVE_LIMIT + 1)
        acquired = True
    if len(raw) > ARCHIVE_LIMIT or hashlib.sha256(raw).hexdigest() != ARCHIVE_SHA256:
        raise Blocked('Pinned driver archive hash mismatch or archive exceeds its size bound: ' + str(path))
    if acquired:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            atomic_write(path, raw)
        except FileExistsError:
            # Never overwrite a file created while the download was in flight.
            return stock_archive(runtime)
    return raw


def stock_binary(archive):
    name = 'null/' + DLL
    if archive.namelist().count(name) != 1:
        raise Blocked('Expected one pinned stock driver DLL')
    data = archive.read(name)
    if hashlib.sha256(data).hexdigest() != STOCK_DLL_SHA256:
        raise Blocked('Pinned driver DLL hash mismatch')
    return data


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


def upstream_payload(raw, *, stock):
    """The legacy Devkit route uses the stock tree. A file run uses settings only."""
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        binary = stock_binary(archive)
        if not stock:
            return settings(archive)
        files = {DLL: binary}
        for name in archive.namelist():
            if name.endswith('/') or name == 'null/' + DLL:
                continue
            path = Path(name)
            if not name.startswith('null/') or '..' in path.parts or ':' in name or '\\' in name:
                raise Blocked('Unsafe pinned driver archive member')
            files[path.relative_to('null').as_posix()] = archive.read(name)
        return files


def source_inputs():
    """Pin both protocol headers, the build recipe and every upstream source."""
    inputs = {name: read_pinned(PACKAGE, name, BUILD[key]) for name, key in INPUTS.items()}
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
        raise Blocked('External driver adapter is stale or source catalogue differs. Run build-driver')
    try:
        adapter = read_pinned(runtime, EXTERNAL + 'driver_null.dll', receipt.get('dllSha256'))
    except Blocked as exc:
        raise Blocked('External driver adapter is stale. Run build-driver') from exc
    return receipt, adapter


def translation_units(catalogue):
    names = catalogue['files']
    if not names or any(Path(name).name != name or '/' in name or '\\' in name or ':' in name
                        or name in ('.', '..') for name in names):
        raise ValueError('Driver catalogue must contain flat file names')
    return sorted(name for name in names if name.endswith('.cpp'))


def payload():
    """Read only the three verified files for this session. No cache writes."""
    source_inputs()
    return {name: read_pinned(PACKAGE, DIRECTORY + '/' + name, digest)
            for name, digest in {**RESOURCES, DLL: BUILD['dllSha256']}.items()}


def verify_staged(driver, *, dll_sha256=None):
    """Recheck the bytes in the active runtime, including the two settings files."""
    for name, digest in {**RESOURCES, DLL: BUILD['dllSha256'] if dll_sha256 is None else dll_sha256}.items():
        read_pinned(driver, name, digest)
    if os.path.lexists(driver / (DLL + '.sig')):
        raise Blocked('Original VR driver signature is present during virtual input')
