"""The release decision joins independently checked packets and one bundle."""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import qualify_release as release
from skyrim_autotest import run_inputs
from skyrim_autotest.qualification_inputs import profile_input_sha256
from skyrim_autotest.runner import DRIVER_ZIP_HASH


CATALOGUE = '1' * 64
MANIFEST = '2' * 64


class ReleaseQualificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bundle = {'manifestSha256': MANIFEST, 'executorSourceSha256': CATALOGUE,
                       'version': '0.4.0.dev0', 'artifacts': []}
        self.paths, self.raw_packets, self.reviews = {}, {}, {}
        for number, edition in enumerate(('se', 'vr'), 3):
            run = self.root / f'20261124-12000{number}-abcde{number}'
            run.mkdir()
            self.paths[edition] = self.root / f'{edition}.json', str(number) * 64
            attempt = f'qualification-{edition}'
            module_hashes = {'devbench.dll': '5' * 64}
            hashes = {'modlist.txt': '6' * 64, 'plugins.txt': '7' * 64, 'loadorder.txt': '8' * 64}
            source = self.root / f'{edition}-profile'
            profile = {'edition': edition, 'profile': edition, 'sourcePath': str(source),
                       'sourceHashes': hashes, 'moduleSha256': module_hashes}
            state = {'order': {'id': attempt}, 'preflight': {'profile': edition},
                     'inputBackend': 'driver' if edition == 'vr' else 'devbench',
                     'driverBackend': 'file' if edition == 'vr' else 'none',
                     'profileOrderInputs': {'sourceProfile': str(source), 'files': hashes}}
            driver = {'stockDriverArchiveSha256': DRIVER_ZIP_HASH} if edition == 'vr' else {}
            if driver:
                state['qualificationDriverArchiveSha256'] = DRIVER_ZIP_HASH
            (run / 'state.json').write_text(json.dumps(state), encoding='utf-8')
            pins = {'schemaVersion': 1, 'configurationSha256': '9' * 64, 'scenarioPlanSha256': 'a' * 64,
                    'scenarioBytesSha256': 'b' * 64, 'executorSourceSha256': CATALOGUE,
                    run_inputs.PROFILE_FIELD: profile_input_sha256(profile)}
            timed = {'manifestSha256': 'c' * 64, 'dllSha256': 'd' * 64, 'scriptSha256': 'e' * 64}
            evidence = {'executor-build': {'catalogueSha256': CATALOGUE},
                        'dispatch-inputs': run_inputs.recorded(pins, pins),
                        'run-lifecycle': {'game': {'pid': 17, 'birth': number}},
                        'owned-launch': driver,
                        'loaded-modules': {'modules': module_hashes}, 'native-timed-example': {'artifactPins': timed}}
            review = {'edition': edition, 'runId': run.name, 'variant': 'native-timed-example',
                      'qualification': 'verified', 'scenarioSha256': pins['scenarioBytesSha256'],
                      'checks': [{'name': name, 'status': 'verified', 'evidence': evidence.get(name, {})}
                                 for name in sorted(release._REQUIRED[edition])]}
            self.reviews[edition] = review
            self.raw_packets[edition] = {
                'runDirectory': run, 'recordedReview': deepcopy(review), 'inputProof': {
                    'runInputPins': pins, 'qualificationProfile': profile,
                    'qualificationInputs': {'timedExample': timed, **driver}},
                'packetSha256': self.paths[edition][1], 'attemptId': attempt, 'packetId': edition, 'runArchiveFiles': 1}

    def qualify(self, packets=('se', 'vr'), *, bundle=None):
        def read(path, sha):
            return deepcopy(self.raw_packets[path.stem])

        with (patch.object(release, 'verify_bundle', return_value=self.bundle if bundle is None else bundle),
              patch.object(release, 'read_packet', side_effect=read),
              patch.object(release.qualification_run, 'verify', side_effect=lambda _, edition: self.reviews[edition])):
            return release.qualify(self.root, MANIFEST, {edition: self.paths[edition] for edition in packets})

    def test_requires_both_editions_and_clears_independent_scoped_pair(self):
        result = self.qualify()
        self.assertEqual(result['readiness'], 'qualified')
        self.assertEqual(result['editions']['vr']['runId'], self.reviews['vr']['runId'])
        self.assertEqual(result['editions']['se']['executorSourceSha256'], CATALOGUE)
        partial = self.qualify(('se',))
        self.assertEqual(partial['readiness'], 'not-qualified')
        self.assertEqual(partial['editions']['se']['status'], 'verified')
        self.assertEqual(partial['editions']['vr']['status'], 'missing')
        self.assertNotIn('controlEvidence', partial['editions']['vr'])

    def test_control_scope_keeps_virtual_input_and_unexercised_actions_explicit(self):
        for review in (self.reviews['vr'], self.raw_packets['vr']['recordedReview']):
            check, = [row for row in review['checks'] if row['name'] == 'vr-physical-gameplay']
            check['evidence']['source'] = 'physical_openvr'
        report = self.qualify()
        self.assertEqual(report['readiness'], 'qualified')
        vr = report['editions']['vr']['controlEvidence']
        self.assertEqual(vr['route'], 'virtual-openvr-file')
        self.assertEqual(vr['physicalVrDevices'], 'not-exercised')
        self.assertIn('higgs-grip', vr['playerActions'])
        self.assertEqual(vr['notExercised'], ['inventory-menu', 'equip', 'weapon-draw', 'combat'])
        self.assertFalse(set(vr['notExercised']) & set(vr['playerActions']))
        self.assertEqual(vr['sessionOperations'], ['owned-save', 'owned-load'])
        se = report['editions']['se']['controlEvidence']
        self.assertEqual(se['route'], 'devbench-keyboard-mouse')
        self.assertEqual(se['physicalVrDevices'], 'not-applicable')
        self.assertTrue(set(vr['notExercised']) <= set(se['playerActions']))
        self.assertEqual(set(report['additionalAcceptanceRequired']), {
            'physical-vr-hardware', 'owner-handoff', 'live-text-and-voice', 'original-png', 'polygon-origin-delivery',
        })

    def test_backend_mismatch_cannot_publish_control_evidence(self):
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition):
                path = self.raw_packets[edition]['runDirectory'] / 'state.json'
                original = path.read_bytes()
                state = json.loads(original)
                path.write_text(json.dumps(dict(state, driverBackend='other')), encoding='utf-8')
                try:
                    report = self.qualify()
                finally:
                    path.write_bytes(original)
                self.assertEqual(report['readiness'], 'not-qualified')
                self.assertEqual(report['editions'][edition]['status'], 'unverified')
                self.assertNotIn('controlEvidence', report['editions'][edition])
                other = 'se' if edition == 'vr' else 'vr'
                self.assertEqual(report['editions'][other]['status'], 'verified')

    def test_refuses_different_archive_sources_and_readiness_without_original_receipt(self):
        result = self.qualify(bundle={**self.bundle, 'executorSourceSha256': 'f' * 64})
        self.assertEqual(result['readiness'], 'not-qualified')
        self.assertIn('source differs', result['editions']['se']['reason'])
        self.raw_packets['se']['recordedReview']['qualification'] = 'not-qualified'
        result = self.qualify()
        self.assertEqual(result['readiness'], 'not-qualified')
        self.assertIn('Original Polygon verdict differs', result['editions']['se']['reason'])
        self.assertEqual(result['editions']['vr']['status'], 'verified')

    def test_rejects_dispatch_or_module_or_timed_provider_substitution(self):
        cases = [('runInputPins', {'configurationSha256': 'f' * 64}, 'dispatch inputs differ'),
                 ('qualificationProfile', {'moduleSha256': {'devbench.dll': 'f' * 64}}, 'source profile order differ'),
                 ('qualificationInputs', {'timedExample': {'dllSha256': 'f' * 64}}, 'Papyrus script differs')]
        proof = self.raw_packets['se']['inputProof']
        for key, edit, reason in cases:
            with self.subTest(key=key):
                original = proof[key]
                proof[key] = {**original, **edit}
                self.assertIn(reason, self.qualify()['editions']['se']['reason'])
                proof[key] = original

    def test_rejects_foreign_attempt_and_preserves_native_refusal(self):
        self.raw_packets['se']['attemptId'] = 'wrong-attempt'
        self.assertIn('original Polygon qualification attempt', self.qualify()['editions']['se']['reason'])
        refusal = {'name': 'playable-world', 'status': 'unverified', 'reason': 'No original world evidence'}
        self.reviews['vr'] = {'qualification': 'not-qualified', 'checks': [refusal]}
        result = self.qualify()['editions']['vr']
        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(result['refusedChecks'], [refusal])

    def test_rejects_missing_stock_vr_driver_receipt(self):
        del self.raw_packets['vr']['inputProof']['qualificationInputs']['stockDriverArchiveSha256']
        report = self.qualify()
        self.assertEqual(report['editions']['se']['status'], 'verified')
        self.assertEqual(report['editions']['vr']['status'], 'unverified')
        self.assertIn('stock driver archive differs', report['editions']['vr']['reason'])

    def test_rejects_reuse_of_one_game_identity_across_editions(self):
        for review in (self.reviews['vr'], self.raw_packets['vr']['recordedReview']):
            next(check for check in review['checks'] if check['name'] == 'run-lifecycle')['evidence']['game']['birth'] = 3
        result = self.qualify()
        self.assertEqual(result['readiness'], 'not-qualified')
        self.assertIn('independent Polygon attempts', result['reason'])


if __name__ == '__main__':
    unittest.main()
