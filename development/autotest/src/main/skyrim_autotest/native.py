"""Windows process identities and the machine-wide Skyrim VR session mutex.

Uses only the Python standard library. A PID alone is never an ownership proof.
"""
import ctypes as C
from ctypes import wintypes as W
import os
import time


QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 258


class PROCESSENTRY32W(C.Structure):
    _fields_ = [('dwSize', W.DWORD), ('cntUsage', W.DWORD), ('th32ProcessID', W.DWORD),
                ('th32DefaultHeapID', C.c_size_t), ('th32ModuleID', W.DWORD),
                ('cntThreads', W.DWORD), ('th32ParentProcessID', W.DWORD),
                ('pcPriClassBase', W.LONG), ('dwFlags', W.DWORD), ('szExeFile', W.WCHAR * 260)]


class MODULEENTRY32W(C.Structure):
    _fields_ = [('dwSize', W.DWORD), ('th32ModuleID', W.DWORD), ('th32ProcessID', W.DWORD),
                ('GlblcntUsage', W.DWORD), ('ProccntUsage', W.DWORD), ('modBaseAddr', C.c_void_p),
                ('modBaseSize', W.DWORD), ('hModule', W.HMODULE), ('szModule', W.WCHAR * 256),
                ('szExePath', W.WCHAR * 260)]


if os.name == 'nt':
    K = C.WinDLL('kernel32', use_last_error=True)
    U = C.WinDLL('user32', use_last_error=True)
    K.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
    K.OpenProcess.restype = W.HANDLE
    K.GetProcessId.argtypes = [W.HANDLE]
    K.GetProcessId.restype = W.DWORD
    K.CloseHandle.argtypes = [W.HANDLE]
    K.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
    K.CreateToolhelp32Snapshot.restype = W.HANDLE
    K.Process32FirstW.argtypes = [W.HANDLE, C.POINTER(PROCESSENTRY32W)]
    K.Process32NextW.argtypes = [W.HANDLE, C.POINTER(PROCESSENTRY32W)]
    K.GetProcessTimes.argtypes = [W.HANDLE] + [C.POINTER(W.FILETIME)] * 4
    K.QueryFullProcessImageNameW.argtypes = [W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD)]
    K.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    K.CreateMutexW.argtypes = [C.c_void_p, W.BOOL, W.LPCWSTR]
    K.CreateMutexW.restype = W.HANDLE
    K.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
    K.WaitForSingleObject.restype = W.DWORD
    K.ReleaseMutex.argtypes = [W.HANDLE]
    for query in (K.QueryPerformanceCounter, K.QueryPerformanceFrequency):
        query.argtypes = [C.POINTER(C.c_longlong)]
        query.restype = W.BOOL
    U.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]


def _read_performance_counter(name):
    if os.name != 'nt':
        raise OSError('Windows performance counter unavailable')
    value = C.c_longlong()
    if not getattr(K, name)(C.byref(value)):
        raise C.WinError(C.get_last_error())
    return value.value


def qpc_ticks():
    """Read native QPC ticks for brackets shared with Windows game providers."""
    return _read_performance_counter('QueryPerformanceCounter')


def qpc_frequency():
    """Return the native ticks per second, without converting the time origin."""
    frequency = _read_performance_counter('QueryPerformanceFrequency')
    if frequency <= 0:
        raise OSError('Windows performance counter frequency is not positive')
    return frequency


