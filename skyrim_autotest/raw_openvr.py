"""Read application-specific SteamVR state in a background client.

ABI checked against Valve openvr v1.26.7 headers/openvr_capi.h, IVRSystem_022.
No copied SDK is stored in Git. This never injects input or takes scene focus.
Background legacy bindings differ from the game's; this is not raw scene input.
"""
import ctypes as C
from pathlib import Path
from . import native


class Axis(C.Structure):
    _fields_ = [('x', C.c_float), ('y', C.c_float)]


class Controller(C.Structure):
    _fields_ = [('packet', C.c_uint32), ('pressed', C.c_uint64),
                ('touched', C.c_uint64), ('axes', Axis * 5)]


def observe(session):
    if not native.alive(session.state.get('game')):
        raise RuntimeError('Raw observation requires our live game session')
    dll = C.CDLL(str(Path(session.state['preflight']['runtime']) / 'bin/win64/openvr_api.dll'))
    dll.VR_InitInternal.argtypes = [C.POINTER(C.c_int), C.c_int]
    dll.VR_InitInternal.restype = C.c_size_t
    dll.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
    dll.VR_GetGenericInterface.restype = C.c_void_p
    error = C.c_int()
    dll.VR_InitInternal(C.byref(error), 3)  # Background, not a scene application.
    if error.value:
        raise RuntimeError(f'OpenVR background init: {error.value}')
    try:
        address = dll.VR_GetGenericInterface(b'FnTable:IVRSystem_022', C.byref(error))
        if error.value or not address:
            raise RuntimeError(f'OpenVR IVRSystem_022: {error.value}')
        table = C.cast(address, C.POINTER(C.c_void_p))
        role_index = C.WINFUNCTYPE(C.c_uint32, C.c_int)(table[17])
        state = C.WINFUNCTYPE(C.c_bool, C.c_uint32, C.POINTER(Controller), C.c_uint32)(table[33])
        result = {}
        for role, code in [('left', 1), ('right', 2)]:
            index, controller = role_index(code), Controller()
            ok = state(index, C.byref(controller), C.sizeof(controller))
            result[role] = {'index': index, 'ok': ok, 'packet': controller.packet,
                            'pressed': controller.pressed, 'touched': controller.touched,
                            'axes': [[a.x, a.y] for a in controller.axes]}
        return result
    finally:
        dll.VR_ShutdownInternal()


def scene_inventory(api, timeout):
    """Bound this background OpenVR read in a dedicated, non-scene process."""
    import json
    import subprocess
    import sys

    bootstrap = ('import json,sys; sys.path.insert(0, sys.argv[1]); '
                 'from skyrim_autotest.raw_openvr import _scene; print(json.dumps(_scene(sys.argv[2])))')
    command = [sys.executable, '-I', '-B', '-c', bootstrap, str(Path(__file__).resolve().parents[1]), api]
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, check=True,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        value = json.loads(result.stdout)
    except (ValueError, subprocess.SubprocessError) as error:
        raise RuntimeError('SteamVR background scene inventory unavailable') from error
    if (type(value) is not dict or value.keys() != {'scenePid', 'headsetConnected', 'calibrationState'}
            or type(value['scenePid']) is not int or not 0 <= value['scenePid'] < 2**32
            or type(value['headsetConnected']) is not bool or type(value['calibrationState']) is not int):
        raise RuntimeError('SteamVR background scene inventory is malformed')
    return value


def _scene(api):
    dll = C.CDLL(api)
    dll.VR_GetRuntimePath.argtypes = [C.POINTER(C.c_char), C.c_uint32, C.POINTER(C.c_uint32)]
    dll.VR_GetRuntimePath.restype = C.c_bool

    def require_runtime():
        path = C.create_string_buffer(32768)
        length = C.c_uint32()
        if (not dll.VR_GetRuntimePath(path, len(path), C.byref(length))
                or not 1 < length.value <= len(path) or path.raw[length.value - 1] != 0
                or Path(path.value.decode('utf-8')).resolve() != Path(api).resolve().parents[2]):
            raise RuntimeError('OpenVR selected a different runtime than the pinned API')

    require_runtime()
    dll.VR_InitInternal.argtypes = [C.POINTER(C.c_int), C.c_int]
    dll.VR_InitInternal.restype = C.c_size_t
    dll.VR_GetGenericInterface.argtypes = [C.c_char_p, C.POINTER(C.c_int)]
    dll.VR_GetGenericInterface.restype = C.c_void_p
    dll.VR_ShutdownInternal.argtypes = []
    dll.VR_ShutdownInternal.restype = None
    error = C.c_int()
    dll.VR_InitInternal(C.byref(error), 3)
    if error.value:
        raise RuntimeError(f'OpenVR background init: {error.value}')
    try:
        def slot(interface, index, return_type, *args):
            address = dll.VR_GetGenericInterface(b'FnTable:' + interface, C.byref(error))
            if error.value or not address:
                raise RuntimeError(f'OpenVR {interface.decode()}: {error.value}')
            table = C.cast(address, C.POINTER(C.c_void_p))
            if not table[index]:
                raise RuntimeError(f'OpenVR {interface.decode()} has no required function')
            return C.WINFUNCTYPE(return_type, *args)(table[index])

        # The producer is our already running SteamVR server. Applications_007
        # slot 29 is GetCurrentSceneProcessId, checked against Valve v1.26.7.
        active = slot(b'IVRApplications_007', 29, C.c_uint32)
        before = active()
        device_class = slot(b'IVRSystem_022', 19, C.c_int, C.c_uint32)
        is_connected = slot(b'IVRSystem_022', 20, C.c_bool, C.c_uint32)
        calibration = slot(b'IVRChaperone_004', 0, C.c_int)
        connected = device_class(0) == 1 and is_connected(0)
        state = calibration()
        if active() != before:
            raise RuntimeError('OpenVR scene changed during the background observation')
        require_runtime()
        return {'scenePid': before, 'headsetConnected': connected, 'calibrationState': state}
    finally:
        dll.VR_ShutdownInternal()
