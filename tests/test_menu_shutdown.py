"""SE menu teardown waits for measured camera motion and the exact cached-reference barrier."""
from copy import deepcopy
import math
import unittest
from unittest.mock import patch

from skyrim_autotest import game_shutdown, menu_shutdown, runner, se_look


GAME = {'pid': 34136, 'birth': 134408700737306503, 'path': 'SkyrimSE.exe'}
CELL = '0x00032AE7'
OTHER_CELL = '0x00032AE8'
TARGET = '0xFF000857'
PINS = {'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64}
EMPTY = {'called': True, 'returned': None, 'returnedType': 'ObjectReference'}
OCCUPIED = {**EMPTY, 'returned': {'formId': TARGET}}
QUIT = {'text': '$QUIT', 'index': 9, 'disabled': False}
DONE = {'called': True, 'returned': None, 'returnedType': 'none'}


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
        if self.pulses and not self.keep_cache_occupied:
            self.after_pulse_reads += 1
            if self.rebound_after_one_empty and self.after_pulse_reads % 2 == 0:
                return deepcopy(OCCUPIED)
            if self.change_cell_when_empty:
                self.cell = OTHER_CELL
            return dict(self.empty_reply)
        return deepcopy(OCCUPIED)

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
            return {'camAngles': 'worldEuler', 'camYaw': self.yaw, 'camPitch': -.1,
                    'camX': -2200., 'camY': 1500., 'camZ': 7095.,
                    'freeCam': False, 'freeCamBackend': 'engine', 'freeCamOwned': False,
                    'orbit': {'on': False, 'applied': False}, 'pov': 'first', 'stateId': 0}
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
            self.yaw = math.remainder(self.yaw + self.motion_per_count * args['dx'], math.tau)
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
                values = {'strCurrentState': self.menu_state, 'length': 1, 'entryList': [QUIT],
                          'selectedEntry': QUIT if self.quit_selected else None}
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
        self.enterContext(patch.object(runner, 'request', side_effect=lambda *a, **kw: self.session.request(*a, **kw)))

    def native_admission(self, *, simulate_scope=True):
        from skyrim_autotest import menu_crosshair

        if simulate_scope:
            self.enterContext(patch.object(menu_crosshair, 'owned_world', side_effect=self.session.read_world))
        self.module = self.enterContext(patch.object(menu_crosshair, '_module', return_value={
            'basename': 'devbench.dll', 'sha256': PINS['devbenchSha256'],
        }))

    def papyrus_calls(self):
        return [entry[2]['function'] for entry in self.session.timeline
                if entry[:2] == ('tool', 'papyrus') and entry[2]['action'] == 'call']

    def record(self):
        return self.session.state['gracefulGameExit']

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
        self.assertGreaterEqual(sum(entry[:2] == ('tool', 'camera') for entry in after[:first_sample]), 2)
        self.assertEqual([entry[1] for entry in after if entry[0] == 'cache'], [EMPTY, EMPTY, EMPTY])
        self.assertEqual(self.papyrus_calls().count('QuitToMainMenu'), 1)
        self.assertNotIn('SetAngle', self.papyrus_calls())
        self.assertTrue(self.record()['crosshairRelease']['released'])
        self.assertTrue(self.record()['observedGone'])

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
