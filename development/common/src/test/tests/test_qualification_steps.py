"""Qualification validation against original-format receipts and tool journal rows."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
import unittest
from unittest.mock import patch

from skyrim_autotest import qualification_example as example, qualification_steps, runner, se_gameplay, test_extension
from skyrim_autotest.restart_budget import digest, step_identity
from skyrim_autotest.scenario_evidence import StepReceipt
from test_inventory_movie import CELL, DIGEST, observed
from test_inventory_actions import Backend, CLOSE, OPEN, transition_sample
from test_qualification_inputs import example_input
from test_skyui_navigation import NAVIGATE, sky_sample


RUN = 'offline-qualification'
SCENARIO_SHA = 'a' * 64
PORT = 8920
PLATFORM = {'name': 'Verify the world', 'tool': 'platform', 'args': {'operation': 'state.read'},
            'assert': [{'path': 'world.ready', 'equals': True}]}
EXTENSION = {'name': 'Read the independent provider', 'tool': 'test-extension',
             'args': {'extension': 'example.owned-snapshot', 'version': '1.0.0',
                      'operation': 'player', 'request': {}},
             'assert': [{'path': 'result.player.loaded3D', 'equals': True}]}
READY = {'world': {'ready': True}}


class JournalStreamTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / 'steps.jsonl'

    def test_exact_bytes_and_original_numbers(self):
        content = b'{"kind":"one"}\r\n{"kind":"two"}\n'
        self.path.write_bytes(content)
        digest = hashlib.sha256()
        result = list(qualification_steps.journal_rows(self.path, digest, require_kind=True))
        self.assertEqual(result, [(1, 16, {'kind': 'one'}), (2, 15, {'kind': 'two'})])
        self.assertEqual(digest.digest(), hashlib.sha256(content).digest())

    def test_no_partial_duplicate_or_oversized_rows(self):
        for raw in (b'{}', b'[]\n', b'{"kind":"a","kind":"b"}\n', b'{"kind":0}\n',
                    b'{"kind":"x","time":NaN}\n', b'x' * 64 + b'\n'):
            self.path.write_bytes(raw)
            with self.subTest(raw=raw), patch.object(qualification_steps, '_JSON_LIMIT', 64):
                with self.assertRaises(ValueError):
                    list(qualification_steps.journal_rows(self.path, require_kind=True))

    def test_detect_growth_during_consumption(self):
        self.path.write_bytes(b'{}\n')
        rows = qualification_steps.journal_rows(self.path)
        next(rows)
        with self.path.open('ab') as stream:
            stream.write(b'{}\n')
        with self.assertRaisesRegex(ValueError, 'changed'):
            list(rows)


class EvidenceSession:
    log = runner.Session.log
    tool = runner.Session.tool

    def __init__(self, directory):
        self.dir = directory
        self.state = {'id': RUN}
        self.lock = RLock()

    def save(self):
        pass


class QualificationStepTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.session = EvidenceSession(self.directory)

    def example_archive(self, edition, *, bad_sample=None, bad_admission=False, endpoint=False, port_fault=None,
                        initial_vr=False):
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
        if endpoint:
            state.update(testExtensionEvidenceVersion=2, port=PORT)
        initial = None
        if initial_vr:
            assert edition == 'vr'
            menus = {'openMenus': ['HUD Menu'], 'menuObservationContract': 'official-menu-blockedBy',
                     'messageBoxOpen': False}
            origin_cell = 0x0601A5C6
            state.update(gameEdition='vr', testProfile='synthetic-owned', initialWorldTransition={
                'mode': 'new-game', 'completed': True, 'beforeGame': game, 'afterGame': game,
                'worldGeneration': 1, 'cursorBefore': 10, 'cursor': 11,
                'events': [{'seq': 11, 'topic': 'scene.cellLoaded',
                            'data': {'cell': 'RealmLorkhan', 'formID': origin_cell}}],
                'scene': {'cell': {'formId': '0x0601A5C6', 'editorId': 'RealmLorkhan'}, 'playerLoaded': True},
                'menus': menus,
            })
            state[transition].update(mode='cell', completed=True, beforeGame=game, cursorBefore=11, cursor=12, menus=menus,
                                     fromWorld={'transitionKey': 'initialWorldTransition', 'worldGeneration': 1,
                                                'cursor': 11}, cellRequest={'cell': 'QASmoke', 'cursorBefore': 11},
                                     events=[{'seq': 12, 'topic': 'scene.cellLoaded',
                                              'data': {'cell': 'QASmoke', 'formID': 0x00032AE7}}],
                                     scene={'cell': {'formId': '0x00032AE7', 'editorId': 'QASmoke'},
                                            'playerLoaded': True})
            initial = {'basis': 'loaded_player3d_attached_cell_no_startup_menu', 'cellFormId': origin_cell}
        modules = {'edition': edition, 'game': game, 'images': {example.DLL.casefold(): image}}
        saves = {'ownedCheckpoint': {'game': {'pid': game['pid'], 'birth': game['birth']},
                                     'beforeGeneration': first_world, 'afterGeneration': first_world + 1}}
        for index, step in enumerate(scenario[section]):
            ports = ({name: {'port': PORT} for name in ('registry', 'capabilities', 'admission', 'intent',
                                                       'snapshot', 'response')} if endpoint else {})
            if index and port_fault:
                name, value = port_fault
                ports[name] = {'port': value} if value is not None else {}
            generation, epoch, sequence = first_world + index, index + 1, index + 1
            if initial is not None and index:
                epoch = 3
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
            if initial is not None and (not index or bad_sample == 'cold after load'):
                witness = {**initial, 'cellFormId': 0x00032AE7} if bad_sample == 'wrong cold cell' else initial
                envelope['initialWorld'] = admitted['initialWorld'] = witness
            admission = {'game': game, 'worldGeneration': generation, 'bindings': {},
                         'observations': {example.PROVIDER: admitted}, 'planSha256': digest(plan),
                         **ports.get('admission', {})}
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
            if initial is not None and not index and bad_sample == 'missing sample witness':
                native.pop('initialWorld')
            with receipt:
                receipt.attempt = 1
                self.session.log('tool', tool='inspect', args={'kind': 'extensions'},
                                 result={'extensions': [] if index and bad_admission else [
                                     {'kind': example.PROVIDER, 'descriptor': {'readOnly': True, 'inputSchema': schema}}]},
                                 **ports.get('registry', {}))
                self.session.log('tool', tool='inspect', args={'kind': example.PROVIDER, 'action': 'capabilities'},
                                 result={**envelope, 'actions': ['snapshot']}, **ports.get('capabilities', {}))
                self.session.log('test-extension-admitted', **admission)
                if endpoint:
                    self.session.log('test-extension-intent', extension=example.IDENTITY,
                                     evidence={**evidence, **ports.get('intent', {})})
                self.session.log('tool', tool='inspect', args={'kind': example.PROVIDER, 'action': 'snapshot',
                                                              'requestNonce': nonce, 'timeoutMs': 3000},
                                 result=native, **ports.get('snapshot', {}))
                evidence.update(ports.get('response', {}))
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

    def test_receipt_cannot_certify_an_unfulfilled_evidence_prerequisite(self):
        step = dict(PLATFORM, requireEvidence=[{'path': 'world.measured', 'equals': True}])
        reply = {'world': {'ready': True, 'measured': False}}
        path = self.platform(step=step, attempts=(reply,))
        with self.assertRaisesRegex(ValueError, 'fails evidence_unavailable at world.measured'):
            qualification_steps.read_step_receipt(self.directory, path, 'steps', 0, step, RUN)

    def test_archive_replays_evidence_prerequisite_before_counting_an_earlier_poll(self):
        step = dict(PLATFORM, poll=True, requireEvidence=[{'path': 'world.measured', 'equals': True}])
        attempts = ({'world': {'ready': True, 'measured': False}},
                    {'world': {'ready': True, 'measured': True}})
        self.platform(step=step, attempts=attempts)
        proof, = self.verify(steps=(step,))['steps']
        self.assertEqual(proof['requestAttempts'], 2)
        self.assertEqual(proof['assertionCount'], 1)

    def inventory_archive(self, request, samples, *, menu_events=()):
        step = {'name': 'Act in Inventory', 'tool': 'platform',
                'args': {'operation': 'input.perform', 'request': request},
                'assert': [{'path': 'gameplay.completed', 'equals': True}]}
        for sample in samples:
            opened = sample['inventory']['open']
            sample['assetIdentity'] = observed(sample['sampleId'], opened)['providerObservation']['assetIdentity']
        backend = Backend(samples)
        backend.keys += (28, 205, 208)
        session = self.session
        session.heartbeat_failed = Event()
        game = {'pid': 52, 'birth': 127, 'path': 'SkyrimSE.exe'}
        session.state.update(configuration={'game_edition': 'se', 'inventory_movie': {'sha256': DIGEST}},
                             gameplayBootstrap={'completed': True}, game=game, testProfile='fixture-profile',
                             ownedWorldGeneration=2, port=8920, initialWorldTransition={
                                 'completed': True, 'afterGame': game, 'worldGeneration': 2, 'cursor': 0})
        generation = 0
        events = []

        def transport(port, route, arguments=None, timeout=None):
            nonlocal generation
            if route == 'api/health':
                return {'pid': session.state['game']['pid']}
            if route == 'api/tool/inspect' and arguments == {'kind': 'scene'}:
                return {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': CELL}}
            if route == 'api/tool/menu' and arguments.get('action') == 'list':
                return {'openMenus': [], 'menuStates': [], 'messageBoxOpen': False}
            if route.startswith('api/events?since='):
                cursor = int(route.split('=')[1])
                return {'headSeq': len(events), 'events': events[cursor:]}
            if route == 'api/tool/input' and arguments.get('action') == 'tapUi':
                generation += 1
                for opening in menu_events:
                    events.append({'seq': len(events) + 1, 'frame': 421, 'topic': 'menu',
                                   'data': {'name': 'InventoryMenu', 'opening': opening}})
                edge = {'generation': generation, 'accepted': True, 'pending': False,
                        'owner': arguments['owner'], 'scancode': arguments['key']}
                return {'contract': se_gameplay.INPUT_CONTRACT, 'action': 'tapUi', 'scancode': arguments['key'],
                        'down': edge, 'up': {**edge, 'released': True}}
            return backend.call(route.removeprefix('api/tool/'), arguments)

        with (patch.object(runner.transport, 'request', side_effect=transport),
              patch.object(runner.native, 'alive', return_value=True),
              StepReceipt(session, step_identity('steps', 0, step), step) as receipt):
            receipt.attempt = 1
            result = session.tool('platform', step['args'])
            receipt.received(result)
            receipt.complete(result, asserted=True)
        return {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [step]}

    def test_inventory_qualification_checks_original_samples_and_one_released_pulse(self):
        request = {'domain': 'se-gameplay', 'action': 'inventory-consume-selected',
                   'actionId': 'use-apple', 'itemFormId': '0x00064B2E', 'skyUi': True}
        scenario = self.inventory_archive(request, [sky_sample(i, count=int(i < 104)) for i in (101, 102, 103, 104)])
        journal = self.directory / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        def qualify():
            step, = qualification_steps.verify(self.directory, scenario, RUN,
                                                inventory_movie={'sha256': DIGEST, 'sampleId': 100})['steps']
            return step

        qualified = qualify()
        proof = qualified['inventoryWindow']
        self.assertEqual((proof['sampleCount'], proof['firstSampleId'], proof['lastSampleId']), (4, 101, 104))
        self.assertEqual(proof['worldCellFormId'], CELL)
        self.assertTrue(proof['openAndUiPausedAtAllSamples'])
        self.assertFalse(proof['continuousPauseProven'])
        self.assertEqual(qualified['inventoryMenuEvents']['status'], 'observed-stream')
        self.assertEqual(qualified['inventoryMenuEvents']['menuTransitions'], [])
        self.assertFalse(qualified['inventoryMenuEvents']['continuousPauseProven'])
        pulse, = qualified['inventoryInputPulses']
        self.assertEqual((pulse['scancode'], pulse['generation']), (28, 1))
        self.assertLess(pulse['beforeSampleLine'], pulse['nativeReplyLine'])
        self.assertLess(pulse['nativeReplyLine'], pulse['checkpointLine'])
        self.assertLess(pulse['neutralAfterLine'], pulse['afterSampleLine'])
        index = pulse['afterSampleLine'] - 1
        reply, marker = pulse['nativeReplyLine'] - 1, pulse['checkpointLine'] - 1
        sample = rows[index]['result']
        mutations = (
            (index, {**rows[index], 'result': observed(103, False)['providerObservation']}, 'menu closed'),
            (index, {**rows[index], 'result': {**sample, 'worldPaused': False}}, 'pause inactive'),
            (index, {**rows[index], 'result': {**sample, 'worldCellFormId': '0x00000ABC'}}, 'cell changed'),
            (index, {**rows[index], 'kind': 'tool-error'}, 'failed or misplaced'),
            (index, {**rows[index], 'result': {**sample, 'sampleId': 102}}, 'sample IDs are not increasing'),
            (pulse['beforeSampleLine'] - 1, {**rows[pulse['beforeSampleLine'] - 1],
                                            'result': {**rows[pulse['beforeSampleLine'] - 1]['result'],
                                                       'differentPayload': True}},
             'differs from a retained action sample'),
            (reply, {**rows[reply], 'args': {**rows[reply]['args'], 'owner': 'another-run'}}, 'native pulse differs'),
            (reply, {**rows[reply], 'args': {**rows[reply]['args'], 'action': 'press'}}, 'undeclared native input'),
            (marker, {**rows[marker], 'actionId': 'unrelated'}, 'native pulse differs'),
            (marker, {**rows[marker], 'kind': 'other'}, 'exactly its declared native UI pulses'),
            (pulse['neutralAfterLine'] - 1, {**rows[pulse['neutralAfterLine'] - 1], 'result': {'held': [28]}},
             'neutral native keyboard'),
        )
        for index, replacement, message in mutations:
            modified = list(rows)
            modified[index] = replacement
            journal.write_text(''.join(json.dumps(row) + '\n' for row in modified), encoding='utf-8')
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                qualify()

    def test_inventory_navigation_proves_repeated_keys_and_already_selected_case(self):
        for index, (samples, expected) in enumerate((
                ([sky_sample(1, category=0), sky_sample(2, category=0),
                  sky_sample(3, selected=None, unavailable='updating'),
                  sky_sample(4, selected=None), sky_sample(5, selected=None),
                  sky_sample(6, selected=0), sky_sample(7, selected=0), sky_sample(8), sky_sample(9)],
                 [205, 208, 208]),
                ([sky_sample(1), sky_sample(2)], []))):
            if index:
                self.directory = self.directory / 'already-selected'
                self.directory.mkdir()
                self.session = EvidenceSession(self.directory)
            scenario = self.inventory_archive(NAVIGATE, samples)
            step, = qualification_steps.verify(self.directory, scenario, RUN,
                                                inventory_movie={'sha256': DIGEST, 'sampleId': 0})['steps']
            self.assertEqual([row['scancode'] for row in step['inventoryInputPulses']], expected)
            self.assertEqual([row['generation'] for row in step['inventoryInputPulses']], list(range(1, len(expected) + 1)))

    def test_inventory_archive_refuses_close_reopen_between_consistent_samples(self):
        request = {'domain': 'se-gameplay', 'action': 'inventory-consume-selected',
                   'actionId': 'use-apple', 'itemFormId': '0x00064B2E', 'skyUi': True}
        scenario = self.inventory_archive(request, [sky_sample(1), sky_sample(2), sky_sample(3, count=0)],
                                          menu_events=(False, True))
        with self.assertRaisesRegex(ValueError, 'menu events contradict'):
            qualification_steps.verify(self.directory, scenario, RUN, inventory_movie={'sha256': DIGEST, 'sampleId': 0})

    def test_inventory_native_open_and_close_keep_the_matching_menu_event(self):
        root = self.directory
        for request, ending, key in ((OPEN, True, 23), (CLOSE, False, 15)):
            with self.subTest(action=request['action']):
                separate = root / request['action']
                separate.mkdir()
                self.directory, self.session = separate, EvidenceSession(separate)
                scenario = self.inventory_archive(request, [transition_sample(1, not ending),
                                                           transition_sample(2, not ending),
                                                           transition_sample(3, ending)], menu_events=(ending,))
                step, = qualification_steps.verify(self.directory, scenario, RUN,
                                                    inventory_movie={'sha256': DIGEST, 'sampleId': 0})['steps']
                self.assertEqual(step['inventoryMenuEvents']['menuTransitions'], [{'sequence': 1, 'opening': ending}])
                pulse, = step['inventoryInputPulses']
                self.assertEqual(pulse['scancode'], key)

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
                self.assertTrue(all('port' not in sample for sample in samples))
                manifest.write_bytes(b'{}')
                with self.assertRaisesRegex(ValueError, 'archived manifest differs'):
                    qualification_steps.verify(self.directory, scenario, RUN, **options)

    def test_full_vr_qualification_retains_only_the_original_preload_witness(self):
        scenario, options, _ = self.example_archive('vr', endpoint=True, initial_vr=True)
        proof = qualification_steps.verify(self.directory, scenario, RUN, **options)
        first, after = (step['extension'] for step in proof['steps'])
        self.assertEqual((first['worldGeneration'], first['epoch']), (2, 1))
        self.assertEqual((after['worldGeneration'], after['epoch']), (3, 3))
        self.assertEqual(first['initialWorld']['cellFormId'], 0x0601A5C6)
        self.assertNotIn('initialWorld', after)

        options['qualification_state']['probeFixtureTransition']['fromWorld']['cursor'] -= 1
        with self.assertRaisesRegex(ValueError, 'owned first gameplay world'):
            qualification_steps.verify(self.directory, scenario, RUN, **options)

    def test_full_vr_qualification_refuses_changed_or_postload_cold_evidence(self):
        root = self.directory
        for fault, reason in (
            ('wrong cold cell', 'owned first gameplay world'),
            ('missing sample witness', 'initial world source'),
            ('cold after load', 'outside the pre-load qualification world'),
        ):
            with self.subTest(fault=fault):
                self.directory = root / fault
                self.directory.mkdir()
                self.session = EvidenceSession(self.directory)
                scenario, options, _ = self.example_archive('vr', endpoint=True, initial_vr=True, bad_sample=fault)
                with self.assertRaisesRegex(ValueError, reason):
                    qualification_steps.verify(self.directory, scenario, RUN, **options)

    def test_full_qualification_correlates_both_samples_with_the_owned_listener(self):
        root = self.directory
        for edition in ('se', 'vr'):
            with self.subTest(edition=edition):
                self.directory = root / edition
                self.directory.mkdir()
                self.session = EvidenceSession(self.directory)
                scenario, options, _ = self.example_archive(edition, endpoint=True)
                proof = qualification_steps.verify(self.directory, scenario, RUN, **options)
                self.assertEqual([step['extension']['port'] for step in proof['steps']], [PORT, PORT])
                self.assertEqual([step['journal']['port'] for step in proof['steps']], [PORT, PORT])

    def test_full_qualification_refuses_foreign_or_missing_endpoint_in_any_original_abi_record(self):
        root = self.directory
        for label, value in [('registry', PORT + 1), ('capabilities', None), ('admission', PORT + 1),
                             ('intent', None), ('snapshot', PORT + 1), ('response', None)]:
            with self.subTest(label=label, value=value):
                self.directory = root / label
                self.directory.mkdir()
                self.session = EvidenceSession(self.directory)
                scenario, options, _ = self.example_archive('se', endpoint=True, port_fault=(label, value))
                with self.assertRaisesRegex(ValueError, 'endpoint differs'):
                    qualification_steps.verify(self.directory, scenario, RUN, **options)

    def test_full_qualification_refuses_foreign_owned_port_or_downgraded_evidence(self):
        scenario, options, _ = self.example_archive('se', endpoint=True)
        state = options['qualification_state']
        state['port'] = PORT + 1
        with self.assertRaisesRegex(ValueError, 'outside the owned DevBench endpoint'):
            qualification_steps.verify(self.directory, scenario, RUN, **options)
        state['port'] = PORT
        del state['testExtensionEvidenceVersion']
        with self.assertRaisesRegex(ValueError, 'lack the original evidence version'):
            qualification_steps.verify(self.directory, scenario, RUN, **options)

    def test_full_qualification_refuses_legacy_evidence_from_an_endpoint_aware_producer(self):
        scenario, options, _ = self.example_archive('se')
        producer = self.directory / 'executor-source' / 'test_extension.py'
        producer.parent.mkdir()
        producer.write_bytes(Path(test_extension.__file__).read_bytes())
        state = options['qualification_state']
        state['executorHashes'] = {producer.name: runner.sha(producer)}
        with self.assertRaisesRegex(ValueError, 'differs from its producer'):
            qualification_steps.verify(self.directory, scenario, RUN, **options)
        state.update(testExtensionEvidenceVersion=2, port=PORT)
        with self.assertRaisesRegex(ValueError, 'endpoint differs'):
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



class TimedExitRequestTests(unittest.TestCase):
    def test_standard_stock_menu_requires_first_exact_owned_mutation(self):
        from skyrim_autotest.qualification_steps import _timed_quit_request
        from skyrim_autotest.se_standard_shutdown import _TO_MENU

        game = {'pid': 42, 'birth': 134409000000000000, 'path': r'C:\SkyrimSE.exe'}
        boundary = {'game': game, 'startedMonotonic': 25.0, 'command': 'menu-main-quit', 'stockMainMenu': True}
        intent = {'game': game, 'requestAttempted': True, 'arguments': _TO_MENU}
        first = {'kind': 'menu-game-exit-intent', 'stage': 'mainMenuReturn', 'intent': intent}

        _timed_quit_request({**first, 'stage': 'desktopQuit'}, 11, boundary)
        self.assertNotIn('line', boundary)
        for change in ({'intent': {**intent, 'game': {**game, 'pid': 44}}},
                       {'intent': {**intent, 'arguments': {**_TO_MENU, 'function': 'Wrong'}}},
                       {'scenarioStep': {}}, {'kind': 'graceful-game-exit-request'}):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'ambiguous or different'):
                _timed_quit_request({**first, **change}, 12, boundary)
        _timed_quit_request(first, 13, boundary)
        self.assertEqual(boundary['line'], 13)
        with self.assertRaisesRegex(ValueError, 'ambiguous or different'):
            _timed_quit_request(first, 14, boundary)

    def test_existing_console_and_window_quit_keep_original_intent(self):
        from skyrim_autotest.qualification_steps import _timed_quit_request

        for command in ('qqq', 'window-close'):
            with self.subTest(command=command):
                boundary = {'game': {'pid': 53}, 'startedMonotonic': 31.0, 'command': command}
                row = {'kind': 'graceful-game-exit-request', 'status': 'request-intent',
                       'requestAttempted': False, **boundary}
                with self.assertRaisesRegex(ValueError, 'ambiguous or different'):
                    _timed_quit_request({'kind': 'menu-game-exit-intent', 'stage': 'mainMenuReturn'}, 5, boundary)
                with self.assertRaisesRegex(ValueError, 'ambiguous or different'):
                    _timed_quit_request({**row, 'requestAttempted': True}, 6, boundary)
                _timed_quit_request(row, 7, boundary)
                self.assertEqual(boundary['line'], 7)

if __name__ == '__main__':
    unittest.main()
