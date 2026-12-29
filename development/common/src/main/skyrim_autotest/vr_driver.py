"""Pinned, offline OpenVR file driver shipped with the VR core only."""
import hashlib
import json
import os
from pathlib import Path
import stat

from . import installation
from .session_guard import Blocked


PACKAGE = Path(__file__).resolve().parent
DIRECTORY = 'virtual-vr'
DLL = 'bin/win64/driver_null.dll'
RESOURCES = {
    'driver.vrdrivermanifest': '6f1b77fe8c8a8a606fe5c7ade3ce1bf2333346509f68aef2c90a556115b3112f',
    'resources/settings/default.vrsettings': '0a721082c0a29dff2eacf1556c93f9dc5ed6ad47f439e7206545046e8f0631d4',
}
# These pins are part of the executor source proof. Never trust an adjacent
# manifest or a cache override to select the binary in an installed core.
BUILD = {
    'dllSha256': '20b5c3b3d260d631e5ac4b88f952a18ff4498951b7da917dcaea45ad5c9b2939',
    'protocolVersion': 2,
    'commit': 'dedb8ab33fc46b25ecee191f882951c064422505',
    'sdkHeaderSha256': '2d0f91ea9bfe0ef1a60d0010f7a8fb8b4ce8bed759803c135ce4f185bdf4a9ab',
    'ownProtocolSha256': 'b6230e0f6bcd93cfaa6b8048dbddb6a874d887c033425cd69733e5545d931218',
    'protocolV2Sha256': 'd7fe73422fb3930c7b241933b1cf08132732fbcf7bdb04851cc75e7345496a13',
    'sourceCatalogueSha256': '0693f0a69a1b072ccd427127eaa855b9aa4c18677f5156d4456a96cb67ea30df',
    'buildScriptSha256': 'db47110a743c42d62a184df36cb1be3fa5e179d4f6474221eb727fea2e023a05',
}
INPUTS = {'autotest_protocol.h': 'ownProtocolSha256', 'driver_protocol_v2.h': 'protocolV2Sha256',
          'driver_sources.json': 'sourceCatalogueSha256', 'build_driver.py': 'buildScriptSha256'}


def bundled():
    # Deleting even the entire driver directory from an MO2 installation
    # must not switch it to the external build or to a network download.
    return installation.application() is not None or os.path.lexists(PACKAGE / DIRECTORY)


def manifest():
    return dict(BUILD, distribution='bundled', resources=dict(RESOURCES))


def bundle_sha256():
    data = json.dumps(manifest(), sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(data).hexdigest()


def qualification_proof(state, archive_sha256):
    """Replay either input set from its own evidence, never substitute one for the other."""
    driver = state.get('driverManifest') or {}
    if 'qualificationBundledDriverSha256' in state or 'distribution' in driver:
        if ('qualificationDriverArchiveSha256' in state or driver != manifest()
                or state.get('driverBackend') != 'file'
                or state.get('qualificationBundledDriverSha256') != bundle_sha256()):
            raise ValueError('VR qualification lacks the verified bundled driver and settings')
        return dict(bundledDriverSha256=bundle_sha256(), fileAdapterSha256=BUILD['dllSha256'])
    if state.get('qualificationDriverArchiveSha256') != archive_sha256:
        raise ValueError('VR qualification lacks the verified stock driver archive pin')
    return dict(stockDriverArchiveSha256=archive_sha256)


def read_pinned(base, name, digest, limit=1024 * 1024):
    """Check fixed members without following junctions or accepting extra bytes."""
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
        raise Blocked('Missing or unreadable VR driver member: ' + name) from exc
    if len(raw) != entry.st_size or hashlib.sha256(raw).hexdigest() != digest:
        raise Blocked('VR driver SHA-256 mismatch: ' + name)
    return raw


def payload():
    """Read only the three verified files for this session. No cache writes."""
    for name, key in INPUTS.items():
        read_pinned(PACKAGE, name, BUILD[key])
    return {name: read_pinned(PACKAGE, DIRECTORY + '/' + name, digest)
            for name, digest in {**RESOURCES, DLL: BUILD['dllSha256']}.items()}


def verify_staged(driver):
    """Recheck the bytes in the active runtime, including the two settings files."""
    for name, digest in {**RESOURCES, DLL: BUILD['dllSha256']}.items():
        read_pinned(driver, name, digest)
    if os.path.lexists(driver / (DLL + '.sig')):
        raise Blocked('Original VR driver signature is present during virtual input')
