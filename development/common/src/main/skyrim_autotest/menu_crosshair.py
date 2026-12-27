"""Observe an owned SE camera turn before releasing the cached crosshair."""

import math
import time
import uuid

from . import se_look
from .platform_client import owned_world
from .inspect_extension import _module
from .platform import Backend
from .readiness_state import gameplay_ready
from .se_camera import Observer
from .se_gameplay import _require_neutral_keyboard


MAX_PULSES = 6
RELEASE_SECONDS = 14
SETTLE_SECONDS = 2.4
MIN_MOTION = math.radians(.15)
STEEP_ELEVATION = math.radians(20)
LEVEL_ELEVATION = math.radians(3)
MAX_PITCH_PULSE = math.radians(12)
MAX_PITCH_EXCURSION = math.radians(30)


def _engine_camera(value, *, third=False):
    pov, state = ('third', 9) if third else ('first', 0)
    orbit = value.get('orbit') if isinstance(value, dict) else None
    if (not isinstance(orbit, dict) or orbit.get('on') is not False or orbit.get('applied') is not False
            or value.get('pov') != pov or type(value.get('stateId')) is not int
            or value['stateId'] != state
            or value.get('freeCamBackend') != 'engine' or value.get('freeCam') is not False
            or value.get('freeCamOwned') is not False):
        raise ValueError(f'Ordinary {pov}-person camera is unavailable for SE menu exit')


def _passive_view(camera, player):
    """Use telemetry for stability only. It cannot authorize look input."""
    point = [camera.get('cam' + axis) for axis in 'XYZ']
    angles = [camera.get('camPitch'), camera.get('camYaw')]
    route = [camera['orbit'].get(k) for k in ('session', 'revision')]
    if (camera.get('camAngles') != 'worldEuler' or not se_look._vector(point)
            or not se_look._vector(player) or not isinstance(camera.get('thirdPersonState'), dict)
            or any(type(v) not in (float, int) or not -math.tau <= v <= math.tau for v in angles)
            or any(type(v) is not int or v < 0 for v in route)):
        raise ValueError('Incomplete third-person camera telemetry for passive SE menu exit')
    return dict(pov='third', stateId=9, position=point, playerPosition=player,
                pitch=angles[0], yaw=angles[1], orbitIdentity=route)


def _yaw(before, after):
    return math.remainder(after['yaw'] - before['yaw'], math.tau)


def _stable(first, second):
    return (abs(_yaw(first, second)) <= se_look._SETTLED_ANGLE
            and abs(first['pitch'] - second['pitch']) <= se_look._SETTLED_ANGLE
            and math.dist(first['position'], second['position']) <= 2
            and math.dist(first['playerPosition'], second['playerPosition']) <= 2)


def _counts(axis, pitch, gain):
    if gain is None:
        # Start toward level on ordinary mouse settings. The measured response
        # supplies the actual sign for subsequent pulses, including inversion.
        direction = pitch if axis == 'pitch' else 1
        return int(math.copysign(se_look._CALIBRATION_COUNTS, direction))
    if axis == 'yaw':
        return min(se_look.MAX_COUNTS, max(1, int(se_look._ANGLE_PER_PULSE / abs(gain))))
    angle = min(abs(pitch), se_look._ANGLE_PER_PULSE)
    limit = min(se_look.MAX_COUNTS, max(1, int(angle / abs(gain))))
    return int(math.copysign(limit, -pitch / gain))


