"""The PID, birth, path and running status are observed on one process handle."""
import unittest
from unittest.mock import Mock, call, patch

from skyrim_autotest import native


class NativeLivenessTests(unittest.TestCase):
    identity = {'pid': 441, 'birth': 134398177452980098, 'path': r'D:\Game\SkyrimVR.exe'}
    handle = 198

    def kernel(self, waits, identity=None, opened=True):
        observed = self.identity if identity is None else identity
        kernel = Mock()
        kernel.OpenProcess.return_value = self.handle if opened else None
        kernel.GetProcessId.return_value = observed['pid']
        kernel.WaitForSingleObject.side_effect = waits

        def times(handle, birth, *_):
            self.assertEqual(handle, self.handle)
            birth._obj.dwHighDateTime = observed['birth'] >> 32
            birth._obj.dwLowDateTime = observed['birth'] & 0xFFFFFFFF
            return True

        def name(handle, flags, target, size):
            self.assertEqual((handle, flags), (self.handle, 0))
            target.value = observed['path']
            size._obj.value = len(observed['path'])
            return True

        kernel.GetProcessTimes.side_effect = times
        kernel.QueryFullProcessImageNameW.side_effect = name
        return kernel

    def test_two_running_checks_bracket_all_identity_reads_on_one_handle(self):
        kernel = self.kernel([258, 258])
        with patch.object(native, 'K', kernel, create=True):
            self.assertTrue(native.alive(self.identity))
        kernel.OpenProcess.assert_called_once_with(0x00101000, False, self.identity['pid'])
        self.assertEqual(kernel.WaitForSingleObject.call_args_list, [call(self.handle, 0), call(self.handle, 0)])
        self.assertEqual([step[0] for step in kernel.method_calls], [
            'OpenProcess', 'WaitForSingleObject', 'GetProcessId', 'GetProcessTimes',
            'QueryFullProcessImageNameW', 'WaitForSingleObject', 'CloseHandle',
        ])
        kernel.CloseHandle.assert_called_once_with(self.handle)

    def test_identity_read_remains_available_on_a_queryable_exited_object(self):
        kernel = self.kernel([0])
        with patch.object(native, 'K', kernel, create=True):
            self.assertEqual(native.identity(self.identity['pid']), self.identity)
            kernel.WaitForSingleObject.assert_not_called()
            kernel.OpenProcess.assert_called_once_with(0x1000, False, self.identity['pid'])
            kernel.GetProcessId.reset_mock()
            self.assertFalse(native.alive(self.identity))
            kernel.GetProcessId.assert_not_called()
        self.assertEqual(kernel.CloseHandle.call_args_list, [call(self.handle), call(self.handle)])

    def test_process_that_exits_between_the_two_observations_is_not_live(self):
        for waits in ([258, 0], [258, 0xFFFFFFFF], [0xFFFFFFFF]):
            with self.subTest(waits=waits):
                kernel = self.kernel(waits)
                with patch.object(native, 'K', kernel, create=True):
                    self.assertFalse(native.alive(self.identity))
                kernel.CloseHandle.assert_called_once_with(self.handle)

    def test_another_identity_cannot_inherit_running_status(self):
        for key, changed in [('pid', 442), ('birth', self.identity['birth'] + 1),
                             ('path', r'D:\Other\SkyrimVR.exe')]:
            with self.subTest(key=key):
                kernel = self.kernel([258], identity=dict(self.identity, **{key: changed}))
                with patch.object(native, 'K', kernel, create=True):
                    self.assertFalse(native.alive(self.identity))
                kernel.WaitForSingleObject.assert_called_once_with(self.handle, 0)
                kernel.CloseHandle.assert_called_once_with(self.handle)

    def test_missing_or_unopenable_handle_is_not_live(self):
        kernel = self.kernel([], opened=False)
        with patch.object(native, 'K', kernel, create=True):
            self.assertFalse(native.alive(None))
            self.assertFalse(native.alive(self.identity))
        kernel.OpenProcess.assert_called_once_with(0x00101000, False, self.identity['pid'])
        kernel.WaitForSingleObject.assert_not_called()
        kernel.CloseHandle.assert_not_called()


if __name__ == '__main__':
    unittest.main()
