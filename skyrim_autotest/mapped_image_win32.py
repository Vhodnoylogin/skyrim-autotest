"""Read a DLL's actual mapped disk backing on Windows with held native handles."""
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
import os

from . import native


_INVALID_HANDLE = C.c_void_p(-1).value
_PROCESS_QUERY_INFORMATION = 0x0400
_MODULE_SNAPSHOT = 0x18  # TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32
_ERROR_NO_MORE_FILES = 18
_MEM_COMMIT = 0x1000
_MEM_IMAGE = 0x1000000
_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 1
_OPEN_EXISTING = 3
_FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000
_FILE_TYPE_DISK = 1
_FILE_ATTRIBUTE_DIRECTORY = 0x10
_VOLUME_NAME_NT = 2
_VOLUME_NAME_DOS = 0
_MAX_PATH = 32768
_MAX_MODULES = 4096


class _MemoryRegion(C.Structure):
    _fields_ = [
        ('base', C.c_void_p), ('allocationBase', C.c_void_p),
        ('allocationProtect', W.DWORD), ('partitionId', W.WORD),
        ('regionSize', C.c_size_t), ('state', W.DWORD),
        ('protect', W.DWORD), ('type', W.DWORD),
    ]


class _FileInformation(C.Structure):
    _fields_ = [
        ('attributes', W.DWORD), ('creation', W.FILETIME), ('access', W.FILETIME),
        ('write', W.FILETIME), ('volumeSerial', W.DWORD), ('sizeHigh', W.DWORD),
        ('sizeLow', W.DWORD), ('links', W.DWORD), ('indexHigh', W.DWORD),
        ('indexLow', W.DWORD),
    ]


def _wide_length(value):
    return len(value.encode('utf-16-le')) // 2


def _uint64(high, low):
    return (high << 32) | low


def _filetime(value):
    return str(_uint64(value.dwHighDateTime, value.dwLowDateTime))


def _native_error(operation):
    error = C.get_last_error()
    if error:
        raise C.WinError(error)
    raise OSError(operation + ' failed without a Win32 error')


def _query_path(operation, query):
    buffer = C.create_unicode_buffer(_MAX_PATH)
    C.set_last_error(0)
    length = query(buffer, len(buffer))
    if length == 0:
        _native_error(operation)
    path = buffer.value
    if length >= len(buffer) - 1 or _wide_length(path) != length:
        raise OSError(operation + ' returned an ambiguous or truncated path')
    return path


