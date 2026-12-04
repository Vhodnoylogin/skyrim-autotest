"""Observe an owned SE camera turn before releasing the cached crosshair."""

import math
import time
import uuid

from . import se_look
from .fixture_actors import owned_world
from .inspect_extension import _module
from .platform import Backend
from .readiness_state import gameplay_ready
from .se_camera import Observer
from .se_gameplay import _require_neutral_keyboard


MAX_PULSES = 6
RELEASE_SECONDS = 14
SETTLE_SECONDS = 2.4
MIN_YAW = math.radians(.15)


def _engine_camera(value):
    orbit = value.get('orbit') if isinstance(value, dict) else None
    if (not isinstance(orbit, dict) or orbit.get('on') is not False or orbit.get('applied') is not False
            or value.get('pov') != 'first' or type(value.get('stateId')) is not int
            or value['stateId'] != 0
            or value.get('freeCamBackend') != 'engine' or value.get('freeCam') is not False
            or value.get('freeCamOwned') is not False):
        raise ValueError('Ordinary first-person camera is unavailable for SE menu exit')


def _yaw(before, after):
    return math.remainder(after['yaw'] - before['yaw'], math.tau)


def _stable(first, second):
    return (abs(_yaw(first, second)) <= se_look._SETTLED_ANGLE
            and abs(first['pitch'] - second['pitch']) <= se_look._SETTLED_ANGLE
            and math.dist(first['position'], second['position']) <= 2
            and math.dist(first['playerPosition'], second['playerPosition']) <= 2)


