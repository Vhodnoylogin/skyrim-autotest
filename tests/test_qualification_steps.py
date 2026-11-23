"""Qualification validation against original-format receipts and tool journal rows."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
import unittest

from skyrim_autotest import qualification_example as example, qualification_steps, runner
from skyrim_autotest.restart_budget import digest, step_identity
from skyrim_autotest.scenario_evidence import StepReceipt
from test_inventory_movie import CELL, DIGEST, observed
from test_qualification_inputs import example_input


RUN = 'offline-qualification'
SCENARIO_SHA = 'a' * 64
PLATFORM = {'name': 'Verify the world', 'tool': 'platform', 'args': {'operation': 'state.read'},
            'assert': [{'path': 'world.ready', 'equals': True}]}
EXTENSION = {'name': 'Read the independent provider', 'tool': 'test-extension',
             'args': {'extension': 'example.owned-snapshot', 'version': '1.0.0',
                      'operation': 'player', 'request': {}},
             'assert': [{'path': 'result.player.loaded3D', 'equals': True}]}
READY = {'world': {'ready': True}}


class EvidenceSession:
    log = runner.Session.log

    def __init__(self, directory):
        self.dir = directory
        self.state = {'id': RUN}
        self.lock = RLock()


class QualificationStepTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.session = EvidenceSession(self.directory)

    def example_archive(self, edition, *, bad_sample=None, bad_admission=False):
        section = 'steps' if edition == 'se' else 'postSteps'
        transition = 'initialWorldTransition' if edition == 'se' else 'probeFixtureTransition'
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', section: [EXTENSION, EXTENSION]}
        if edition == 'vr':
            scenario['kind'] = 'vr-mobility-probe'
        game = {'pid': 125, 'birth': 987654321, 'path': f'C:/fixture/Skyrim{edition.upper()}.exe'}
        image = {'path': 'C:/archived/AutotestExampleObserver.dll', 'sha256': '7' * 64,
                 'basis': 'unique loaded module path and stable disk image',
                 'fileIdentity': {'device': '1', 'inode': '5', 'size': '8192', 'mtimeNs': '1000'}}
        plan, pins = example_input(edition, scenario, image['sha256'])
        record = plan[f'{section}:0']
        manifest = {'abiVersion': 1, 'id': example.IDENTITY['extension'], 'version': example.VERSION,
                    'editions': [edition], 'exports': {'player': record['export']}}
        manifest_dir = self.directory / 'test-extensions'
        manifest_dir.mkdir()
        artifact = manifest_dir / (record['manifestSha256'] + '.json')
        artifact.write_bytes(json.dumps(manifest, indent=2).encode('utf-8') + b'\n')
        first_world = 1 if edition == 'se' else 2
        state = {'configuration': {'test_extensions': pins}, 'testExtensionPlan': plan,
                 'testExtensionPlanSha256': digest(plan), transition: {
                     'afterGame': game, 'worldGeneration': first_world}}
        modules = {'edition': edition, 'game': game, 'images': {example.DLL.casefold(): image}}
        saves = {'ownedCheckpoint': {'game': {'pid': game['pid'], 'birth': game['birth']},
                                     'beforeGeneration': first_world, 'afterGeneration': first_world + 1}}
        for index, step in enumerate(scenario[section]):
            generation, epoch, sequence = first_world + index, index + 1, index + 1
            nonce, clock = str(index + 1) * 32, (index + 1) * 1000
            if index and bad_sample == 'old world':
                generation -= 1
            if index and bad_sample == 'old epoch':
                epoch -= 1
            if index and bad_sample == 'sequence replay':
                sequence -= 1
            event_process = {'identityAvailable': True, 'pid': game['pid'], 'createdFileTime100ns': game['birth']}
            schema = record['export']['inputSchema']
            envelope = {'schemaVersion': 2, 'contract': 'owned-snapshot-v2', 'provider': example.PROVIDER,
                        'providerVersion': example.VERSION, 'ok': True, 'readOnly': True,
                        'process': event_process, 'lifecycleEpoch': epoch}
            admitted = {'module': image, 'session': f'{game["pid"]}:{game["birth"]}', 'epoch': epoch,
                        'inputSchemaSha256': digest(schema)}
            admission = {'game': game, 'worldGeneration': generation, 'bindings': {},
                         'observations': {example.PROVIDER: admitted}, 'planSha256': digest(plan)}
            receipt = StepReceipt(self.session, step_identity(section, index, step), step)
            cursor = {'game': game, 'session': admitted['session'], 'worldGeneration': generation,
                      'sequence': sequence, 'epoch': epoch, 'clock': clock, 'clockId': 'steady_clock'}
            evidence = {'runId': RUN, 'scenarioSha256': SCENARIO_SHA, 'manifestSha256': record['manifestSha256'],
                        'gameEdition': edition, 'game': game, 'worldGeneration': generation, 'step': receipt.identity,
                        'provider': {'identifier': example.PROVIDER, 'version': example.VERSION, 'module': image,
                                     'inputSchemaSha256': digest(schema), 'sample': cursor}}
            if index and bad_sample == 'wrong provider image':
                evidence['provider']['module'] = {**image, 'sha256': '8' * 64}
            native = {**envelope, 'available': True,
                      'sample': {'requestNonce': nonce, 'sequence': sequence, 'lifecycleEpoch': epoch,
                                 'producerMonotonicNs': clock, 'clock': 'steady_clock', 'phase': 'skse_main_thread_task'},
                      'player': {'formId': '0x00000014', 'loaded3D': True, 'position': [1, 2, 3]},
                      'units': 'skyrim_engine_units'}
            with receipt:
                receipt.attempt = 1
                self.session.log('tool', tool='inspect', args={'kind': 'extensions'},
                                 result={'extensions': [] if index and bad_admission else [
                                     {'kind': example.PROVIDER, 'descriptor': {'readOnly': True, 'inputSchema': schema}}]})
                self.session.log('tool', tool='inspect', args={'kind': example.PROVIDER, 'action': 'capabilities'},
                                 result={**envelope, 'actions': ['snapshot']})
                self.session.log('test-extension-admitted', **admission)
                self.session.log('tool', tool='inspect', args={'kind': example.PROVIDER, 'action': 'snapshot',
                                                              'requestNonce': nonce, 'timeoutMs': 3000}, result=native)
                self.session.log('test-extension-returned', extension=example.IDENTITY, evidence=evidence)
                reply = {'extension': example.IDENTITY, 'evidence': evidence, 'result': native}
                receipt.received(reply)
                receipt.complete(reply, asserted=True)
        return scenario, {'qualification_state': state, 'modules': modules, 'saves': saves}, artifact

    def platform(self, index=0, section='steps', step=PLATFORM, attempts=(READY,), *, duplicate_row=False):
        receipt = StepReceipt(self.session, step_identity(section, index, step), step)
        with receipt:
            self.session.log('phase', name='scenario: ' + step['name'])
            for attempt, result in enumerate(attempts, start=1):
                receipt.attempt = attempt
                self.session.log('tool', tool='platform', args=step['args'], result=result)
                receipt.received(result)
            if duplicate_row:
                self.session.log('tool', tool='platform', args=step['args'], result=attempts[-1])
            receipt.complete(attempts[-1], asserted=True)
        return self.directory / (receipt.name + '.receipt.json')

    def extension(self, index=0, section='steps', *, nonce='b' * 32, raw_changes=None):
        receipt = StepReceipt(self.session, step_identity(section, index, EXTENSION), EXTENSION)
        identity = {'extension': 'example.owned-snapshot', 'version': '1.0.0',
                    'operation': 'player', 'abiVersion': 1}
        provider = 'autotest_example_player'
        evidence = {'runId': RUN, 'scenarioSha256': SCENARIO_SHA, 'manifestSha256': 'c' * 64,
                    'step': receipt.identity, 'provider': {'identifier': provider}}
        native = {'ok': True, 'available': True, 'sample': {'requestNonce': nonce},
                  'player': {'loaded3D': True}, 'units': 'skyrim_engine_units'}
        with receipt:
            self.session.log('phase', name='scenario: ' + EXTENSION['name'])
            receipt.attempt = 1
            self.session.log('test-extension-intent', extension=identity, evidence=evidence)
            self.session.log('tool', tool='inspect',
                             args={'kind': provider, 'action': 'snapshot', 'requestNonce': nonce, 'timeoutMs': 3000},
                             result=native)
            self.session.log('test-extension-returned', extension=identity, evidence=evidence)
            reply = {'result': dict(native, **(raw_changes or {})), 'extension': identity, 'evidence': evidence}
            receipt.received(reply)
            receipt.complete(reply, asserted=True)
        return self.directory / (receipt.name + '.receipt.json')

    def verify(self, steps=(PLATFORM,), *, vr=False, scenario_sha256=SCENARIO_SHA):
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke',
                    'postSteps' if vr else 'steps': list(steps)}
        if vr:
            scenario['kind'] = 'vr-mobility-probe'
        return qualification_steps.verify(self.directory, scenario, RUN, scenario_sha256=scenario_sha256)

    def test_inventory_qualification_checks_every_bound_original_sample(self):
        action = 'inventory-consume-selected'
        step = {'name': 'Use selected apple', 'tool': 'platform',
                'args': {'operation': 'input.perform', 'request': {'domain': 'se-gameplay', 'action': action,
                         'actionId': 'use-apple', 'itemFormId': '0x00064B2E', 'skyUi': True}},
                'assert': [{'path': 'gameplay.completed', 'equals': True}]}
        before, middle, after = (observed(sample_id, True) for sample_id in (101, 102, 103))
        result = {'gameplay': {'completed': True, 'action': action},
                  'beforeObservation': before, 'afterObservation': after}
        with StepReceipt(self.session, step_identity('steps', 0, step), step) as receipt:
            receipt.attempt = 1
            for sample in (before, middle, after):
                self.session.log('tool', tool='inventory_menu', args={'assetIdentity': True},
                                 result=sample['providerObservation'])
            self.session.log('tool', tool='platform', args=step['args'], result=result)
            receipt.received(result)
            receipt.complete(result, asserted=True)
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [step]}

        def qualify():
            return qualification_steps.verify(self.directory, scenario, RUN,
                                              inventory_movie={'sha256': DIGEST, 'sampleId': 100})

        proof = qualify()['steps'][0]['inventoryWindow']
        self.assertEqual((proof['sampleCount'], proof['firstSampleId'], proof['lastSampleId']), (3, 101, 103))
        self.assertEqual(proof['worldCellFormId'], CELL)
        self.assertEqual((proof['firstLine'], proof['lastLine']), (1, 3))
        self.assertTrue(proof['openAndUiPausedAtAllSamples'])
        self.assertFalse(proof['continuousPauseProven'])
        mutations = (
            (1, {**rows[1], 'result': observed(102, False)['providerObservation']}, 'line 2:.*menu closed'),
            (1, {**rows[1], 'result': {**rows[1]['result'], 'worldPaused': False}}, 'line 2:.*pause inactive'),
            (1, {**rows[1], 'result': {**rows[1]['result'], 'worldCellFormId': '0x00000ABC'}}, 'line 2:.*cell changed'),
            (1, {**rows[1], 'kind': 'tool-error'}, 'failed or misplaced'),
            (1, {**rows[1], 'result': before['providerObservation']}, 'sample IDs are not increasing'),
            (1, {**rows[1], 'result': {**rows[1]['result'], 'sampleId': 100}}, 'sample IDs are not increasing'),
            (0, {**rows[0], 'result': {**before['providerObservation'], 'differentPayload': True}},
             'differs from a retained action sample'),
        )
        for index, replacement, message in mutations:
            modified = list(rows)
            modified[index] = replacement
            journal.write_text(''.join(json.dumps(row) + '\n' for row in modified), encoding='utf-8')
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                qualify()

    def test_pass_and_hash_exact_ordered_receipts_and_journal(self):
        first, second = self.platform(), self.extension(1)
        self.session.log('restored', files=3)
        proof = self.verify((PLATFORM, EXTENSION))
        self.assertEqual((proof['section'], proof['count']), ('steps', 2))
        self.assertEqual(proof['journal']['sha256'], runner.sha(self.directory / 'steps.jsonl'))
        for index, path in enumerate((first, second)):
            row = proof['steps'][index]
            self.assertEqual(row['receipt'], {'file': path.name, 'sha256': runner.sha(path)})
            self.assertEqual(row['response']['sha256'], runner.sha(self.directory / f'step-{index:03d}.json'))
            self.assertEqual(row['assertionCount'], 1)
        self.assertLess(proof['steps'][1]['journal']['providerLine'], proof['steps'][1]['journal']['returnedLine'])
        json.dumps(proof, allow_nan=False)

    def test_full_qualification_joins_both_native_abi_samples_to_the_owned_world(self):
        root = self.directory
        for edition, epochs in (('se', [1, 2]), ('vr', [2, 3])):
            with self.subTest(edition=edition):
                self.directory = root / edition
                self.directory.mkdir()
                self.session = EvidenceSession(self.directory)
                scenario, options, manifest = self.example_archive(edition)
                proof = qualification_steps.verify(self.directory, scenario, RUN, scenario_sha256=SCENARIO_SHA,
                                                   **options)
                samples = [step['extension'] for step in proof['steps']]
                self.assertEqual([step['worldGeneration'] for step in samples], epochs)
                self.assertEqual({step['manifestSha256'] for step in samples}, {runner.sha(manifest)})
                manifest.write_bytes(b'{}')
                with self.assertRaisesRegex(ValueError, 'archived manifest differs'):
                    qualification_steps.verify(self.directory, scenario, RUN, **options)

    def test_full_qualification_refuses_internally_matching_but_stale_or_foreign_evidence(self):
        cases = [
            ({'bad_sample': 'old world'}, 'admission differs'),
            ({'bad_sample': 'old epoch'}, 'replay or unexpected native world transition'),
            ({'bad_sample': 'sequence replay'}, 'replay or unexpected native world transition'),
            ({'bad_sample': 'wrong provider image'}, 'typed player sample and matching cursor'),
            ({'bad_admission': True}, 'registration is missing'),
        ]
        root = self.directory
        for index, (changes, message) in enumerate(cases):
            with self.subTest(changes=changes):
                self.directory = root / str(index)
                self.directory.mkdir()
                self.session = EvidenceSession(self.directory)
                scenario, options, _ = self.example_archive('se', **changes)
                with self.assertRaisesRegex(ValueError, message):
                    qualification_steps.verify(self.directory, scenario, RUN, **options)

    def test_vr_accepts_only_post_steps_and_can_use_the_original_fallback_filename(self):
        runner.atomic_json(self.directory / 'step-000.json', {'retained': 'historical filename'})
        receipt = self.platform(section='postSteps')
        proof = self.verify(vr=True)
        self.assertEqual(proof['section'], 'postSteps')
        self.assertEqual(proof['steps'][0]['response']['file'],
                         receipt.name.removesuffix('.receipt.json') + '.response.json')
        with self.assertRaisesRegex(ValueError, 'unexpected qualification receipt slot'):
            self.verify()

    def test_vr_rejects_no_declarative_work(self):
        with self.assertRaisesRegex(ValueError, 'needs declarative'):
            self.verify((), vr=True)

    def test_duplicate_or_failed_step_receipt_is_refused(self):
        path = self.platform()
        original = runner.read_json(path)
        for changes in ({'status': 'started'}, {'status': 'failed'}, {'status': 'interrupted'},
                        {'requestAttempts': 2}, {'requestAttempts': True}, {'runId': 'other-process'},
                        {'stepSha256': '1' * 64}, {'finishedMonotonicNs': 0}):
            with self.subTest(changes=changes):
                runner.atomic_json(path, dict(original, **changes))
                with self.assertRaises(ValueError):
                    self.verify()
        runner.atomic_json(path, original)
        self.platform()
        with self.assertRaisesRegex(ValueError, 'Duplicate or unexpected qualification receipt'):
            self.verify()

    def test_foreign_response_name_or_stale_byte_hash_is_refused(self):
        path = self.platform()
        original = runner.read_json(path)
        for name in ('../step-000.json', 'step-001.json', 'C:\\outside.json'):
            with self.subTest(name=name):
                invalid = dict(original, response=dict(original['response'], file=name))
                runner.atomic_json(path, invalid)
                with self.assertRaisesRegex(ValueError, 'own flat response'):
                    self.verify()
        runner.atomic_json(path, original)
        raw_path = self.directory / original['response']['file']
        runner.atomic_json(raw_path, {'world': {'ready': False}})
        with self.assertRaisesRegex(ValueError, 'byte hash differs'):
            self.verify()
        original['response']['sha256'] = runner.sha(raw_path)
        runner.atomic_json(path, original)
        with self.assertRaisesRegex(ValueError, 'assertion_failed'):
            self.verify()

    def test_passing_artifact_with_new_hash_must_match_original_outer_tool_row(self):
        receipt = self.platform()
        edited = runner.read_json(receipt)
        response = self.directory / edited['response']['file']
        runner.atomic_json(response, dict(READY, forged=True))
        edited['response']['sha256'] = runner.sha(response)
        runner.atomic_json(receipt, edited)
        with self.assertRaisesRegex(ValueError, 'journal tool response does not match'):
            self.verify()

    def test_duplicate_outer_response_is_not_counted_twice(self):
        self.platform(duplicate_row=True)
        with self.assertRaisesRegex(ValueError, 'Duplicate.*journal response'):
            self.verify()

    def test_journal_cannot_reference_a_foreign_receipt_identity(self):
        self.platform()
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        rows[-1]['scenarioStep']['receiptId'] = 'e' * 32
        journal.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'unknown receipt'):
            self.verify()

    def test_extension_native_payload_and_root_scenario_hash_are_both_required(self):
        self.extension(raw_changes={'units': 'incorrect'})
        with self.assertRaisesRegex(ValueError, 'does not bind.*run and scenario'):
            self.verify((EXTENSION,), scenario_sha256='d' * 64)
        with self.assertRaisesRegex(ValueError, 'extension journal does not match'):
            self.verify((EXTENSION,))

    def test_extension_nonce_cannot_be_reused_across_two_receipts(self):
        self.extension()
        self.extension(1)
        with self.assertRaisesRegex(ValueError, 'reuses a nonce'):
            self.verify((EXTENSION, EXTENSION))

    def test_polling_attempts_must_be_ordered_and_reach_assertions_once(self):
        step = dict(deepcopy(PLATFORM), poll=True)
        self.platform(step=step, attempts=({'world': {'ready': False}}, READY))
        self.assertEqual(self.verify((step,))['steps'][0]['requestAttempts'], 2)
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        rows[1]['result'] = READY
        journal.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'declared attempt outcome'):
            self.verify((step,))

    def test_missing_receipt_or_partial_journal_cannot_pass(self):
        receipt = self.platform()
        journal = self.directory / 'steps.jsonl'
        with journal.open('ab') as stream:
            stream.write(b'{"kind":"partial"')
        with self.assertRaisesRegex(ValueError, 'partial final line'):
            self.verify()
        receipt.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing qualification step'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
