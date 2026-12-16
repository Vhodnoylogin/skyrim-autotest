"""Read-only verification of one exact Skyrim Autotest distribution set."""

import hashlib
import json
import ntpath
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import stat
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from skyrim_autotest import __version__, executor_sources
from skyrim_autotest.restart_budget import digest


_MAX_FILES = 4096
_MAX_MANIFEST = 2 * 1024**2
_MAX_ARTIFACT = 128 * 1024**2
_MAX_MEMBER = 32 * 1024**2
_MAX_EXPANDED = 256 * 1024**2
_SHA256 = re.compile(r'[0-9a-f]{64}')
_UNSAFE_CHARACTER = re.compile(r'[<>:"\\|?*\x00-\x1f\x7f]')
_CATALOGUE_SUFFIXES = {'.py', '.h', '.json'}
_SOURCE_SUFFIXES = {*_CATALOGUE_SUFFIXES, '.cmd', '.cpp', '.js', '.lock', '.lua', '.md', '.psc', '.toml', '.txt'}
_GUIDE_NAMES = ('START-HERE.md', 'PROMPT.txt', 'test-plan.example.json')
_PACKAGE = PurePosixPath('skyrim_autotest')
_PACKAGE_ROOT = Path(executor_sources.__file__).parent
_MIRRORED_DOCS = (b'(../skyrim_autotest/examples/', b'(../examples/')
_WINDOWS_RESERVED = getattr(ntpath, 'isreserved', lambda name: PureWindowsPath(name).is_reserved())


def _is_hash(value):
    return isinstance(value, str) and _SHA256.fullmatch(value) is not None


def _regular(path, *, directory=False):
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        kind = stat.S_ISDIR if item != path or directory else stat.S_ISREG
        if not kind(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError(f'Nonregular distribution entry: {item}')
    return info


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate manifest member: {key}')
        result[key] = value
    return result


def _safe_name(name):
    return (isinstance(name, str) and 0 < len(name) <= 512 and not _UNSAFE_CHARACTER.search(name)
            and all(part and part not in ('.', '..') and part == part.rstrip(' .')
                    and not _WINDOWS_RESERVED(part) for part in name.split('/')))


def _source_name(name):
    path = PurePosixPath(name)
    return (name in {'LICENSE', 'tools/polygon/LICENSE', 'tools/polygon/board.html'}
            or path.suffix in _SOURCE_SUFFIXES
            or (path.suffix == '.inl' and path.parts[0] == 'native'))


def _manifest(path, expected):
    if not _is_hash(expected):
        raise ValueError('A lowercase SHA-256 pin for the distribution manifest is required')
    if not 0 < _regular(path).st_size <= _MAX_MANIFEST:
        raise ValueError('Distribution manifest exceeds its read budget or is empty')
    with path.open('rb') as stream:
        raw = stream.read(_MAX_MANIFEST + 1)
    if len(raw) > _MAX_MANIFEST or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Distribution manifest differs from its pinned SHA-256')
    value = json.loads(raw.decode('utf-8'), object_pairs_hook=_object)
    if (not isinstance(value, dict) or set(value) != {
            'schemaVersion', 'version', 'pythonRuntimeDependencies', 'artifacts', 'sourceFiles'}
            or type(value['schemaVersion']) is not int or value['schemaVersion'] != 1
            or value['version'] != __version__ or value['pythonRuntimeDependencies'] != []):
        raise ValueError('Unsupported distribution manifest, version or Python dependencies')
    files = value['sourceFiles']
    if (not isinstance(files, dict) or not 0 < len(files) <= _MAX_FILES
            or any(not _safe_name(name) or not _is_hash(sha256) for name, sha256 in files.items())
            or any(not _source_name(name) for name in files)
            or len({name.casefold() for name in files}) != len(files)
            or not {'LICENSE', 'dependencies.json', 'run.py', *('agent-kit/' + name for name in _GUIDE_NAMES)} <= files.keys()):
        raise ValueError('Invalid, colliding or incomplete portable source file manifest')
    return value


def _artifact_rows(rows):
    expected = {f'skyrim-autotest-{__version__}-portable.zip': 'portable',
                f'skyrim-autotest-{__version__}-agent-kit.zip': 'agent-kit',
                f'skyrim_autotest-{__version__}-py3-none-any.whl': 'wheel'}
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError('Distribution requires exactly the portable, wheel and agent kit artifacts')
    result = {}
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {'name', 'sha256', 'size'}
                or not isinstance(row['name'], str) or row['name'] not in expected or not _is_hash(row['sha256'])
                or type(row['size']) is not int or not 0 < row['size'] <= _MAX_ARTIFACT):
            raise ValueError('Invalid distribution artifact name, size or SHA-256')
        role = expected[row['name']]
        if role in result:
            raise ValueError(f'Duplicate {role} distribution artifact')
        result[role] = row
    return result


