"""Offline planning checks for extension actors across owned-world changes."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from skyrim_autotest import scenarios, subject_state, test_extension
from test_test_extension import BINDING, EXTENSION, step


BASE = '0x000A2C91'
OTHER_BASE = '0x000A2C92'
SAVE_LABEL = 'owned-save'


def platform_step(operation, request):
    return {'name': request['action'], 'tool': 'platform',
            'args': {'operation': operation, 'request': request}, 'observe': True}


def plain_saves(action):
    return platform_step('input.perform', {'action': action, 'saveTag': SAVE_LABEL,
                                           'scope': 'owned-disposable-profile'})


def subject_settings_restart():
    return platform_step('object.perform', {
        'action': subject_state.ACTION, 'subject': 'test-module', 'saveTag': SAVE_LABEL,
        'scope': 'owned-disposable-profile', 'settings': {'language': 'en', 'logLevel': 'info', 'mayEnableSlots': True},
        'inputHandedness': 'right', 'bodySlotFixtures': [], 'restoration': subject_state.RESTORATION,
    })


def spawn(tag, base=BASE, *, persistent=False):
    request = {'tag': tag, 'base': base, 'forwardGameUnits': 80, 'rightGameUnits': 0}
    if persistent:
        request['persistentForOwnedSave'] = True
    return step('spawn', request, observe=True)


def read_actor(tag):
    read = step('inspect-actor', {'args': [{'fixtureTag': tag}]})
    read['assert'] = [{'path': 'result.returned', 'equals': 0}]
    return read


class ExtensionPlanLifetimeTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        binding = dict(BINDING, id='probe.inspect-actor', function='InspectActor', params=['actor'], actorArgs=[0])
        exports = dict(EXTENSION['exports'], **{'inspect-actor': {'kind': 'native-binding', 'binding': binding}})
        data = json.dumps(dict(EXTENSION, exports=exports)).encode('utf-8')
        manifest = Path(sandbox.name) / 'manifest.json'
        manifest.write_bytes(data)
        self.configuration = {
            'game_edition': 'se', 'allow_owned_save_load': True,
            'native_session': {'nativeBindings': {
                'schemaVersion': 1, 'fixtureActorBases': [BASE, OTHER_BASE],
                'allowedRaceForms': [], 'bindings': [binding],
            }},
            'test_extensions': [{'path': str(manifest), 'sha256': hashlib.sha256(data).hexdigest()}],
        }

    def prepare(self, *steps):
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': list(steps)}
        scenarios.validate(scenario)
        plan, _ = test_extension.prepare(self.configuration, scenario)
        return plan

    def test_refuses_old_actor_after_plain_owned_load_or_restart(self):
        for transition in (plain_saves('load_game'), plain_saves('restart_game'), subject_settings_restart()):
            with self.subTest(action=transition['name']):
                with self.assertRaisesRegex(ValueError, 'TestNpc is from a previous world'):
                    self.prepare(spawn('TestNpc'), plain_saves('save_game'), transition, read_actor('TestNpc'))

    def test_plans_fresh_actor_after_owned_load(self):
        plan = self.prepare(spawn('TestNpc'), plain_saves('save_game'), plain_saves('load_game'),
                            spawn('FreshNpc'), read_actor('FreshNpc'))
        self.assertEqual(list(plan), ['steps:0', 'steps:3', 'steps:4'])

    def test_refuses_reuse_of_retained_tag_after_owned_load(self):
        with self.assertRaisesRegex(ValueError, 'Duplicate.*extension fixture tags'):
            self.prepare(spawn('TestNpc'), plain_saves('save_game'), plain_saves('load_game'),
                         spawn('TestNpc'), read_actor('TestNpc'))

    def test_explicit_persistence_preserves_remap_plan(self):
        self.configuration['native_session'].update(npcPersistence=True, npcPersistenceRoster={
            'mode': 'generic-two-actor-v1', 'fixtures': {'TestNpc': BASE, 'OtherNpc': OTHER_BASE},
        })
        save = platform_step('object.perform', {'domain': 'save-state', 'action': 'save-disposable-once',
            'saveLabel': SAVE_LABEL, 'actors': ['TestNpc', 'OtherNpc'],
            'scope': 'current-temporary-profile', 'maximumSaves': 1})
        load = platform_step('object.perform', {'domain': 'save-state', 'action': 'load-owned-disposable-once',
            'saveLabel': SAVE_LABEL, 'maximumLoads': 1, 'processRestart': False})
        plan = self.prepare(spawn('TestNpc', persistent=True), spawn('OtherNpc', OTHER_BASE, persistent=True),
                            save, load, read_actor('TestNpc'), read_actor('OtherNpc'))
        self.assertEqual(list(plan), ['steps:0', 'steps:1', 'steps:4', 'steps:5'])