class NativeRelease:
    def __init__(self, session, record, receipt, crosshair, mutate):
        self.session = session
        self.backend = Backend(session, min(record['deadlineMonotonic'], time.monotonic() + RELEASE_SECONDS))
        self.receipt = receipt
        self.crosshair = crosshair
        self.mutate = mutate
        pins = se_look.policy(session.state['configuration']['se_look'])
        if 'cameraObserverSha256' not in pins:
            raise ValueError('SE menu exit requires a pinned camera observer')
        self.image = {'basename': 'devbench.dll', 'sha256': pins['devbenchSha256']}
        self.world = owned_world(self.backend)
        self.cell = self._cell()
        self.context = None
        self.cleared_view = None
        _engine_camera(self.backend.call('camera', {'action': 'get'}))
        self.camera = Observer(self.backend, self.world, self.cell, pins['cameraObserverSha256'])
        receipt.update(route='native-projected-camera-yaw', world=self.world, cellId=self.cell,
                       cameraAdmission=self.camera.admission,
                       deadlineMonotonic=self.backend.end, pulses=[])
        session.save()

    def _game(self, backend=None):
        if owned_world(self.backend if backend is None else backend) != self.world:
            raise ValueError('Owned world or endpoint changed during SE crosshair release')

    def _cell(self):
        scene = self.backend.call('inspect', {'kind': 'scene'})
        menus = self.backend.call('menu', {'action': 'list'})
        if not gameplay_ready(scene, menus):
            raise ValueError('Playable world or unobstructed input unavailable during SE crosshair release')
        form_id = scene['cell'].get('formId')
        if not se_look._id(form_id):
            raise ValueError('Exact gameplay cell unavailable during SE crosshair release')
        return int(form_id, 16)

    def _scope(self):
        self._game()
        if self._cell() != self.cell:
            raise ValueError('Gameplay cell changed during SE crosshair release')
        _engine_camera(self.backend.call('camera', {'action': 'get'}))

    def _view(self, backend=None):
        sample = self.camera.read(backend)
        context = (sample['pov'], sample['stateId'], sample['playerHandle'])
        if self.context is None:
            self.context = context
        elif self.context != context:
            raise ValueError('Ordinary camera context changed during SE crosshair release')
        return sample

    def _admit(self):
        from .runner import request
        module = _module(self.backend, self.world['game'], self.image)
        registry = request(self.world['port'], 'api/tools', timeout=min(3, self.backend.remaining()))
        schema = se_look.require_input_schema(registry)
        caps = self.backend.call(se_look.TOOL, {'action': 'capabilities'})
        se_look.require_input_capability(caps)
        self.receipt.update(devbenchModule=module, inputSchema=schema, inputCapability=caps)
        self.session.save()
        return module

    def _settle(self, before, counts, gain):
        end = min(self.backend.end, time.monotonic() + SETTLE_SECONDS)
        backend = Backend(self.session, end)
        prior = None
        while time.monotonic() < end:
            self._game(backend)
            after = self._view(backend)
            yaw = _yaw(before, after)
            if (abs(yaw) > math.radians(30) or math.dist(before['position'], after['position']) > 8
                    or math.dist(before['playerPosition'], after['playerPosition']) > 8
                    or abs(after['pitch'] - before['pitch']) > max(.007, .25 * abs(yaw))
                    or (gain is not None and abs(yaw) > MIN_YAW and yaw * gain * counts < 0)):
                raise ValueError('Camera response exceeds the bounded SE shutdown yaw')
            if time.monotonic() >= end:
                break
            if abs(yaw) >= MIN_YAW and prior is not None and _stable(prior, after):
                return prior, after, yaw
            prior = after if abs(yaw) >= MIN_YAW else None
            time.sleep(min(.08, max(0, end - time.monotonic())))
        raise TimeoutError('Actual SE shutdown camera rotation did not settle')

    def _read_cache(self, view):
        self._scope()
        before = self._view()
        entry = self.crosshair(self.backend.call)
        after = self._view()
        self._scope()
        if not _stable(view, before) or not _stable(view, after):
            raise ValueError('Camera moved during the SE crosshair-cache observation')
        self.receipt['samples'].append({'value': entry, 'beforeCamera': before, 'afterCamera': after,
                                        'observedMonotonic': time.monotonic()})
        self.session.save()
        return entry['returned'] is None

    def _clear_pair(self, view):
        self.backend.pause(.2)
        if not self._read_cache(view):
            raise ValueError('SKSE crosshair reference rebounded before SE menu exit')
        self.cleared_view = view

    def verify(self):
        if not self._read_cache(self.cleared_view):
            raise ValueError('SKSE crosshair reference returned before the SE menu transition')

    def run(self, initially_clear):
        self._scope()
        view = self._view()
        if initially_clear:
            if not self._read_cache(view):
                raise ValueError('SKSE crosshair was no longer empty before SE menu exit')
            self._clear_pair(view)
            return

        module = self._admit()
        gain = None
        for index in range(MAX_PULSES):
            if _module(self.backend, self.world['game'], self.image) != module:
                raise ValueError('DevBench image changed during SE crosshair release')
            _require_neutral_keyboard(self.backend)
            self._scope()
            before = self._view()
            if not _stable(view, before):
                raise ValueError('Camera moved before bounded SE shutdown input')
            counts = (se_look._CALIBRATION_COUNTS if gain is None else
                      min(se_look.MAX_COUNTS, int(se_look._ANGLE_PER_PULSE / abs(gain))))
            timeout = min(se_look.MAX_TIMEOUT_MS, int((self.backend.remaining() - .15) * 1000))
            if counts < 1 or timeout < 100:
                raise TimeoutError('Cannot reserve a bounded SE shutdown mouse pulse')
            wire = {'action': 'pulse', 'dx': counts, 'dy': 0, 'timeoutMs': timeout,
                    'requestNonce': uuid.uuid4().hex, 'expectedCellId': self.cell}
            step = {'stage': f'crosshairPulse{index + 1}', 'before': before, 'request': wire, 'status': 'intent'}
            self.receipt['pulses'].append(step)
            answer = self.mutate(step['stage'], se_look.TOOL, wire, action_call=self.backend.call)
            se_look.require_mouse_pulse(answer, wire)
            first, view, yaw = self._settle(before, counts, gain)
            self._scope()
            step.update(status='observed', firstSettled=first, after=view, yawDeltaRadians=yaw,
                        observedMonotonic=time.monotonic())
            self.session.save()
            if self._read_cache(view):
                self._clear_pair(view)
                if _module(self.backend, self.world['game'], self.image) != module:
                    raise ValueError('DevBench image changed before the SE menu transition')
                self._game()
                return
            gain = yaw / counts
        raise ValueError('SKSE crosshair reference remains after bounded native camera rotation')
