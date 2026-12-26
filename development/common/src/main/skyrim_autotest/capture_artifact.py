"""Bounded, stable reads of files from an owned capture directory."""
import os
import struct
import zlib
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


def image_info(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        offset, compressed, dimensions = 8, bytearray(), None
        ended = False
        while offset + 12 <= len(data):
            size = struct.unpack_from('>I', data, offset)[0]
            kind = data[offset + 4:offset + 8]
            end = offset + 12 + size
            if end > len(data):
                raise ValueError('Truncated PNG chunk')
            payload = data[offset + 8:offset + 8 + size]
            if zlib.crc32(kind + payload) & 0xffffffff != struct.unpack_from('>I', data, end - 4)[0]:
                raise ValueError('PNG CRC mismatch')
            if dimensions is None:
                if kind != b'IHDR' or size != 13:
                    raise ValueError('PNG header missing')
                width, height, depth, colour, compression, filtering, interlace = struct.unpack('>IIBBBBB', payload)
                if depth != 8 or colour not in (0, 2, 4, 6) or compression or filtering or interlace:
                    raise ValueError('Unsupported PNG encoding; do not claim verified image')
                dimensions = width, height
                channels = {0: 1, 2: 3, 4: 2, 6: 4}[colour]
            elif kind == b'IDAT':
                compressed.extend(payload)
            elif kind == b'IEND':
                if size or end != len(data):
                    raise ValueError('Invalid PNG end')
                ended = True
                break
            offset = end
        if not ended or not dimensions or not compressed:
            raise ValueError('Incomplete PNG')
        width, height = dimensions
        expected = height * (1 + width * channels)
        if not width or not height or expected > 128 * 1024 * 1024:
            raise ValueError('Image dimensions exceed bounded decoder')
        decoder = zlib.decompressobj()
        raw = decoder.decompress(compressed, expected + 1)
        if len(raw) != expected or not decoder.eof or decoder.unused_data:
            raise ValueError('Incomplete/excess PNG pixels')
        stride = 1 + width * channels
        if any(raw[i] > 4 for i in range(0, len(raw), stride)):
            raise ValueError('Invalid PNG row filter')
        return dict(format='png', width=width, height=height)
    if data.startswith(b'BM') and len(data) >= 54:
        declared, offset = struct.unpack_from('<I', data, 2)[0], struct.unpack_from('<I', data, 10)[0]
        header, width, height, planes, bits, compression = struct.unpack_from('<IiiHHI', data, 14)
        if header < 40 or width <= 0 or not height or planes != 1 or bits not in (24, 32) or compression != 0:
            raise ValueError('Unsupported BMP encoding')
        expected = abs(height) * (((width * bits + 31) // 32) * 4)
        if declared != len(data) or offset < 14 + header or offset + expected > len(data):
            raise ValueError('Incomplete BMP pixels')
        return dict(format='bmp', width=width, height=abs(height))
    raise ValueError('Unsupported/invalid image; expected PNG or uncompressed BMP')
