"""Original readback requests prove their DevBench endpoint when the producer records it."""

import json

from skyrim_autotest import runner, save_archive
import test_save_archive


def endpoint_rows(readback):
    admission = readback['admission']
    return {
        'registry response': admission['registryLine'],
        'provider probe': admission['probeLines'][test_save_archive.PROVIDER],
        'admission before guard': admission['guards'][0],
        'admission after guard': admission['guards'][1],
        **{f'readback {i} {kind}': line
           for i, attempt in enumerate(readback['attempts'], start=1)
           for kind, line in zip(('response', 'before guard', 'after guard'),
                                 [attempt['responseLine'], *attempt['guards']], strict=True)},
    }


class ReadbackEndpointTests(test_save_archive.ArchiveTestCase):
    with_readback = True
    version_field = 'inspectDependencyEndpointEvidenceVersion'
    module_version_field = 'inspectDependencyModuleEvidenceVersion'

    def verify(self):
        return save_archive.verify(self.directory, 'steps', 2, 4)

    def remove_producer_marker(self, field, marker):
        state_path = self.directory / 'state.json'
        state = json.loads(state_path.read_bytes())
        del state[field]
        producer = self.directory / 'executor-source' / 'inspect_dependencies.py'
        source = producer.read_bytes().splitlines(keepends=True)
        self.assertTrue(any(line.strip() == marker for line in source))
        producer.write_bytes(b''.join(line for line in source if line.strip() != marker))
        state['executorHashes'][producer.name] = runner.sha(producer)
        runner.atomic_json(state_path, state)

    def make_module_legacy(self):
        self.remove_producer_marker(self.module_version_field, b'INSPECT_MODULE_EVIDENCE = 1')

        def remove_samples(rows):
            for row in rows:
                if row['kind'] == 'inspect-dependency-observed':
                    del row['modulesBefore']
                    del row['modulesAfter']

        self.mutate_journal(remove_samples)

    def test_original_admission_and_poll_attempts_name_the_proven_port(self):
        proof = self.verify()
        self.assertEqual(proof['status'], 'verified', proof)
        port = proof['load']['afterWorld']['port']
        self.assertEqual(proof['readback']['devbenchEndpoint'], {'status': 'verified', 'port': port})
        rows = [json.loads(line) for line in self.journal.read_bytes().splitlines()]
        for name, line in endpoint_rows(proof['readback']).items():
            with self.subTest(record=name):
                self.assertEqual(rows[line - 1]['port'], port)

    def test_each_required_port_rejects_substitution_or_omission(self):
        original = self.journal.read_bytes()
        proof = self.verify()
        self.assertEqual(proof['status'], 'verified', proof)
        for name, line in endpoint_rows(proof['readback']).items():
            for missing in (False, True):
                with self.subTest(record=name, missing=missing):
                    self.journal.write_bytes(original)

                    def change(rows):
                        row = rows[line - 1]
                        if missing:
                            del row['port']
                        else:
                            row['port'] += 1

                    self.mutate_journal(change)
                    refused = self.verify()
                    self.assertEqual(refused['status'], 'unverified', refused)
                    self.assertIn('original owned DevBench port', refused['reason'])

    def test_endpoint_aware_producer_refuses_missing_state_marker(self):
        state_path = self.directory / 'state.json'
        state = json.loads(state_path.read_bytes())
        del state[self.version_field]
        runner.atomic_json(state_path, state)
        refused = self.verify()
        self.assertEqual(refused['status'], 'unverified', refused)
        self.assertIn('Archived evidence version differs from its producer', refused['reason'])
        self.assertNotIn('readback', refused)

    def test_original_readback_attempts_prove_the_admitted_module_images(self):
        current = self.verify()
        self.assertEqual(current['status'], 'verified', current)
        readback = current['readback']
        images = readback['admission']['modules']
        self.assertEqual(readback['moduleContinuity']['status'], 'verified')
        self.assertEqual(readback['moduleContinuity']['moduleNames'], sorted(images))
        rows = [json.loads(line) for line in self.journal.read_bytes().splitlines()]
        for attempt in readback['attempts']:
            observed = rows[attempt['line'] - 1]
            self.assertEqual(observed['modulesBefore'], images)
            self.assertEqual(observed['modulesAfter'], images)

    def test_each_attempt_requires_both_module_samples_with_exact_image_evidence(self):
        original = self.journal.read_bytes()
        proof = self.verify()
        self.assertEqual(proof['status'], 'verified', proof)
        for attempt in proof['readback']['attempts']:
            for key in ('modulesBefore', 'modulesAfter'):
                for tamper in ('missing', 'changed identity', 'extra module'):
                    with self.subTest(line=attempt['line'], sample=key, tamper=tamper):
                        self.journal.write_bytes(original)

                        def change(rows):
                            row = rows[attempt['line'] - 1]
                            if tamper == 'missing':
                                del row[key]
                            elif tamper == 'changed identity':
                                image = row[key]['devbench.dll']
                                inode = image['fileIdentity']['inode']
                                image['fileIdentity']['inode'] = str(int(inode) + 1)
                            else:
                                row[key]['extra.dll'] = row[key]['devbench.dll']

                        self.mutate_journal(change)
                        refused = self.verify()
                        self.assertEqual(refused['status'], 'unverified', refused)
                        self.assertIn(f'{key} does not match its admitted module image set', refused['reason'])

    def test_module_aware_producer_refuses_missing_state_marker(self):
        state_path = self.directory / 'state.json'
        state = json.loads(state_path.read_bytes())
        del state[self.module_version_field]
        runner.atomic_json(state_path, state)
        refused = self.verify()
        self.assertEqual(refused['status'], 'unverified', refused)
        self.assertIn('Archived evidence version differs from its producer', refused['reason'])

    def test_endpoint_only_archive_does_not_infer_module_continuity(self):
        current = self.verify()
        self.assertEqual(current['status'], 'verified', current)
        self.make_module_legacy()
        legacy = self.verify()
        self.assertEqual(legacy['status'], 'verified', legacy)
        self.assertEqual(legacy['readback']['devbenchEndpoint'], current['readback']['devbenchEndpoint'])
        self.assertEqual(legacy['readback']['moduleContinuity'], {'status': 'legacy-unrecorded'})

        def add_unversioned_sample(rows):
            line = legacy['readback']['attempts'][0]['line']
            rows[line - 1]['modulesBefore'] = current['readback']['admission']['modules']

        self.mutate_journal(add_unversioned_sample)
        refused = self.verify()
        self.assertEqual(refused['status'], 'unverified', refused)
        self.assertIn('lack a matching archived evidence version', refused['reason'])

    def test_legacy_archive_retains_proof_without_claiming_a_wire_port(self):
        current = self.verify()
        self.assertEqual(current['status'], 'verified', current)
        self.make_module_legacy()
        self.remove_producer_marker(self.version_field, b'INSPECT_ENDPOINT_EVIDENCE = 1')
        records = endpoint_rows(current['readback'])

        def remove_wire_fields(rows):
            for line in records.values():
                if rows[line - 1]['kind'] == 'tool':
                    del rows[line - 1]['port']

        self.mutate_journal(remove_wire_fields)
        legacy = self.verify()
        self.assertEqual(legacy['status'], 'verified', legacy)
        self.assertEqual(legacy['readback']['devbenchEndpoint'], {'status': 'legacy-unrecorded'})
        self.assertEqual(legacy['readback']['moduleContinuity'], {'status': 'legacy-unrecorded'})

        def insert_conflicting_field(rows):
            rows[records['readback 1 response'] - 1]['port'] = current['load']['afterWorld']['port'] + 1

        self.mutate_journal(insert_conflicting_field)
        refused = self.verify()
        self.assertEqual(refused['status'], 'unverified', refused)
        self.assertIn('original owned DevBench port', refused['reason'])

    def test_replacement_process_readback_uses_its_distinct_port(self):
        directory = self.directory / 'se-restart'
        test_save_archive.create_restart_archive(directory, 'se')
        proof = save_archive.verify(directory, 'steps', 5, 6)
        self.assertEqual(proof['status'], 'verified', proof)
        target = proof['load']['afterWorld']['port']
        self.assertNotEqual(proof['load']['beforeWorld']['port'], target)
        self.assertEqual(proof['readback']['devbenchEndpoint'], {'status': 'verified', 'port': target})
        self.assertEqual(proof['readback']['moduleContinuity']['status'], 'verified')
