"""Small synthetic Skyrim 3.2 scripts for testing files.read with no VM or game files."""

from base64 import b64encode
from struct import pack


def native_script(script, function, result, parameters, *, member=False):
    first = ('', script, 'Form' if member else '', function, result)
    fields = [(f'arg{i}', type_name) for i, type_name in enumerate(parameters)]
    words = (*first, *(word for pair in fields for word in pair))
    table = pack('>H', len(words)) + b''.join(pack('>H', len(w)) + w.encode('ascii') for w in words)
    header = bytes.fromhex('fa57c0de03020001') + bytes(14) + table + bytes(3)
    body = pack('>HHIHHHHHH', 2, 0, 0, 0, 0, 0, 1, 0, 1)
    body += pack('>HHHIBH', 3, 4, 0, 0, 2 if member else 3, len(parameters))
    body += b''.join(pack('>HH', i, i + 1) for i in range(len(first), len(words), 2)) + bytes(4)
    return header + pack('>HHI', 1, 1, 4 + len(body)) + body


def file_reply(script, data):
    return dict(root='data', path=f'Scripts/{script}.pex', bytes=len(data),
                encoding='base64', content=b64encode(data).decode('ascii'))
