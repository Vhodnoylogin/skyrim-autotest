"""HTTP to the exact local process, shared by MO2 transfer and supervised game capture."""

from contextlib import closing
import ctypes
import http.client
import json
from pathlib import Path
import socket
import struct

from . import native
from .storage import json_checks


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _peer(sock, pid):
    """Bind this connected loopback socket to the exact server PID before sending any data."""
    local, remote = sock.getsockname(), sock.getpeername()
    require(local[0] == remote[0] == '127.0.0.1', 'endpoint must be local')
    table = ctypes.WinDLL('iphlpapi').GetExtendedTcpTable
    size = ctypes.c_uint32()
    for _ in range(3):
        require(size.value <= 16 * 1024 * 1024, 'TCP owner inventory too large')
        raw = ctypes.create_string_buffer(size.value) if size.value else None
        # AF_INET, TCP_TABLE_OWNER_PID_CONNECTIONS
        error = table(raw, ctypes.byref(size), False, socket.AF_INET, 4, 0)
        if error == 122:  # ERROR_INSUFFICIENT_BUFFER
            continue
        require(not error and raw and 4 <= size.value <= len(raw), 'Cannot verify local endpoint')
        count, = struct.unpack_from('<I', raw)
        require(count <= (size.value - 4) // 24, 'Truncated TCP owner inventory')
        addresses = (socket.inet_aton(remote[0]), socket.htons(remote[1]),
                     socket.inet_aton(local[0]), socket.htons(local[1]))
        owners = [row[-1] for row in struct.iter_unpack('<I4sI4sII', raw[4:4+count*24])
                  if row[0] == 5 and row[1:5] == addresses]  # MIB_TCP_STATE_ESTAB
        require(owners == [pid], 'HTTP connection does not belong to the selected process')
        return
    raise ValueError('TCP owner inventory changed repeatedly')


def request(ident, port, route, body=None, *, token_file=None, timeout=12):
    """One bounded request, with no proxy, redirect, automatic retry or server error body."""
    require(type(port) is int and 0 < port < 65536, 'Invalid local port')
    with closing(http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)) as conn:
        conn.connect()
        _peer(conn.sock, ident['pid'])
        headers = {'Content-Type': 'application/json'}
        if token_file is not None:
            token = Path(token_file).read_text(encoding='utf-8-sig').strip()
            require(token and token.isascii() and token.isprintable(), 'Invalid local Bridge credential')
            headers['X-Token'] = token
        require(native.alive(ident), 'Target process changed during connection')
        try:
            conn.request('GET' if body is None else 'POST', '/' + route,
                         body=None if body is None else json.dumps(body, allow_nan=False).encode('ascii'),
                         headers=headers)
            with conn.getresponse() as response:
                require(response.status == 200, 'Endpoint refused ' + route)
                raw = response.read(1024 * 1024 + 1)
            require(len(raw) <= 1024 * 1024, 'Local observation too large')
            data = json.loads(raw, **json_checks(duplicate='Duplicate response field'))
        except (http.client.HTTPException, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError('Incomplete local observation') from exc
        require(type(data) is dict, 'Invalid local observation')
        return data
