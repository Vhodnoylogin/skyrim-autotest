"""Bounded, stable reads of files from an owned capture directory."""
import os
from pathlib import Path

from .devbench_startup import _metadata, _regular


MAX_BYTES = 32 * 1024 * 1024


def _owned_path(path, root):
    path, root = Path(path).absolute(), Path(root).absolute()
    if not path.is_relative_to(root) or path == root or root.resolve(strict=True) != root:
        raise ValueError('Capture artifact path is outside its owned directory or traverses a link')
    return path, root


def _directory(path):
    info = path.lstat()
    if not path.is_dir() or path.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError('Capture artifact directory traverses a link or is not a directory')


def prepare_output(path, root):
    """Prepare a fresh filename without handing the provider a pre-existing target."""
    path, root = _owned_path(path, root)
    _directory(root)
    parents = [p for p in path.parents if p != root and p.is_relative_to(root)]
    for directory in reversed(parents):
        directory.mkdir(exist_ok=True)
        _directory(directory)
    try:
        path.lstat()
    except FileNotFoundError:
        return
    raise ValueError('Capture path already exists; never adopt or overwrite old pixels')


def read(path, root):
    path, root = _owned_path(path, root)
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as error:
        raise ValueError('Provider image missing from external output directory') from error
    if resolved != path:
        raise ValueError('Capture artifact path is outside its owned directory or traverses a link')
    # Windows resolve() may return the original spelling for some reparse points.
    for directory in (root, *[p for p in path.parents if p != root and p.is_relative_to(root)]):
        _directory(directory)
    selected = path.lstat()
    if not _regular(selected) or selected.st_nlink != 1 or not 0 < selected.st_size <= MAX_BYTES:
        raise ValueError('Capture artifact must be a single regular nonempty file within 32 MiB')
    with path.open('rb') as stream:
        before = os.fstat(stream.fileno())
        if _metadata(before) != _metadata(selected) or not _regular(before) or before.st_nlink != 1:
            raise ValueError('Capture artifact identity changed while opening')
        limit = before.st_size + 1
        data = stream.read(limit)
        stream.seek(0)
        if len(data) != before.st_size or stream.read(limit) != data:
            raise ValueError('Capture artifact bytes changed during observation')
        after, current = os.fstat(stream.fileno()), path.lstat()
        if (not _regular(current) or _metadata(before) != _metadata(after) or _metadata(before) != _metadata(current)
                or after.st_nlink != 1 or current.st_nlink != 1 or path.resolve(strict=True) != path):
            raise ValueError('Capture artifact handle or path changed during observation')
    return data
