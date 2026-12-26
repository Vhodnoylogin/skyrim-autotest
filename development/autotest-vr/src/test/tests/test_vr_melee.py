"""Run the owned VR swing and health observation over modeled native replies."""

import copy
import hashlib
import json
import threading
import time
import unittest
from unittest.mock import patch

import test_vr_hand_world as hand_fixture
from skyrim_autotest import editions, inspect_dependencies, inspect_extension, owned_saves, platform, runner, scenarios, test_extension
from skyrim_autotest.restart_budget import digest


ACTOR_TAG = 'MeleeTarget'
TARGET = '0xFF000123'
BASE = '0x00013475'
WEAPON = '0x0001397E'
PLAYER = hand_fixture.PLAYER
CELL = hand_fixture.CELL
INVENTORY = 'autotest_vr_inventory_selection'
INVENTORY_DLL = 'autotestvrinventoryselection.dll'
INVENTORY_SCHEMA = {'type': 'object', 'required': ['kind'], 'additionalProperties': False,
                    'properties': {'kind': {'const': INVENTORY}}}
TARGET_QUERY = dict(hand_fixture.WIRE, refs=[PLAYER, TARGET])
ACTION = {'operation': 'controller.perform', 'request': {
    'action': 'swing-vive-weapon', 'hand': 'right', 'slot': 'right', 'formId': WEAPON,
    'actorTag': ACTOR_TAG, 'offsetMetres': [0.2, 0.1, 0], 'durationMs': 300,
}}
SCENARIO = {'schemaVersion': 1, 'name': 'Read one owned actor health change', 'cell': 'RealmLorkhan', 'steps': [
    {'name': 'Observe a bounded swing', 'tool': 'platform', 'args': ACTION, 'timeout': 19,
     'assert': [{'path': 'controllerMotion.completed', 'equals': True}]},
]}
MANIFEST = {'abiVersion': 1, 'id': 'vr.melee-fixture', 'version': '1.0.0', 'editions': ['vr'],
            'exports': {'spawn': {'kind': 'fixture-npc'}}}
SPAWN = {'name': 'Stage the disposable actor', 'tool': 'test-extension', 'observe': True, 'args': {
    'extension': MANIFEST['id'], 'version': MANIFEST['version'], 'operation': 'spawn', 'request': {
        'tag': ACTOR_TAG, 'base': BASE, 'forwardGameUnits': 60, 'rightGameUnits': 0,
        'persistentForOwnedSave': False,
    },
}}


