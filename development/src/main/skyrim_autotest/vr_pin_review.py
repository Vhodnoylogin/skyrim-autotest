"""Offline review of replacement SteamVR image pins."""
import hashlib
import json
import os
from pathlib import Path
import re
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from . import vr_process_custody as custody
from . import vr_startup


APP_ID = '250820'
_BLOCKING_IMAGES = custody.IMAGES.keys() | vr_startup.GAMES
_TOKEN = re.compile(r'\s+|//[^\r\n]*|[{}]|"(?:\\[^\r\n]|[^"\\\r\n])*"')
_APP_FIELDS = {'appid', 'stateflags', 'installdir', 'buildid', 'targetbuildid'}
_VALVE_SUBJECT = 'CN=Valve Corp., O=Valve Corp., L=Bellevue, S=Washington, C=US'


def _tokens(text):
    end = 0
    for match in _TOKEN.finditer(text):
        if match.start() != end:
            raise ValueError('Malformed SteamVR app manifest')
        end = match.end()
        token = match.group()
        if not (token[0].isspace() or token.startswith('//')):
            yield token
    if end != len(text):
        raise ValueError('Malformed SteamVR app manifest')


def _manifest_fields(raw):
    tokens = _tokens(raw.decode('utf-8-sig'))
    if next(tokens, '').casefold() != '"appstate"' or next(tokens, '') != '{':
        raise ValueError('SteamVR app manifest requires one AppState section')
    fields = {}
    depth = 1
    for key in tokens:
        if key == '}':
            depth -= 1
            if depth == 0:
                if next(tokens, None) is not None:
                    raise ValueError('Unexpected data after SteamVR AppState')
                return fields
            continue
        value = next(tokens, '')
        if not key.startswith('"') or (value != '{' and not value.startswith('"')):
            raise ValueError('Malformed SteamVR AppState entry')
        name = key[1:-1].casefold()
        if depth == 1 and name in _APP_FIELDS:
            if value == '{' or name in fields:
                raise ValueError('Invalid or duplicate SteamVR AppState field: ' + name)
            fields[name] = re.sub(r'\\(["\\])', r'\1', value[1:-1])
        if value == '{':
            depth += 1
    raise ValueError('Unclosed SteamVR AppState section')


def _read_manifest(path, install_name, build):
    if path.resolve(strict=True) != path:
        raise ValueError('SteamVR app manifest is outside its declared installation path')
    with path.open('rb') as stream:
        raw = stream.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError('SteamVR app manifest exceeds 1 MiB')
    fields = _manifest_fields(raw)
    if (fields.get('appid') != APP_ID or fields.get('stateflags') != '4'
            or fields.get('installdir', '').casefold() != install_name.casefold()):
        raise ValueError('SteamVR AppState does not identify the complete registered installation')
    if fields.get('buildid') != build or fields.get('targetbuildid', '0') not in ('0', build):
        raise ValueError(f'SteamVR build differs from reviewed build {build}: '
                         f'{fields.get("buildid", "missing")} (target {fields.get("targetbuildid", "none")})')
    return hashlib.sha256(raw).hexdigest()


def _require_cold():
    from . import native

    try:
        rows = custody.inventory(native.processes())
    except custody.Refused as error:
        raise ValueError(str(error)) from error
    if not rows:
        raise ValueError('Process inventory unavailable during SteamVR pin review')
    for row in rows.values():
        if row['name'].casefold() in _BLOCKING_IMAGES:
            raise ValueError(f'SteamVR pin review requires a cold runtime: {row["name"]} PID {row["pid"]}')


