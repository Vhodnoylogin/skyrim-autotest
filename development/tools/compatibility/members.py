"""Bounded decompression for TES5 archives. Header and payload sizes must agree."""
import zlib


def _expand(data, history, end):
    """One LZ4 block. Matches can overlap and can refer to the preceding frame block."""
    pos = 0

    def length(n):
        nonlocal pos
        if n == 15:
            while True:
                if pos >= len(data):
                    raise ValueError('short LZ4 length')
                extra = data[pos]
                pos += 1
                n += extra
                if extra < 255:
                    break
        return n

    while pos < len(data):
        token = data[pos]
        pos += 1
        size = length(token >> 4)
        if pos + size > len(data) or len(history) + size > end:
            raise ValueError('invalid LZ4 literals')
        history.extend(data[pos:pos + size])
        pos += size
        if pos == len(data):
            return
        if pos + 2 > len(data):
            raise ValueError('short LZ4 offset')
        back = data[pos] | data[pos+1] << 8
        pos += 2
        size = length(token & 15) + 4
        if not 0 < back <= len(history) or len(history) + size > end:
            raise ValueError('invalid LZ4 match')
        # Double the copied range for runs with very short match distances.
        start = len(history) - back
        while size:
            count = min(len(history) - start, size)
            history.extend(history[start:start + count])
            size -= count


def _frame(raw, expected):
    at = 4

    def take(n):
        nonlocal at
        at += n
        if at > len(raw):
            raise ValueError('short LZ4 frame')
        return raw[at-n:at]

    flags, bd = take(2)
    if flags & 0xc3 != 0x40 or bd & 0x8f or not 4 <= bd >> 4 <= 7:
        raise ValueError('unsupported LZ4 frame')
    maximum = 1 << (8 + 2 * (bd >> 4))
    if flags & 8 and int.from_bytes(take(8), 'little') != expected:
        raise ValueError('wrong LZ4 content size')
    take(1)  # Frame checksum is not used as proof of file identity.
    output = bytearray()
    while True:
        field = int.from_bytes(take(4), 'little')
        if not field:
            break
        size = field & 0x7fffffff
        if not 0 < size <= maximum:
            raise ValueError('oversized LZ4 block')
        data = take(size)
        if field >> 31:
            if len(output) + size > expected:
                raise ValueError('LZ4 block exceeds declared output')
            output.extend(data)
        elif flags & 32:
            block = bytearray()
            _expand(data, block, min(maximum, expected-len(output)))
            output.extend(block)
        else:
            _expand(data, output, min(expected, len(output) + maximum))
        if flags & 16:
            take(4)
    if flags & 4:
        take(4)
    if at != len(raw):
        raise ValueError('trailing LZ4 bytes')
    return output


def decode(data, version, limit):
    if len(data) < 5:
        raise ValueError('missing BSA compressed size')
    size = int.from_bytes(data[:4], 'little')
    if size > limit:
        raise ValueError('oversized BSA decompressed member')
    raw = data[4:]
    if version == 104:
        reader = zlib.decompressobj()
        try:
            out = reader.decompress(raw, size + 1)
        except zlib.error as exc:
            raise ValueError('invalid BSA zlib data') from exc
        if not reader.eof or reader.unused_data:
            raise ValueError('incomplete zlib stream')
    elif version == 105 and raw.startswith(b'\x04\x22\x4d\x18'):
        out = _frame(raw, size)
    else:
        raise ValueError('unsupported BSA compression')
    if len(out) != size:
        raise ValueError('incorrect BSA unpacked size')
    return bytes(out)
