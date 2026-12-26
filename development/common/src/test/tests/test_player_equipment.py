"""Shared equipment observation through actual scenario and runner entry points."""

import copy
import threading
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import editions, platform, runner, scenarios
from skyrim_autotest.platform_mapping import operations


ARGS = {'operation': 'world.read', 'request': {'observation': 'player.equipment'}}
GAME = {'pid': 1024, 'birth': 42}
IDENTITY = {'formId': '0x0001397E', 'formType': 'WEAP'}
PLAYER = {
    'playerLoaded': True,
    'equipped': {'left': None, 'right': dict(IDENTITY, name='Iron Dagger'), 'ammo': None},
    'hands': {'weaponState': 'sheathing', 'weaponDrawn': True, 'weaponSettledDrawn': False},
}


class PlayerEquipmentTests(unittest.TestCase):
    def setUp(self):
        self.session = runner.Session.__new__(runner.Session)
        self.session.state = {
            'game': GAME.copy(), 'ownedWorldGeneration': 1, 'port': 9777,
            'gameplayBootstrap': {'completed': True}, 'id': 'equipment',
            'initialWorldTransition': {'completed': True, 'afterGame': GAME.copy(), 'worldGeneration': 1, 'cursor': 9},
        }
        self.session.heartbeat_failed = threading.Event()
        self.session.save = Mock()
        self.session.log = Mock()
        self.raw = copy.deepcopy(PLAYER)
        self.calls = []
        self.request = lambda: self.raw
        self.deadline = time.monotonic() + 10
        self.enterContext(patch('skyrim_autotest.runner.native.alive', return_value=True))
        self.enterContext(patch('skyrim_autotest.transport.request', side_effect=self.respond))
        self.enterContext(patch('skyrim_autotest.owned_saves.Events.read', return_value=[]))

    def respond(self, port, route, *args, **kwargs):
        self.assertEqual(port, 9777)
        if route == 'api/health':
            return {'pid': GAME['pid']}
        self.assertEqual(route, 'api/tool/inspect')
        self.assertEqual(args[0] if args else kwargs.get('data'), {'kind': 'player'})
        self.calls.append(route)
        return self.request()

    def observe(self):
        return self.session.tool('platform', ARGS, deadline=self.deadline)

    def test_both_editions_admit_the_same_exact_read_and_fields(self):
        scenario = {'schemaVersion': 1, 'name': 'Equipment', 'steps': [
            {'name': 'Read equipped right hand', 'tool': 'platform', 'args': ARGS,
             'assert': [{'path': 'playerEquipment.right.formId', 'equals': IDENTITY['formId']}]}]}
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition):
                scenarios.validate(scenario)
                editions.validate_scenario({'game_edition': edition}, scenario, 'none', 'devbench')
        paths = operations()['world.read']['fields']
        self.assertEqual(paths['playerEquipment.right.formId'], 'playerEquipment.right.formId')
        with self.assertRaises(ValueError):
            platform.validate(dict(ARGS, request=dict(ARGS['request'], owner='other')))

    def test_native_hand_slots_and_all_weapon_states(self):
        for state in ('sheathed', 'wantToDraw', 'drawing', 'drawn', 'wantToSheathe', 'sheathing'):
            with self.subTest(state=state):
                self.raw['hands'].update(weaponState=state, weaponSettledDrawn=state == 'drawn')
                result = self.observe()
                self.assertEqual(result['playerEquipment'], {
                    'left': None, 'right': IDENTITY, 'ammo': None, 'weaponState': state,
                    'worldGeneration': 1, 'settledDrawn': state == 'drawn', 'settledSheathed': state == 'sheathed',
                })
                self.assertEqual(result['providerObservation'], self.raw)
        self.assertEqual(self.calls, ['api/tool/inspect'] * 6)

    def test_unavailable_or_malformed_samples_refuse(self):
        bad = [
            dict(PLAYER, playerLoaded=False), dict(PLAYER, equipped={'right': None, 'left': None}),
            dict(PLAYER, equipped=dict(PLAYER['equipped'], right=dict(IDENTITY, formId='0x00000000'))),
            dict(PLAYER, equipped=dict(PLAYER['equipped'], right=dict(IDENTITY, formType='weapon'))),
            dict(PLAYER, hands={'weaponState': None, 'weaponSettledDrawn': False}),
            dict(PLAYER, hands={'weaponState': 'sheathing', 'weaponSettledDrawn': True}),
            dict(PLAYER, hands={'weaponState': 'sheathed', 'weaponSettledDrawn': 0}),
        ]
        for self.raw in bad:
            with self.subTest(observation=self.raw), self.assertRaises(ValueError):
                self.observe()

    def test_late_or_invalidated_reply_refuses_after_one_sample(self):
        def changed():
            self.session.state['initialWorldTransition']['worldInvalidated'] = True
            return self.raw
        self.request = changed
        with self.assertRaisesRegex(ValueError, 'unavailable or invalidated'):
            self.observe()
        self.session.state['initialWorldTransition'].pop('worldInvalidated')

        def endpoint_changed():
            self.session.state['port'] = 9778
            return self.raw
        self.request = endpoint_changed
        with self.assertRaisesRegex(runner.Blocked, 'endpoint or owned world changed'):
            self.observe()
        self.session.state['port'] = 9777

        clock = time.monotonic()

        def late():
            nonlocal clock
            clock = self.deadline + 1
            return self.raw

        self.request = late
        with patch('skyrim_autotest.platform.time.monotonic', side_effect=lambda: clock):
            with self.assertRaises(TimeoutError):
                self.observe()
        self.assertEqual(self.calls, ['api/tool/inspect'] * 3)
