"""Inspect one new SKSE log and retire it through the handle checked by the caller."""
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import os


_INVALID = C.c_void_p(-1).value
_OPEN_REPARSE = 0x00200000
_READ = 0x80000000
_DELETE = 0x10000


def _kernel():
    kernel = C.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
    kernel.CreateFileW.restype = W.HANDLE
    kernel.CloseHandle.argtypes = [W.HANDLE]
    kernel.ReOpenFile.argtypes = [W.HANDLE, W.DWORD, W.DWORD, W.DWORD]
    kernel.ReOpenFile.restype = W.HANDLE
    kernel.SetFileInformationByHandle.argtypes = [W.HANDLE, C.c_int, W.LPVOID, W.DWORD]
    return kernel


@contextmanager
def _open(kernel, path, access, share):
    import msvcrt
    handle = kernel.CreateFileW(str(path), access, share, None, 3, _OPEN_REPARSE, None)
    if handle == _INVALID:
        raise C.WinError(C.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_RDONLY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    with os.fdopen(fd, 'rb', buffering=0) as stream:
        yield handle, stream


def _users(handle):
    """Local FileProcessIdsUsingFileInformation. Reject unsupported or truncated results."""
    query = C.WinDLL('ntdll').NtQueryInformationFile
    query.argtypes = [W.HANDLE, W.LPVOID, W.LPVOID, W.ULONG, C.c_int]
    query.restype = W.LONG
    io = (C.c_size_t * 2)()
    # A ULONG count followed by an aligned ULONG_PTR array.
    data = (C.c_size_t * 17)()
    if query(handle, C.byref(io), C.byref(data), C.sizeof(data), 47) != 0:
        return None
    count = data[0]
    if not 0 < count < len(data) or io[1] != (1 + count) * C.sizeof(C.c_size_t):
        return None
    return set(data[1:count+1])


def game_writer(path, info, pid):
    """An open reader alone is not a writer. Do not open or duplicate game handles."""
    if pid == os.getpid():
        return False
    kernel = _kernel()
    with _open(kernel, path, _READ, 7) as (handle, stream):
        def only_game():
            users = _users(handle)
            return users is not None and users - {os.getpid()} == {pid}
        if not os.path.samestat(info, os.fstat(stream.fileno())) or not only_game():
            return False
        # Same read access, same open file, omit only FILE_SHARE_WRITE. A sharing
        # violation corroborates an existing writer. Our own handle is read-only.
        check = kernel.ReOpenFile(handle, _READ, 5, _OPEN_REPARSE)
        if check != _INVALID:
            kernel.CloseHandle(check)
            return False
        return C.get_last_error() == 32 and only_game()


def remove_verified(path, verify):
    """No shared writer, rename or path-based unlink between verification and disposition."""
    kernel = _kernel()
    with _open(kernel, path, _READ | _DELETE, 0) as (handle, stream):
        verify(stream)
        disposition = W.BOOL(True)
        if not kernel.SetFileInformationByHandle(handle, 4, C.byref(disposition), C.sizeof(disposition)):
            raise C.WinError(C.get_last_error())
