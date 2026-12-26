"""Ordinary generic NPC requests never require a subject's morph adapter."""
import copy
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import fixture_actors, npc_persistence, platform
from skyrim_autotest.interactive_bindings import BindingError


BASE = '0x000A2C91'
OTHER = '0x000A2C92'


class GenericNPCSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.policy = {'schemaVersion': 1, 'fixtureActorBases': [BASE, OTHER], 'allowedRaceForms': [],
                       'bindings': [{'id': 'read-race', 'script': 'Actor', 'function': 'GetRace',
                                     'scope': 'member', 'params': [], 'returnType': 'race', 'effect': 'read',
                                     'actorSelf': True, 'actorArgs': [], 'raceArgs': [], 'completion': 'native-return'}]}
        self.session = Mock()
        self.session.state = {'id': 'owned-run', 'game': {'pid': 41}, 'gameplayBootstrap': {'completed': True},
            'configuration': {'game_edition': 'se', 'native_session': {'nativeBindings': self.policy,
                'npcPersistence': True, 'npcPersistenceRoster': {'mode': 'generic-two-actor-v1',
                    'fixtures': {'first': BASE, 'second': OTHER}}}}}
        self.deadline = time.monotonic() + 10

    def creation(self, tag='first'):
        return {'operation': 'object.perform', 'request': {'domain': 'actor-fixture', 'action': 'create',
            'actor': {'fixtureTag': tag}, 'base': {'plugin': 'Skyrim.esm', 'formId': '0x0A2C91'},
            'placement': {'forwardGameUnits': 100, 'rightGameUnits': -100},
            'persistence': 'save-load-witness-required', 'maximumCreations': 2}}

    def test_normal_platform_create_preserves_native_result_and_one_absolute_budget(self):
        native = {'fixture': {'tag': 'first', 'status': 'created', 'creationId': 'a' * 32},
                  'actor': {'reference': '0xFF000001', 'persistentSaveWitnessAvailable': True},
                  'incarnation': {'runtimeHandle': 0x80000001},
                  'nativePersistentIdentity': {'persistent': True}, 'placement': {'units': 'Skyrim game units'}}
        with (patch.object(npc_persistence, 'Backend') as backend,
              patch.object(fixture_actors, '_owned') as owned,
              patch.object(fixture_actors, 'create', return_value=native) as create,
              patch.object(platform.legacy_adapters, 'require', side_effect=AssertionError('subject adapter reached'))):
            backend.return_value.resolve.return_value = BASE
            result = platform.execute(self.session, self.creation(), self.deadline)
        self.assertIs(result, native)
        owned.assert_called_once_with(backend.return_value, self.session.state['game'])
        backend.assert_called_once_with(self.session, self.deadline)
        backend.return_value.resolve.assert_called_once_with({'plugin': 'Skyrim.esm', 'localId': '0A2C91'})
        create.assert_called_once_with(self.session, {'tag': 'first', 'base': BASE,
            'forwardGameUnits': 100, 'rightGameUnits': -100, 'persistentForOwnedSave': True},
            self.deadline, self.policy)
        self.assertNotIn('morphSession', self.session.state)

    def test_foreign_tag_or_count_refuses_before_resolution_or_creation(self):
        cases = [self.creation('foreign'), self.creation()]
        cases[1]['request']['maximumCreations'] = 6
        for args in cases:
            with self.subTest(request=args), patch.object(npc_persistence, 'Backend') as backend, \
                    patch.object(fixture_actors, 'create') as create:
                with self.assertRaisesRegex(BindingError, 'exact two-actor roster'):
                    platform.execute(self.session, args, self.deadline)
                backend.assert_not_called()
                create.assert_not_called()

    def test_resolved_allowlisted_but_wrong_tag_base_is_not_created(self):
        with (patch.object(npc_persistence, 'Backend') as backend,
              patch.object(fixture_actors, '_owned'), patch.object(fixture_actors, 'create') as create):
            backend.return_value.resolve.return_value = OTHER
            with self.assertRaisesRegex(BindingError, 'declared tag/base'):
                platform.execute(self.session, self.creation(), self.deadline)
            create.assert_not_called()

    def test_changed_frozen_policy_is_not_used(self):
        changed = copy.deepcopy(self.policy)
        changed['fixtureActorBases'].reverse()
        with patch.object(fixture_actors, 'create') as create:
            with self.assertRaisesRegex(BindingError, 'frozen run configuration'):
                npc_persistence.execute_generic(self.session, self.creation(), self.deadline, changed)
            create.assert_not_called()

    def test_identity_reads_real_created_native_witness_without_morph_ledger(self):
        spec = {'reference': '0xFF000001', 'base': BASE}
        native = {'persistent': True, 'currentReference': spec['reference'], 'currentVmHandle': 123,
                  'runtimeHandle': 0x80000001}
        witness = {'method': 'ObjectReference.PlaceAtMe'}
        entry = {'tag': 'first', **spec, 'nativePersistentIdentity': native, 'creationWitness': witness}
        self.session.state['interactiveActorFixtures'] = {'first': entry}
        observation = {'actor': {**spec, 'sex': 1, 'loaded3D': True}, 'incarnation': {'runtimeHandle': 0x80000001}}
        args = {'operation': 'world.read', 'request': {'domain': 'actor-fixture-identity', 'actor': {'fixtureTag': 'first'}}}
        with (patch.object(fixture_actors, 'guard', return_value=observation) as guard,
              patch.object(fixture_actors, '_persistent_identity', return_value=native) as read,
              patch.object(platform.legacy_adapters, 'require', side_effect=AssertionError('subject adapter reached'))):
            result = platform.execute(self.session, args, self.deadline)
        guard.assert_called_once_with(self.session, spec, self.deadline, self.policy)
        self.assertEqual(read.call_args.args[1:], (spec, observation, native))
        self.assertEqual(result['nativePersistentIdentity'], native)
        self.assertEqual(result['creationWitness'], witness)
        self.assertEqual(result['actor']['sameRunCreationWitnessCount'], 1)
        self.assertTrue(result['actor']['persistentSaveWitnessAvailable'])
        self.assertNotIn('morphSession', self.session.state)

    def test_existing_generic_save_dispatch_stays_independent(self):
        args = {'operation': 'object.perform', 'request': {'domain': 'save-state',
            'action': 'save-disposable-once', 'saveLabel': 'owned-save', 'actors': ['first', 'second'],
            'scope': 'current-temporary-profile', 'maximumSaves': 1}}
        with patch.object(npc_persistence, 'perform', return_value={'saveState': 'saved'}) as perform:
            result = platform.execute(self.session, args, self.deadline)
        self.assertEqual(result, {'saveState': 'saved'})
        perform.assert_called_once_with(self.session,
            {'action': 'save', 'saveTag': 'owned-save', 'fixtureTags': ['first', 'second']}, self.deadline, self.policy)

    def test_identity_after_load_uses_only_proven_remapped_native_handles(self):
        spec = {'reference': '0xFF000002', 'base': BASE}
        initial = {'persistent': True, 'currentReference': '0xFF000001', 'currentVmHandle': 123, 'runtimeHandle': 41}
        restored = {'currentReference': spec['reference'], 'currentVmHandle': 456, 'runtimeHandle': 0x80000001}
        entry = {'tag': 'first', **spec, 'nativePersistentIdentity': initial,
                 'creationWitness': {'method': 'ObjectReference.PlaceAtMe'}, 'restorationWitness': {'saveTag': 'owned-save'}}
        self.session.state['interactiveActorFixtures'] = {'first': entry}
        observation = {'actor': {**spec, 'sex': 1, 'loaded3D': True}, 'incarnation': {'runtimeHandle': restored['runtimeHandle']}}
        args = {'operation': 'world.read', 'request': {'domain': 'actor-fixture-identity', 'actor': {'fixtureTag': 'first'}}}
        expected = dict(initial, **restored)
        with (patch.object(fixture_actors, 'guard', return_value=observation),
              patch.object(npc_persistence, 'require_restoration', return_value={'native': restored}) as proof,
              patch.object(fixture_actors, '_persistent_identity', return_value=expected) as read):
            result = platform.execute(self.session, args, self.deadline)
        proof.assert_called_once_with(self.session, entry)
        self.assertEqual(read.call_args.args[1:], (spec, observation, expected))
        self.assertEqual(result['nativePersistentIdentity'], expected)
        self.assertEqual(entry['nativePersistentIdentity'], initial)


if __name__ == '__main__':
    unittest.main()
