"""Read-only diagnostic for the pinned Skyrim VR 1.4.15 message queue.

No memory writes, injection, callback invocation or arbitrary address interface.
Layout: CommonLibVR abe9ca7 / MessageBoxData and BSTArray; queue id519819 is
RVA3013ac8 in the installed VR Address Library. Never qualify another executable
by its filename alone. Pointer ids describe only the current process lifetime.
"""
import struct

ENGINE_SHA = '6961efb4f4775a307b0fc9a3d637542c1e090be207d3b09467eab216b7f87971'
QUEUE_RVA = 0x3013AC8


def decode_queue(read, address):
    def array(raw, maximum):
        pointer, capacity, _, count, _ = struct.unpack('<QIIII', raw)
        if count > capacity or capacity > 4096 or count > maximum or (count and pointer < 65536):
            raise ValueError('Unqualified message array layout')
        return pointer, count

    def string(raw):
        pointer, size, capacity, _ = struct.unpack('<QHHI', raw)
        if size > capacity or size > 8192 or (size and pointer < 65536):
            raise ValueError('Unqualified message string layout')
        if not size:
            return ''
        value = read(pointer, size + 1)
        if value[-1] != 0:
            raise ValueError('Message string is not terminated')
        return value[:-1].decode('utf-8')

    header = read(address, 24)
    pointer, count = array(header, 32)
    ids = read(pointer, count * 8) if count else b''
    queued = []
    for identity in struct.unpack('<' + 'Q' * count, ids):
        if identity < 65536:
            raise ValueError('Invalid message identity')
        data = read(identity, 80)
        buttons_pointer, buttons_count = array(data[32:56], 8)
        buttons = read(buttons_pointer, buttons_count * 16) if buttons_count else b''
        queued.append({'id': hex(identity), 'bodyText': string(data[16:32]),
                       'buttons': [string(buttons[i:i+16]) for i in range(0, len(buttons), 16)],
                       'cancelIndex': struct.unpack_from('<i', data, 60)[0],
                       'buttonPressOffset': data[76]})
    if read(address, 24) != header or (count and read(pointer, count * 8) != ids):
        raise ValueError('Message queue changed during diagnostic read')
    return {'available': True, 'depth': count, 'queued': queued, 'coherence': 'stable header and ids'}


def snapshot(ident):
    from .native import vr_diagnostic
    return vr_diagnostic(ident, 'queue')
