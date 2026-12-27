"""SE menu teardown waits for measured camera motion and the exact cached-reference barrier."""
from copy import deepcopy
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import game_shutdown, menu_shutdown, runner, se_look


GAME = {'pid': 34136, 'birth': 134408700737306503, 'path': 'SkyrimSE.exe'}
CELL = '0x00032AE7'
OTHER_CELL = '0x00032AE8'
TARGET = '0xFF000857'
PINS = {'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64, 'cameraObserverSha256': 'c' * 64}
EMPTY = {'called': True, 'returned': None, 'returnedType': 'ObjectReference'}
OCCUPIED = {**EMPTY, 'returned': {'formId': TARGET}}
OTHER_REFERENCE = {**EMPTY, 'returned': {'formId': '0x0402A1C2'}}
QUIT = {'text': '$QUIT', 'index': 9, 'disabled': False}
DONE = {'called': True, 'returned': None, 'returnedType': 'none'}
# Original 20261204-182943-f3d2af camera lines 1258, 1266 and 1292.
ARCHIVE_EULER_DEGREES = ((114.285785, 14.601876), (114.924681, 14.970233), (118.230520, 16.855117))


def describe(script):
    if script == 'Game':
        scope = 'globalFunctions'
        methods = {'QuitToMainMenu': ([], 'none'), 'GetCurrentCrosshairRef': ([], 'objectreference')}
    else:
        if script != 'ObjectReference':
            raise AssertionError(script)
        scope = 'memberFunctions'
        methods = {'SetAngle': (['float'] * 3, 'none'),
                   'GetAngleX': ([], 'float'), 'GetAngleY': ([], 'float'), 'GetAngleZ': ([], 'float')}
    return {'name': script, scope: [
        {'name': key, 'params': [{'type': param} for param in params], 'returnType': result, 'native': True}
        for key, (params, result) in methods.items()
    ]}


def registry():
    properties = {'action': {'type': 'string', 'enum': ['capabilities', 'pulse']},
                  'requestNonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}
    for name, low, high in [('dx', -64, 64), ('dy', -64, 64), ('timeoutMs', 100, 1000),
                            ('expectedCellId', 1, 2**32 - 1)]:
        properties[name] = {'type': 'integer', 'minimum': low, 'maximum': high}
    return {'tools': [
        {'name': 'gfx', 'inputSchema': {'properties': {
            'op': {'enum': ['get', 'set', 'call']}, 'menu': {'type': 'string'},
            'path': {'type': 'string'}, 'args': {'type': 'array'},
        }}},
        {'name': se_look.TOOL, 'readOnly': False, 'inputSchema': {
            'type': 'object', 'additionalProperties': False, 'properties': properties,
        }},
    ]}


class MenuExitSession:
    def __init__(self, *, pinned=True, occupied=True):
        config = {'game_edition': 'se', 'se_shutdown': 'main-menu-v1'}
        if pinned:
            config['se_look'] = dict(PINS)
        self.state = {'id': 'menu-crosshair-fixture', 'configuration': config,
                      'game': deepcopy(GAME), 'port': 8123, 'ownedWorldGeneration': 1,
                      'owned': [{'role': 'game', 'identity': deepcopy(GAME)}],
                      'testProfile': 'disposable', 'gameplayBootstrap': {'completed': True},
                      'initialWorldTransition': {'completed': True, 'afterGame': deepcopy(GAME),
                                                 'worldGeneration': 1, 'cursor': 40}}
        self.clock = 100.0
        self.alive = True
        self.occupied = occupied
        self.empty_reply = dict(EMPTY)
        self.cell = CELL
        self.change_cell_when_empty = False
        self.load_at_menu_cursor = False
        self.load_started = False
        self.yaw = math.pi - .01
        self.motion_per_count = .0028
        self.projected_pitch = -.1
        self.pitch_per_count = math.radians(-.06088)
        self.vertical_yaw_per_count = 0.
        self.reverse_pitch_after_calibration = False
        self.use_other_reference = False
        self.projection_reads = 0
        self.euler_by_pulse = ()
        self.host_pov = 'first'
        self.clear_after_pulses = 1
        self.pulse_error = None
        self.native_schema = registry()
        self.pulses = []
        self.after_pulse_reads = 0
        self.keep_cache_occupied = False
        self.rebound_after_one_empty = False
        self.rebound_at_menu_cursor = False
        self.legacy_pitch_applied = False
        self.menu_state = None
        self.quit_selected = False
        self.timeline = []

    def guard_shutdown(self):
        self.assert_live()

    def assert_live(self):
        if not self.alive or self.state['game'] != GAME:
            raise AssertionError('fixture game unavailable')

    def observe_game_exit(self, _stage):
        if self.alive:
            raise AssertionError('cannot record exit for a live fixture')
        self.state['gameProcessObservations'] = [{'identity': deepcopy(GAME), 'identityVerified': True,
                                                 'status': 'exited', 'exitCode': 0}]

    def read_world(self, _backend):
        return {key: deepcopy(self.state[src]) for key, src in (
            ('game', 'game'), ('worldGeneration', 'ownedWorldGeneration'),
            ('runId', 'id'), ('port', 'port'),
        )}

    def advance(self, seconds):
        self.clock += seconds

    def save(self):
        self.timeline.append(('save', deepcopy(self.state.get('gracefulGameExit'))))

    def log(self, kind, **fields):
        self.timeline.append(('log', kind, deepcopy(fields)))

    def request(self, port, route, *, timeout):
        if port != self.state['port'] or not 0 < timeout <= 3:
            raise AssertionError((port, route, timeout))
        if route == 'api/tools':
            return deepcopy(self.native_schema)
        if route == 'api/health':
            return {'ok': True, 'pid': GAME['pid'], 'frame': 100, 'version': '1.39.0'}
        if route == 'api/events':
            self.load_started = self.load_at_menu_cursor
            if self.rebound_at_menu_cursor:
                self.keep_cache_occupied = True
            return {'headSeq': 41 if self.load_started else 40, 'events': []}
        if route.startswith('api/events?since='):
            since = int(route.rsplit('=', 1)[1])
            if self.load_started and since == 40:
                return {'headSeq': 41, 'events': [
                    {'seq': 41, 'topic': 'lifecycle', 'data': {'event': 'preLoadGame'}},
                ]}
            if self.menu_state and since == 40:
                return {'headSeq': 41, 'events': [
                    {'seq': 41, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': True}},
                ]}
            return {'headSeq': since, 'events': []}
        raise AssertionError(route)

    def crosshair(self):
        if not self.occupied or self.legacy_pitch_applied:
            return dict(self.empty_reply)
        if len(self.pulses) >= self.clear_after_pulses and not self.keep_cache_occupied:
            self.after_pulse_reads += 1
            if self.rebound_after_one_empty and self.after_pulse_reads % 2 == 0:
                return deepcopy(OCCUPIED)
            if self.change_cell_when_empty:
                self.cell = OTHER_CELL
            return dict(self.empty_reply)
        return deepcopy(OTHER_REFERENCE if self.use_other_reference and self.pulses else OCCUPIED)

    def projected_camera(self, _backend=None):
        self.projection_reads += 1
        self.timeline.append(('projection', len(self.pulses)))
        return {'pov': 'first', 'stateId': 0, 'yaw': self.yaw, 'pitch': self.projected_pitch,
                'position': [-2200., 1500., 7095.], 'playerHandle': 1048576,
                'playerPosition': [-2200., 1500., 6976.],
                'projectionSample': {'sequence': self.projection_reads,
                                     'requestNonce': f'{self.projection_reads:032x}'}}

    def tool(self, name, args, *, timeout, deadline):
        if timeout <= 0 or self.clock >= deadline:
            raise AssertionError((name, timeout, deadline, self.clock))
        self.timeline.append(('tool', name, deepcopy(args)))
        action = args.get('action')
        if name == 'menu' and action == 'list':
            menus = ['Main Menu'] if self.menu_state else ['HUD Menu']
            return {'openMenus': menus, 'menuObservationContract': 'official-menu-blockedBy',
                    'blockedBy': [], 'messageBoxOpen': False}
        if name == 'inspect' and args.get('kind') == 'scene':
            return {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': self.cell},
                    'position': [-2200., 1500., 6976.]}
        if name == 'camera' and action == 'get':
            yaw, pitch = self.yaw, -.1
            if self.euler_by_pulse:
                point = min(len(self.pulses), len(self.euler_by_pulse) - 1)
                yaw, pitch = map(math.radians, self.euler_by_pulse[point])
            return {'camAngles': 'worldEuler', 'camYaw': yaw, 'camPitch': pitch,
                    'camX': -2200., 'camY': 1500., 'camZ': 7095.,
                    'freeCam': False, 'freeCamBackend': 'engine', 'freeCamOwned': False,
                    'orbit': {'on': False, 'applied': False}, 'pov': self.host_pov, 'stateId': 0}
        if name == 'input' and action == 'status':
            return {'contract': {'name': 'devbench.input', 'version': {'major': 2, 'minor': 0}},
                    'device': 'keyboard', 'held': [], 'ready': True}
        if name == se_look.TOOL and action == 'capabilities':
            return {'contract': se_look.DRIVER_CONTRACT, 'action': action, 'available': True,
                    'maximumDeltaCounts': 64, 'maximumTimeoutMs': 1000,
                    'injection': 'Skyrim.BSInputEventQueue.MouseMoveEvent'}
        if name == se_look.TOOL and action == 'pulse':
            self.pulses.append(deepcopy(args))
            if self.pulse_error is not None:
                raise TimeoutError(self.pulse_error)
            yaw_delta = self.motion_per_count * args['dx'] + self.vertical_yaw_per_count * args['dy']
            self.yaw = math.remainder(self.yaw + yaw_delta, math.tau)
            pitch_delta = self.pitch_per_count * args['dy']
            if self.reverse_pitch_after_calibration and len(self.pulses) > 1:
                pitch_delta = -pitch_delta
            self.projected_pitch += pitch_delta
            return {'contract': se_look.DRIVER_CONTRACT, 'action': action, 'queued': True,
                    'requestNonce': args['requestNonce'], 'frame': 100 + len(self.pulses),
                    'dx': args['dx'], 'dy': args['dy'], 'cellId': int(self.cell, 16)}
        if name == 'papyrus':
            if action == 'describe':
                return describe(args['script'])
            function = args.get('function')
            if function == 'GetCurrentCrosshairRef':
                value = self.crosshair()
                self.timeline.append(('cache', deepcopy(value)))
                return value
            if function == 'QuitToMainMenu':
                self.menu_state = 'Main'
                return dict(DONE)
            if function == 'SetAngle':
                self.legacy_pitch_applied = True
                return dict(DONE)
            if function in ('GetAngleX', 'GetAngleY', 'GetAngleZ'):
                return {'called': True, 'returned': 0., 'returnedType': 'float'}
        if name == 'gfx':
            if args['op'] == 'get':
                prop = args['path'].rsplit('.', 1)[-1]
                quit_entry = self.state.get('fixtureQuitEntry', QUIT)
                values = {'strCurrentState': self.menu_state, 'length': 1, 'entryList': [quit_entry],
                          'selectedEntry': quit_entry if self.quit_selected else None}
                return {'ok': True, 'truncated': False, 'value': deepcopy(values[prop])}
            if args['op'] == 'set':
                self.quit_selected = True
                return {'ok': True}
            if args['path'].endswith('.onItemPress'):
                self.menu_state = 'MainConfirm'
                return {'ok': True}
            if args['path'].endswith('.onAcceptPress'):
                self.alive = False
                return {'ok': True}
        raise AssertionError((name, args))


class MenuCrosshairShutdownTests(unittest.TestCase):
    def setUp(self):
        self.session = MenuExitSession()
        self.enterContext(patch.object(menu_shutdown.time, 'monotonic', side_effect=lambda: self.session.clock))
        self.enterContext(patch.object(menu_shutdown.time, 'sleep', side_effect=lambda delay: self.session.advance(delay)))
        self.enterContext(patch.object(game_shutdown.native, 'identity',
                                       side_effect=lambda pid: GAME if self.session.alive and pid == GAME['pid'] else None))
        self.enterContext(patch.object(game_shutdown.native, 'alive',
                                       side_effect=lambda identity: self.session.alive and identity == GAME))
        self.enterContext(patch.object(runner.transport, 'request', side_effect=lambda *a, **kw: self.session.request(*a, **kw)))

    def native_admission(self, *, simulate_scope=True):
        from skyrim_autotest import menu_crosshair

        if simulate_scope:
            self.enterContext(patch.object(menu_crosshair, 'owned_world', side_effect=self.session.read_world))
        def observer(backend, world, cell, pin):
            self.assertIs(backend.s, self.session)
            self.assertEqual(world, self.session.read_world(backend))
            self.assertEqual(cell, int(self.session.cell, 16))
            self.assertEqual(pin, PINS['cameraObserverSha256'])
            admission = {'module': {'basename': 'autotestsecameraobserver.dll',
                                    'sha256': pin}, 'session': 'modeled-camera', 'epoch': 1}
            return SimpleNamespace(admission=admission, read=self.session.projected_camera)

        self.enterContext(patch.object(menu_crosshair, 'Observer', side_effect=observer))
        self.module = self.enterContext(patch.object(menu_crosshair, '_module', return_value={
            'basename': 'devbench.dll', 'sha256': PINS['devbenchSha256'],
        }))

    def papyrus_calls(self):
        return [entry[2]['function'] for entry in self.session.timeline
                if entry[:2] == ('tool', 'papyrus') and entry[2]['action'] == 'call']

    def record(self):
        return self.session.state['gracefulGameExit']

    def test_vr_menu_quit_uses_the_stock_vr_index_and_retained_exit(self):
        self.session.state['configuration'] = {'game_edition': 'vr', 'vr_shutdown': 'main-menu-v1'}
        self.session.state['fixtureQuitEntry'] = {**QUIT, 'index': 7}
        self.session.occupied = False
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(self.record()['desktopConfirmationBefore']['selected']['index'], 7)
        self.assertTrue(self.record()['mainMenuOpenedObserved'])
        self.assertTrue(game_shutdown._observed_vr_menu_quit(self.session.state, GAME))
        self.record()['desktopConfirmationBefore']['selected']['index'] = 9
        self.assertFalse(game_shutdown._observed_vr_menu_quit(self.session.state, GAME))

    def test_vr_rejects_a_desktop_se_quit_entry_without_confirming(self):
        self.session.state['configuration'] = {'game_edition': 'vr', 'vr_shutdown': 'main-menu-v1'}
        self.session.occupied = False
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertIn('Unique enabled stock QUIT', self.record()['error']['message'])
        self.assertNotIn('desktopQuit', self.record())
        self.assertTrue(self.session.alive)

    def test_native_turn_crosses_the_yaw_wrap_before_two_empty_reads_and_one_quit(self):
        self.native_admission()
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        self.assertLess(self.session.yaw, -3.)
        self.assertEqual(len(self.session.pulses), 1)
        pulse, = self.session.pulses
        self.assertEqual((pulse['dx'], pulse['dy'], pulse['expectedCellId']), (12, 0, int(CELL, 16)))
        start = self.session.timeline.index(('tool', se_look.TOOL, pulse))
        quit_at = next(i for i, entry in enumerate(self.session.timeline)
                       if entry[:2] == ('tool', 'papyrus') and entry[2].get('function') == 'QuitToMainMenu')
        self.assertTrue(any(entry[0] == 'save' and entry[1].get('crosshairPulse1', {}).get('arguments') == pulse
                            for entry in self.session.timeline[:start]))
        after = self.session.timeline[start + 1:quit_at]
        first_sample = next(i for i, entry in enumerate(after) if entry[0] == 'cache')
        self.assertGreaterEqual(sum(entry[0] == 'projection' for entry in after[:first_sample]), 2)
        self.assertEqual([entry[1] for entry in after if entry[0] == 'cache'], [EMPTY, EMPTY, EMPTY])
        self.assertEqual(self.papyrus_calls().count('QuitToMainMenu'), 1)
        self.assertNotIn('SetAngle', self.papyrus_calls())
        self.assertTrue(self.record()['crosshairRelease']['released'])
        self.assertTrue(self.record()['observedGone'])

    def test_projected_horizontal_motion_is_accepted_with_coupled_euler_telemetry(self):
        self.native_admission()
        self.session.yaw = math.radians(109.621966)
        self.session.motion_per_count = math.radians(.044)
        # Model the horizontal route at fixed moderate elevation, preserving the archived Euler disagreement.
        self.session.projected_pitch = math.radians(-15)
        self.session.euler_by_pulse = ARCHIVE_EULER_DEGREES
        self.session.clear_after_pulses = 2
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        self.assertEqual([(pulse['dx'], pulse['dy']) for pulse in self.session.pulses], [(12, 0), (64, 0)])
        receipt = self.record()['crosshairRelease']
        self.assertEqual([pulse['status'] for pulse in receipt['pulses']], ['observed', 'observed'])
        self.assertAlmostEqual(receipt['pulses'][1]['yawDeltaRadians'], math.radians(2.816))
        before = receipt['pulses'][1]['before']
        after = receipt['pulses'][1]['after']
        self.assertEqual((before['pitch'], after['pitch']), (self.session.projected_pitch,) * 2)
        self.assertLess(before['projectionSample']['sequence'], after['projectionSample']['sequence'])
        self.assertEqual([sample['value'] for sample in receipt['samples']], [OCCUPIED, EMPTY, EMPTY, EMPTY])
        self.assertEqual(self.papyrus_calls().count('QuitToMainMenu'), 1)

    def test_euler_difference_cannot_substitute_for_stationary_projected_direction(self):
        self.native_admission()
        self.session.motion_per_count = 0.
        self.session.euler_by_pulse = ((0., 0.), (2., 0.))
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(len(self.session.pulses), 1)
        self.assertFalse(self.record()['crosshairRelease']['released'])
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_queued_input_without_camera_motion_keeps_teardown_unattempted(self):
        self.native_admission()
        self.session.motion_per_count = 0.
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(len(self.session.pulses), 1)
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())
        self.assertNotIn('SetAngle', self.papyrus_calls())
        self.assertFalse(self.record()['crosshairRelease']['released'])

    def test_uncertain_pulse_holds_original_grace_and_does_not_replay(self):
        self.native_admission()
        self.session.pulse_error = 'native response lost'
        self.assertFalse(menu_shutdown.request_and_wait(self.session, seconds=19))
        record = self.record()
        self.assertEqual(record['status'], 'grace-expired')
        self.assertEqual((record['startedMonotonic'], record['deadlineMonotonic']), (100., 119.))
        self.assertGreaterEqual(record['waitFinishedMonotonic'], 119.)
        self.assertEqual(record['error']['message'], 'native response lost')
        self.assertFalse(menu_shutdown.request_and_wait(self.session, seconds=40))
        self.assertEqual(len(self.session.pulses), 1)
        self.assertEqual(self.papyrus_calls(), ['GetCurrentCrosshairRef'])
        self.assertEqual(record['deadlineMonotonic'], 119.)

    def test_empty_read_from_changed_cell_does_not_open_the_main_menu(self):
        self.native_admission()
        self.session.change_cell_when_empty = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(len(self.session.pulses), 1)
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())
        self.assertFalse(self.record()['crosshairRelease']['released'])

    def test_null_value_with_no_typed_return_cannot_clear_the_cache(self):
        self.native_admission()
        self.session.empty_reply['returnedType'] = None
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(len(self.session.pulses), 1)
        self.assertEqual(self.session.after_pulse_reads, 1)
        self.assertIn('Typed SKSE crosshair-cache read unavailable', self.record()['error']['message'])
        self.assertFalse(self.record()['crosshairRelease']['released'])
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_load_between_empty_cache_pair_and_quit_intent_refuses_world_teardown(self):
        self.native_admission(simulate_scope=False)
        self.session.load_at_menu_cursor = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(len(self.session.pulses), 1)
        self.assertEqual(self.session.after_pulse_reads, 2)
        self.assertEqual(self.record()['cursorBeforeMainMenu'], 41)
        self.assertTrue(self.session.state['initialWorldTransition']['worldInvalidated'])
        self.assertNotIn('mainMenuReturn', self.record())
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_reference_returning_after_the_empty_pair_refuses_world_teardown(self):
        self.native_admission()
        self.session.rebound_at_menu_cursor = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(len(self.session.pulses), 1)
        cache = [sample['value'] for sample in self.record()['crosshairRelease']['samples']]
        self.assertEqual(cache, [EMPTY, EMPTY, OCCUPIED])
        self.assertNotIn('mainMenuReturn', self.record())
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_transient_empty_sample_followed_by_rebound_never_satisfies_the_barrier(self):
        self.native_admission()
        self.session.rebound_after_one_empty = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertGreaterEqual(self.session.after_pulse_reads, 2)
        self.assertLessEqual(len(self.session.pulses), 6)
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())
        self.assertFalse(self.record()['crosshairRelease']['released'])

    def test_persistent_crosshair_stops_after_six_observed_turns(self):
        self.native_admission()
        self.session.keep_cache_occupied = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(len(self.session.pulses), 6)
        self.assertEqual(len({pulse['requestNonce'] for pulse in self.session.pulses}), 6)
        self.assertTrue(all(pulse['dy'] == 0 and 0 < pulse['dx'] <= 64 for pulse in self.session.pulses))
        self.assertTrue(all(pulse['status'] == 'observed' for pulse in self.record()['crosshairRelease']['pulses']))
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_steep_view_uses_projected_pitch_and_target_handover_cannot_release(self):
        self.native_admission()
        self.session.projected_pitch = math.radians(-34.21)
        self.session.clear_after_pulses = 2
        self.session.use_other_reference = True
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        self.assertEqual([(pulse['dx'], pulse['dy']) for pulse in self.session.pulses], [(0, -12), (0, -64)])
        receipt = self.record()['crosshairRelease']
        self.assertEqual(receipt['route'], 'native-projected-camera-axis')
        self.assertEqual([sample['value'] for sample in receipt['samples']], [OTHER_REFERENCE, EMPTY, EMPTY, EMPTY])
        for pulse in receipt['pulses']:
            self.assertEqual((pulse['axis'], pulse['status']), ('pitch', 'observed'))
            self.assertAlmostEqual(pulse['yawDeltaRadians'], 0.)
            self.assertGreater(pulse['pitchDeltaRadians'], 0.)
            before = pulse['before']['projectionSample']['sequence']
            settled = pulse['firstSettled']['projectionSample']['sequence']
            after = pulse['after']['projectionSample']['sequence']
            self.assertLess(before, settled)
            self.assertLess(settled, after)
        self.assertEqual(self.papyrus_calls()[-4:], ['GetCurrentCrosshairRef'] * 3 + ['QuitToMainMenu'])
        self.assertEqual(self.papyrus_calls().count('QuitToMainMenu'), 1)

    def test_inverted_vertical_input_calibrates_direction_before_correcting(self):
        self.native_admission()
        self.session.projected_pitch = math.radians(-34.21)
        self.session.pitch_per_count *= -1
        self.session.clear_after_pulses = 2
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        self.assertEqual([pulse['dy'] for pulse in self.session.pulses], [-12, 64])
        first, second = self.record()['crosshairRelease']['pulses']
        self.assertLess(first['pitchDeltaRadians'], 0.)
        self.assertGreater(second['pitchDeltaRadians'], 0.)
        self.assertLess(abs(second['after']['pitch']), abs(first['before']['pitch']))

    def test_changed_vertical_response_after_calibration_refuses_without_third_input(self):
        self.native_admission()
        self.session.projected_pitch = math.radians(-34.21)
        self.session.keep_cache_occupied = True
        self.session.reverse_pitch_after_calibration = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual([pulse['dy'] for pulse in self.session.pulses], [-12, -64])
        receipt = self.record()['crosshairRelease']
        self.assertEqual([pulse['status'] for pulse in receipt['pulses']], ['observed', 'intent'])
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_vertical_camera_drift_or_stationarity_refuses_without_more_input(self):
        from skyrim_autotest import menu_crosshair

        for pitch_gain, yaw_drift in ((0., 0.), (math.radians(-.06088), .01), (.03, 0.)):
            with self.subTest(pitch_gain=pitch_gain, yaw_drift=yaw_drift):
                session = MenuExitSession()
                session.projected_pitch = math.radians(-34.21)
                session.pitch_per_count = pitch_gain
                session.vertical_yaw_per_count = yaw_drift
                admission = {'module': {'sha256': PINS['cameraObserverSha256']}}
                self.session = session
                with (patch.object(menu_crosshair, 'owned_world', side_effect=session.read_world),
                      patch.object(menu_crosshair, 'Observer',
                                   return_value=SimpleNamespace(read=session.projected_camera, admission=admission)),
                      patch.object(menu_crosshair, '_module', return_value={'sha256': PINS['devbenchSha256']})):
                    self.assertFalse(menu_shutdown.request_and_wait(session))
                self.assertEqual(len(session.pulses), 1)
                self.assertEqual(self.papyrus_calls(), ['GetCurrentCrosshairRef'])
                self.assertFalse(self.record()['crosshairRelease']['released'])

    def test_level_transition_shares_same_six_inputs_and_keeps_occupied_cache_guard(self):
        self.native_admission()
        self.session.projected_pitch = math.radians(20.5)
        self.session.pitch_per_count = -.005
        self.session.keep_cache_occupied = True
        self.session.use_other_reference = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        receipt = self.record()['crosshairRelease']
        axes = [pulse['axis'] for pulse in receipt['pulses']]
        self.assertEqual(axes, ['pitch'] * 3 + ['yaw'] * 3)
        self.assertEqual(len({pulse['requestNonce'] for pulse in self.session.pulses}), 6)
        self.assertTrue(all(sample['value'] == OTHER_REFERENCE for sample in receipt['samples']))
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_terminal_engine_comparison_cannot_authorize_an_exit_or_extend_grace(self):
        from skyrim_autotest import menu_pick_comparison

        self.native_admission()
        self.session.keep_cache_occupied = True
        diagnostic = {'status': 'compared', 'classification': 'native-none-cache-occupied'}
        with patch.object(menu_pick_comparison, 'compare', return_value=diagnostic) as compare:
            self.assertFalse(menu_shutdown.request_and_wait(self.session, seconds=19))
        self.assertEqual(len(self.session.pulses), 6)
        self.assertEqual(self.record()['deadlineMonotonic'], 119.)
        self.assertEqual(self.record()['crosshairRelease']['enginePickComparison'], diagnostic)
        args = compare.call_args.args
        self.assertEqual(args[4:6], (OCCUPIED, 119.))
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_relocation_requires_a_post_move_empty_pair_and_fresh_final_null(self):
        from skyrim_autotest import menu_pick_comparison, se_fixture_retirement

        self.native_admission()
        self.session.keep_cache_occupied = True
        agrees = {'status': 'compared', 'classification': 'engine-and-cache-select-fixture'}

        def moved(backend, _world, _cell, _view, comparison, receipt, _observe, _cache, _mutate):
            self.assertLessEqual(backend.end, self.record()['deadlineMonotonic'])
            self.assertIs(comparison, agrees)
            self.session.keep_cache_occupied = False
            receipt['fixtureRelocation'] = {'status': 'observed'}

        with (patch.object(menu_pick_comparison, 'compare', return_value=agrees),
              patch.object(se_fixture_retirement, 'relocate', side_effect=moved) as move):
            self.assertTrue(menu_shutdown.request_and_wait(self.session))
        move.assert_called_once()
        self.assertEqual(len(self.session.pulses), 6)
        cache = [sample['value'] for sample in self.record()['crosshairRelease']['samples']]
        self.assertEqual(cache, [OCCUPIED] * 6 + [EMPTY] * 3)
        self.assertEqual(self.papyrus_calls().count('QuitToMainMenu'), 1)

    def test_verified_relocation_with_occupied_cache_does_not_open_menu(self):
        from skyrim_autotest import menu_pick_comparison, se_fixture_retirement

        self.native_admission()
        self.session.keep_cache_occupied = True
        agrees = {'status': 'compared', 'classification': 'engine-and-cache-select-fixture'}
        with (patch.object(menu_pick_comparison, 'compare', return_value=agrees),
              patch.object(se_fixture_retirement, 'relocate') as move):
            self.assertFalse(menu_shutdown.request_and_wait(self.session))
        move.assert_called_once()
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())
        self.assertIn('remains after observed SE fixture relocation', self.record()['error']['message'])

    def third_person(self, *, advance=True, change=None):
        self.session = MenuExitSession(occupied=False)
        self.session.empty_reply = dict(EMPTY, returnedType='none')
        self.native_admission(simulate_scope=False)
        original = self.session.tool
        request = self.session.request
        start = self.session.clock

        def telemetry(name, args, **kw):
            value = original(name, args, **kw)
            if name == 'camera':
                value.update(pov='third', stateId=9, thirdPersonState={'currentZoomOffset': -.2})
                value['orbit'].update(session=2, revision=1)
                if change and self.session.clock > start:
                    change(value)
            return value

        def tick(port, route, **kw):
            value = request(port, route, **kw)
            if advance and route == 'api/health':
                value['frame'] += round((self.session.clock - start) * 60)
            return value

        self.session.tool = telemetry
        self.session.request = tick

    def test_passive_third_person_empty_needs_frame_pair_and_final_typed_guard(self):
        self.third_person()
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        receipt = self.record()['crosshairRelease']
        self.assertEqual(receipt['route'], 'passive-third-person')
        self.assertTrue(receipt['emptyFrameInterval']['advanced'])
        self.assertEqual(len(receipt['samples']), 3)
        self.assertEqual(self.session.pulses, [])
        self.assertEqual(self.session.projection_reads, 0)
        self.assertEqual(self.papyrus_calls(), ['GetCurrentCrosshairRef'] * 4 + ['QuitToMainMenu'])

    def test_passive_third_person_refuses_stalled_frame(self):
        self.third_person(advance=False)
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertIn('No advancing frame', self.record()['error']['message'])
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_passive_third_person_refuses_reference_rebound_at_final_guard(self):
        self.third_person()
        with patch.object(self.session, 'crosshair', side_effect=[EMPTY, EMPTY, EMPTY, OCCUPIED]):
            self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertNotIn('mainMenuReturn', self.record())
        self.assertEqual(self.papyrus_calls(), ['GetCurrentCrosshairRef'] * 4)

    def test_passive_third_person_refuses_world_change_at_menu_cursor(self):
        self.third_person()
        self.session.load_at_menu_cursor = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertTrue(self.session.state['initialWorldTransition']['worldInvalidated'])
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_passive_third_person_cannot_become_an_input_or_camera_fallback(self):
        self.third_person()
        self.session.occupied = True
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(self.session.pulses, [])
        self.assertEqual(self.papyrus_calls(), ['GetCurrentCrosshairRef'])

    def test_passive_third_person_rejects_view_changes(self):
        for change in [lambda x: x.update(freeCam=True), lambda x: x.update(stateId=0),
                       lambda x: x.update(camX=x['camX'] + 10), lambda x: x.update(camPitch=math.nan),
                       lambda x: x.update(camAngles='unknown'), lambda x: x.pop('thirdPersonState'),
                       lambda x: x['orbit'].update(revision=2), lambda x: x['orbit'].update(on=True)]:
            with self.subTest(change=change):
                self.third_person(change=change)
                self.assertFalse(menu_shutdown.request_and_wait(self.session))
                self.assertNotIn('QuitToMainMenu', self.papyrus_calls())
                self.assertEqual(self.session.pulses, [])

    def test_native_route_requires_its_own_camera_observer_pin(self):
        self.native_admission()
        del self.session.state['configuration']['se_look']['cameraObserverSha256']
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(self.session.pulses, [])
        self.assertNotIn('SetAngle', self.papyrus_calls())
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_third_person_host_context_refuses_native_menu_input(self):
        self.native_admission()
        self.session.host_pov = 'third'
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(self.session.pulses, [])
        self.assertNotIn('QuitToMainMenu', self.papyrus_calls())

    def test_missing_pinned_route_never_substitutes_the_actor_angle(self):
        self.native_admission()
        self.session.native_schema['tools'].pop()
        self.assertFalse(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(self.session.pulses, [])
        self.assertEqual(self.papyrus_calls(), ['GetCurrentCrosshairRef'])
        self.assertIsNone(self.session.menu_state)

    def test_initial_empty_path_requires_fresh_pair_without_sending_input(self):
        self.native_admission()
        self.session.occupied = False
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(self.session.pulses, [])
        self.assertEqual(self.papyrus_calls(), ['GetCurrentCrosshairRef'] * 4 + ['QuitToMainMenu'])

    def test_legacy_unpinned_route_keeps_the_original_angle_and_cache_pair(self):
        self.session = MenuExitSession(pinned=False)
        self.assertTrue(menu_shutdown.request_and_wait(self.session))
        self.assertEqual(self.session.pulses, [])
        self.assertEqual(self.papyrus_calls().count('SetAngle'), 1)
        self.assertEqual(self.papyrus_calls()[-3:], ['GetCurrentCrosshairRef'] * 2 + ['QuitToMainMenu'])


if __name__ == '__main__':
    unittest.main()