def _signature(path):
    # The command and executable are fixed. The target path is data over stdin.
    system_root = os.environ.get('SystemRoot')
    if os.name != 'nt' or not system_root or not Path(system_root).is_absolute():
        raise ValueError('SteamVR signature review requires the local Windows trust provider')
    executable = Path(system_root) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    script = ("$ErrorActionPreference='Stop'; "
              "Import-Module (Join-Path $PSHOME 'Modules/Microsoft.PowerShell.Security/Microsoft.PowerShell.Security.psd1'); "
              "[Console]::InputEncoding=[Text.Encoding]::UTF8; "
              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "$signature=Get-AuthenticodeSignature -LiteralPath ([Console]::ReadLine()); "
              "$result=@{status=[string]$signature.Status; subject=$null}; "
              "if ($signature.SignerCertificate) {$result.subject=$signature.SignerCertificate.Subject}; "
              "$result | ConvertTo-Json -Compress")
    try:
        result = subprocess.run([str(executable), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', script],
                                input=str(path) + '\n', encoding='utf-8', errors='replace', capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=15)
        return json.loads(result.stdout.removeprefix('\ufeff'))
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise ValueError('Windows signature verification unavailable for ' + str(path)) from error


def _valve_signature(path, expected_hash):
    # Trust the bytes selected by the review even if Steam replaces the source
    # while the signature provider runs. Do not execute the temporary file.
    with TemporaryDirectory(prefix='autotest-steamvr-signature-') as directory:
        reviewed = Path(directory) / path.name
        copyfile(path, reviewed)
        if custody.digest(reviewed) != expected_hash:
            raise ValueError('SteamVR image changed before signature verification: ' + str(path))
        verification = _signature(reviewed)
        if custody.digest(reviewed) != expected_hash:
            raise ValueError('SteamVR review copy changed during signature verification: ' + str(path))
    if (not isinstance(verification, dict) or verification.get('status') != 'Valid'
            or verification.get('subject') != _VALVE_SUBJECT):
        raise ValueError('Changed SteamVR image requires a valid Valve signature: ' + str(path))
    return verification


def _snapshot(runtime):
    hashes = {}
    for name, (relative, _) in custody.IMAGES.items():
        path = runtime / relative
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('SteamVR image is outside its declared installation path: ' + str(path))
        hashes[name] = custody.digest(path)
    return hashes


def review(previous_config, openvr_registration, expected_build):
    """Return a reviewed custody fragment and its old/new inputs, without writing either."""
    if not re.fullmatch(r'[1-9][0-9]{0,19}', expected_build):
        raise ValueError('Expected SteamVR build must be a positive decimal ID')
    previous_bytes = previous_config.read_bytes()
    previous_document = json.loads(previous_bytes.decode('utf-8-sig'))
    if not isinstance(previous_document, dict):
        raise ValueError('Previous VR configuration must contain vr_process_custody')
    previous = custody.configuration(previous_document.get('vr_process_custody'), require_source=False)
    if previous['mode'] != custody.MODE:
        raise ValueError('SteamVR update review requires a previous exact custody policy')

    _require_cold()
    registration_digest = custody.digest(openvr_registration)
    paths, registered = vr_startup.registered_runtime(openvr_registration)
    try:
        vr_startup._startup_logs(paths)
    except vr_startup.Refused as error:
        raise ValueError(str(error)) from error
    runtime = registered.resolve(strict=True)
    if (custody.normalized(runtime) != custody.normalized(previous['runtime'])
            or runtime.parent.name.casefold() != 'common' or runtime.parent.parent.name.casefold() != 'steamapps'):
        raise ValueError('Previous custody policy and OpenVR must select the same Steam library installation')
    manifest = runtime.parent.parent / f'appmanifest_{APP_ID}.acf'
    manifest_digest = _read_manifest(manifest, runtime.name, expected_build)
    images = _snapshot(runtime)
    changes = {}
    for name, new_hash in images.items():
        old_hash = previous['images'][name]
        if old_hash != new_hash:
            relative = custody.IMAGES[name][0]
            changes[relative] = {'oldSha256': old_hash, 'newSha256': new_hash,
                                 'signature': _valve_signature(runtime / relative, new_hash)}

    _require_cold()
    if (_snapshot(runtime) != images or _read_manifest(manifest, runtime.name, expected_build) != manifest_digest
            or custody.digest(openvr_registration) != registration_digest
            or previous_config.read_bytes() != previous_bytes):
        raise ValueError('SteamVR review inputs changed during verification; review the new inputs separately')
    policy = {**previous, 'moduleSha256': custody.digest(custody.__file__), 'runtime': str(runtime), 'images': images}
    return {'vr_process_custody': policy,
            'steamvrReview': {'appId': APP_ID, 'buildId': expected_build, 'manifestSha256': manifest_digest,
                              'openvrPathsSha256': registration_digest,
                              'previousConfigSha256': hashlib.sha256(previous_bytes).hexdigest(),
                              'changedImages': changes}}