def _inventory(archive, *, portable):
    entries = archive.infolist()
    if not 0 < len(entries) <= _MAX_FILES or sum(info.file_size for info in entries) > _MAX_EXPANDED:
        raise ValueError('Distribution archive exceeds its expanded read budget or is empty')
    names, files, docs = set(), {}, {}
    for info in entries:
        name = info.filename
        if (name != info.orig_filename or not _safe_name(name) or name.casefold() in names
                or stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                or info.external_attr & 0x410 or info.flag_bits & 1
                or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or info.file_size > _MAX_MEMBER):
            raise ValueError(f'Unsafe, colliding or oversized distribution archive member: {name!r}')
        names.add(name.casefold())
        with archive.open(info) as member:
            if portable and PurePosixPath(name).parent == PurePosixPath('docs') and name.endswith('.md'):
                raw = member.read()
                docs[str(_PACKAGE / name)] = hashlib.sha256(raw.replace(*_MIRRORED_DOCS)).hexdigest()
                files[name] = hashlib.sha256(raw).hexdigest()
            else:
                files[name] = hashlib.file_digest(member, 'sha256').hexdigest()
    if any(str(parent).casefold() in names for name in files for parent in PurePosixPath(name).parents):
        raise ValueError('Unsafe distribution archive file and directory collision')
    return files, docs


def _archive(path, pin, *, portable=False):
    original = _regular(path)
    if original.st_size != pin['size']:
        raise ValueError(f'Distribution artifact size differs: {path.name}')
    with path.open('rb') as stream:
        if not os.path.samestat(os.fstat(stream.fileno()), original):
            raise ValueError(f'Distribution artifact changed while opening: {path.name}')
        if hashlib.file_digest(stream, 'sha256').hexdigest() != pin['sha256']:
            raise ValueError(f'Distribution artifact SHA-256 differs: {path.name}')
        try:
            with ZipFile(stream) as archive:
                contents = _inventory(archive, portable=portable)
        except (BadZipFile, RuntimeError) as error:
            raise ValueError(f'Could not verify distribution archive: {path.name}') from error
    verified = _regular(path)
    if (not os.path.samestat(verified, original) or verified.st_size != original.st_size
            or verified.st_mtime_ns != original.st_mtime_ns):
        raise ValueError(f'Distribution artifact changed while verifying: {path.name}')
    return contents


def _wheel_contents(files, docs):
    payload = dict(docs)
    for name, pin in files.items():
        path = PurePosixPath(name)
        if _PACKAGE in path.parents:
            payload[name] = pin
        elif path.parent in (PurePosixPath('agent-kit'), PurePosixPath('integrations')):
            payload[str(_PACKAGE / path)] = pin
    payload[str(_PACKAGE / 'docs/dependencies.json')] = files['dependencies.json']
    info = f'skyrim_autotest-{__version__}.dist-info/'
    payload[info + 'licenses/LICENSE'] = files['LICENSE']
    metadata = {info + filename for filename in ('METADATA', 'WHEEL', 'entry_points.txt', 'RECORD')}
    return payload, metadata


def verify_bundle(distribution: Path, manifest_sha256: str) -> dict:
    """Bind all three package bytes and this verifier's executor catalogue."""
    distribution = Path(distribution).absolute()
    if '..' in distribution.parts:
        raise ValueError('Distribution must be an unambiguous directory path')
    _regular(distribution, directory=True)
    manifest_path = distribution / 'manifest.json'
    manifest = _manifest(manifest_path, manifest_sha256)
    rows = _artifact_rows(manifest['artifacts'])
    expected = manifest['sourceFiles']
    catalogue = {path.name: pin for name, pin in expected.items()
                 if (path := PurePosixPath(name)).parent == _PACKAGE and path.suffix in _CATALOGUE_SUFFIXES}
    executor_sources.require_current(_PACKAGE_ROOT, catalogue,
                                     'Executing package differs from the pinned release executor catalogue')
    portable, docs = _archive(distribution / rows['portable']['name'], rows['portable'], portable=True)
    if portable != expected:
        raise ValueError('Portable archive contents differ from the complete source manifest')
    kit, _ = _archive(distribution / rows['agent-kit']['name'], rows['agent-kit'])
    kit_expected = {**expected, **{name: expected['agent-kit/' + name] for name in _GUIDE_NAMES}}
    if kit != kit_expected:
        raise ValueError('Agent kit archive differs from portable source and mirrored guide')
    wheel, _ = _archive(distribution / rows['wheel']['name'], rows['wheel'])
    wheel_expected, metadata = _wheel_contents(expected, docs)
    if (wheel.keys() != wheel_expected.keys() | metadata
            or any(wheel[name] != pin for name, pin in wheel_expected.items())):
        raise ValueError('Wheel archive contents differ from the pinned source, documentation or executor catalogue')
    _manifest(manifest_path, manifest_sha256)
    return {'manifestSha256': manifest_sha256, 'executorSourceSha256': digest(catalogue),
            'artifacts': manifest['artifacts'], 'version': manifest['version']}
