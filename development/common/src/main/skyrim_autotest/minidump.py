"""Read exception and image identity from an existing Windows minidump."""
import hashlib
import mmap
import ntpath
import os
import stat
import struct


FILETIME_EPOCH = 116444736000000000


def image_path(value):
    return ntpath.normcase(ntpath.normpath(value.removeprefix('\\\\?\\')))


def _streams(data, earliest, latest):
    if len(data) < 32 or data[:4] != b'MDMP':
        raise ValueError('Invalid minidump header')
    count, directory = struct.unpack_from('<II', data, 8)
    timestamp, = struct.unpack_from('<I', data, 20)
    if not earliest <= timestamp <= latest:
        raise ValueError('Minidump timestamp is outside the owned shutdown interval')
    if count > 4096 or directory < 32 or directory + count * 12 > len(data):
        raise ValueError('Invalid minidump stream directory')
    streams = {}
    for index in range(count):
        kind, size, offset = struct.unpack_from('<III', data, directory + index * 12)
        if not kind or not size:
            continue
        if offset + size > len(data) or kind in streams:
            raise ValueError('Invalid or duplicate minidump stream')
        streams[kind] = offset, size
    if any(streams.get(kind, (0, 0))[1] < size for kind, size in ((15, 16), (6, 168), (4, 4))):
        raise ValueError('Minidump lacks process, exception or image data')
    return streams, timestamp


def _images(data, offset, size):
    count, = struct.unpack_from('<I', data, offset)
    if not 0 < count <= 4096 or 4 + 108 * count > size:
        raise ValueError('Invalid minidump image list')
    images = []
    for index in range(count):
        row = offset + 4 + 108 * index
        base, image_size, _, _, name_at = struct.unpack_from('<QIIII', data, row)
        if not base or not image_size or base + image_size > 2**64 or name_at + 4 > len(data):
            raise ValueError('Invalid minidump image range or name')
        name_size, = struct.unpack_from('<I', data, name_at)
        start = name_at + 4
        if not 0 < name_size <= 65536 or name_size % 2 or start + name_size > len(data):
            raise ValueError('Invalid minidump image name')
        path = data[start:start + name_size].decode('utf-16-le')
        if '\0' in path:
            raise ValueError('Invalid minidump image path')
        images.append((base, image_size, path))
    images.sort()
    if any(left[0] + left[1] > right[0] for left, right in zip(images, images[1:])):
        raise ValueError('Overlapping minidump images')
    return images


def read_exception(path, game, exit_code, earliest, latest):
    """Bind by PID, birth second, loader image, exception code and time bracket."""
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError('Expected a regular Windows minidump file')
    with path.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        before = os.fstat(stream.fileno())
        streams, timestamp = _streams(data, earliest, latest)
        misc, misc_size = streams[15]
        reported_size, flags, pid, created = struct.unpack_from('<IIII', data, misc)
        if (not 16 <= reported_size <= misc_size or flags & 3 != 3 or pid != game['pid']
                or created != (game['birth'] - FILETIME_EPOCH) // 10_000_000):
            raise ValueError('Minidump process ID or birth second differs')
        exception = streams[6][0]
        code, = struct.unpack_from('<I', data, exception + 8)
        address, = struct.unpack_from('<Q', data, exception + 24)
        if code != exit_code:
            raise ValueError('Minidump exception code differs from the native exit')
        images = _images(data, *streams[4])
        if sum(image_path(name) == image_path(game['path']) for _, _, name in images) != 1:
            raise ValueError('Minidump does not identify the exact game image')
        fault = next(((base, size, name, address - base) for base, size, name in images
                      if base <= address < base + size), None)
        receipt = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': before.st_size, 'unixTime': timestamp}
        after = os.fstat(stream.fileno())
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError('Minidump changed while reading')
    return receipt, fault
