"""Duplicate notifications require queue identity, not repeated similar text."""
import struct
import unittest
from unittest.mock import patch
from skyrim_autotest import modal_debug, native, vr_handler_debug
from skyrim_autotest.modal_debug import decode_queue


class ModalQueueTests(unittest.TestCase):
    def test_owned_vr_views_are_fixed_and_close_their_handle_even_on_failure(self):
        game = {'pid': 22, 'path': 'SkyrimVR.exe'}
        with (patch.object(native, 'K', create=True) as kernel, patch.object(native, 'alive', return_value=True) as alive,
              patch.object(native, '_module_entries', return_value=[(game['path'], 0x10000)]) as entries,
              patch('skyrim_autotest.storage.sha', return_value=modal_debug.ENGINE_SHA) as digest,
              patch.object(modal_debug, 'decode_queue', return_value={'depth': 2}),
              patch.object(vr_handler_debug, 'decode_runtime', return_value={'active': False}),
              patch.object(vr_handler_debug, 'decode_handlers', return_value={'code': []}) as handlers):
            kernel.OpenProcess.return_value = 7
            self.assertEqual(modal_debug.snapshot(game)['depth'], 2)
            self.assertNotIn('code', vr_handler_debug.snapshot(game, include_code=False))
            handlers.assert_not_called()
            self.assertEqual(vr_handler_debug.snapshot(game)['code'], [])
            alive.side_effect = [True, True, False]
            with self.assertRaisesRegex(ValueError, 'identity changed'):
                modal_debug.snapshot(game)
            alive.side_effect = None
            handlers.side_effect = PermissionError('denied')
            with self.assertRaises(PermissionError):
                vr_handler_debug.snapshot(game)
            self.assertEqual(kernel.CloseHandle.call_count, 5)
            kernel.CloseHandle.assert_called_with(7)
            entries.return_value *= 2
            with self.assertRaisesRegex(ValueError, 'module unavailable'):
                modal_debug.snapshot(game)
            digest.return_value = 'wrong build'
            with self.assertRaisesRegex(ValueError, 'engine build'):
                vr_handler_debug.snapshot(game)
            with self.assertRaisesRegex(ValueError, 'Unknown'):
                native.vr_diagnostic(game, 'unknown')
            self.assertEqual(kernel.OpenProcess.call_count, 5)
            kernel.ReadProcessMemory.assert_not_called()

    def fixture(self):
        memory={0x10000:struct.pack('<QIIII',0x20000,2,0,2,0),
                0x20000:struct.pack('<QQ',0x30000,0x40000)}
        for identity, text, button in ((0x30000,0x50000,0x60000),(0x40000,0x70000,0x80000)):
            data=bytearray(80)
            data[16:32]=struct.pack('<QHHI',text,4,4,0)
            data[32:56]=struct.pack('<QIIII',button,1,0,1,0)
            struct.pack_into('<i',data,60,-1)
            memory[identity]=bytes(data);memory[text]=b'Same\0'
            memory[button]=struct.pack('<QHHI',button+32,2,2,0)
            memory[button+32]=b'OK\0'
        return memory
    def test_identical_text_does_not_merge_distinct_queued_notifications(self):
        memory=self.fixture()
        value=decode_queue(lambda address,size:memory[address][:size],0x10000)
        self.assertEqual(value['depth'],2)
        self.assertEqual([x['bodyText'] for x in value['queued']],['Same','Same'])
        self.assertEqual([x['id'] for x in value['queued']],['0x30000','0x40000'])
    def test_queue_change_cannot_be_reported_as_coherent(self):
        memory=self.fixture();reads=[]
        def read(address,size):
            reads.append(address)
            if address==0x10000 and reads.count(address)>1:
                return struct.pack('<QIIII',0x20000,2,0,1,0)
            return memory[address][:size]
        with self.assertRaisesRegex(ValueError,'changed during'):
            decode_queue(read,0x10000)
    def test_invalid_header_stops_before_following_any_pointer(self):
        reads=[]
        def read(address,size):
            reads.append(address)
            return struct.pack('<QIIII',0x20000,2,0,1000,0)
        with self.assertRaisesRegex(ValueError,'array layout'):
            decode_queue(read,0x10000)
        self.assertEqual(reads,[0x10000])


if __name__=='__main__':unittest.main()
