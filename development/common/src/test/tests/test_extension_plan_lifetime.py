"""Offline checks for extension actors and required images in the owned world."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import mapped_image_win32, mapped_images, scenarios, subject_state, test_extension
from skyrim_autotest.platform import Backend
from skyrim_autotest.restart_budget import step_identity
from test_qualification_modules import MappedFileTransport
from test_test_extension import BINDING, DESCRIPTION, EXTENSION, step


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


class RequiredModuleRuntimeTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.module = directory / 'dependency.dll'
        helper = directory / 'helper.dll'
        self.module.write_bytes(b'pinned test module')
        helper.write_bytes(b'pinned test helper')
        self.pin = {'basename': self.module.name, 'sha256': hashlib.sha256(self.module.read_bytes()).hexdigest()}
        helper_pin = {'basename': helper.name, 'sha256': hashlib.sha256(helper.read_bytes()).hexdigest()}
        self.pins = {pin['basename']: pin['sha256'] for pin in (self.pin, helper_pin)}
        self.loader = r'C:\Loader\dependency.dll'
        self.helper_loader = r'C:\Loader\helper.dll'
        manifest = copy.deepcopy(EXTENSION)
        manifest['exports']['mod-index']['requiredModules'] = [self.pin, helper_pin]
        manifest['exports']['unused'] = {**manifest['exports']['mod-index'], 'requiredModules': [
            {'basename': 'unused.dll', 'sha256': '9' * 64},
        ]}
        source = directory / 'manifest.json'
        data = json.dumps(manifest).encode('utf-8')
        source.write_bytes(data)
        configuration = {'game_edition': 'se', 'native_session': {'nativeBindings': {
            'schemaVersion': 1, 'fixtureActorBases': [], 'allowedRaceForms': [], 'bindings': [BINDING],
        }}, 'test_extensions': [{'path': str(source), 'sha256': hashlib.sha256(data).hexdigest()}]}
        self.step = step(**{'assert': [{'path': 'result.returned', 'equals': 0}]})
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [self.step]}
        scenarios.validate(scenario)
        plan, sources = test_extension.prepare(configuration, scenario)

        self.session = Mock()
        self.session.dir = directory
        self.session.state = {
            'id': 'required-module-run', 'scenarioHash': '1' * 64, 'gameEdition': 'se',
            'ownedWorldGeneration': 1, 'game': {'pid': 41, 'birth': 300, 'path': r'C:\Game\SkyrimSE.exe'},
            'port': 8800, 'testProfile': 'owned', 'gameplayBootstrap': {'completed': True},
            'phase': 'scenario', 'configuration': configuration, 'activeScenarioStep': step_identity('steps', 0, self.step),
        }
        self.journal = []
        self.session.log.side_effect = lambda kind, **fields: self.journal.append((kind, copy.deepcopy(fields)))
        self.session.tool.side_effect = self.native_call
        self.enterContext(patch.object(Backend, 'guard_world'))
        self.enterContext(patch.object(test_extension.native, 'alive', return_value=True))
        self.transport = MappedFileTransport({self.loader: self.module, self.helper_loader: helper})
        self.enterContext(patch.object(mapped_image_win32, 'Win32Backend', return_value=self.transport))
        self.collect = self.enterContext(patch.object(mapped_images, 'collect', wraps=mapped_images.collect))
        test_extension.preserve(self.session, plan, sources)

    def native_call(self, tool, args, **kwargs):
        if args['action'] == 'describe':
            return DESCRIPTION
        return {'called': True, 'returnedType': 'int', 'returned': 0}

    def replacement(self):
        path = self.module.parent / 'replacement' / self.module.name
        path.parent.mkdir()
        path.write_bytes(self.module.read_bytes())
        new_loader = r'C:\Replacement\dependency.dll'
        self.transport.files[new_loader] = path
        self.transport.paths = [new_loader, self.helper_loader]

    def test_admitted_images_are_retained_before_and_after_the_selected_call(self):
        test_extension.qualify(self.session, time.monotonic() + 10)
        self.session.state['ownedWorldGeneration'] = 2
        receipt = test_extension.execute(self.session, self.step, time.monotonic() + 10)

        admission = self.session.state['testExtensionAdmission']
        images = admission['requiredModuleImages']
        self.assertEqual(set(images), set(self.pins))
        self.assertEqual(images[self.module.name]['sha256'], self.pin['sha256'])
        self.assertEqual(images[self.module.name]['path'], self.loader)
        self.assertEqual(images[self.module.name]['basis'], mapped_images.BASIS)
        self.assertNotEqual(images[self.module.name]['path'], images[self.module.name]['backing']['physicalPath'])
        self.assertEqual([call.args[1] for call in self.collect.call_args_list], [self.pins] * 6)
        self.assertEqual(admission['worldGeneration'], 2)
        self.assertEqual(receipt['evidence']['worldGeneration'], 2)
        self.assertEqual(receipt['evidence']['requiredModuleImages'], {'before': images, 'after': images})
        intent = next(fields for kind, fields in self.journal if kind == 'test-extension-intent')
        self.assertEqual(intent['evidence']['requiredModuleImages'], {'before': images})

    def test_missing_ambiguous_and_wrong_images_refuse_admission_before_native_calls(self):
        for paths, message in (([self.helper_loader], 'missing or ambiguous'),
                               ([self.loader, self.loader, self.helper_loader], 'missing or ambiguous'),
                               ([self.loader, self.helper_loader], 'differs from its pin')):
            with self.subTest(paths=paths):
                self.module.write_bytes(b'unexpected test module')
                self.transport.paths = paths
                with self.assertRaisesRegex(ValueError, message):
                    test_extension.qualify(self.session, time.monotonic() + 10)
                refusal = self.journal[-1]
                self.assertEqual(refusal[0], 'test-extension-required-module-refused')
                self.assertEqual(refusal[1]['stage'], 'before-admission')
                self.assertEqual(refusal[1]['pins'], self.pins)
        self.session.tool.assert_not_called()
        self.assertNotIn('testExtensionAdmission', self.session.state)

    def test_mapped_path_changes_during_admission_are_refused(self):
        def describe(tool, args, **kwargs):
            self.replacement()
            return DESCRIPTION

        self.session.tool.side_effect = describe
        with self.assertRaisesRegex(ValueError, 'required module image changed'):
            test_extension.qualify(self.session, time.monotonic() + 10)
        self.assertEqual(self.journal[-1][1]['stage'], 'after-admission')
        self.assertNotIn('testExtensionAdmission', self.session.state)

    def test_mapped_path_changes_before_dispatch_refuse_without_invoking(self):
        test_extension.qualify(self.session, time.monotonic() + 10)
        self.replacement()

        with self.assertRaisesRegex(ValueError, 'required module image changed'):
            test_extension.execute(self.session, self.step, time.monotonic() + 10)
        self.assertEqual(self.journal[-1][1]['stage'], 'before-dispatch')
        self.assertEqual([call.args[1]['action'] for call in self.session.tool.call_args_list], ['describe'])
        self.assertEqual(self.session.state['testExtensionAttempts'], {})

    def test_module_change_after_call_retains_intent_and_refuses_replay(self):
        test_extension.qualify(self.session, time.monotonic() + 10)

        def change_module(tool, args, **kwargs):
            if args['action'] == 'call':
                self.module.write_bytes(b'changed by the modeled call')
            return self.native_call(tool, args, **kwargs)

        self.session.tool.side_effect = change_module
        with self.assertRaisesRegex(ValueError, 'differs from its pin'):
            test_extension.execute(self.session, self.step, time.monotonic() + 10)
        self.assertEqual(self.journal[-1][1]['stage'], 'after-dispatch')
        intent = self.session.state['testExtensionAttempts']['steps:0']
        self.assertEqual(intent['status'], 'intent')
        self.assertEqual(set(intent['evidence']['requiredModuleImages']), {'before'})
        self.assertNotIn('test-extension-returned', [kind for kind, fields in self.journal])
        with self.assertRaisesRegex(ValueError, 'already attempted'):
            test_extension.execute(self.session, self.step, time.monotonic() + 10)
        self.assertEqual([call.args[1]['action'] for call in self.session.tool.call_args_list],
                         ['describe', 'describe', 'call'])
