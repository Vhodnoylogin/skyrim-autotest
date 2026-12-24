"""Bounded, read-only inventories of explicitly selected save directories."""

from contextlib import contextmanager
import hashlib
import math
import os
from pathlib import Path
import re
import stat
import time


SCHEMA = 1
MAX_ROOTS = 8
MAX_ENTRIES = 16_384
MAX_FILE_BYTES = 2 * 1024**3
MAX_TOTAL_BYTES = 512 * 1024**3
READ_CHUNK = 1024**2
_LABEL = re.compile(r'[a-z][a-z0-9_-]{0,63}\Z')
_REPARSE = 0x400


def _remaining(deadline):
    if time.monotonic() >= deadline:
        raise TimeoutError('Original save custody snapshot deadline expired')


def _entry_info(path, deadline):
    _remaining(deadline)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & _REPARSE:
        raise ValueError('Original save custody path contains a link or reparse point: ' + str(path))
    return info


def _root_info(root, deadline):
    # Check lexical components first. Resolving a junction would hide it.
    for path in (*reversed(root.parents), root):
        info = _entry_info(path, deadline)
        if info is None:
            return None
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError('Original save custody path is not a directory: ' + str(path))
    return info


def _signature(info):
    if info is None:
        return None
    # Access time can change when this executor reads the file.
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _windows_read_fd(path, share_read):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetFileType.argtypes = [wintypes.HANDLE]
    kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    # GENERIC_READ, optional FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT.
    handle = create(str(path), 0x80000000, int(share_read), None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        error = ctypes.WinError(ctypes.get_last_error())
        error.filename = str(path)
        raise error
    try:
        attributes = (wintypes.DWORD * 2)()
        if (kernel.GetFileType(handle) != 1
                or not kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(attributes), ctypes.sizeof(attributes))
                or attributes[0] & (_REPARSE | 0x10)):
            raise ValueError('Original save custody requires a regular non-reparse file: ' + str(path))
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise


@contextmanager
def _open_regular(path, *, share_read=True):
    if os.name == 'nt':
        fd = _windows_read_fd(path, share_read)
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        yield stream


