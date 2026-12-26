"""Real executor dispatch and driver custody logic over modeled OpenVR tools."""

import copy
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import editions, hardware, inspect_dependencies, platform, runner, scenarios, vr_tween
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
INVENTORY_KIND = 'autotest_vr_inventory_selection'
INVENTORY_CELL = '0x00032AE7'
FROM_FORM = '0x0001397E'
TO_FORM = '0x00012EB7'
OTHER_FORM = '0x00013982'
TOUCH = {'operation': 'controller.perform', 'request': {
    'action': 'touch-vive-inventory', 'hand': 'left', 'direction': 'north', 'holdSeconds': .25,
    'fromFormId': FROM_FORM, 'toFormId': TO_FORM,
}}
TOUCH_SCENARIO = {'schemaVersion': 1, 'name': 'Inventory selection fixture', 'cell': 'QASmoke', 'steps': [
    {'name': 'Read a changed inventory selection after the controller touch', 'tool': 'platform', 'args': TOUCH,
     'assert': [{'path': 'inventorySelection.after.inventory.selection.formId', 'equals': TO_FORM}]},
]}
EQUIP = {'operation': 'controller.perform', 'request': {
    'action': 'equip-vive-inventory', 'hand': 'right', 'slot': 'right',
    'formId': FROM_FORM, 'holdSeconds': .25,
}}
EQUIP_SCENARIO = {'schemaVersion': 1, 'name': 'Inventory equipment fixture', 'cell': 'QASmoke', 'steps': [
    {'name': 'Read the equipped right hand after a trigger pulse', 'tool': 'platform', 'args': EQUIP,
     'assert': [{'path': 'inventoryEquipment.after.equippedHands.right', 'equals': FROM_FORM}]},
]}
EQUIP_VFS = (
    {'path': 'Interface/Controls/PC/controlmapvr.txt',
     'real': 'D:/fixture/overwrite/Interface/Controls/PC/controlmapvr.txt',
     'sha256': 'd7d948d692ecf462dd8b21bc667c8ab0d1ebf7c279f800a1eb1181a9817be72a'},
    {'path': 'Interface/InventoryMenu.swf', 'real': 'D:/fixture/SkyUI VR/Interface/InventoryMenu.swf',
     'sha256': '1f2ddb4698dc8903b053a7fa6e8d0ae3a2eb2e0c5d4cfaaef69dd8329ced2f37'},
)
READY = {'operation': 'controller.perform', 'request': {
    'action': 'ready-vive-weapon', 'hand': 'right', 'slot': 'right', 'formId': FROM_FORM,
    'targetState': 'drawn', 'holdSeconds': .5,
}}
READY_SCENARIO = {'schemaVersion': 1, 'name': 'Ready Weapon fixture', 'cell': 'QASmoke', 'steps': [
    {'name': 'Observe the equipped weapon drawn', 'tool': 'platform', 'args': READY,
     'assert': [{'path': 'weaponTransition.after.playerEquipment.settledDrawn', 'equals': True}]},
]}
TWEEN_PIN = {'path': 'Interface/TweenMenu.swf', 'real': 'D:/fixture/overwrite/Interface/TweenMenu.swf',
             'sha256': vr_tween.MOVIE_SHA256}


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
        self.scene = {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan'}}
        self.inspect_player = None
        self.gfx = None
        self.event_stream = []
        self.mode = 'normal'
        self.enterContext(patch('skyrim_autotest.runner.native.alive', return_value=True))
        self.focus = self.enterContext(patch('skyrim_autotest.native.focus_owned', return_value={'focused': True}))
        self.enterContext(patch('skyrim_autotest.transport.request', side_effect=self.request))
        self.enterContext(patch('skyrim_autotest.owned_saves.Events.read', autospec=True, side_effect=self.read_events))
        self.enterContext(patch('skyrim_autotest.hardware.tick_ms', side_effect=self.tick))
        self.enterContext(patch('skyrim_autotest.vr_button.time.monotonic', side_effect=lambda: self.clock))
        self.enterContext(patch('skyrim_autotest.vr_button.time.sleep', side_effect=self.advance))

    def advance(self, seconds):
        self.clock += seconds

    def tick(self):
        return int(round(self.clock * 1000))

    def read_events(self, events):
        fresh = [row for row in self.event_stream if row['seq'] > events.cursor]
        if fresh:
            events.cursor = fresh[-1]['seq']
        return copy.deepcopy(fresh)

    def driver(self, args, *, deadline=None):
        action = args['action']
        state = self.session.state
        self.driver_calls.append(copy.deepcopy(args))
        frame = state['hardwareFrame']
        if action == 'publish':
            self.driver_sequence += 1
            frame = copy.deepcopy(args['frame'])
            frame['_command'] = ('c' if self.driver_sequence == 2 else 'e') * 32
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
            if args == {'kind': 'player'} and self.inspect_player:
                return self.inspect_player()
            return self.scene
        if route == 'api/tool/menu':
            return self.menus
        if route == 'api/tool/gfx' and self.gfx:
            self.assertEqual(args, {'op': 'get', 'menu': 'TweenMenu',
                                   'path': '_root.TweenMenu_mc.Selections_mc._currentframe',
                                   'depth': 0, 'limit': 0})
            return self.gfx()
        self.assertEqual((route, args), ('api/tool/input', {'device': 'vrTrackedSet', 'action': 'observe'}))
        frame = copy.deepcopy(self.session.state['hardwareFrame'])
        for index, role in enumerate(('hmd', 'left', 'right')):
            frame[role].update(index=index, available=True, valid=True, connected=True, trackingResult=200)
            if role != 'hmd':
                frame[role]['controller']['packetNumber'] = self.driver_sequence
        if self.driver_sequence == 2:
            if self.mode == 'grip-touch':
                frame['right']['controller']['touched'] = 4
            elif self.mode.startswith('trigger-'):
                ctrl = frame['right']['controller']
                ctrl['touched'] = 1 << 33
                if self.mode != 'trigger-click':
                    ctrl['pressed'] = 0
                    if self.mode == 'trigger-delay':
                        self.mode = 'trigger-click'
            elif self.mode == 'menu-touch':
                frame['right']['controller']['touched'] = 2
            elif self.mode == 'other-touch':
                frame['right']['controller']['touched'] = 6
            elif self.mode == 'no-press':
                hardware.release(frame)
            elif self.mode == 'wrong-route':
                frame['right']['index'] = 9
        if self.driver_sequence == 3 and self.mode == 'no-release':
            frame['right']['controller'].update(pressed=1 << 33)
            frame['right']['controller']['axes'][1] = [1, 0]
        return {'device': 'vrTrackedSet', 'action': 'observe', 'source': 'physical_openvr', 'frame': frame}

    def dispatch(self, args=ACTION, timeout=8):
        return self.session.tool('platform', args, deadline=time.monotonic() + timeout)

    def inventory_fixture(self, *, before=(FROM_FORM,), after=(TO_FORM,), overrides=None):
        self.menus = {**MENUS, 'openMenus': ['HUD Menu', 'InventoryMenu'],
                      'blockedBy': [{'name': 'InventoryMenu'}]}
        self.scene = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': INVENTORY_CELL}}
        self.session.state['configuration']['inspect_dependencies'] = inspect_dependencies.policy({
            INVENTORY_KIND: {
                'inputSchemaSha256': '840cb0f58caa3a7e2c7256a22e961f064f3f02c1e42b4f456c08e4c99747bc02',
                'modules': {'autotestvrinventoryselection.dll': 'a' * 64, 'devbench.dll': 'b' * 64},
                'probe': {'args': {}, 'equals': {'ok': True, 'contract': 'autotest.vr.inventory-selection/1',
                                                  'phase': 'skse_ui_task'}},
            },
        })
        observations = {False: [], True: []}

        def observe(session, args, deadline):
            self.assertIs(session, self.session)
            self.assertEqual(args, {'kind': INVENTORY_KIND})
            self.assertGreater(deadline, self.clock)
            dispatched = self.driver_sequence > 1
            if dispatched:
                self.assertFalse(hardware.active(self.session.state['hardwareFrame']))
            forms = after if dispatched else before
            form_id = forms[min(len(observations[dispatched]), len(forms) - 1)]
            raw = {'ok': True, 'contract': 'autotest.vr.inventory-selection/1', 'phase': 'skse_ui_task',
                   'sampleId': sum(len(samples) for samples in observations.values()) + 1,
                   'worldCellFormId': INVENTORY_CELL, 'worldPaused': True,
                   'inventory': {'open': True, 'selection': {'status': 'selected', 'formId': form_id,
                                                            'formType': 'WEAP'}}}
            if overrides:
                raw.update(overrides(dispatched))
            observations[dispatched].append(raw)
            return copy.deepcopy(raw)

        self.enterContext(patch.object(inspect_dependencies, 'observe', side_effect=observe))
        return observations

    def assert_one_touch_and_neutral_release(self):
        self.assertEqual([row['action'] for row in self.driver_calls], ['status', 'publish', 'release'])
        self.assertFalse(hardware.active(self.session.state['hardwareFrame']))

    def tween_fixture(self, action, *, before=1.0, after=4.0):
        self.session.state['configuration']['vfs_pins'] = [dict(EQUIP_VFS[0]), dict(TWEEN_PIN)]
        self.gfx = lambda: {'ok': True, 'truncated': False, 'value': after if self.driver_sequence > 1 else before}
        return {'operation': 'controller.perform', 'request': {
            'action': action, 'hand': 'right', 'holdSeconds': .25,
        }}

    def test_tween_touch_highlights_inventory_without_pressing_click(self):
        args = self.tween_fixture(vr_tween.TOUCH, before=3.0)
        result = self.dispatch(args)
        self.assertEqual(result['tweenInventory'], {'beforeFrame': 3, 'afterFrame': 4})
        self.assertEqual(result['controllerTouch']['direction'], 'east')
        self.assertTrue(result['controllerTouch']['releaseObserved'])
        ctrl = self.driver_calls[1]['frame']['right']['controller']
        self.assertEqual((ctrl['pressed'], ctrl['touched'], ctrl['axes'][0]), (0, 1 << 32, [1, 0]))
        self.assert_one_touch_and_neutral_release()

    def test_transient_highlight_during_touch_cannot_confirm_selection(self):
        args = self.tween_fixture(vr_tween.TOUCH)
        args['request']['holdSeconds'] = .5
        self.gfx = lambda: {'ok': True, 'truncated': False, 'value': 4 if self.driver_sequence == 2 else 1}
        with self.assertRaises(TimeoutError):
            self.dispatch(args)
        self.assert_one_touch_and_neutral_release()
        samples = [c.kwargs['sample'] for c in self.session.log.call_args_list
                   if c.args and c.args[0] == 'vive-tween-touch-sample']
        self.assertEqual(len(samples), 1)
        self.assertEqual(samples[0]['frame'], 4)
        self.assertTrue(samples[0]['withinLease'])

    def test_touch_response_at_expiry_is_not_a_held_sample(self):
        with patch.object(vr_tween, '_frame', return_value=4):
            sample = vr_tween.sample_touch(None, 400, iter([300, 400]).__next__)
        self.assertFalse(sample['withinLease'])

    def test_tween_swipe_observes_center_and_direction_without_click(self):
        for action, direction, value, target in ((vr_tween.SWIPE, 'east', 1, 4),
                                                  (vr_tween.SWIPE_MAGIC, 'west', -1, 3)):
            with self.subTest(action=action):
                self.driver_sequence = 1
                self.driver_calls.clear()
                args = self.tween_fixture(action)
                self.gfx = lambda: {'ok': True, 'truncated': False, 'value': 1 if self.driver_sequence < 3 else target}
                result = self.dispatch(args)
                self.assertEqual(result['controllerTouch']['direction'], direction)
                for phase, x in [('center', 0), ('press', value)]:
                    ctrl = result['openVR'][phase]['right']['controller']
                    self.assertEqual((ctrl['pressed'], ctrl['touched'], ctrl['axes'][0]), (0, 1 << 32, [x, 0]))
                self.assertEqual([c['action'] for c in self.driver_calls],
                                 ['status', 'publish', 'status', 'publish', 'release'])

    def test_swipe_opens_inventory_and_reads_but_never_answers_message(self):
        args = self.tween_fixture(vr_tween.SWIPE)
        def gfx():
            if self.driver_sequence == 3:
                for n, name in enumerate(('InventoryMenu', 'MessageBoxMenu'), 4):
                    self.menus['openMenus'].append(name)
                    self.menus['blockedBy'].append({'name': name})
                    self.event_stream.append({'seq': n, 'topic': 'menu', 'data': {'name': name, 'opening': True}})
                self.menus['messageBoxOpen'] = True
                return {'ok': True, 'truncated': False, 'value': 4}
            return {'ok': True, 'truncated': False, 'value': 1}
        self.gfx = gfx
        result = self.dispatch(args)['tweenInventory']
        self.assertTrue(result['targetOpened'])
        self.assertTrue(result['messageBoxOpen'])
        self.assertEqual(result['contactFrame'], 4)
        self.assertNotIn('afterFrame', result)
        self.assertEqual([c['action'] for c in self.driver_calls],
                         ['status', 'publish', 'status', 'publish', 'release'])

    def test_child_grip_requires_prior_swipe_and_unbroken_menu_history(self):
        args = dict(ACTION, request=dict(ACTION['request'], button='grip', expectedMenu='InventoryMenu'))
        self.menus['openMenus'].append('InventoryMenu')
        self.menus['blockedBy'].append({'name': 'InventoryMenu'})
        self.event_stream = [{'seq': 4, 'topic': 'menu', 'data': {'name': 'InventoryMenu', 'opening': True}}]
        with self.assertRaisesRegex(ValueError, 'unknown menu'):
            self.dispatch(args)
        anchor = {'game': GAME, 'cursor': 3, 'transitionKey': 'initialWorldTransition',
                  'port': 9876, 'worldGeneration': 1}
        self.session._vive_swipe = (vr_tween.SWIPE, anchor, 'InventoryMenu')
        self.assertTrue(self.dispatch(args)['controllerButton']['releaseObserved'])
        self.event_stream.extend([{'seq': n, 'topic': 'menu', 'data': {'name': 'InventoryMenu', 'opening': opening}}
                                  for n, opening in ((5, False), (6, True))])
        with self.assertRaisesRegex(ValueError, 'Unexpected menu change'):
            self.dispatch(args)
        self.assertEqual(sum(c['action'] == 'publish' for c in self.driver_calls), 1)

    def test_swipe_will_not_credit_a_missing_or_repeated_event(self):
        menus = copy.deepcopy(MENUS)
        menus['openMenus'].append('InventoryMenu')
        menus['blockedBy'].append({'name': 'InventoryMenu'})
        event = {'seq': 4, 'topic': 'menu', 'data': {'name': 'InventoryMenu', 'opening': True}}
        for events in ([], [event, dict(event, seq=5)], [dict(event, topic='scene.cellLoaded')]):
            self.event_stream = events
            with self.assertRaises(ValueError):
                vr_tween.swipe_transition(Mock(), vr_tween.SWIPE, {'cursor': 3, 'transitionKey': 'w'}, menus, None)

    def test_changed_tween_at_center_stops_before_second_publication(self):
        args = self.tween_fixture(vr_tween.SWIPE, after=3)
        with self.assertRaisesRegex(ValueError, 'changed at the center'):
            self.dispatch(args)
        self.assert_one_touch_and_neutral_release()

    def test_tween_previous_highlight_refuses_second_touch(self):
        args = self.tween_fixture(vr_tween.TOUCH, before=4)
        with self.assertRaisesRegex(ValueError, 'already highlighted'):
            self.dispatch(args)
        self.assertEqual([row['action'] for row in self.driver_calls], ['status'])

    def test_tween_magic_touch_uses_west_and_requires_the_magic_highlight(self):
        args = self.tween_fixture(vr_tween.TOUCH_MAGIC, before=4.0, after=3.0)
        result = self.dispatch(args)
        self.assertEqual(result['tweenMagic'], {'beforeFrame': 4, 'afterFrame': 3})
        self.assertEqual(result['controllerTouch']['direction'], 'west')
        ctrl = self.driver_calls[1]['frame']['right']['controller']
        self.assertEqual((ctrl['pressed'], ctrl['touched'], ctrl['axes'][0]), (0, 1 << 32, [-1, 0]))
        self.assert_one_touch_and_neutral_release()

    def test_tween_magic_refuses_wrong_or_already_highlighted_options(self):
        for action, frame, message in (
            (vr_tween.ACCEPT_MAGIC, 4, 'fresh Magic highlight'),
            (vr_tween.TOUCH_MAGIC, 3, 'already highlighted'),
        ):
            with self.subTest(action=action):
                args = self.tween_fixture(action, before=frame)
                with self.assertRaisesRegex(ValueError, message):
                    self.dispatch(args)
        self.assertEqual([row['action'] for row in self.driver_calls], ['status', 'status'])

    def test_tween_magic_touch_releases_before_refusing_a_different_highlight(self):
        args = self.tween_fixture(vr_tween.TOUCH_MAGIC, after=4.0)
        with self.assertRaisesRegex(ValueError, 'highlighted a different Tween option'):
            self.dispatch(args)
        self.assert_one_touch_and_neutral_release()

    def test_tween_magic_accept_uses_one_trigger_for_a_fresh_magic_highlight(self):
        args = self.tween_fixture(vr_tween.ACCEPT_MAGIC, before=3.0)
        result = self.dispatch(args)
        self.assertEqual(result['tweenMagic'], {'beforeFrame': 3})
        self.assertEqual(result['controllerButton']['button'], 'trigger')
        self.assertTrue(result['controllerButton']['releaseObserved'])
        self.assert_one_touch_and_neutral_release()

    def test_tween_accept_uses_trigger_for_current_inventory_highlight(self):
        args = self.tween_fixture(vr_tween.ACCEPT, before=4.0)
        result = self.dispatch(args)
        self.assertEqual(result['tweenInventory'], {'beforeFrame': 4})
        ctrl = self.driver_calls[1]['frame']['right']['controller']
        self.assertEqual((ctrl['pressed'], ctrl['touched'], ctrl['axes'][1]), (1 << 33, 0, [1, 0]))
        self.assertTrue(result['controllerButton']['releaseObserved'])
        self.assert_one_touch_and_neutral_release()

    def test_tween_accept_refuses_unproved_inventory_highlight(self):
        args = self.tween_fixture(vr_tween.ACCEPT)
        for candidate in (3, 5, '4', True, 4.5, float('nan')):
            with self.subTest(frame=candidate):
                self.gfx = lambda: {'ok': True, 'truncated': False, 'value': candidate}
                with self.assertRaisesRegex(ValueError, 'selection frame|fresh Inventory highlight'):
                    self.dispatch(args)
        self.assertTrue(all(row['action'] == 'status' for row in self.driver_calls))
        self.gfx = lambda: {'ok': True, 'truncated': True, 'value': 4.0}
        with self.assertRaisesRegex(ValueError, 'selection frame'):
            self.dispatch(args)

    def test_tween_reopen_before_accept_refuses_even_if_current_frame_is_four(self):
        args = self.tween_fixture(vr_tween.ACCEPT, before=4)
        observed = self.gfx

        def gfx():
            self.event_stream.extend(
                {'seq': seq, 'topic': 'menu', 'data': {'name': 'TweenMenu', 'opening': flag}}
                for seq, flag in ((4, False), (5, True)))
            return observed()

        self.gfx = gfx
        with self.assertRaisesRegex(ValueError, 'blocking menu changed'):
            self.dispatch(args)
        self.assertEqual([row['action'] for row in self.driver_calls], ['status'])

    def test_tween_touch_with_late_blocker_neutralizes_before_refusal(self):
        args = self.tween_fixture(vr_tween.TOUCH)
        driver = self.session.driver_tool

        def publish(args, *, deadline):
            result = driver(args, deadline=deadline)
            if args['action'] == 'publish':
                self.event_stream.extend(
                    {'seq': seq, 'topic': 'menu', 'data': {'name': 'InventoryMenu', 'opening': flag}}
                    for seq, flag in ((4, True), (5, False)))
            return result

        self.session.driver_tool = publish
        with self.assertRaisesRegex(ValueError, 'blocking menu changed'):
            self.dispatch(args)
        self.assert_one_touch_and_neutral_release()

    def test_tween_missing_and_wrong_pinned_asset_refuse_before_input(self):
        args = self.tween_fixture(vr_tween.TOUCH)
        cfg = self.session.state['configuration']
        cfg['vfs_pins'][1]['sha256'] = '0' * 64
        scenario = {**SCENARIO, 'steps': [{**SCENARIO['steps'][0], 'args': args}]}
        with self.assertRaisesRegex(ValueError, 'stock Tween movie'):
            inspect_dependencies.planned(scenario, cfg)
        cfg['vfs_pins'].pop()
        with self.assertRaisesRegex(ValueError, 'stock Tween movie'):
            self.dispatch(args)
        self.assertEqual(self.driver_calls, [])

    def equipment_fixture(self, *, slot='right', left_handed=False, overrides=None):
        self.session.state['configuration']['vfs_pins'] = [dict(pin) for pin in EQUIP_VFS]
        other = 'left' if slot == 'right' else 'right'

        def fields(dispatched):
            value = {'equippedHands': {'status': 'observed', slot: FROM_FORM if dispatched else None,
                                        other: OTHER_FORM},
                     'viveEquip': {'status': 'observed', 'leftHanded': left_handed}}
            if dispatched:
                value['inventory'] = {'open': True, 'selection': {'status': 'unavailable',
                                                                 'reason': 'item_list_unavailable_or_updating'}}
            if overrides:
                value.update(overrides(dispatched))
            return value

        return self.inventory_fixture(overrides=fields)

    def ready_fixture(self, *, slot='right', left_handed=False, before=('sheathed',),
                      after=('wantToDraw', 'drawing', 'drawn'), provider=True,
                      sidecar_overrides=None, player_overrides=None):
        self.session.state['configuration']['vfs_pins'] = [dict(EQUIP_VFS[0])]

        def sidecar(dispatched):
            raw = {'worldPaused': False, 'inventory': {'open': False, 'selection': {'status': 'closed'}}}
            if provider:
                raw['viveReady'] = {'status': 'observed', 'leftHanded': left_handed,
                                    'event': 'Tween Or Ready Weapon', 'key': 1}
            if sidecar_overrides:
                raw.update(sidecar_overrides(dispatched))
            return raw

        self.inventory_fixture(overrides=sidecar)
        self.menus = {**MENUS, 'openMenus': ['HUD Menu'], 'blockedBy': []}
        observations = {False: [], True: []}

        def player():
            dispatched = self.driver_sequence > 1
            if dispatched:
                self.assertFalse(hardware.active(self.session.state['hardwareFrame']))
            states = after if dispatched else before
            weapon_state = states[min(len(observations[dispatched]), len(states) - 1)]
            raw = {'playerLoaded': True,
                   'equipped': {'left': None, 'right': None, 'ammo': None,
                                slot: {'formId': FROM_FORM, 'formType': 'WEAP'}},
                   'hands': {'weaponState': weapon_state,
                             'weaponDrawn': weapon_state in ('drawn', 'wantToSheathe', 'sheathing'),
                             'weaponSettledDrawn': weapon_state == 'drawn'}}
            if player_overrides:
                player_overrides(raw, dispatched)
            observations[dispatched].append(raw)
            return copy.deepcopy(raw)

        self.inspect_player = player
        return observations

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

    def test_trigger_touch_requires_a_later_digital_press(self):
        self.mode = 'trigger-delay'
        result = self.dispatch()
        sample = result['openVR']['press']['right']['controller']
        self.assertEqual((sample['pressed'], sample['touched']), (1 << 33, 1 << 33))
        self.assert_one_touch_and_neutral_release()

    def test_trigger_touch_alone_never_proves_a_press(self):
        self.mode = 'trigger-only'
        with self.assertRaises(TimeoutError):
            self.dispatch()
        self.assert_one_touch_and_neutral_release()

    def test_openvr_menu_touch_preserves_raw_sample_and_neutral_release(self):
        self.mode = 'menu-touch'
        args = dict(ACTION, request=dict(ACTION['request'], hand='right', button='application-menu'))
        result = self.dispatch(args)
        self.assertEqual(self.driver_calls[1]['frame']['right']['controller']['touched'], 0)
        self.assertEqual(result['openVR']['press']['right']['controller']['touched'], 2)
        self.assertEqual(result['openVR']['release']['right']['controller']['touched'], 0)

    def test_grip_mirror_is_observed_but_not_injected(self):
        self.mode = 'grip-touch'
        args = dict(ACTION, request=dict(ACTION['request'], button='grip'))
        result = self.dispatch(args)
        self.assertEqual(self.driver_calls[1]['frame']['right']['controller']['touched'], 0)
        observed = result['openVR']['press']['right']['controller']
        self.assertEqual((observed['pressed'], observed['touched']), (4, 4))
        self.assertEqual(result['openVR']['release']['right']['controller']['touched'], 0)

    def test_grip_refuses_a_menu_touch_on_the_same_hand(self):
        self.mode = 'menu-touch'
        args = dict(ACTION, request=dict(ACTION['request'], button='grip'))
        with self.assertRaisesRegex(ValueError, 'Unexpected OpenVR controls'):
            self.dispatch(args)
        self.assert_one_touch_and_neutral_release()

    def test_unrelated_touch_during_menu_press_still_fails(self):
        self.mode = 'other-touch'
        args = dict(ACTION, request=dict(ACTION['request'], hand='right', button='application-menu'))
        with self.assertRaisesRegex(ValueError, 'Unexpected OpenVR controls'):
            self.dispatch(args)

    def test_explicit_foreground_recovery_precedes_one_press(self):
        self.session.state['configuration']['allow_background_physical_vr'] = False
        self.focus.side_effect = [{'focused': False}, {'focused': True}, {'focused': True}]
        self.session.pause_focus_input = Mock(return_value=False)
        self.session.resume_focus_input = Mock()
        self.dispatch()
        self.session.resume_focus_input.assert_called_once()
        self.assertEqual([r['action'] for r in self.driver_calls], ['status', 'publish', 'release'])
        self.assertEqual(self.focus.call_args_list[-1].kwargs, {'activate': False})

    def test_background_file_driver_still_requires_button_edges_and_neutral_release(self):
        self.session.state['configuration']['allow_background_physical_vr'] = True
        self.focus.return_value = {'focused': False, 'requested': False}
        self.dispatch()
        self.assert_one_touch_and_neutral_release()
        self.assertFalse(self.focus.call_args.kwargs['activate'])

    def test_focus_lost_again_refuses_press(self):
        self.session.state['configuration']['allow_background_physical_vr'] = False
        self.focus.side_effect = [{'focused': True}, {'focused': False}]
        with self.assertRaisesRegex(ValueError, 'foreground'):
            self.dispatch()
        self.assertEqual([r['action'] for r in self.driver_calls], ['status'])

    def test_engine_input_diagnostics_are_opt_in_and_do_not_replace_openvr_edges(self):
        args = dict(ACTION, request=dict(ACTION['request'], recordEngineInput=True))
        platform.validate(args)
        with patch('skyrim_autotest.input_activity.button_activity') as record:
            record.return_value.__enter__.return_value = {'inputEventCount': 0}
            result = self.dispatch(args)
        self.assertEqual(result['engineInputRecording']['inputEventCount'], 0)
        self.assertTrue(result['controllerButton']['releaseObserved'])
        args['request']['recordEngineInput'] = 1
        with self.assertRaises(ValueError):
            platform.validate(args)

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

    def test_inventory_touch_requires_a_fresh_changed_selection_after_neutral_release(self):
        observations = self.inventory_fixture()
        before_frame = copy.deepcopy(self.session.state['hardwareFrame'])
        result = self.dispatch(TOUCH)
        self.assertEqual(result['controllerTouch'], {
            'hand': 'left', 'direction': 'north', 'requestedHoldSeconds': .25,
            'worldGeneration': 1, 'touchObserved': True, 'releaseObserved': True,
        })
        self.assertGreaterEqual(len(observations[False]), 2)
        self.assertEqual(observations[True][-1]['inventory']['selection']['formId'], TO_FORM)
        self.assertEqual(result['inventorySelection'], {'before': observations[False][-1],
                                                        'after': observations[True][-1]})
        self.assert_one_touch_and_neutral_release()
        issued = self.driver_calls[1]['frame']
        self.assertEqual(issued['left']['controller'],
                         {'pressed': 0, 'touched': 1 << 32, 'axes': [[0, 1], [0, 0], [0, 0], [0, 0], [0, 0]]})
        self.assertEqual(issued['right'], before_frame['right'])
        self.assertEqual(result['openVR']['press']['left']['controller']['touched'], 1 << 32)
        self.assertEqual(result['openVR']['release']['left']['controller']['touched'], 0)
        self.assertTrue(result['driver']['release'])

    def test_inventory_touch_south_moves_only_the_selected_trackpad_axis(self):
        self.inventory_fixture()
        args = dict(TOUCH, request=dict(TOUCH['request'], hand='right', direction='south', holdSeconds=.5))
        self.dispatch(args)
        self.assert_one_touch_and_neutral_release()
        pulse = self.driver_calls[1]['frame']
        self.assertEqual(pulse['right']['controller']['axes'], [[0, -1], [0, 0], [0, 0], [0, 0], [0, 0]])
        self.assertEqual(pulse['right']['controller']['pressed'], 0)
        self.assertEqual(pulse['right']['controller']['touched'], 1 << 32)
        self.assertEqual(pulse['left']['controller'], hardware.neutral()['left']['controller'])

    def test_inventory_touch_refuses_selection_change_before_dispatch(self):
        self.inventory_fixture(before=(FROM_FORM, OTHER_FORM))
        with self.assertRaises(ValueError):
            self.dispatch(TOUCH)
        self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_touch_refuses_an_unpaused_menu_before_dispatch(self):
        self.inventory_fixture(overrides=lambda dispatched: {'worldPaused': False})
        with self.assertRaises(ValueError):
            self.dispatch(TOUCH)
        self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_touch_refuses_stale_target_even_after_the_driver_released(self):
        self.inventory_fixture(overrides=lambda dispatched: {'sampleId': 2} if dispatched else {})
        with self.assertRaises((ValueError, TimeoutError)):
            self.dispatch(TOUCH)
        self.assert_one_touch_and_neutral_release()

    def test_inventory_touch_refuses_wrong_target_and_does_not_retry(self):
        self.inventory_fixture(after=(OTHER_FORM,))
        with self.assertRaises((ValueError, TimeoutError)):
            self.dispatch(TOUCH)
        self.assert_one_touch_and_neutral_release()

    def test_inventory_touch_refuses_unchanged_selection_without_retry(self):
        observations = self.inventory_fixture(after=(FROM_FORM,))
        with self.assertRaises((ValueError, TimeoutError)):
            self.dispatch(TOUCH)
        self.assertGreaterEqual(len(observations[True]), 1)
        self.assert_one_touch_and_neutral_release()

    def test_inventory_touch_refuses_other_cell_even_with_target_selection(self):
        self.inventory_fixture(overrides=lambda dispatched: {'worldCellFormId': '0x0001A26F'} if dispatched else {})
        with self.assertRaises((ValueError, TimeoutError)):
            self.dispatch(TOUCH)
        self.assert_one_touch_and_neutral_release()

    def test_inventory_touch_refuses_a_menu_close_and_reopen_between_samples(self):
        self.inventory_fixture()

        def transition(args, *, deadline=None):
            result = self.driver(args, deadline=deadline)
            if args['action'] == 'publish':
                self.event_stream.extend([{'seq': 4, 'topic': 'menu',
                                           'data': {'name': 'InventoryMenu', 'opening': False}},
                                          {'seq': 5, 'topic': 'menu',
                                           'data': {'name': 'InventoryMenu', 'opening': True}}])
            return result

        self.session.driver_tool = transition
        with self.assertRaises(ValueError):
            self.dispatch(TOUCH)
        self.assert_one_touch_and_neutral_release()

    def test_inventory_touch_refuses_a_new_world_between_samples(self):
        self.inventory_fixture()

        def transition(args, *, deadline=None):
            result = self.driver(args, deadline=deadline)
            if args['action'] == 'publish':
                self.event_stream.append({'seq': 4, 'topic': 'lifecycle', 'data': {'event': 'newGame'}})
            return result

        self.session.driver_tool = transition
        with self.assertRaises(ValueError):
            self.dispatch(TOUCH)
        self.assert_one_touch_and_neutral_release()

    def test_inventory_touch_needs_the_configured_dependency_before_dispatch(self):
        with self.assertRaises(ValueError):
            inspect_dependencies.planned(TOUCH_SCENARIO, self.session.state['configuration'])
        with self.assertRaises(ValueError):
            self.dispatch(TOUCH)
        self.assertNotIn('publish', [row['action'] for row in self.driver_calls])
        self.inventory_fixture()
        inspect_dependencies.planned(TOUCH_SCENARIO, self.session.state['configuration'])

    def test_inventory_touch_is_virtual_only_and_cannot_poll_or_select_the_same_row(self):
        self.inventory_fixture()
        config = self.session.state['configuration']
        scenarios.validate(TOUCH_SCENARIO)
        editions.validate_scenario(config, TOUCH_SCENARIO, 'file', 'driver')
        with self.assertRaisesRegex(ValueError, 'virtual OpenVR file adapter'):
            editions.validate_scenario(config, TOUCH_SCENARIO, 'hardware', 'devbench')
        polling = copy.deepcopy(TOUCH_SCENARIO)
        polling['steps'][0]['poll'] = True
        with self.assertRaisesRegex(ValueError, 'read-only'):
            scenarios.validate(polling)
        for fields in ({'direction': 'right'}, {'holdSeconds': .75}, {'fromFormId': TO_FORM},
                       {'toFormId': TO_FORM.lower()}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                platform.validate(dict(TOUCH, request=dict(TOUCH['request'], **fields)))

    def test_inventory_equip_resolves_either_equipment_slot_to_the_sampled_controller(self):
        for slot, left_handed, hand in (('right', False, 'right'), ('left', False, 'left'),
                                        ('right', True, 'left'), ('left', True, 'right')):
            with self.subTest(slot=slot, left_handed=left_handed, hand=hand):
                self.driver_sequence = 1
                self.driver_calls.clear()
                observations = self.equipment_fixture(slot=slot, left_handed=left_handed)
                args = dict(EQUIP, request=dict(EQUIP['request'], hand=hand, slot=slot))
                result = self.dispatch(args)
                self.assert_one_touch_and_neutral_release()
                self.assertGreaterEqual(len(observations[False]), 2)
                self.assertEqual(result['inventoryEquipment'], {'before': observations[False][-1],
                                                                'after': observations[True][-1]})
                self.assertEqual(result['inventoryEquipment']['after']['inventory']['selection']['status'],
                                 'unavailable')
                self.assertEqual(result['controllerButton'], {
                    'hand': hand, 'button': 'trigger', 'requestedHoldSeconds': .25,
                    'worldGeneration': 1, 'pressObserved': True, 'releaseObserved': True,
                })
                pulse = self.driver_calls[1]['frame']
                self.assertEqual(pulse[hand]['controller']['pressed'], 1 << 33)
                self.assertEqual(pulse[hand]['controller']['axes'][1], [1, 0])
                self.assertEqual(pulse[hand]['controller']['touched'], 0)
                other = 'left' if hand == 'right' else 'right'
                self.assertEqual(pulse[other]['controller'], hardware.neutral()[other]['controller'])
                self.assertEqual(result['openVR']['release'][hand]['controller']['pressed'], 0)

    def test_inventory_equip_refuses_the_wrong_physical_hand_before_press(self):
        self.equipment_fixture(left_handed=True)
        with self.assertRaises(ValueError):
            self.dispatch(EQUIP)
        self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_equip_refuses_a_selection_only_v1_provider_before_trigger(self):
        observations = self.inventory_fixture()
        self.session.state['configuration']['vfs_pins'] = [dict(pin) for pin in EQUIP_VFS]
        with self.assertRaises(ValueError):
            self.dispatch(EQUIP)
        self.assertTrue(observations[False])
        self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_equip_refuses_unavailable_or_changing_loaded_mapping(self):
        for observations in (
                ({'status': 'unavailable'},),
                ({'status': 'observed', 'leftHanded': False}, {'status': 'observed', 'leftHanded': True}),
        ):
            with self.subTest(mapping=observations):
                stream = iter(observations)
                self.driver_calls.clear()
                self.equipment_fixture(overrides=lambda dispatched: {'viveEquip': next(stream, observations[-1])})
                with self.assertRaises(ValueError):
                    self.dispatch(EQUIP)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_equip_refuses_a_target_already_equipped_in_either_hand(self):
        for already_equipped in ('left', 'right'):
            with self.subTest(slot=already_equipped):
                prior = {'status': 'observed', 'left': None, 'right': None, already_equipped: FROM_FORM}
                self.driver_calls.clear()
                self.equipment_fixture(overrides=lambda dispatched: {'equippedHands': prior})
                with self.assertRaises(ValueError):
                    self.dispatch(EQUIP)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_equip_refuses_changed_source_hand_state_or_nonweapon_selection(self):
        for change in ('offhand', 'formType'):
            with self.subTest(change=change):
                before = iter((OTHER_FORM, TO_FORM))
                self.driver_calls.clear()

                def override(dispatched):
                    if change == 'formType':
                        return {'inventory': {'open': True, 'selection': {'status': 'selected',
                                              'formId': FROM_FORM, 'formType': 'ARMO'}}}
                    return {'equippedHands': {'status': 'observed', 'left': next(before), 'right': None}}

                self.equipment_fixture(overrides=override)
                with self.assertRaises(ValueError):
                    self.dispatch(EQUIP)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_equip_requires_target_in_requested_slot_and_unchanged_offhand(self):
        for left, right in ((OTHER_FORM, None), (FROM_FORM, OTHER_FORM), (None, FROM_FORM)):
            with self.subTest(left=left, right=right):
                self.driver_sequence = 1
                self.driver_calls.clear()
                self.equipment_fixture(overrides=lambda dispatched: {
                    'equippedHands': {'status': 'observed', 'left': left, 'right': right},
                } if dispatched else {})
                with self.assertRaises(ValueError):
                    self.dispatch(EQUIP)
                self.assert_one_touch_and_neutral_release()

    def test_inventory_equip_refuses_stale_gear_or_unpaused_menu_after_neutral_release(self):
        for invalid in ({'sampleId': 2}, {'worldPaused': False}, {'worldCellFormId': '0x0001A26F'}):
            with self.subTest(invalid=invalid):
                self.driver_sequence = 1
                self.driver_calls.clear()
                self.equipment_fixture(overrides=lambda dispatched: invalid if dispatched else {})
                with self.assertRaises(ValueError):
                    self.dispatch(EQUIP)
                self.assert_one_touch_and_neutral_release()

    def test_inventory_equip_requires_menu_continuity_even_when_slot_changed(self):
        self.equipment_fixture()

        def transition(args, *, deadline=None):
            result = self.driver(args, deadline=deadline)
            if args['action'] == 'publish':
                self.event_stream.extend([{'seq': 4, 'topic': 'menu',
                                           'data': {'name': 'InventoryMenu', 'opening': False}},
                                          {'seq': 5, 'topic': 'menu',
                                           'data': {'name': 'InventoryMenu', 'opening': True}}])
            return result

        self.session.driver_tool = transition
        with self.assertRaises(ValueError):
            self.dispatch(EQUIP)
        self.assert_one_touch_and_neutral_release()

    def test_inventory_equip_requires_positive_pins_for_both_vfs_paths(self):
        self.equipment_fixture()
        config = self.session.state['configuration']
        for missing in EQUIP_VFS:
            with self.subTest(path=missing['path']):
                config['vfs_pins'] = [dict(pin) if pin is not missing else {'path': pin['path'], 'absent': True}
                                      for pin in EQUIP_VFS]
                self.driver_calls.clear()
                with self.assertRaises(ValueError):
                    editions.validate_scenario(config, EQUIP_SCENARIO, 'file', 'driver')
                with self.assertRaises(ValueError):
                    self.dispatch(EQUIP)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_inventory_equip_admits_only_one_virtual_controller_step_and_exact_fields(self):
        self.equipment_fixture()
        config = self.session.state['configuration']
        scenarios.validate(EQUIP_SCENARIO)
        editions.validate_scenario(config, EQUIP_SCENARIO, 'file', 'driver')
        with self.assertRaisesRegex(ValueError, 'virtual OpenVR file adapter'):
            editions.validate_scenario(config, EQUIP_SCENARIO, 'hardware', 'devbench')
        polling = copy.deepcopy(EQUIP_SCENARIO)
        polling['steps'][0]['poll'] = True
        with self.assertRaisesRegex(ValueError, 'read-only'):
            scenarios.validate(polling)
        for fields in ({'slot': 'primary'}, {'hand': 'secondary'}, {'holdSeconds': .1},
                       {'formId': FROM_FORM.lower()}, {'formId': '0x00000000'}, {'button': 'trigger'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                platform.validate(dict(EQUIP, request=dict(EQUIP['request'], **fields)))

    def test_ready_weapon_observes_both_settled_targets_with_the_primary_controller(self):
        cases = (
            ('drawn', False, 'right', 'left', 'sheathed', ('wantToDraw', 'drawing', 'drawn')),
            ('sheathed', True, 'left', 'right', 'drawn', ('wantToSheathe', 'sheathing', 'sheathed')),
        )
        for target, left_handed, hand, slot, start, transition in cases:
            with self.subTest(target=target, hand=hand, slot=slot):
                self.driver_sequence = 1
                self.driver_calls.clear()
                observations = self.ready_fixture(slot=slot, left_handed=left_handed,
                                                  before=(start,), after=transition)
                args = dict(READY, request=dict(READY['request'], slot=slot, hand=hand, targetState=target))
                result = self.dispatch(args)
                self.assert_one_touch_and_neutral_release()
                self.assertGreaterEqual(len(observations[False]), 2)
                observed_states = [raw['hands']['weaponState'] for raw in observations[True]]
                self.assertEqual(observed_states[:len(transition)], list(transition))
                self.assertEqual(observed_states[-2:], [target, target])
                self.assertGreater(len(observed_states), len(transition))
                before, after = (result['weaponTransition'][key] for key in ('before', 'after'))
                self.assertEqual(before['providerObservation'], observations[False][-1])
                self.assertEqual(after['providerObservation'], observations[True][-1])
                self.assertEqual(after['playerEquipment'][slot], {'formId': FROM_FORM, 'formType': 'WEAP'})
                self.assertIs(after['playerEquipment']['settledDrawn'], target == 'drawn')
                self.assertIs(after['playerEquipment']['settledSheathed'], target == 'sheathed')
                self.assertEqual(result['controllerButton'], {
                    'hand': hand, 'button': 'application-menu', 'requestedHoldSeconds': .5,
                    'worldGeneration': 1, 'pressObserved': True, 'releaseObserved': True,
                })
                frame = self.driver_calls[1]['frame']
                self.assertEqual(frame[hand]['controller'], dict(hardware.neutral()[hand]['controller'],
                                                                 pressed=1 << 1))
                other = 'left' if hand == 'right' else 'right'
                self.assertEqual(frame[other]['controller'], hardware.neutral()[other]['controller'])
                self.assertEqual(result['openVR']['release'][hand]['controller']['pressed'], 0)

    def test_ready_weapon_rejects_unobserved_or_wrong_primary_route_before_press(self):
        for mode in ('missing', 'wrong-hand', 'wrong-key'):
            with self.subTest(mode=mode):
                self.driver_calls.clear()
                self.ready_fixture(provider=mode != 'missing', left_handed=mode == 'wrong-hand',
                                   sidecar_overrides=(lambda dispatched: {'viveReady': {
                                       'status': 'observed', 'leftHanded': False,
                                       'event': 'Tween Or Ready Weapon', 'key': 2,
                                   }}) if mode == 'wrong-key' else None)
                with self.assertRaises(ValueError):
                    self.dispatch(READY)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_ready_weapon_requires_opposite_settled_status_to_survive_both_pre_reads(self):
        for before in (('drawing',), ('sheathed', 'wantToDraw'), ('drawn',)):
            with self.subTest(before=before):
                self.driver_calls.clear()
                self.ready_fixture(before=before)
                with self.assertRaises(ValueError):
                    self.dispatch(READY)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_ready_weapon_rejects_nonweapons_and_a_weapon_in_the_wrong_slot(self):
        cases = ({'right': {'formId': FROM_FORM, 'formType': 'SPEL'}},
                 {'right': {'formId': TO_FORM, 'formType': 'WEAP'}},
                 {'left': {'formId': FROM_FORM, 'formType': 'WEAP'}, 'right': None})
        for changes in cases:
            with self.subTest(changes=changes):
                self.driver_calls.clear()
                self.ready_fixture(player_overrides=lambda raw, dispatched: raw['equipped'].update(changes))
                with self.assertRaises(ValueError):
                    self.dispatch(READY)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_ready_weapon_never_replays_an_unchanged_or_wrong_direction_transition(self):
        for after in (('sheathed',), ('sheathing', 'drawn'), ('drawn', 'sheathed')):
            with self.subTest(after=after):
                self.driver_sequence = 1
                self.expiry = self.tick() + 5000
                self.driver_calls.clear()
                self.ready_fixture(after=after)
                with self.assertRaises((ValueError, TimeoutError)):
                    self.dispatch(READY)
                self.assert_one_touch_and_neutral_release()

    def test_ready_weapon_rejects_post_state_when_any_equipment_slot_changed(self):
        for slot, form_type in (('right', 'WEAP'), ('left', 'WEAP'), ('ammo', 'AMMO')):
            with self.subTest(slot=slot):
                self.driver_sequence = 1
                self.driver_calls.clear()

                def change_slot(raw, dispatched):
                    if dispatched:
                        raw['equipped'][slot] = {'formId': TO_FORM, 'formType': form_type}

                self.ready_fixture(after=('drawn',), player_overrides=change_slot)
                with self.assertRaises(ValueError):
                    self.dispatch(READY)
                self.assert_one_touch_and_neutral_release()

    def test_ready_weapon_rejects_a_tween_menu_event_even_if_closed_at_every_sample(self):
        self.ready_fixture(after=('drawn',))

        def transition(args, *, deadline=None):
            result = self.driver(args, deadline=deadline)
            if args['action'] == 'publish':
                self.event_stream.extend([{'seq': 4, 'topic': 'menu',
                                           'data': {'name': 'TweenMenu', 'opening': True}},
                                          {'seq': 5, 'topic': 'menu',
                                           'data': {'name': 'TweenMenu', 'opening': False}}])
            return result

        self.session.driver_tool = transition
        with self.assertRaises(ValueError):
            self.dispatch(READY)
        self.assert_one_touch_and_neutral_release()

    def test_ready_weapon_rejects_a_tween_menu_visible_after_release(self):
        self.ready_fixture(after=('drawn',))

        def transition(args, *, deadline=None):
            result = self.driver(args, deadline=deadline)
            if args['action'] == 'release':
                self.menus = copy.deepcopy(MENUS)
            return result

        self.session.driver_tool = transition
        with self.assertRaises(ValueError):
            self.dispatch(READY)
        self.assert_one_touch_and_neutral_release()

    def test_ready_weapon_rejects_stale_post_sidecar_or_a_different_cell(self):
        for invalid in ({'sampleId': 1}, {'worldCellFormId': '0x0001A26F'}):
            with self.subTest(invalid=invalid):
                self.driver_sequence = 1
                self.driver_calls.clear()
                self.ready_fixture(after=('drawn',),
                                   sidecar_overrides=lambda dispatched: invalid if dispatched else {})
                with self.assertRaises(ValueError):
                    self.dispatch(READY)
                self.assert_one_touch_and_neutral_release()

    def test_ready_weapon_requires_the_loaded_provider_and_positive_control_map_pin(self):
        self.ready_fixture()
        config = self.session.state['configuration']
        configuration = copy.deepcopy(config)
        for missing in ('inspect_dependencies', 'vfs_pins'):
            with self.subTest(missing=missing):
                config.update(configuration)
                config.pop(missing)
                with self.assertRaises(ValueError):
                    editions.validate_scenario(config, READY_SCENARIO, 'file', 'driver')
                with self.assertRaises(ValueError):
                    self.dispatch(READY)
                self.assertNotIn('publish', [row['action'] for row in self.driver_calls])

    def test_ready_weapon_accepts_only_exact_virtual_nonpolling_declarations(self):
        self.ready_fixture()
        config = self.session.state['configuration']
        scenarios.validate(READY_SCENARIO)
        editions.validate_scenario(config, READY_SCENARIO, 'file', 'driver')
        with self.assertRaisesRegex(ValueError, 'virtual OpenVR file adapter'):
            editions.validate_scenario(config, READY_SCENARIO, 'hardware', 'devbench')
        polling = copy.deepcopy(READY_SCENARIO)
        polling['steps'][0]['poll'] = True
        with self.assertRaisesRegex(ValueError, 'read-only'):
            scenarios.validate(polling)
        for fields in ({'slot': 'primary'}, {'hand': 'secondary'}, {'holdSeconds': .1}, {'holdSeconds': 4.01},
                       {'formId': FROM_FORM.lower()}, {'targetState': 'sheathing'}, {'button': 'trigger'}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                platform.validate(dict(READY, request=dict(READY['request'], **fields)))