class NativeRelease:
    def __init__(self, session, record, receipt, crosshair, mutate):
        self.session = session
        self.backend = Backend(session, min(record['deadlineMonotonic'], time.monotonic() + RELEASE_SECONDS))
        self.fallback_deadline = record['deadlineMonotonic']
        self.receipt = receipt
        self.crosshair = crosshair
        self.mutate = mutate
        pins = se_look.policy(session.state['configuration']['se_look'])
        if 'cameraObserverSha256' not in pins:
            raise ValueError('SE menu exit requires a pinned camera observer')
        self.image = {'basename': 'devbench.dll', 'sha256': pins['devbenchSha256']}
        self.world = owned_world(self.backend)
        self.cell, position = self._cell()
        self.context = None
        self.cleared_view = None
        host = self.backend.call('camera', {'action': 'get'})
        self.initially_clear = receipt['before']['returned'] is None
        third = (self.initially_clear and 'standardAnchor' not in record
                 and isinstance(host, dict) and host.get('pov') == 'third')
        _engine_camera(host, third=third)
        self.passive = _passive_view(host, position) if third else None
        if third:
            receipt.update(route='passive-third-person', initialCamera=self.passive,
                           devbenchModule=_module(self.backend, self.world['game'], self.image))
        else:
            self.camera = Observer(self.backend, self.world, self.cell, pins['cameraObserverSha256'])
            receipt.update(route='native-projected-camera-axis', cameraAdmission=self.camera.admission)
        receipt.update(world=self.world, cellId=self.cell, deadlineMonotonic=self.backend.end, pulses=[])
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
        return int(form_id, 16), scene.get('position')

    def _scope(self):
        self._game()
        cell, position = self._cell()
        if cell != self.cell:
            raise ValueError('Gameplay cell changed during SE crosshair release')
        host = self.backend.call('camera', {'action': 'get'})
        _engine_camera(host, third=self.passive is not None)
        if self.passive is not None:
            view = _passive_view(host, position)
            if view['orbitIdentity'] != self.passive['orbitIdentity'] or not _stable(self.passive, view):
                raise ValueError('Third-person camera changed during passive SE menu exit')
            return view

    def _view(self, backend=None):
        sample = self.camera.read(self.backend if backend is None else backend)
        context = (sample['pov'], sample['stateId'], sample['playerHandle'])
        if self.context is None:
            self.context = context
        elif self.context != context:
            raise ValueError('Ordinary camera context changed during SE crosshair release')
        return sample

    def _admit(self):
        from .transport import request
        module = _module(self.backend, self.world['game'], self.image)
        registry = request(self.world['port'], 'api/tools', timeout=min(3, self.backend.remaining()))
        schema = se_look.require_input_schema(registry)
        caps = self.backend.call(se_look.TOOL, {'action': 'capabilities'})
        se_look.require_input_capability(caps)
        self.receipt.update(devbenchModule=module, inputSchema=schema, inputCapability=caps)
        self.session.save()
        return module

    def _settle(self, before, axis, counts, gain, start_pitch):
        end = min(self.backend.end, time.monotonic() + SETTLE_SECONDS)
        backend = Backend(self.session, end)
        prior = None
        while time.monotonic() < end:
            self._game(backend)
            after = self._view(backend)
            yaw = _yaw(before, after)
            pitch = after['pitch'] - before['pitch']
            if axis == 'pitch':
                primary, secondary = pitch, yaw
                limit = MAX_PITCH_PULSE
                if abs(after['pitch'] - start_pitch) > MAX_PITCH_EXCURSION:
                    raise ValueError('Camera exceeded the SE shutdown pitch excursion')
            else:
                primary, secondary = yaw, pitch
                limit = math.radians(30)
            moving = abs(primary) >= MIN_MOTION
            if (abs(primary) > limit or math.dist(before['position'], after['position']) > 8
                    or math.dist(before['playerPosition'], after['playerPosition']) > 8
                    or abs(secondary) > max(.007, .25 * abs(primary))
                    or (gain is not None and moving and primary * gain * counts < 0)):
                raise ValueError(f'Camera response exceeds the bounded SE shutdown {axis}')
            if axis == 'pitch' and gain is not None and moving and abs(after['pitch']) >= abs(before['pitch']):
                raise ValueError('Camera moved away from level during SE shutdown')
            if time.monotonic() >= end:
                break
            if moving and prior is not None and _stable(prior, after):
                return prior, after, primary
            prior = after if moving else None
            time.sleep(min(.08, max(0, end - time.monotonic())))
        raise TimeoutError('Actual SE shutdown camera rotation did not settle')

    def _read_cache(self, view):
        before = self._scope() or self._view()
        entry = self.crosshair(self.backend.call)
        if self.passive is None:
            after = self._view()
            self._scope()
        else:
            after = self._scope()
        if not _stable(view, before) or not _stable(view, after):
            raise ValueError('Camera moved during the SE crosshair-cache observation')
        self.receipt['samples'].append({'value': entry, 'beforeCamera': before, 'afterCamera': after,
                                        'observedMonotonic': time.monotonic()})
        self.session.save()
        return entry['returned'] is None

    def _clear_pair(self, view):
        if self.passive is None:
            self.backend.pause(.2)
        else:
            from . import frame_progress
            sample = frame_progress.observe(self.backend, dict(
                domain=frame_progress.DOMAIN, observationSeconds=.2, minimumAdvance=1))
            self.receipt['emptyFrameInterval'] = sample['gameFrames']
            if not sample['gameFrames']['advanced']:
                raise ValueError('No advancing frame between empty third-person cache observations')
        if not self._read_cache(view):
            raise ValueError('SKSE crosshair reference rebounded before SE menu exit')
        self.cleared_view = view

    def verify(self):
        if not self._read_cache(self.cleared_view):
            raise ValueError('SKSE crosshair reference returned before the SE menu transition')

    def _return_from_hold(self, view):
        from . import fixture_anchor as arena, se_standard_shutdown as shutdown

        if not shutdown._level(view):
            return False
        reference = shutdown.interactive_marker(self.backend, self.world, view['playerHandle'])
        if not reference or shutdown._pose(view, view['playerHandle']):
            return False
        arena._qualify(self.backend)
        _require_neutral_keyboard(self.backend)
        self._scope()
        current = self._view()
        if (current['playerHandle'] != view['playerHandle'] or not _stable(view, current)
                or shutdown.interactive_marker(self.backend, self.world, current['playerHandle']) != reference):
            raise ValueError('Player or marker changed before interactive anchor return')
        args = {'action': 'call', 'script': 'ObjectReference', 'function': 'MoveTo',
                'self': {'form': shutdown.MOVE_TARGET}, 'args': [{'form': reference}, *arena.OFFSET, False]}
        answer = self.mutate('crosshairReturn', 'papyrus', args, action_call=self.backend.call)
        if (answer.get('called') is not True or str(answer.get('returnedType')).lower() != 'none'
                or 'returned' not in answer or answer['returned'] is not None):
            raise ValueError('Interactive return acknowledgement unavailable. No retry.')
        self.backend.pause(.21)
        self._scope()
        after = self._view()
        if (not shutdown._pose(after, view['playerHandle'])
                or shutdown.interactive_marker(self.backend, self.world, view['playerHandle']) != reference):
            raise ValueError('Original interactive QASmoke anchor could not be verified')
        self.receipt['interactiveReturn'] = dict(before=view, after=after, marker=reference)
        return True

    def run(self):
        initially_clear = self.initially_clear
        view = self._scope() or self._view()
        if not initially_clear and self._return_from_hold(view):
            view = self._view()
            initially_clear = self._read_cache(view)
        if initially_clear:
            if not self._read_cache(view):
                raise ValueError('SKSE crosshair was no longer empty before SE menu exit')
            self._clear_pair(view)
            return

        module = self._admit()
        start_pitch = view['pitch']
        axis = 'pitch' if abs(start_pitch) >= STEEP_ELEVATION else 'yaw'
        gain = None
        for index in range(MAX_PULSES):
            if _module(self.backend, self.world['game'], self.image) != module:
                raise ValueError('DevBench image changed during SE crosshair release')
            _require_neutral_keyboard(self.backend)
            self._scope()
            before = self._view()
            if not _stable(view, before):
                raise ValueError('Camera moved before bounded SE shutdown input')
            counts = _counts(axis, before['pitch'], gain)
            dx, dy = (0, counts) if axis == 'pitch' else (counts, 0)
            timeout = min(se_look.MAX_TIMEOUT_MS, int((self.backend.remaining() - .15) * 1000))
            if not 1 <= abs(counts) <= se_look.MAX_COUNTS or timeout < 100:
                raise TimeoutError('Cannot reserve a bounded SE shutdown mouse pulse')
            wire = {'action': 'pulse', 'dx': dx, 'dy': dy, 'timeoutMs': timeout,
                    'requestNonce': uuid.uuid4().hex, 'expectedCellId': self.cell}
            step = {'stage': f'crosshairPulse{index + 1}', 'axis': axis, 'status': 'intent',
                    'before': before, 'request': wire}
            self.receipt['pulses'].append(step)
            answer = self.mutate(step['stage'], se_look.TOOL, wire, action_call=self.backend.call)
            se_look.require_mouse_pulse(answer, wire)
            first, view, observed = self._settle(before, axis, counts, gain, start_pitch)
            self._scope()
            step.update(status='observed', firstSettled=first, after=view,
                        yawDeltaRadians=_yaw(before, view), pitchDeltaRadians=view['pitch'] - before['pitch'],
                        observedMonotonic=time.monotonic())
            self.session.save()
            if self._read_cache(view):
                self._clear_pair(view)
                if _module(self.backend, self.world['game'], self.image) != module:
                    raise ValueError('DevBench image changed before the SE menu transition')
                self._game()
                return
            if axis == 'pitch' and abs(view['pitch']) <= LEVEL_ELEVATION:
                axis, gain = 'yaw', None
            else:
                gain = observed / counts
        from .menu_pick_comparison import compare
        comparison = self.receipt['enginePickComparison'] = compare(
            self.session, self.world, self.cell, view, self.receipt['samples'][-1]['value'],
            self.fallback_deadline, self.crosshair)
        self.session.save()
        if comparison.get('classification') != 'engine-and-cache-select-fixture':
            raise ValueError('SKSE crosshair reference remains after bounded native camera rotation')
        from . import se_fixture_retirement
        self.backend = Backend(self.session, min(self.fallback_deadline, time.monotonic() + se_fixture_retirement.SECONDS))

        def observe():
            self._scope()
            latest = self._view()
            if not _stable(view, latest):
                raise ValueError('SE camera changed during the owned fixture relocation')
            return latest

        se_fixture_retirement.relocate(
            self.backend, self.world, self.cell, view, comparison, self.receipt, observe, self.crosshair, self.mutate)
        if not self._read_cache(view):
            raise ValueError('SKSE crosshair reference remains after observed SE fixture relocation')
        self._clear_pair(view)
        self.backend = Backend(self.session, self.fallback_deadline)
