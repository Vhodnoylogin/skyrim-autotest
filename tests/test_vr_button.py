"""Real executor dispatch and driver custody logic over modeled OpenVR tools."""

import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import editions, hardware, platform, runner, scenarios
from skyrim_autotest.readiness_state import OFFICIAL_MENU_CONTRACT


ACTION = {'operation': 'controller.perform', 'request': {
    'action': 'press-vive-button', 'hand': 'right', 'button': 'trigger', 'expectedMenu': 'TweenMenu', 'holdSeconds': .25,
}}
GAME = {'pid': 9237, 'birth': 22}
MENUS = {'openMenus': ['HUD Menu', 'TweenMenu'], 'messageBoxOpen': False,
         'blockedBy': [{'name': 'TweenMenu'}], 'menuObservationContract': OFFICIAL_MENU_CONTRACT}
SCENARIO = {'schemaVersion': 1, 'name': 'Controller button fixture', 'cell': 'RealmLorkhan', 'steps': [
    {'name': 'Confirm input in the owned menu', 'tool': 'platform', 'args': ACTION,
     'assert': [{'path': 'controllerButton.releaseObserved', 'equals': True}]},
]}


class VrButtonTests(unittest.TestCase):
    def setUp(self):
        session = runner.Session.__new__(runner.Session)
        self.session = session
        session.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        session.state = {
            'id': 'pulse', 'game': GAME.copy(), 'port': 9876, 'ownedWorldGeneration': 1,
            'gameplayBootstrap': {'completed': True}, 'configuration': {'game_edition': 'vr'},
            'driverBackend': 'file', 'inputBackend': 'driver', 'checks': [], 'hardwareOwner': 'a' * 32,
            'initialWorldTransition': {'completed': True, 'afterGame': GAME.copy(), 'worldGeneration': 1, 'cursor': 3},
            'hardwareFrame': dict(hardware.neutral(), _owner='a' * 32, _command='b' * 32),
        }
        session.heartbeat_failed = threading.Event()
        session.save, session.log, session.phase = Mock(), Mock(), Mock()
        session.driver_tool = self.driver
        self.clock = 100.0
        self.driver_sequence = 1
        self.expiry = int(self.clock * 1000) + 5000
        self.driver_calls = []
        self.menus = copy.deepcopy(MENUS)
        self.mode = 'normal'
        self.enterContext(patch('skyrim_autotest.runner.native.alive', return_value=True))
        self.focus = self.enterContext(patch('skyrim_autotest.vr_button.native.focus_owned', return_value={'focused': True}))
        self.enterContext(patch('skyrim_autotest.runner.request', side_effect=self.request))
        self.enterContext(patch('skyrim_autotest.owned_saves.Events.read', return_value=[]))
        self.enterContext(patch('skyrim_autotest.hardware.tick_ms', side_effect=self.tick))
        self.enterContext(patch('skyrim_autotest.vr_button.time.monotonic', side_effect=lambda: self.clock))
        self.enterContext(patch('skyrim_autotest.vr_button.time.sleep', side_effect=self.advance))

    def advance(self, seconds):
        self.clock += seconds

    def tick(self):
        return int(round(self.clock * 1000))

    def driver(self, args, *, deadline=None):
        action = args['action']
        state = self.session.state
        self.driver_calls.append(copy.deepcopy(args))
        frame = state['hardwareFrame']
        if action == 'publish':
            self.driver_sequence += 1
            frame = copy.deepcopy(args['frame'])
            frame['_command'] = 'c' * 32
            state['hardwareFrame'] = frame
            self.expiry = self.tick() + int(args['holdSeconds'] * 1000)
        if action == 'release':
            self.driver_sequence += 1
            frame = copy.deepcopy(frame)
            hardware.release(frame)
            frame['_command'] = 'd' * 32
            state['hardwareFrame'] = frame
            self.expiry = self.tick() + 5000
        return {'publication': {'version': 2, 'owner': frame['_owner'], 'command': frame['_command'],
                                'sequence': self.driver_sequence, 'publishedTickMs': self.tick(),
                                'expiresTickMs': self.expiry},
                'acknowledgedByDriver': True, 'gameConsumptionProven': False, 'protocolVersion': 2,
                'command': frame['_command'], 'sequence': self.driver_sequence, 'rolesUpdated': 7,
                'errorRoles': 0, 'expired': False, 'acknowledgedTickMs': self.tick(),
                'driverInstance': '55-8', 'controlsNeutral': not hardware.active(frame),
                'published': True, 'released': action == 'release'}

    def request(self, port, route, args=None, **kwargs):
        self.assertEqual(port, 9876)
        if route == 'api/health':
            return {'pid': GAME['pid']}
        if route == 'api/tool/inspect':
            return {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan'}}
        if route == 'api/tool/menu':
            return self.menus
        self.assertEqual((route, args), ('api/tool/input', {'device': 'vrTrackedSet', 'action': 'observe'}))
        frame = copy.deepcopy(self.session.state['hardwareFrame'])
        for index, role in enumerate(('hmd', 'left', 'right')):
            frame[role].update(index=index, available=True, valid=True, connected=True, trackingResult=200)
            if role != 'hmd':
                frame[role]['controller']['packetNumber'] = self.driver_sequence
        if self.driver_sequence == 2:
            if self.mode == 'no-press':
                hardware.release(frame)
            elif self.mode == 'wrong-route':
                frame['right']['index'] = 9
        if self.driver_sequence == 3 and self.mode == 'no-release':
            frame['right']['controller'].update(pressed=1 << 33)
            frame['right']['controller']['axes'][1] = [1, 0]
        return {'device': 'vrTrackedSet', 'action': 'observe', 'source': 'physical_openvr', 'frame': frame}

    def dispatch(self, args=ACTION, timeout=8):
        return self.session.tool('platform', args, deadline=time.monotonic() + timeout)

    def test_scenario_observes_press_and_release_with_no_pose_change(self):
        base = copy.deepcopy(self.session.state['hardwareFrame'])
        scenarios.validate(SCENARIO)
        scenarios.execute(self.session, SCENARIO)
        result = json.loads((self.session.dir / 'step-000.json').read_bytes())
        self.assertTrue(result['controllerButton']['pressObserved'])
        self.assertTrue(result['controllerButton']['releaseObserved'])
        self.assertEqual(result['controllerButton']['worldGeneration'], 1)
        self.assertEqual([call['action'] for call in self.driver_calls], ['status', 'publish', 'release'])
        issued = self.driver_calls[1]['frame']
        self.assertEqual(issued['right']['controller']['pressed'], 1 << 33)
        self.assertEqual(issued['right']['controller']['axes'][1], [1, 0])
        self.assertEqual(issued['left'], base['left'])
        for role in ('hmd', 'left', 'right'):
            self.assertEqual(issued[role]['matrix'], base[role]['matrix'])
            self.assertEqual(self.session.state['hardwareFrame'][role]['matrix'], base[role]['matrix'])
        self.assertFalse(hardware.active(self.session.state['hardwareFrame']))
        self.focus.assert_called_once_with(GAME, activate=False)

    def test_application_menu_and_grip_change_only_the_button_bit(self):
        for button, bit in (('application-menu', 1), ('grip', 2)):
            with self.subTest(button=button):
                args = dict(ACTION, request=dict(ACTION['request'], hand='left', button=button))
                self.dispatch(args)
                issued = self.driver_calls[-2]['frame']
                expected = hardware.neutral()['left']['controller']
                self.assertEqual(issued['left']['controller'], dict(expected, pressed=1 << bit))

    def test_bad_context_or_focus_refuses_before_publish(self):
        self.menus['openMenus'].append('InventoryMenu')
        with self.assertRaisesRegex(ValueError, 'unknown menu'):
            self.dispatch()
        self.menus = copy.deepcopy(MENUS)
        self.focus.return_value = {'focused': False}
        with self.assertRaisesRegex(ValueError, 'foreground'):
            self.dispatch()
        self.assertEqual([row['action'] for row in self.driver_calls], ['status', 'status'])

    def test_unobserved_press_and_ambiguous_role_still_release_exactly_once(self):
        for mode, error in (('no-press', TimeoutError), ('wrong-route', ValueError), ('no-release', TimeoutError)):
            with self.subTest(mode=mode):
                self.mode = mode
                self.driver_sequence = 1
                self.driver_calls.clear()
                with self.assertRaises(error):
                    self.dispatch()
                self.assertEqual([row['action'] for row in self.driver_calls], ['status', 'publish', 'release'])
                self.assertFalse(hardware.active(self.session.state['hardwareFrame']))

    def test_gameplay_requires_clear_context_and_available_original_world(self):
        args = dict(ACTION, request=dict(ACTION['request'], expectedMenu=None, button='application-menu'))
        with self.assertRaisesRegex(ValueError, 'unknown menu'):
            self.dispatch(args)
        self.menus = dict(MENUS, openMenus=['HUD Menu'], blockedBy=[])
        self.dispatch(args)
        self.assertEqual([call['action'] for call in self.driver_calls], ['status', 'status', 'publish', 'release'])

    def test_a_world_change_after_press_cannot_return_a_complete_input(self):
        original = self.session.driver_tool

        def change_world(args, *, deadline=None):
            result = original(args, deadline=deadline)
            if args['action'] == 'publish':
                self.session.state['initialWorldTransition']['worldInvalidated'] = True
            return result

        self.session.driver_tool = change_world
        with self.assertRaisesRegex(ValueError, 'unavailable or invalidated'):
            self.dispatch()
        self.assertEqual([call['action'] for call in self.driver_calls], ['status', 'publish', 'release'])
        self.assertFalse(hardware.active(self.session.state['hardwareFrame']))

    def test_input_is_opt_in_file_route_and_cannot_poll(self):
        editions.validate_scenario({'game_edition': 'vr'}, SCENARIO, 'file', 'driver')
        for edition, driver, control in (('se', 'none', 'devbench'), ('vr', 'hardware', 'devbench')):
            with self.assertRaisesRegex(ValueError, 'virtual OpenVR file adapter'):
                editions.validate_scenario({'game_edition': edition}, SCENARIO, driver, control)
        bad = copy.deepcopy(SCENARIO)
        bad['steps'][0]['poll'] = True
        with self.assertRaisesRegex(ValueError, 'read-only'):
            scenarios.validate(bad)
        for fields in ({'button': 'system'}, {'holdSeconds': True}, {'expectedMenu': 'Console'}, {'hand': 'primary'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                platform.validate(dict(ACTION, request=dict(ACTION['request'], **fields)))
