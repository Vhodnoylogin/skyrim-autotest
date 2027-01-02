"""Replay standalone series from the normal executor's offline receipts."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
import time
import unittest
from unittest.mock import patch

from skyrim_autotest import inspect_extension, mapped_images, runner, scenarios, snapshot_archive, test_extension
from test_inspect_extension import GAME, IMAGE, mapped_image, owned_capabilities, owned_export, owned_snapshot


class EvidenceSession:
    log = runner.Session.log

    def __init__(self, directory, state, capability, subject_states=None):
        self.dir, self.state, self.capability = directory, state, capability
        self.subject_states = subject_states
        self.lock = RLock()
        self.sequence = 0

    def save(self):
        pass

    def phase(self, name, _seconds):
        self.state['phase'] = name

    def tool(self, name, args, **_kwargs):
        if args.get('kind') == 'extensions':
            export = next(iter(self.state['testExtensionPlan'].values()))['export']
            result = {'extensions': [{'kind': export['provider'], 'descriptor': {
                'readOnly': True, 'inputSchema': export['inputSchema']}}]}
        elif args.get('action') == 'capabilities':
            result = self.capability
        else:
            self.sequence += 1
            result = {**owned_snapshot(self.sequence, self.sequence * 1000), 'schemaVersion': 2,
                      'contract': 'owned-snapshot-v2'}
            result['sample']['requestNonce'] = args['requestNonce']
            if self.subject_states is not None:
                result['subject'].update(self.subject_states[self.sequence - 1])
        port, fenced = runner.devbench_endpoint(self)
        self.log('tool', tool=name, args=args, result=result, **({'port': port} if fenced else {}))
        return result


class SnapshotArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def execute(self, *, witness=False, until=False, required=False, edition='se',
                subject_states=None, subject_poll=True, failure=None):
        export = owned_export()
        export['responseContract'] = 'owned-snapshot-v2'
        export['inputSchema']['properties']['requestNonce'] = {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}
        export['resultTypes'].update({'subject.loadGeneration': 'integer', 'subject.available': 'boolean'})
        if required:
            export['requiredModules'] = [{'basename': 'subject.dll', 'sha256': 'a' * 64}]
        sampling = {'samples': 3 if until else 2, 'intervalSeconds': .2}
        assertion = {'path': 'result.complete', 'equals': True}
        if witness:
            sampling['witness'] = {'identityPaths': ['subject.loadGeneration'],
                                   'requireEvidence': [{'path': 'subject.available', 'equals': True}]}
        if until:
            sampling['until'] = {'assert': [{'path': 'subject.runtime.assignmentCount', 'equals': 0}],
                                 'identityPaths': ['subject.loadGeneration'], 'consecutiveSamples': 2}
            assertion = {'path': 'result.convergence.status', 'equals': 'matched'}
        manifest = self.directory / 'input.json'
        step = {'name': 'Read the sampled fixture', 'tool': 'test-extension', 'timeout': 5,
                'args': {'extension': 'example.series', 'version': '1.0.0', 'operation': 'read',
                         'request': {}, 'sampling': sampling}, 'assert': [assertion]}
        if subject_states is not None:
            export['inputs'].append('targetFormId')
            export['inputSchema']['properties']['targetFormId'] = {'type': 'string'}
            export['resultTypes'].update({'subject.actor': 'string', 'subject.ready': 'boolean',
                                          'subject.condition': 'number[]', 'subject.day': 'number'})
            step['poll'] = subject_poll
            del step['args']['sampling']
            step['args'].update(request={'targetFormId': '0x00000014'},
                                subjectSampling={'samples': len(subject_states), 'intervalSeconds': .2,
                                                 'identityPaths': {'subject.actor': 'targetFormId'}})
            step['assert'] = [{'path': 'result.subject.ready', 'equals': True},
                              {'path': 'result.subject.condition', 'equals': [0, 0]},
                              {'path': 'result.subject.day', 'exists': True}]
        raw = json.dumps({'abiVersion': 1, 'id': 'example.series', 'version': '1.0.0', 'editions': [edition],
                          'exports': {'read': export}}).encode()
        manifest.write_bytes(raw)
        cfg = {'game_edition': edition, 'test_extensions': [{'path': str(manifest), 'sha256': sha256(raw).hexdigest()}]}
        scenarios.validate({'schemaVersion': 1, 'steps': [step]})
        self.section = 'steps' if edition == 'se' else 'postSteps'
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', self.section: [step]}
        if edition == 'vr':
            scenario['kind'] = 'vr-hand-probe'
        scenario_file = self.directory / 'scenario.json'
        runner.atomic_json(scenario_file, scenario)
        executable = 'SkyrimSE.exe' if edition == 'se' else 'SkyrimVR.exe'
        game = {**GAME, 'path': 'C:/Synthetic/' + executable}
        state = {'id': '20261124-115454-59a415', 'scenarioHash': runner.sha(scenario_file), 'scenario': scenario,
                 'configuration': cfg, 'game': game, 'gameEdition': edition, 'ownedWorldGeneration': 1,
                 'owned': [{'role': 'game', 'identity': game}], 'port': 8920, 'testProfile': 'owned',
                 'gameplayBootstrap': {'completed': True}, 'initialWorldTransition': {
                     'completed': True, 'afterGame': game, 'worldGeneration': 1, 'cursor': 10},
                 'checks': []}
        capability = {**owned_capabilities(), 'schemaVersion': 2, 'contract': 'owned-snapshot-v2'}
        session = EvidenceSession(self.directory, state, capability, subject_states)
        test_extension.preserve(session, *test_extension.prepare(cfg, scenario))

        def events(_port, route, *, timeout):
            cursor = int(route.rsplit('=', 1)[1])
            return {'headSeq': cursor, 'events': []}

        def modules(_game, pins, _deadline):
            return {name: mapped_image('C:/Synthetic/' + name, pin, ordinal=index)
                    for index, (name, pin) in enumerate(pins.items(), 1)}

        # Model the fixture's sampling interval without depending on host load.
        # test_inspect_extension separately exercises late samples and missed slots.
        from skyrim_autotest import platform
        now = time.monotonic()

        def advance(_backend, seconds):
            nonlocal now
            now += seconds

        def timestamp():
            nonlocal now
            now += .0001
            return int(now * 1e9)

        with (patch.object(time, 'monotonic', lambda: now), patch.object(time, 'monotonic_ns', timestamp),
              patch.object(platform.Backend, 'pause', advance),
              patch.object(runner.transport, 'request', side_effect=events), patch.object(test_extension.native, 'alive', return_value=True),
              patch('skyrim_autotest.vr_probe.execute'),
              patch.object(inspect_extension, '_module',
                           return_value=mapped_image('C:/Synthetic/ExampleState.dll', IMAGE['sha256'])),
              patch.object(mapped_images, 'collect', side_effect=modules)):
            test_extension.qualify(session, time.monotonic() + 10)
            if failure is None:
                scenarios.execute(session, scenario)
            else:
                with self.assertRaisesRegex((AssertionError, ValueError), failure):
                    scenarios.execute(session, scenario)
        source_root = self.directory / 'executor-source'
        source_root.mkdir()
        catalogue = {}
        platform = 'vr_driver.py' if edition == 'vr' else 'se_motion.py'
        for name in ('runner.py', platform, 'scenarios.py', 'scenario_evidence.py', 'test_extension.py', 'inspect_extension.py',
                     'inspect_series.py'):
            source = Path(scenarios.__file__).with_name(name).read_bytes()
            (source_root / name).write_bytes(source)
            catalogue[name] = sha256(source).hexdigest()
        session.state.update(done=True, executorHashes=catalogue)
        runner.atomic_json(self.directory / 'state.json', session.state)
        return session

    def verify(self):
        return snapshot_archive.verify(self.directory, self.section, 0)

    def journal(self):
        return [json.loads(line) for line in (self.directory / 'steps.jsonl').read_bytes().splitlines()]

    def write_journal(self, rows):
        (self.directory / 'steps.jsonl').write_text(
            ''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')

    def test_fixed_series_replays_exact_native_admission_and_samples(self):
        self.execute()
        proof = self.verify()
        self.assertEqual(proof['status'], 'verified', proof)
        self.assertEqual(proof['count'], 2)
        self.assertEqual(proof['producerSpanNs'], 1000)
        self.assertEqual(proof['maximumProducerGapNs'], 1000)
        self.assertEqual(proof['lifecycle']['status'], 'observed-stream')
        self.assertTrue(all(a < b for a, b in zip(proof['nativeLines'], proof['markerLines'], strict=True)))

    def test_convergence_and_witness_are_reconstructed_from_native_payload(self):
        self.execute(witness=True, until=True, required=True)
        proof = self.verify()
        self.assertEqual(proof['status'], 'verified', proof)
        self.assertEqual(proof['convergence']['matchedAtSample'], 2)
        self.assertEqual(proof['witness']['identity'], {'subject.loadGeneration': 1})
        rows = self.journal()
        sample = next(row for row in rows if row['kind'] == 'test-extension-series-sample')
        sample['witness']['identity']['subject.loadGeneration'] = 2
        self.write_journal(rows)
        self.assertIn('witness identity or conditions', self.verify()['reason'])

    def test_compiled_subject_poll_has_one_receipt_and_replays_original_predicates(self):
        observed = {'actor': '0x00000014', 'ready': True, 'condition': [0.0, 0.0], 'day': .25}
        session = self.execute(subject_states=[{**observed, 'ready': False}, observed])
        proof = self.verify()
        self.assertEqual(proof['status'], 'verified', proof)
        self.assertEqual(proof['count'], 2)
        self.assertEqual(proof['convergence']['matchedAtSample'], 2)
        self.assertEqual(proof['witness']['identity'], {'subject.actor': observed['actor']})
        self.assertEqual(proof['evidence']['requestAttempts'], 1)
        self.assertEqual(session.state['checks'][0]['result'], 'passed')
        rows = self.journal()
        accepted = [row for row in rows if row.get('args', {}).get('action') == 'snapshot'][-1]
        accepted['result']['subject']['ready'] = False
        self.write_journal(rows)
        self.assertIn('convergence comparison differs', self.verify()['reason'])

    def test_compiled_subject_poll_records_exhaustion_without_a_second_attempt(self):
        observed = {'actor': '0x00000014', 'ready': False, 'condition': [0, 0], 'day': .25}
        session = self.execute(subject_states=[observed, observed], failure='Assertion failed')
        receipt, = self.directory.glob('*.receipt.json')
        payload = json.loads(receipt.read_bytes())
        self.assertEqual(payload['requestAttempts'], 1)
        self.assertEqual(payload['lastReply']['result']['result']['convergence']['status'], 'exhausted')
        self.assertEqual(session.state['scenarioStepFailure']['kind'], 'assertion_failed')

    def test_compiled_subject_mapping_keeps_nonpolling_read_single_shot(self):
        observed = {'actor': '0x00000014', 'ready': True, 'condition': [0, 0], 'day': .25}
        session = self.execute(subject_states=[observed, observed], subject_poll=False)
        self.assertEqual(session.sequence, 1)
        self.assertEqual(session.state['checks'][0]['observation']['result']['subject']['day'], .25)

    def test_compiled_subject_poll_rejects_wrong_actor_without_losing_prior_sample(self):
        observed = {'actor': '0x00000014', 'ready': False, 'condition': [0, 0], 'day': .25}
        foreign = {**observed, 'actor': '0x00000015', 'ready': True}
        session = self.execute(subject_states=[observed, foreign, observed], failure='subject.actor')
        attempt = session.state['testExtensionAttempts']['steps:0']
        partial = json.loads((self.directory / attempt['seriesArtifact']).read_bytes())
        self.assertEqual(partial['result']['convergence']['status'], 'unavailable')
        self.assertEqual(partial['result']['count'], 1)
        self.assertEqual(partial['failure']['assertionPath'], 'subject.actor')
        self.assertEqual(session.sequence, 2)

    def test_vr_poststeps_retain_the_owned_process_and_exact_section(self):
        self.execute(witness=True, edition='vr')
        proof = self.verify()
        self.assertEqual(proof['status'], 'verified', proof)
        self.assertEqual(proof['section'], 'postSteps')
        self.assertEqual(proof['world']['game']['path'], 'C:/Synthetic/SkyrimVR.exe')
        wrong = snapshot_archive.verify(self.directory, 'steps', 0)
        self.assertIn('Select a declared snapshot series step', wrong['reason'])

    def test_substituted_or_duplicated_native_nonce_and_phase_are_refused(self):
        self.execute()
        rows = self.journal()
        read = next(row for row in rows if row['kind'] == 'tool' and row['args'].get('action') == 'snapshot')
        for field, value, reason in [('requestNonce', '5' * 32, 'requestNonce'),
                                     ('phase', 'physics callback', 'lifecycle epoch')]:
            with self.subTest(field=field):
                updated = deepcopy(rows)
                changed = next(row for row in updated if row['kind'] == 'tool' and row['args'] == read['args'])
                changed['result']['sample'][field] = value
                self.write_journal(updated)
                self.assertIn(reason, self.verify()['reason'])
        duplicate = deepcopy(read)
        del duplicate['scenarioStep']
        self.write_journal([*rows, duplicate])
        self.assertIn('nonce is missing or repeated', self.verify()['reason'])

    def test_missing_receipt_or_required_module_evidence_is_refused(self):
        self.execute(required=True)
        self.assertEqual(self.verify()['status'], 'verified')
        rows = self.journal()
        marker = next(row for row in rows if row['kind'] == 'test-extension-series-sample')
        del marker['requiredModuleImagesSha256']
        self.write_journal(rows)
        self.assertIn('required module digest', self.verify()['reason'])
        receipt, = self.directory.glob('*.receipt.json')
        receipt.rename(receipt.with_suffix('.held'))
        self.assertIn('one original step receipt', self.verify()['reason'])

    def test_lifecycle_gap_after_a_valid_sample_is_refused(self):
        self.execute()
        rows = self.journal()
        index = next(index for index, row in enumerate(rows) if row['kind'] == 'test-extension-series-sample')
        envelope = next(row for row in reversed(rows[:index]) if row['kind'] == 'owned-save-lifecycle-envelope')
        envelope['envelope']['headSeq'] += 1
        self.write_journal(rows)
        self.assertIn('unreconciled-world-guard', self.verify()['reason'])
