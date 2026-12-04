"""A target-independent read of the projected, ordinary SE camera."""

import math

from . import inspect_extension, se_look


MODULE = 'AutotestSECameraObserver.dll'
PROVIDER = 'autotest_se_camera'
PROTOCOL = 'se-gameplay-camera/1'
CAPABILITIES = {'protocol': PROTOCOL, 'edition': 'se', 'runtimeVersion': '1.7.104.0',
                'units': 'skyrim_engine_units'}


def export(pin):
    return {'kind': inspect_extension.KIND, 'provider': PROVIDER, 'providerVersion': '1.0.0',
            'providerModule': {'basename': MODULE, 'sha256': pin}, 'responseContract': 'owned-snapshot-v2',
            'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['kind', 'action'],
                            'properties': {'kind': {'const': PROVIDER},
                                           'action': {'enum': ['snapshot', 'capabilities']},
                                           'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
                                           'requestNonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}},
            'inputs': [], 'resultTypes': {'player': 'object', 'camera': 'object'}}


def projected_view(raw, cell):
    if not all(raw.get(key) == value for key, value in CAPABILITIES.items()):
        raise ValueError('Projected SE camera snapshot does not match its admitted protocol')
    player, camera = raw['player'], raw['camera']
    if (not se_look._valid_ref(player) or player['formId'] != '0x00000014' or player['baseFormId'] != '0x00000007'
            or int(player['cellFormId'], 16) != cell or not se_look._vector(player.get('position'))):
        raise ValueError('Projected SE camera sample is outside the owned player or cell')
    if (camera.get('pov') != 'first' or type(camera.get('stateId')) is not int or camera['stateId'] != 0
            or not se_look._basis(camera)):
        raise ValueError('Ordinary first-person SE camera projection is unavailable')
    x, y, z = camera['forward']
    horizontal = math.hypot(x, y)
    if horizontal < .1:
        raise ValueError('Camera view is too close to vertical to measure azimuth')
    return {'pov': camera['pov'], 'stateId': camera['stateId'],
            'yaw': math.atan2(x, y), 'pitch': math.atan2(z, horizontal), 'position': camera['origin'],
            'playerHandle': player['runtimeHandle'], 'playerPosition': player['position']}


class Observer:
    def __init__(self, backend, world, cell, pin):
        self.backend = backend
        self.world = world
        self.cell = cell
        self.export = export(pin)
        inspect_extension.validate_export(self.export)
        self.admission = inspect_extension.admit(
            backend, self.export, world['game'], backend.call('inspect', {'kind': 'extensions'}), [],
            required_capabilities=CAPABILITIES)

    def read(self, backend=None):
        source = self.backend if backend is None else backend
        raw, cursor = inspect_extension.snapshot(source, self.export, {}, self.world['game'],
                                                 self.world['worldGeneration'], self.admission)
        result = projected_view(raw, self.cell)
        source.s.state.setdefault('testExtensionReadCursors', {})[PROVIDER] = cursor
        source.s.save()
        return {**result, 'projectionSample': {'requestNonce': raw['sample']['requestNonce'], **cursor}}