class Win32Backend:
    """Query one exact owner-approved process without reading or changing its memory."""

    def __init__(self):
        if os.name != 'nt' or C.sizeof(C.c_void_p) != 8:
            raise OSError('Mapped DLL observation requires 64-bit Windows Python')
        if (C.sizeof(_MemoryRegion) != 48 or C.sizeof(_FileInformation) != 52
                or C.sizeof(native.MODULEENTRY32W) != 1080):
            raise OSError('Unexpected Win32 mapped image ABI')
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        self.psapi = C.WinDLL('psapi', use_last_error=True)
        signatures = {
            'OpenProcess': ([W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            'CloseHandle': ([W.HANDLE], W.BOOL),
            'WaitForSingleObject': ([W.HANDLE, W.DWORD], W.DWORD),
            'CreateToolhelp32Snapshot': ([W.DWORD, W.DWORD], W.HANDLE),
            'Module32FirstW': ([W.HANDLE, C.POINTER(native.MODULEENTRY32W)], W.BOOL),
            'Module32NextW': ([W.HANDLE, C.POINTER(native.MODULEENTRY32W)], W.BOOL),
            'VirtualQueryEx': ([W.HANDLE, C.c_void_p, C.POINTER(_MemoryRegion), C.c_size_t], C.c_size_t),
            'CreateFileW': ([W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE], W.HANDLE),
            'GetFileType': ([W.HANDLE], W.DWORD),
            'GetFinalPathNameByHandleW': ([W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD], W.DWORD),
            'GetFileInformationByHandle': ([W.HANDLE, C.POINTER(_FileInformation)], W.BOOL),
            'ReadFile': ([W.HANDLE, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p], W.BOOL),
        }
        for name, (parameters, result) in signatures.items():
            function = getattr(self.kernel, name)
            function.argtypes, function.restype = parameters, result
        self.psapi.GetMappedFileNameW.argtypes = [W.HANDLE, C.c_void_p, W.LPWSTR, W.DWORD]
        self.psapi.GetMappedFileNameW.restype = W.DWORD

    @contextmanager
    def process(self, game):
        handle = self.kernel.OpenProcess(_PROCESS_QUERY_INFORMATION | native.SYNCHRONIZE, False, game['pid'])
        if not handle:
            _native_error('OpenProcess')
        try:
            if self.identity(handle) != game:
                raise RuntimeError('Mapped module process identity differs from the owned game')
            yield handle
        finally:
            self.kernel.CloseHandle(handle)

    def identity(self, handle):
        if self.kernel.WaitForSingleObject(handle, 0) != native.WAIT_TIMEOUT:
            raise RuntimeError('Mapped module process is no longer live')
        identity = native._identity_from_handle(handle)
        if identity is None or self.kernel.WaitForSingleObject(handle, 0) != native.WAIT_TIMEOUT:
            raise RuntimeError('Mapped module process identity is unavailable')
        return identity

    def inventory(self, handle):
        identity = self.identity(handle)
        snapshot = self.kernel.CreateToolhelp32Snapshot(_MODULE_SNAPSHOT, identity['pid'])
        if snapshot == _INVALID_HANDLE:
            _native_error('CreateToolhelp32Snapshot')
        try:
            entry = native.MODULEENTRY32W()
            entry.dwSize = C.sizeof(entry)
            C.set_last_error(0)
            if not self.kernel.Module32FirstW(snapshot, C.byref(entry)):
                _native_error('Module32FirstW')
            result = []
            while True:
                name, path, base = entry.szModule, entry.szExePath, entry.modBaseAddr
                if (entry.th32ProcessID != identity['pid'] or type(base) is not int or base <= 0
                        or base != entry.hModule or entry.modBaseSize <= 0
                        or not 0 < _wide_length(name) < 255 or not 0 < _wide_length(path) < 259):
                    raise OSError('Module snapshot contains an invalid or truncated entry')
                result.append({'name': name, 'path': path, 'base': base, 'size': entry.modBaseSize})
                if len(result) > _MAX_MODULES:
                    raise OSError('Complete module snapshot exceeds its entry bound')
                C.set_last_error(0)
                if not self.kernel.Module32NextW(snapshot, C.byref(entry)):
                    if C.get_last_error() != _ERROR_NO_MORE_FILES:
                        _native_error('Module32NextW')
                    break
        finally:
            self.kernel.CloseHandle(snapshot)
        if self.identity(handle) != identity:
            raise RuntimeError('Mapped module process identity changed while enumerating')
        return result

    def mapping(self, handle, base):
        region = _MemoryRegion()
        C.set_last_error(0)
        length = self.kernel.VirtualQueryEx(handle, base, C.byref(region), C.sizeof(region))
        if length != C.sizeof(region):
            _native_error('VirtualQueryEx')
        if (region.base != base or region.allocationBase != base or region.state != _MEM_COMMIT
                or region.type != _MEM_IMAGE or region.regionSize <= 0):
            raise OSError('Selected module base is not a committed image allocation')
        path = _query_path('GetMappedFileNameW',
                           lambda buffer, size: self.psapi.GetMappedFileNameW(handle, base, buffer, size))
        return {'base': base, 'ntPath': path}

    @contextmanager
    def open_image(self, nt_path):
        # The collector validates the complete local NT path before calling us.
        # Reader-only sharing disallows ordinary write/delete opens during hashing.
        handle = self.kernel.CreateFileW(r'\\?\GLOBALROOT' + nt_path, _GENERIC_READ, _FILE_SHARE_READ,
                                         None, _OPEN_EXISTING, _FILE_FLAG_SEQUENTIAL_SCAN, None)
        if handle == _INVALID_HANDLE:
            _native_error('CreateFileW mapped backing')
        try:
            if self.kernel.GetFileType(handle) != _FILE_TYPE_DISK:
                raise OSError('Mapped image backing handle is not a disk file')
            yield handle
        finally:
            self.kernel.CloseHandle(handle)

    def file_info(self, handle):
        info = _FileInformation()
        C.set_last_error(0)
        if not self.kernel.GetFileInformationByHandle(handle, C.byref(info)):
            _native_error('GetFileInformationByHandle')
        if info.attributes & _FILE_ATTRIBUTE_DIRECTORY:
            raise OSError('Mapped image backing handle refers to a directory')

        def final_path(flags):
            return _query_path('GetFinalPathNameByHandleW',
                               lambda buffer, size: self.kernel.GetFinalPathNameByHandleW(handle, buffer, size, flags))

        return {
            'ntPath': final_path(_VOLUME_NAME_NT),
            'physicalPath': final_path(_VOLUME_NAME_DOS),
            'volumeSerial': str(info.volumeSerial),
            'fileId': f'{_uint64(info.indexHigh, info.indexLow):016x}',
            'size': _uint64(info.sizeHigh, info.sizeLow),
            'createdTime': _filetime(info.creation),
            'lastWriteTime': _filetime(info.write),
        }

    def read(self, handle, size):
        if type(size) is not int or not 0 < size <= 1024 * 1024:
            raise ValueError('Mapped image read requires a bounded positive chunk size')
        buffer, count = C.create_string_buffer(size), W.DWORD()
        C.set_last_error(0)
        if not self.kernel.ReadFile(handle, buffer, size, C.byref(count), None):
            _native_error('ReadFile mapped backing')
        if count.value > size:
            raise OSError('Mapped image read returned an invalid byte count')
        return buffer.raw[:count.value]
