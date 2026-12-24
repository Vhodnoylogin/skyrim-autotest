"""Read the file named by a committed image mapping in an exact owned process."""

from contextlib import ExitStack
import hashlib
import math
import ntpath
import re
import time


BASIS = 'unique mapped image and stable backing file'
IMAGE_LIMIT = 512 * 1024**2
MODULE_LIMIT = 4096
INVENTORY_PATH_LIMIT = 1024**2
MAX_PINNED_MODULES = 64
_DLL = re.compile(r'[a-z0-9][a-z0-9_. -]{0,251}\.dll')
_DIGEST = re.compile(r'[0-9a-f]{64}')
_NT_VOLUME = re.compile(r'\\Device\\HarddiskVolume[1-9][0-9]*\\.+', re.I)
_DOS_VOLUME = re.compile(r'[a-z]:|volume\{[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\}', re.I)
_FILE_ID = re.compile(r'[0-9a-f]{16}')
_NUMBER = re.compile(r'0|[1-9][0-9]{0,19}')
_BACKING_FIELDS = {'ntPath', 'physicalPath', 'volumeSerial', 'fileId', 'size', 'createdTime', 'lastWriteTime'}


def _match(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _absolute_path(path):
    return isinstance(path, str) and 0 < len(path) < 32767 and '\0' not in path and ntpath.isabs(path)


def _mapped_path(path, name):
    return (_match(_NT_VOLUME, path) and len(path) < 32767 and ntpath.basename(path).casefold() == name
            and not any(not part or part in ('.', '..') or any(ord(char) < 32 or char in '/:<>"|?*'
                                                               for char in part)
                        for part in path.split('\\')[1:]))


def _number(value, maximum=2**64 - 1, *, minimum=0):
    return _match(_NUMBER, value) and minimum <= int(value) <= maximum


def _matches_name(path, name):
    return _absolute_path(path) and ntpath.basename(path).casefold() == name


def _physical_path(path, name):
    if not _matches_name(path, name):
        return False
    drive, _ = ntpath.splitdrive(path)
    return _match(_DOS_VOLUME, drive.removeprefix('\\\\?\\'))


def _range(base, size):
    return (type(base) is int and type(size) is int and base > 0 and base % 4096 == 0
            and size > 0 and base + size < 2**64)


def _backing(info, name):
    return (type(info) is dict and info.keys() == _BACKING_FIELDS and _mapped_path(info['ntPath'], name)
            and _physical_path(info['physicalPath'], name) and _number(info['volumeSerial'])
            and _match(_FILE_ID, info['fileId']) and int(info['fileId'], 16) != 0
            and _number(info['createdTime']) and _number(info['lastWriteTime']))


def require_image(name, sha256, image):
    """Validate a retained mapped-image receipt independently of a live process."""
    if (not _match(_DLL, name) or not _match(_DIGEST, sha256) or type(image) is not dict
            or image.keys() != {'path', 'sha256', 'basis', 'backing', 'mapping'} or image['basis'] != BASIS
            or image['sha256'] != sha256 or not _matches_name(image['path'], name)
            or not _backing(info := image['backing'], name) or not _number(info['size'], IMAGE_LIMIT, minimum=1)
            or type(mapping := image['mapping']) is not dict or mapping.keys() != {'base', 'size'}
            or not all(_number(value, minimum=1) for value in mapping.values())
            or not _range(int(mapping['base']), int(mapping['size']))):
        raise ValueError(f'Invalid mapped module image evidence: {name}')


def _inventory(rows):
    if type(rows) is not list or not 1 <= len(rows) <= MODULE_LIMIT:
        raise ValueError('Complete bounded loaded module inventory unavailable')
    for row in rows:
        if (type(row) is not dict or row.keys() != {'name', 'path', 'base', 'size'}
                or not isinstance(row['name'], str) or not _matches_name(row['path'], row['name'].casefold())
                or not _range(row['base'], row['size'])):
            raise ValueError('Loaded module identity, path or address range unavailable')
    if sum(len(row['path']) for row in rows) > INVENTORY_PATH_LIMIT:
        raise ValueError('Complete loaded module inventory exceeds its path bound')
    ordered = sorted(rows, key=lambda row: row['base'])
    if any(left['base'] + left['size'] > right['base'] for left, right in zip(ordered, ordered[1:])):
        raise ValueError('Overlapping or duplicate module ranges')
    return ordered


def _deadline(deadline):
    if type(deadline) not in (float, int) or not math.isfinite(deadline) or time.monotonic() >= deadline:
        raise TimeoutError('Mapped module evidence exceeded its original deadline')


def _digest(backend, handle, size, deadline):
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        _deadline(deadline)
        want = min(1024 * 1024, remaining)
        block = backend.read(handle, want)
        if type(block) is not bytes or not 0 < len(block) <= want:
            raise ValueError('Incomplete mapped backing file read')
        remaining -= len(block)
        digest.update(block)
    _deadline(deadline)
    if backend.read(handle, 1) != b'':
        raise ValueError('Mapped backing file grew during read')
    return digest.hexdigest()


def collect(game, pins, deadline, *, backend=None):
    """Return receipts for pinned module names."""
    return observe(game, pins, deadline, backend=backend)['images']


def observe(game, pins, deadline, *, loader_paths=None, absent_modules=(), backend=None):
    """Return a complete loader inventory and pinned images from the same bracket.

    The loader path identifies a module row. Only the path named by that row's
    current image mapping is opened. The resulting digest describes the file
    read from that handle within the observed interval.
    """
    _deadline(deadline)
    if (type(game) is not dict or game.keys() != {'pid', 'birth', 'path'}
            or type(game['pid']) is not int or not 0 < game['pid'] < 2**32
            or type(game['birth']) is not int or not 0 < game['birth'] < 2**64
            or not _absolute_path(game['path'])):
        raise ValueError('Mapped module evidence requires the exact owned process identity')
    if (type(pins) is not dict or not 1 <= len(pins) <= MAX_PINNED_MODULES
            or any(not _match(_DLL, name) or not _match(_DIGEST, sha) for name, sha in pins.items())):
        raise ValueError(f'Mapped module evidence requires 1..{MAX_PINNED_MODULES} exact DLL name and SHA-256 pins')
    if loader_paths is not None and (type(loader_paths) is not dict or loader_paths.keys() != pins.keys()
                                     or any(not _matches_name(path, name) for name, path in loader_paths.items())):
        raise ValueError('Mapped image loader policy requires the exact absolute path of each pinned DLL')
    if (type(absent_modules) not in (list, tuple) or len(absent_modules) > MODULE_LIMIT
            or any(not _match(_DLL, name) or name in pins for name in absent_modules)
            or len(set(absent_modules)) != len(absent_modules)):
        raise ValueError('Mapped image policy requires unique, disjoint absent DLL basenames')
    if backend is None:
        from .mapped_image_win32 import Win32Backend

        backend = Win32Backend()
    result = {}
    with backend.process(game) as process:
        def require_identity():
            _deadline(deadline)
            if backend.identity(process) != game:
                raise ValueError('Owned process identity changed during mapped module verification')
            _deadline(deadline)

        require_identity()
        before = _inventory(backend.inventory(process))
        require_identity()
        absent = set(absent_modules).intersection(row['name'].casefold() for row in before)
        if absent:
            raise ValueError('An explicitly absent module is loaded: ' + ', '.join(sorted(absent)))
        selected = {}
        for name in pins:
            matches = [row for row in before if row['name'].casefold() == name]
            if len(matches) != 1:
                raise ValueError(f'Loaded module missing or ambiguous: {name}')
            row = matches[0]
            if (loader_paths is not None
                    and ntpath.normcase(ntpath.normpath(row['path'])) != ntpath.normcase(ntpath.normpath(loader_paths[name]))):
                raise ValueError(f'Pinned module actual loaded path differs: {name}')
            selected[name] = row
        with ExitStack() as opened:
            observed = {}
            for name, row in selected.items():
                _deadline(deadline)
                mapping = backend.mapping(process, row['base'])
                if (type(mapping) is not dict or mapping.keys() != {'base', 'ntPath'}
                        or mapping['base'] != row['base'] or not _mapped_path(mapping['ntPath'], name)):
                    raise ValueError(f'Local mapped image path or address unavailable: {name}')
                handle = opened.enter_context(backend.open_image(mapping['ntPath']))
                info = backend.file_info(handle)
                if (not _backing(info, name) or type(info['size']) is not int or not 0 < info['size'] <= IMAGE_LIMIT
                        or info['ntPath'].casefold() != mapping['ntPath'].casefold()):
                    raise ValueError(f'Opened physical file differs from the mapped image path: {name}')
                digest = _digest(backend, handle, info['size'], deadline)
                if digest != pins[name]:
                    raise ValueError(f'Mapped module backing file SHA-256 differs from its pin: {name}')
                observed[name] = (handle, mapping, info)

            require_identity()
            if _inventory(backend.inventory(process)) != before:
                raise ValueError('Loaded module inventory changed during backing verification')
            for name, (handle, mapping, info) in observed.items():
                row = selected[name]
                _deadline(deadline)
                if backend.mapping(process, row['base']) != mapping or backend.file_info(handle) != info:
                    raise ValueError(f'Mapped module path or backing file identity changed: {name}')
                image = {'path': row['path'], 'sha256': pins[name], 'basis': BASIS,
                         'backing': {**info, 'size': str(info['size'])},
                         'mapping': {'base': str(row['base']), 'size': str(row['size'])}}
                require_image(name, pins[name], image)
                result[name] = image
            require_identity()
        require_identity()
    _deadline(deadline)
    return {'inventory': [row['path'] for row in before], 'images': result}