def _read_file(path, info, deadline):
    signature = _signature(info)
    digest = hashlib.sha256()
    total = 0
    _remaining(deadline)
    with _open_regular(path) as stream:
        opened = _signature(os.fstat(stream.fileno()))
        # Windows exposes creation time through lstat and may report change
        # time through fstat. Compare the other fields across interfaces.
        if opened[:-1] != signature[:-1] or (os.name != 'nt' and opened[-1] != signature[-1]):
            raise ValueError('Original save custody file changed before reading: ' + str(path))
        while True:
            _remaining(deadline)
            chunk = stream.read(READ_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > info.st_size:
                raise ValueError('Original save custody file grew while reading: ' + str(path))
            digest.update(chunk)
        if total != info.st_size or _signature(os.fstat(stream.fileno())) != opened:
            raise ValueError('Original save custody file changed while reading: ' + str(path))
    return {'bytes': total, 'sha256': digest.hexdigest(), 'modifiedNs': info.st_mtime_ns}


def _scan_root(root, deadline, budget):
    initial = _root_info(root, deadline)
    result = {'path': str(root), 'state': 'absent' if initial is None else 'directory',
              'files': {}, 'directories': []}
    signatures = {root: _signature(initial)}
    if initial is None:
        return result, signatures
    pending = [root]
    while pending:
        folder = pending.pop()
        if _signature(_root_info(folder, deadline)) != signatures[folder]:
            raise ValueError('Original save custody directory changed during enumeration: ' + str(folder))
        with os.scandir(folder) as children:
            for entry in children:
                path = folder / entry.name
                info = _entry_info(path, deadline)
                if info is None:
                    raise ValueError('Original save custody entry disappeared: ' + str(path))
                budget['entries'] += 1
                if budget['entries'] > MAX_ENTRIES:
                    raise ValueError('Original save custody entry limit exceeded')
                signatures[path] = _signature(info)
                relative = path.relative_to(root).as_posix()
                if stat.S_ISDIR(info.st_mode):
                    result['directories'].append(relative)
                    pending.append(path)
                else:
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                        raise ValueError('Original save custody requires one regular file: ' + str(path))
                    budget['bytes'] += info.st_size
                    if info.st_size > MAX_FILE_BYTES or budget['bytes'] > MAX_TOTAL_BYTES:
                        raise ValueError('Original save custody file size limit exceeded: ' + str(path))
                    result['files'][relative] = _read_file(path, info, deadline)
    result['files'] = dict(sorted(result['files'].items()))
    result['directories'].sort()
    return result, signatures


def snapshot(roots, *, deadline):
    """Compare two bounded reads without following links or persisting file contents."""
    if not isinstance(roots, dict) or not 1 <= len(roots) <= MAX_ROOTS:
        raise ValueError('Choose between one and eight explicit original save custody roots')
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        raise ValueError('Original save custody needs a finite monotonic deadline')
    if any(not isinstance(label, str) or not _LABEL.fullmatch(label) for label in roots):
        raise ValueError('Original save custody root labels require stable lowercase ASCII names')
    results, observed = {}, []
    budget = {'entries': 0, 'bytes': 0}
    for label, value in sorted(roots.items()):
        root = Path(value)
        if not root.is_absolute() or '..' in root.parts:
            raise ValueError('Original save custody requires explicit absolute paths without traversal')
        results[label], signatures = _scan_root(root, deadline, budget)
        observed.append((label, root, signatures))
    confirmation_budget = {'entries': 0, 'bytes': 0}
    for label, root, signatures in observed:
        confirmed, confirmed_signatures = _scan_root(root, deadline, confirmation_budget)
        if confirmed != results[label] or confirmed_signatures != signatures:
            raise ValueError('Original save custody entry changed during snapshot: ' + str(root))
    # Recheck metadata after the confirmation reads to catch later changes to
    # an already confirmed root within the same bounded observation.
    for _, root, signatures in observed:
        if _signature(_root_info(root, deadline)) != signatures[root]:
            raise ValueError('Original save custody root changed during snapshot: ' + str(root))
        for path, signature in signatures.items():
            if path != root and _signature(_entry_info(path, deadline)) != signature:
                raise ValueError('Original save custody entry changed during snapshot: ' + str(path))
    _remaining(deadline)
    return {'schemaVersion': SCHEMA, 'roots': results}


def compare(before, after):
    """Describe additions, removals and content or timestamp differences."""
    if (before.get('schemaVersion') != SCHEMA or after.get('schemaVersion') != SCHEMA
            or not before.get('roots') or before['roots'].keys() != after.get('roots', {}).keys()):
        raise ValueError('Original save custody snapshots must cover the same root labels')
    roots = {}
    for label, original in sorted(before['roots'].items()):
        current = after['roots'][label]
        first, second = original['files'], current['files']
        added = sorted(second.keys() - first.keys())
        removed = sorted(first.keys() - second.keys())
        changed = sorted(path for path in first.keys() & second.keys() if first[path] != second[path])
        first_dirs, second_dirs = set(original['directories']), set(current['directories'])
        added_dirs = sorted(second_dirs - first_dirs)
        removed_dirs = sorted(first_dirs - second_dirs)
        same_path = Path(original['path']) == Path(current['path'])
        identical = (same_path and original['state'] == current['state']
                     and not (added or removed or changed or added_dirs or removed_dirs))
        roots[label] = {'identical': identical, 'beforeState': original['state'], 'afterState': current['state'],
                        'samePath': same_path, 'added': added, 'removed': removed, 'changed': changed,
                        'addedDirectories': added_dirs, 'removedDirectories': removed_dirs}
    return {'schemaVersion': SCHEMA, 'identical': all(row['identical'] for row in roots.values()), 'roots': roots}
