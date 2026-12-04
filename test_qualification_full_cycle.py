import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import qualification_full_cycle as contract


class QualificationFullCycleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.order_path = self.root / 'draft' / 'order.json'
        self.configuration = {
            'game_edition': 'se',
            'profiles': str(self.root / 'MO2' / 'profiles'),
            'mo2_ini': str(self.root / 'MO2' / 'ModOrganizer.ini'),
        }
        self.scenario = {'schemaVersion': 1, 'steps': [
            {'name': 'Read observed name é', 'observe': True},
            {'name': 'Read asserted state', 'assert': [{'path': 'ready', 'equals': True}]},
            {'name': 'Local setup action'},
        ]}
        canonical = patch.dict(contract.CANONICAL_SCENARIOS,
                               {'se': {contract._scenario_digest(self.scenario)}}, clear=False)
        canonical.start()
        self.addCleanup(canonical.stop)
        self.order = {'profile': 'LP Walk RC3', 'gameEdition': 'se', 'inputs': [
            {'path': '../MO2/profiles/LP Walk RC3/' + name, 'sha256': '1' * 64}
            for name in ('modlist.txt', 'plugins.txt', 'loadorder.txt')
        ] + [{'path': self.configuration['mo2_ini'], 'sha256': '2' * 64}],
            'testing': contract.testing_for(self.configuration, self.scenario)}

    def validate(self):
        return contract.validate(self.order, self.configuration, self.scenario, self.order_path)

    def test_pins_semantic_scenario_and_exact_testing(self):
        self.scenario = json.loads(json.dumps(self.scenario, sort_keys=True, ensure_ascii=True))
        self.validate()
        self.assertEqual(self.order['testing'], {
            'start': {'kind': 'event', 'event': 'phase', 'name': 'start-skse'},
            'checks': [{'name': 'Read observed name é', 'role': 'tooling'},
                       {'name': 'Read asserted state', 'role': 'subject'}],
        })
        self.order['testing']['checks'].pop()
        with self.assertRaisesRegex(ValueError, 'exact testing boundary'):
            self.validate()

    def test_refuses_unreviewed_scenario_and_conflicting_edition(self):
        self.order['gameEdition'] = 'vr'
        with self.assertRaisesRegex(ValueError, 'editions differ'):
            self.validate()
        self.order['gameEdition'] = 'se'
        self.scenario['steps'][0]['name'] = 'Replacement'
        with self.assertRaisesRegex(ValueError, 'exact reviewed scenario'):
            self.validate()

    def test_standard_timed_pin_is_scoped_to_se(self):
        digest = '8c8d900de953e2a2eb418fe64efb91b8806056a9cb86e4fc875eab6b00411585'
        with patch.object(contract, '_scenario_digest', return_value=digest):
            self.assertEqual(contract.scenario_variant('se', self.scenario), contract.TIMED_VARIANT)
            self.assertIsNone(contract.scenario_variant('vr', self.scenario))
        with patch.object(contract, '_scenario_digest', return_value='0' + digest[1:]):
            self.assertIsNone(contract.scenario_variant('se', self.scenario))

    def test_requires_exact_source_and_ini_pins(self):
        for index in range(len(self.order['inputs'])):
            with self.subTest(index=index):
                pin = self.order['inputs'].pop(index)
                with self.assertRaisesRegex(ValueError, 'source profile files and ModOrganizer.ini'):
                    self.validate()
                self.order['inputs'].insert(index, pin)
        self.order['inputs'][0]['path'] = '../MO2/profiles/Other/modlist.txt'
        with self.assertRaisesRegex(ValueError, 'source profile files and ModOrganizer.ini'):
            self.validate()

    def test_requires_safe_profile_and_explicit_configuration_paths(self):
        for name in ('../Core', r'..\Core', 'C:Core', 'Core.', 'NUL', ''):
            with self.subTest(name=name):
                self.order['profile'] = name
                with self.assertRaisesRegex(ValueError, 'safe source profile'):
                    self.validate()
        self.order['profile'] = 'LP Walk RC3'
        self.configuration['mo2_ini'] = 'ModOrganizer.ini'
        with self.assertRaisesRegex(ValueError, 'absolute profiles and ModOrganizer.ini'):
            self.validate()

    def profile_dispatch_inputs(self):
        plan = {'order': str(self.order_path), 'orderData': self.order, 'configuration': self.configuration,
                'scenario': self.scenario, 'scenarioSha256': 'a' * 64}
        profile = {'edition': 'se', 'profile': self.order['profile'],
                   'sourcePath': str(Path(self.configuration['profiles']) / self.order['profile']),
                   'sourceHashes': {name: '1' * 64 for name in ('modlist.txt', 'plugins.txt', 'loadorder.txt')},
                   'moduleSha256': {'devbench.dll': '2' * 64}}
        pins = {'schemaVersion': 1, 'scenarioBytesSha256': plan['scenarioSha256'],
                'scenarioPlanSha256': contract._scenario_digest(self.scenario),
                'configurationSha256': '3' * 64, 'executorSourceSha256': '4' * 64,
                'qualificationProfileSha256': contract._scenario_digest(profile)}
        return plan, {'runInputPins': pins, 'qualificationProfile': profile}

    def test_timed_profile_fingerprint_is_verifiable_and_reaches_dispatch(self):
        plan, proof = self.profile_dispatch_inputs()
        pins = contract.timed_dispatch_pins(plan, proof)
        fields = [*contract._DISPATCH_FIELDS, 'qualificationProfileSha256']
        evidence = {**pins, 'verifiedFields': fields}
        review = {'checks': [{'name': 'dispatch-inputs', 'evidence': evidence}]}
        self.assertTrue(contract.dispatch_matches(review, pins))
        review['checks'][0]['evidence'] = {**evidence, 'verifiedFields': fields[:-1]}
        self.assertFalse(contract.dispatch_matches(review, pins))
        legacy_pins = {field: value for field, value in pins.items() if field != 'qualificationProfileSha256'}
        self.assertEqual(legacy_pins, contract.timed_dispatch_pins(plan, {'runInputPins': legacy_pins}))

    def test_timed_fingerprint_does_not_approve_rehashed_profile_order_drift(self):
        plan, proof = self.profile_dispatch_inputs()
        profile = proof['qualificationProfile']
        profile['sourceHashes']['plugins.txt'] = '5' * 64
        proof['runInputPins']['qualificationProfileSha256'] = contract._scenario_digest(profile)
        with self.assertRaisesRegex(ValueError, 'differ from the original order pins'):
            contract.timed_dispatch_pins(plan, proof)

    def test_timed_fingerprint_rejects_tampered_or_foreign_receipt(self):
        plan, proof = self.profile_dispatch_inputs()
        profile = proof['qualificationProfile']
        profile['moduleSha256']['devbench.dll'] = '5' * 64
        with self.assertRaisesRegex(ValueError, 'fingerprint differs'):
            contract.timed_dispatch_pins(plan, proof)
        profile['sourcePath'] = str(self.root / 'other-profile')
        proof['runInputPins']['qualificationProfileSha256'] = contract._scenario_digest(profile)
        with self.assertRaisesRegex(ValueError, 'different source profile'):
            contract.timed_dispatch_pins(plan, proof)

    def test_vr_checks_include_imperative_and_post_steps(self):
        steps = [{'name': 'Read the loaded player', 'assert': [{'path': 'loaded', 'equals': True}]}]
        scenario = {'kind': 'vr-mobility-probe', 'steps': [], 'postSteps': steps}
        self.assertEqual(contract.effective_steps(scenario), steps)
        testing = contract.testing_for({'game_edition': 'vr'}, scenario)
        names = {row['name'] for row in testing['checks']}
        self.assertEqual(names, {
            'tracked left hand moves', 'tracked right hand moves', 'controller forward movement',
            'vanilla physical inventory pickup', 'controller grip causes HIGGS grab',
            'owned reference remains held with button down', 'controller release causes HIGGS drop',
            'released reference remains in the loaded world', 'Read the loaded player',
        })


if __name__ == '__main__':
    unittest.main()