def _identity_from_handle(h):
    pid = K.GetProcessId(h)
    if not pid:
        return None
    values = [W.FILETIME() for _ in range(4)]
    if not K.GetProcessTimes(h, *(C.byref(v) for v in values)):
        return None
    birth = (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime
    path = C.create_unicode_buffer(32768)
    size = W.DWORD(len(path))
    if not K.QueryFullProcessImageNameW(h, 0, path, C.byref(size)):
        return None
    return {'pid': int(pid), 'birth': birth, 'path': path.value}


def identity(pid):
    h = K.OpenProcess(QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return None
    try:
        return _identity_from_handle(h)
    finally:
        K.CloseHandle(h)


def alive(ident):
    """Observe this exact process running on both sides of the identity read."""
    if not ident:
        return False
    expected = {key: ident[key] for key in ('pid', 'birth', 'path')}
    h = K.OpenProcess(QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, int(expected['pid']))
    if not h:
        return False
    try:
        return (K.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
                and _identity_from_handle(h) == expected
                and K.WaitForSingleObject(h, 0) == WAIT_TIMEOUT)
    finally:
        K.CloseHandle(h)


def focus_owned(ident, timeout=3, *, activate=True):
    """Bounded foreground requests; observe success and never touch foreign queues."""
    import math
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 5:
        raise ValueError('Owned focus timeout must be finite within (0, 5]')
    if type(activate) is not bool: raise ValueError('Owned activation choice must be boolean')
    if not alive(ident):
        raise RuntimeError('Cannot focus a process whose identity changed')
    U.GetForegroundWindow.restype = W.HWND
    U.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    U.GetWindowThreadProcessId.restype = W.DWORD
    U.IsWindowVisible.argtypes = [W.HWND]
    U.ShowWindowAsync.argtypes = [W.HWND, C.c_int]
    U.SetForegroundWindow.argtypes = [W.HWND]
    U.AttachThreadInput.argtypes = [W.DWORD, W.DWORD, W.BOOL]
    U.PeekMessageW.argtypes = [C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]
    U.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    U.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    K.GetCurrentThreadId.restype = W.DWORD
    found = []
    callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def visit(hwnd, _):
        pid = W.DWORD()
        U.GetWindowThreadProcessId(hwnd, C.byref(pid))
        if pid.value == ident['pid'] and U.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True
    callback = callback_type(visit)
    U.EnumWindows(callback, 0)
    if not found:
        return {'requested': False, 'focused': False, 'reason': 'no-owned-visible-window', 'attempts': 0}
    window = found[0]
    attachment = {'attempted': False, 'attached': False}
    windows = []
    for hwnd in found:
        title, classname = C.create_unicode_buffer(512), C.create_unicode_buffer(256)
        U.GetWindowTextW(hwnd, title, len(title))
        U.GetClassNameW(hwnd, classname, len(classname))
        windows.append({'hwnd': int(hwnd), 'title': title.value, 'class': classname.value})
    def result(**values):
        foreground = U.GetForegroundWindow()
        pid = W.DWORD()
        foreground_thread = U.GetWindowThreadProcessId(foreground, C.byref(pid)) if foreground else 0
        return {**values, 'ownedWindows': windows, 'targetWindow': int(window), 'foreground': {'hwnd': int(foreground or 0), 'pid': int(pid.value), 'thread': int(foreground_thread)}, 'attachment': dict(attachment)}
    started = time.monotonic()
    deadline = started + timeout
    requested, attempts, attached_attempted = False, 0, False
    def target_thread():
        if not alive(ident):
            return 0
        pid = W.DWORD()
        thread = U.GetWindowThreadProcessId(window, C.byref(pid))
        return thread if pid.value == ident['pid'] and U.IsWindowVisible(window) else 0
    def focused():
        pid = W.DWORD()
        U.GetWindowThreadProcessId(U.GetForegroundWindow(), C.byref(pid))
        return pid.value == ident['pid'] and alive(ident)
    if not activate:
        if not target_thread(): raise RuntimeError('Owned window identity changed during focus observation')
        return result(requested=False, focused=focused(), reason='observe-only', attempts=0)
    while time.monotonic() < deadline:
        thread = target_thread()
        if not thread:
            return result(requested=requested, focused=False, reason='owned-window-identity-changed', attempts=attempts)
        if focused():
            return result(requested=requested, focused=True, attempts=attempts)
        # This API posts the restore request instead of waiting for a possibly
        # still-loading window. Foreground activation may also settle later.
        U.ShowWindowAsync(window, 9)
        requested = bool(U.SetForegroundWindow(window)) or requested
        attempts += 1
        if not attached_attempted and time.monotonic() - started >= .5:
            attached_attempted = True
            current = K.GetCurrentThreadId()
            # Only our own live game's input thread may be joined. Never attach
            # to the unrelated foreground application or inject keyboard events.
            if current != thread and target_thread() == thread:
                # Ensure the executor has its own message queue before attaching.
                message = W.MSG()
                U.PeekMessageW(C.byref(message), None, 0, 0, 0)
                attachment.update(attempted=True, executorThread=int(current), gameThread=int(thread))
                C.set_last_error(0)
                attached = bool(U.AttachThreadInput(current, thread, True))
                attachment.update(attached=attached, error=0 if attached else C.get_last_error())
                if attached:
                    try:
                        if target_thread() == thread:
                            requested = bool(U.SetForegroundWindow(window)) or requested
                            attempts += 1
                    finally:
                        C.set_last_error(0)
                        detached = bool(U.AttachThreadInput(current, thread, False))
                        attachment.update(detached=detached, detachError=0 if detached else C.get_last_error())
        if focused():
            return result(requested=requested, focused=True, attempts=attempts)
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(.1, remaining))
    return result(requested=requested, focused=False, reason='foreground-request-deadline', attempts=attempts)


def processes():
    snap = K.CreateToolhelp32Snapshot(2, 0)
    if snap == C.c_void_p(-1).value:
        raise C.WinError(C.get_last_error())
    out = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = C.sizeof(entry)
        C.set_last_error(0)
        ok = K.Process32FirstW(snap, C.byref(entry))
        if not ok:
            error = C.get_last_error()
            if error:
                raise C.WinError(error)
            raise OSError('Process32FirstW failed without a Win32 error; process inventory unavailable')
        while True:
            out.append({'pid': entry.th32ProcessID, 'parent': entry.th32ParentProcessID,
                        'name': entry.szExeFile})
            C.set_last_error(0)
            if not K.Process32NextW(snap, C.byref(entry)):
                error = C.get_last_error()
                if error == 18:  # ERROR_NO_MORE_FILES is the only complete end.
                    break
                if error:
                    raise C.WinError(error)
                raise OSError('Process32NextW failed without a Win32 error; partial inventory refused')
    finally:
        K.CloseHandle(snap)
    return out


def modules(ident):
    """Identity-bracketed module paths; unavailable enumeration is an error."""
    if not alive(ident):
        raise RuntimeError('Module inventory process identity changed')
    K.Module32FirstW.argtypes = [W.HANDLE, C.POINTER(MODULEENTRY32W)]
    K.Module32NextW.argtypes = [W.HANDLE, C.POINTER(MODULEENTRY32W)]
    snapshot = None
    for attempt in range(3):
        snapshot = K.CreateToolhelp32Snapshot(0x18, ident['pid'])
        if snapshot != C.c_void_p(-1).value:
            break
        error = C.get_last_error()
        if error != 24 or attempt == 2:
            raise C.WinError(error)
        time.sleep(.05)
    try:
        entry = MODULEENTRY32W()
        entry.dwSize = C.sizeof(entry)
        out = []
        if not K.Module32FirstW(snapshot, C.byref(entry)):
            raise C.WinError(C.get_last_error())
        while True:
            out.append(entry.szExePath)
            if not K.Module32NextW(snapshot, C.byref(entry)):
                if C.get_last_error() != 18:
                    raise C.WinError(C.get_last_error())
                break
    finally:
        K.CloseHandle(snapshot)
    if not alive(ident):
        raise RuntimeError('Module inventory process identity changed')
    return out


def close(ident, *, system_command=False):
    if not alive(ident):
        return {'requested': False, 'windows': [], 'reason': 'identity-not-live'}
    if type(system_command) is not bool: raise ValueError('Close route must be boolean')
    requests = []
    U.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    U.PostMessageW.restype = W.BOOL
    U.IsWindowVisible.argtypes = [W.HWND]
    U.IsWindowVisible.restype = W.BOOL
    callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def callback(hwnd, _):
        pid = W.DWORD()
        U.GetWindowThreadProcessId(hwnd, C.byref(pid))
        if pid.value == ident['pid'] and alive(ident) and (not system_command or U.IsWindowVisible(hwnd)):
            # SC_CLOSE takes the application's ordinary system-menu close path.
            # It is a graceful request, never a process termination/dismissal.
            message, wparam = (0x112, 0xF060) if system_command else (0x10, 0)
            C.set_last_error(0)
            accepted = bool(U.PostMessageW(hwnd, message, wparam, 0))
            requests.append({'hwnd': int(hwnd), 'message': message, 'accepted': accepted,
                             'error': 0 if accepted else C.get_last_error()})
        return True
    U.EnumWindows.argtypes = [callback_type, W.LPARAM]
    U.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    U.EnumWindows(callback_type(callback), 0)
    return {'requested': bool(requests), 'windows': requests, 'systemCommand': system_command,
            'shutdownObserved': False}


def close_game_window(ident, *, expected_class):
    """Post one WM_CLOSE only to a uniquely identified owned primary window.

    Unlike generic close(), this never closes helper windows. A query failure,
    ambiguous selection or identity change refuses without a broad fallback.
    Posting remains asynchronous and never proves exit or a successful teardown.
    """
    if (not isinstance(expected_class, str) or not 1 <= len(expected_class) <= 128
            or '\0' in expected_class):
        raise ValueError('Primary game close requires an explicit window class')
    selection = {'policy': 'unique-visible-ownerless-game-class-v1',
                 'expectedClass': expected_class, 'observedOwnedWindows': []}
    result = {'requested': False, 'windows': [], 'systemCommand': False,
              'shutdownObserved': False, 'selection': selection}
    if not alive(ident):
        return dict(result, reason='identity-not-live')
    U.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
    U.GetWindowThreadProcessId.restype = W.DWORD
    U.IsWindowVisible.argtypes = [W.HWND]
    U.IsWindowVisible.restype = W.BOOL
    U.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    U.GetClassNameW.restype = C.c_int
    U.GetWindow.argtypes = [W.HWND, W.UINT]
    U.GetWindow.restype = W.HWND
    U.GetWindowLongPtrW.argtypes = [W.HWND, C.c_int]
    U.GetWindowLongPtrW.restype = C.c_ssize_t
    U.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    U.PostMessageW.restype = W.BOOL
    callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    U.EnumWindows.argtypes = [callback_type, W.LPARAM]
    U.EnumWindows.restype = W.BOOL
    errors, candidates = [], []

    def query(hwnd):
        pid = W.DWORD()
        thread = int(U.GetWindowThreadProcessId(hwnd, C.byref(pid)))
        if not thread:
            raise RuntimeError('Window thread/process identity unavailable')
        if pid.value != ident['pid']:
            return None
        name = C.create_unicode_buffer(256)
        length = int(U.GetClassNameW(hwnd, name, len(name)))
        if not 0 < length < len(name) - 1:
            raise RuntimeError('Owned window class unavailable or truncated')
        C.set_last_error(0)
        owner = U.GetWindow(hwnd, 4)  # GW_OWNER; an owned popup is not primary.
        if not owner and C.get_last_error():
            raise RuntimeError('Owned window owner query unavailable')
        C.set_last_error(0)
        style = int(U.GetWindowLongPtrW(hwnd, -20))  # GWL_EXSTYLE / LONG_PTR.
        if style == 0 and C.get_last_error():
            raise RuntimeError('Owned window extended styles unavailable')
        return {'hwnd': int(hwnd), 'pid': int(pid.value), 'thread': thread,
                'class': name.value, 'visible': bool(U.IsWindowVisible(hwnd)),
                'owner': int(owner or 0), 'extendedStyle': style}

    def eligible(row):
        return (row['class'] == expected_class and row['visible'] and
                row['owner'] == 0 and not row['extendedStyle'] & 0x80)  # WS_EX_TOOLWINDOW.

    def visit(hwnd, _):
        try:
            row = query(hwnd)
            if row is not None:
                selection['observedOwnedWindows'].append(row)
                if eligible(row):
                    candidates.append(row)
            return True
        except Exception as error:
            # ctypes callbacks cannot propagate Python exceptions safely.
            errors.append(str(error))
            return False

    C.set_last_error(0)
    enumerated = bool(U.EnumWindows(callback_type(visit), 0))
    if errors or not enumerated:
        selection['queryErrors'] = errors
        return dict(result, reason='window-inventory-unavailable')
    selection['candidateCount'] = len(candidates)
    if len(candidates) != 1:
        return dict(result, reason='primary-window-unavailable' if not candidates else 'primary-window-ambiguous')
    chosen = candidates[0]
    if not alive(ident):
        return dict(result, reason='identity-changed-before-close')
    try:
        current = query(chosen['hwnd'])
    except Exception as error:
        selection['recheckError'] = str(error)
        return dict(result, reason='primary-window-recheck-unavailable')
    if current != chosen or current is None or not eligible(current) or not alive(ident):
        return dict(result, reason='primary-window-changed-before-close')
    selection['targetWindow'] = chosen['hwnd']
    C.set_last_error(0)
    accepted = bool(U.PostMessageW(chosen['hwnd'], 0x10, 0, 0))
    result['windows'] = [dict(current, message=0x10, accepted=accepted,
                              error=0 if accepted else C.get_last_error())]
    result['requested'] = True
    return result


def terminate(ident):
    if not alive(ident):
        return
    h = K.OpenProcess(0x1001, False, ident['pid'])
    if not h:
        raise C.WinError(C.get_last_error())
    try:
        # Recheck after acquiring the process handle; a reused PID cannot be killed.
        values = [W.FILETIME() for _ in range(4)]
        if not K.GetProcessTimes(h, *(C.byref(v) for v in values)):
            raise C.WinError(C.get_last_error())
        birth = (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime
        if birth != ident['birth']:
            return
        if not K.TerminateProcess(h, 125):
            raise C.WinError(C.get_last_error())
    finally:
        K.CloseHandle(h)


class Busy(RuntimeError):
    pass


class SessionMutex:
    def __enter__(self):
        self.handle = K.CreateMutexW(None, False, 'Local\\SkyrimVRAutotestSession-v1')
        if not self.handle:
            raise C.WinError(C.get_last_error())
        result = K.WaitForSingleObject(self.handle, 0)
        if result not in (0, 0x80):
            K.CloseHandle(self.handle)
            raise Busy('Another test runner or recovery owns the Skyrim VR session')
        return self

    def __exit__(self, *args):
        K.ReleaseMutex(self.handle)
        K.CloseHandle(self.handle)