class VrMeleeTests(unittest.TestCase):
    def setUp(self):
        self.hand = hand_fixture.VrHandWorldTests()
        self.addCleanup(self.hand.doCleanups)
        self.hand.setUp()
        self.transport = self.hand.transport
        self.session = self.hand.session
        self.session.lock = threading.RLock()
        self.session.heartbeat_thread_id = None
        self.session.save.side_effect = lambda: runner.Session.save(self.session)
        self.scenario = copy.deepcopy(SCENARIO)
        state = self.session.state
        self.config = state['configuration']
        self.nodes = self.hand.reads
        self.mode = None
        self.health_replies = []
        self.last_inventory_sample = 0
        self.post_response = 91.6
        self.intents_at_post = []
        self.events = []
        self.target = {
            'status': 'created', 'tag': ACTOR_TAG, 'reference': TARGET, 'createdReference': TARGET, 'base': BASE,
            'runId': state['id'], 'worldGeneration': state['ownedWorldGeneration'], 'game': copy.deepcopy(state['game']),
            'creationId': '1' * 32, 'incarnation': {'sessionId': 'observer-fixture', 'loadGeneration': 4,
                                                    'runtimeHandle': 47},
            'actor': {'reference': TARGET, 'base': BASE, 'loaded3D': True, 'sex': 'female'},
            'position': [0.0, 60.0, 0.0],
            'creationWitness': {'method': 'ObjectReference.PlaceAtMe', 'runId': state['id'], 'creationId': '1' * 32,
                                'reference': TARGET, 'base': BASE, 'anchor': PLAYER, 'count': 1, 'nativeReturned': True,
                                'forcePersist': False, 'priorActorCount': 1, 'priorActorsSha256': '2' * 64},
        }
        state.update(scenario=self.scenario, interactiveActorFixtures={ACTOR_TAG: self.target})
        self.config['vfs_pins'] = [{'path': 'Interface/Controls/PC/controlmapvr.txt',
                                   'real': 'C:/Synthetic/controlmapvr.txt', 'sha256': 'd' * 64}]
        self.config['inspect_dependencies'] = inspect_dependencies.policy({
            **self.config['inspect_dependencies'], INVENTORY: {
                'inputSchemaSha256': digest(INVENTORY_SCHEMA),
                'modules': {'devbench.dll': 'a' * 64, INVENTORY_DLL: 'e' * 64},
                'probe': {'args': {}, 'equals': {'ok': True, 'contract': 'autotest.vr.inventory-selection/1'}},
            },
        })
        self.hand.registry['extensions'].append({'kind': INVENTORY, 'descriptor': {
            'inputSchema': INVENTORY_SCHEMA, 'readOnly': True,
        }})
        self.enterContext(patch.object(inspect_extension, '_module', side_effect=self.module))
        self.enterContext(patch.object(runner.transport, 'request', side_effect=self.request))
        owned_saves.Events.read.side_effect = self.read_events

    def module(self, backend, game, pin):
        name = pin['basename'].casefold()
        if name == INVENTORY_DLL:
            self.assertIs(backend.s, self.session)
            self.assertEqual(pin['sha256'], 'e' * 64)
            return {'path': 'C:/Synthetic/' + name, 'sha256': pin['sha256'], 'bytes': 128}
        return self.hand.module(backend, game, pin)

    def read_events(self, events):
        rows = [row for row in self.events if row['seq'] > events.cursor]
        if rows:
            events.cursor = rows[-1]['seq']
        return copy.deepcopy(rows)

    def request(self, port, route, args=None, **kwargs):
        if route == 'api/tool/inspect':
            if args == {'kind': 'player'}:
                state = 'sheathed' if self.mode == 'sheathed' else 'drawn'
                equipped = BASE if self.mode == 'wrong-weapon' else WEAPON
                slots = {'left': None, 'right': None, 'ammo': None}
                slots['left' if self.mode == 'off-hand-only' else 'right'] = {'formId': equipped, 'formType': 'WEAP'}
                return {'playerLoaded': True, 'equipped': slots, 'hands': {'weaponState': state,
                        'weaponSettledDrawn': state == 'drawn'}}
            if args == {'kind': INVENTORY}:
                self.last_inventory_sample += 1
                return {'ok': True, 'contract': 'autotest.vr.inventory-selection/1', 'phase': 'skse_ui_task',
                        'worldPaused': False, 'worldCellFormId': CELL, 'sampleId': self.last_inventory_sample,
                        'inventory': {'open': False, 'selection': {'status': 'closed'}},
                        'viveReady': {'status': 'observed', 'event': 'Tween Or Ready Weapon', 'key': 1,
                                      'leftHanded': self.mode == 'left-handed'}}
            if args.get('kind') == hand_fixture.KIND and 'refs' in args:
                self.assertEqual(args, TARGET_QUERY)
                return self.target_world()
            if args == {'kind': 'refs', 'formId': TARGET}:
                return self.health()
        if route == 'api/tool/input' and args['action'] == 'sequence':
            saved = json.loads((self.session.dir / 'state.json').read_text(encoding='utf-8'))
            self.intents_at_post.append(saved['interactiveActorFixtures'][ACTOR_TAG].get('vrMeleeAttempt'))
            if self.mode == 'transient-menu':
                self.events.extend({'seq': seq, 'topic': 'menu', 'data': {'name': 'TweenMenu', 'opening': opening}}
                                   for seq, opening in ((4, True), (5, False)))
        return self.hand.request(port, route, args, **kwargs)

    def target_world(self):
        raw = self.hand.sample()
        playback = self.transport.playback
        for key, (_, baseline) in hand_fixture.NODE_POSITIONS.items():
            raw['vrPicking']['nodes'][key]['world']['translation'] = baseline.copy()
        if playback and not self.transport.stopped:
            elapsed = round((self.transport.clock - playback['started']) * 1000)
            if 300 <= elapsed < 1800:
                wand = 'leftWand' if self.mode == 'left-handed' else 'rightWand'
                raw['vrPicking']['nodes'][wand]['world']['translation'][0] += 15
        incarnation = self.target['incarnation']
        foreign_handle = self.mode == 'wrong-handle' or self.mode == 'post-health-handle' and len(self.health_replies) >= 3
        handle = 99 if foreign_handle else incarnation['runtimeHandle']
        raw['refs'].append({'identity': {'form': TARGET, 'runtimeHandle': handle,
                                        'loadGeneration': incarnation['loadGeneration']},
                            'status': 'available', 'loaded3D': True, 'disabled': False, 'deleted': False,
                            'baseForm': '0x00000008' if self.mode == 'wrong-world-base' else BASE,
                            'cellForm': '0x0000003C' if self.mode == 'wrong-cell' else CELL,
                            'position': self.target['position'].copy()})
        self.nodes[-1] = copy.deepcopy(raw)
        return raw

    def health(self):
        delivered = self.transport.playback is not None
        value = self.post_response if delivered else 96.0
        if not delivered and self.mode == 'unstable-health' and self.health_replies:
            value -= 1.0
        reply = {'count': 1, 'refs': [{'formId': TARGET, 'formType': 'ACHR',
                                     'base': {'formId': '0x00000008' if self.mode == 'wrong-health-base' else BASE},
                                     'cell': {'formId': CELL}, 'position': self.target['position'].copy(),
                                     'actor': {'health': value, 'alive': True, 'loaded3D': True}}]}
        self.health_replies.append(copy.deepcopy(reply))
        return reply

    def execute(self):
        scenarios.validate(self.scenario)
        editions.validate_scenario(self.config, self.scenario, 'file', 'driver')
        inspect_dependencies.planned(self.scenario, self.config)
        scenarios.execute(self.session, self.scenario)
        return json.loads((self.session.dir / 'step-000.json').read_text(encoding='utf-8'))

    def assert_submissions(self, expected):
        self.assertEqual(len(self.transport.calls('sequence')), expected)

    def test_measures_same_actor_health_and_observed_wand_motion(self):
        result = self.execute()
        melee = result['meleeObservation']
        self.assertEqual((melee['actorTag'], melee['reference'], melee['base']), (ACTOR_TAG, TARGET, BASE))
        self.assertEqual(melee['before']['initialHealthPoints'], 96.0)
        self.assertEqual(melee['before']['healthPoints'], 96.0)
        self.assertEqual(melee['after']['healthPoints'], 91.6)
        self.assertTrue(melee['before']['alive'])
        self.assertTrue(melee['after']['alive'])
        self.assertAlmostEqual(melee['healthChangePoints'], 4.4)
        self.assertEqual(melee['before']['initialRaw'], self.health_replies[0])
        self.assertEqual(melee['before']['raw'], self.health_replies[1])
        self.assertEqual(melee['after']['raw'], self.health_replies[-1])
        self.assertTrue(result['controllerMotion']['completed'])
        world = result['controllerMotion']['worldObservation']
        self.assertEqual(world['endpointDisplacementGameUnits']['right'], 15)
        for phase in ('before', 'endpoint', 'after'):
            target = world[phase]['target']
            self.assertEqual(target, {'reference': TARGET, 'base': BASE, 'runtimeHandle': 47,
                                      'cellFormId': CELL, 'positionGameUnits': self.target['position']})
        self.assertEqual(self.intents_at_post[0]['status'], 'intent')
        self.assertEqual(self.target['vrMeleeAttempt']['status'], 'observed')
        self.assert_submissions(1)

    def test_no_damage_is_a_valid_zero_observation(self):
        self.post_response = 96.0
        result = self.execute()
        self.assertEqual(result['meleeObservation']['healthChangePoints'], 0)
        self.assertEqual(self.target['vrMeleeAttempt']['status'], 'observed')
        self.assert_submissions(1)

    def test_wrong_target_health_or_world_identity_refuses_before_input(self):
        for mode in ('wrong-handle', 'wrong-world-base', 'wrong-health-base', 'wrong-cell', 'unstable-health'):
            with self.subTest(mode=mode):
                self.mode = mode
                self.health_replies.clear()
                with self.assertRaises((ValueError, runner.Blocked)):
                    self.execute()
                self.assert_submissions(0)
                self.assertNotIn('vrMeleeAttempt', self.target)

    def test_unavailable_or_persistent_actor_rejects_before_attempt(self):
        self.scenario['steps'][0]['args']['request']['actorTag'] = 'AbsentTag'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.scenario['steps'][0]['args']['request']['actorTag'] = ACTOR_TAG
        self.target['creationWitness']['forcePersist'] = True
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(0)
        self.assertNotIn('vrMeleeAttempt', self.target)

    def test_invalid_weapon_or_observed_primary_hand_refuses_before_attempt(self):
        for mode in ('sheathed', 'left-handed', 'wrong-weapon'):
            with self.subTest(mode=mode):
                self.mode = mode
                with self.assertRaises((ValueError, runner.Blocked)):
                    self.execute()
                self.assert_submissions(0)
                self.assertNotIn('vrMeleeAttempt', self.target)

    def test_off_hand_slot_refuses_before_swing_in_scenario_and_runtime(self):
        self.mode = 'off-hand-only'
        args = self.scenario['steps'][0]['args']
        args['request']['slot'] = 'left'
        with self.assertRaisesRegex(ValueError, 'logical primary slot'):
            scenarios.validate(self.scenario)
        with self.assertRaisesRegex(ValueError, 'logical primary slot'):
            platform.execute(self.session, args, time.monotonic() + 19)
        self.assert_submissions(0)
        self.assertNotIn('vrMeleeAttempt', self.target)

    def test_left_handed_primary_controller_keeps_logical_right_slot(self):
        self.mode = 'left-handed'
        self.scenario['steps'][0]['args']['request']['hand'] = 'left'
        result = self.execute()
        world = result['controllerMotion']['worldObservation']
        self.assertEqual(world['endpointDisplacementGameUnits']['left'], 15)
        primary = result['meleeObservation']['before']['weapon']['playerEquipment']['right']
        self.assertEqual(primary, {'formId': WEAPON, 'formType': 'WEAP'})
        self.assert_submissions(1)

    def test_uncertain_response_persists_attempt_and_refuses_replay(self):
        self.transport.mode = 'lost-start-ack'
        with self.assertRaisesRegex(TimeoutError, 'loss of the sequence POST response'):
            self.execute()
        self.assertEqual(self.intents_at_post[0]['status'], 'intent')
        self.assertEqual(self.target['vrMeleeAttempt']['status'], 'intent')
        self.assert_submissions(1)
        self.assertEqual(len(self.transport.calls('stop')), 0)
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.intents_at_post), 1)

    def test_transient_menu_refuses_even_if_sampled_menus_are_clear(self):
        self.mode = 'transient-menu'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.events), 2)
        self.assertFalse((self.session.dir / 'step-000.json').exists())

    def test_final_readback_rejects_changed_handle_after_native_health_read(self):
        self.mode = 'post-health-handle'
        with self.assertRaises((ValueError, runner.Blocked)):
            self.execute()
        self.assert_submissions(1)
        self.assertEqual(len(self.health_replies), 3)
        self.assertEqual(self.target['vrMeleeAttempt']['status'], 'intent')
        self.assertFalse((self.session.dir / 'step-000.json').exists())

    def test_declared_scenario_can_stage_the_owned_actor_before_the_swing(self):
        path = self.session.dir / 'vr-melee-fixture.manifest.json'
        contents = json.dumps(MANIFEST).encode('utf-8')
        path.write_bytes(contents)
        self.config['test_extensions'] = [{'path': str(path), 'sha256': hashlib.sha256(contents).hexdigest()}]
        read_binding = {'id': 'fixture.health', 'script': 'Actor', 'function': 'GetActorValue', 'scope': 'member',
                        'params': ['string'], 'returnType': 'float', 'effect': 'read', 'actorSelf': True,
                        'actorArgs': [], 'raceArgs': [], 'completion': 'native-return'}
        self.config['native_session'] = {'nativeBindings': {'schemaVersion': 1, 'fixtureActorBases': [BASE],
                                                           'allowedRaceForms': [], 'bindings': [read_binding]}}
        self.scenario['steps'].insert(0, copy.deepcopy(SPAWN))
        scenarios.validate(self.scenario)
        editions.validate_scenario(self.config, self.scenario, 'file', 'driver')
        inspect_dependencies.planned(self.scenario, self.config)
        plan, _ = test_extension.prepare(self.config, self.scenario)
        self.assertEqual(plan['steps:0']['export']['kind'], 'fixture-npc')
        spawn, swing = self.scenario['steps']
        self.scenario['steps'] = [swing, spawn]
        with self.assertRaisesRegex(ValueError, 'requires an earlier nonpersistent fixture'):
            test_extension.prepare(self.config, self.scenario)
        self.scenario['steps'] = [spawn, swing, copy.deepcopy(swing)]
        with self.assertRaisesRegex(ValueError, 'only one virtual Vive swing'):
            test_extension.prepare(self.config, self.scenario)


if __name__ == '__main__':
    unittest.main()
