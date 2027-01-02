"""The archive gate refuses partial evidence without mutating the archive."""

import copy
import hashlib
from importlib.resources import files
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import executor_sources, qualification_run as qualification


RUN_ID = '20261122-140005-5152da'
GAME = {'pid': 30, 'birth': 134000000000000000, 'path': r'D:\SkyrimSE\SkyrimSE.exe'}


def example(edition):
    return json.loads(files('skyrim_autotest').joinpath('examples', f'{edition}-full-cycle.scenario.json').read_bytes())


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def write(self, name, value):
        raw = json.dumps(value).encode('utf-8')
        (self.directory / name).write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()

    def archive(self, scenario):
        scenario_hash = self.write('scenario.json', scenario)
        state = {'id': RUN_ID, 'configuration': {'game_edition': 'se'}, 'gameEdition': 'se',
                 'scenario': scenario, 'scenarioHash': scenario_hash, 'result': 'passed'}
        self.write('state.json', state)
        self.write('result.json', {'id': RUN_ID, 'result': 'passed', 'restored': True})
        self.write('run-review.json', {'runId': RUN_ID, 'gameEdition': 'se', 'result': 'passed'})
        return state

    def test_status_alone_and_missing_gates_return_not_qualified_without_writing(self):
        self.archive(example('se'))
        before = {path.name: path.read_bytes() for path in self.directory.iterdir()}
        report = qualification.verify(self.directory, 'se')
        self.assertEqual(report['qualification'], 'not-qualified')
        self.assertEqual(report['runId'], RUN_ID)
        self.assertIn('owned-and-original-saves', [row['name'] for row in report['checks']])
        after = {path.name: path.read_bytes() for path in self.directory.iterdir()}
        self.assertEqual(before, after)

    def test_explicit_vfs_pins_require_an_original_cold_sample(self):
        state = self.archive(example('se'))
        state['configuration']['vfs_pins'] = [
            {'path': 'Example.esp', 'real': r'D:\MO2\mods\Test\Example.esp', 'sha256': 'a' * 64},
        ]
        state_hash = self.write('state.json', state)
        sample = {'stateSha256': state_hash, 'sourceLines': {'bridgeTarget': 1, 'vfs': 2, 'lineage': 4}}
        for evidence, status in [(sample, 'verified'), ({**sample, 'stateSha256': 'b' * 64}, 'unverified'),
                                 ({**sample, 'sourceLines': {'bridgeTarget': 1, 'vfs': 2}}, 'unverified')]:
            with self.subTest(status=status), patch('skyrim_autotest.vfs_compare.verify_sample',
                                                    return_value=(evidence, {})) as verify:
                report = qualification.verify(self.directory, 'se')
                check = next(row for row in report['checks'] if row['name'] == 'prelaunch-vfs')
                self.assertEqual(check['status'], status)
                verify.assert_called_once_with(self.directory, 0)

    def test_shortened_scenario_fails_even_when_rehashed_and_malformed_records_return_json(self):
        scenario = example('se')
        scenario['steps'].pop()
        state = self.archive(scenario)
        first = qualification.verify(self.directory, 'se')
        self.assertEqual([row['name'] for row in first['checks']], ['archive'])
        state['configuration'] = None
        self.write('state.json', state)
        self.assertEqual(qualification.verify(self.directory, 'se')['qualification'], 'not-qualified')

    def test_only_exact_packaged_vr_variants_are_accepted(self):
        scenario = example('vr')
        self.assertTrue(qualification.canonical_scenario('vr', scenario))
        scenario.update(pickupBindingMode='direct-vive-primary', recordPickupInput=True)
        self.assertTrue(qualification.canonical_scenario('vr', scenario))
        self.assertFalse(qualification.canonical_scenario('se', scenario))
        scenario['recordPickupInput'] = False
        self.assertFalse(qualification.canonical_scenario('vr', scenario))

    def test_timed_variants_preserve_each_existing_full_cycle(self):
        for edition, direct in [('se', False), ('vr', False), ('vr', True)]:
            with self.subTest(edition=edition, direct=direct):
                original = qualification.packaged_scenario(edition, direct_vive=direct)
                timed = qualification.packaged_scenario(edition, direct_vive=direct, timed=True)
                self.assertTrue(qualification.canonical_scenario(edition, timed))
                section, first, last = qualification.qualification_timing.span(timed)
                self.assertEqual(first, len(original[section]))
                self.assertEqual(last, first + 3)
                self.assertEqual({**timed, section: timed[section][:first]}, original)
                timed[section][last]['assert'][-1]['min'] -= 1
                self.assertFalse(qualification.canonical_scenario(edition, timed))

    def test_timed_variant_requires_its_own_archive_proof(self):
        self.archive(qualification.packaged_scenario('se', timed=True))
        report = qualification.verify(self.directory, 'se')
        self.assertEqual(report['variant'], 'native-timed-example')
        timed = next(row for row in report['checks'] if row['name'] == 'native-timed-example')
        self.assertEqual(timed['status'], 'unverified')
        self.assertIn('prelaunch VFS', timed['reason'])
        self.assertEqual(report['qualification'], 'not-qualified')

    def test_executor_source_snapshot_preserves_the_bytes_it_hashes(self):
        package = self.directory / 'installed'
        package.mkdir()
        archive = self.directory / 'executor-source'
        archive.mkdir()
        modules = {'runner.py': b'original runner\r\n', 'se_motion.py': b'', 'scenario_evidence.py': b''}
        for name, contents in modules.items():
            (package / name).write_bytes(contents)
        (package / 'guide.md').write_bytes(b'not part of the root source catalogue')
        snapshot = executor_sources.read(package)
        self.assertEqual(snapshot, modules)
        pins = executor_sources.catalogue(snapshot)
        executor_sources.require_current(package, pins, 'executor changed')

        runner = package / 'runner.py'
        controls = {
            'changed': (runner, b'replacement runner\n'),
            'added': (package / 'new.json', b'{}'),
            'removed': (runner, None),
        }
        for case, (path, replacement) in controls.items():
            with self.subTest(case=case):
                if replacement is None:
                    path.unlink()
                else:
                    path.write_bytes(replacement)
                with self.assertRaisesRegex(ValueError, 'executor changed'):
                    executor_sources.require_current(package, pins, 'executor changed')
                if path.name in modules:
                    path.write_bytes(modules[path.name])
                else:
                    path.unlink()

        runner.write_bytes(b'changed before the archive copy')
        executor_sources.preserve(archive, snapshot)
        self.assertEqual((archive / runner.name).read_bytes(), modules[runner.name])
        self.assertEqual(qualification._archived_source_proof(self.directory, pins, 'se')['files'], len(modules))

    def test_archived_sources_require_the_module_of_the_recorded_edition(self):
        archive = self.directory / 'executor-source'
        archive.mkdir()
        modules = {name: name.encode('ascii') for name in
                   ('runner.py', 'scenario_evidence.py', 'se_motion.py', 'vr_driver.py')}
        executor_sources.preserve(archive, modules)
        pins = executor_sources.catalogue(modules)
        for edition, required, other in [('vr', 'vr_driver.py', 'se_motion.py'), ('se', 'se_motion.py', 'vr_driver.py')]:
            with self.subTest(edition=edition):
                verify = qualification._archived_source_proof
                self.assertEqual(verify(self.directory, pins, edition)['files'], 4)
                selected = {k:v for k,v in pins.items() if k != other}
                self.assertEqual(verify(self.directory, selected, edition)['files'], 3)
                with self.assertRaisesRegex(ValueError, 'catalogue'):
                    verify(self.directory, {k:v for k,v in pins.items() if k != required}, edition)
                with self.assertRaisesRegex(ValueError, 'differs'):
                    verify(self.directory, {**selected, required: pins[other]}, edition)
        with self.assertRaisesRegex(ValueError, 'catalogue'):
            qualification._archived_source_proof(self.directory, pins, 'unknown')

    def test_native_new_game_is_required_even_with_ready_scene_and_menu_events(self):
        scene = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': '0x00032AE7'}}
        menus = {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}
        events = [
            {'seq': 5, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': False}},
            {'seq': 6, 'topic': 'menu', 'data': {'name': 'Loading Menu', 'opening': True}},
            {'seq': 7, 'topic': 'lifecycle', 'data': {'event': 'newGame'}},
            {'seq': 8, 'topic': 'scene.cellLoaded', 'data': {'cell': 'QASmoke'}},
        ]
        state = {'game': GAME, 'ownedWorldGeneration': 2,
                 'initialWorldTransition': {'beforeGame': GAME, 'afterGame': GAME, 'completed': True,
                                            'mode': 'new-game', 'worldGeneration': 1, 'events': events,
                                            'scene': scene, 'menus': menus},
                 'newGameStarted': {'events': copy.deepcopy(events), 'saveLoaded': False,
                                    'consoleBootstrap': False, 'initialScene': scene}}
        self.assertEqual(qualification._world(state, example('se'), 'se')['initialCell'], 'QASmoke')
        state['initialWorldTransition']['events'].pop(2)
        state['newGameStarted']['events'].pop(2)
        with self.assertRaisesRegex(ValueError, 'initial fresh game'):
            qualification._world(state, example('se'), 'se')

    def vr_marker_archive(self):
        game = {**GAME, 'path': r'D:\SkyrimVR\SkyrimVR.exe'}
        port = 4321
        recipe = 'qasmoke-marker-moveto-v1'
        source = {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan', 'formId': '0x0601A5C6'}}
        scene = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': '0x00032AE7'}}
        menus = {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}
        events = [
            {'seq': 8, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': False}},
            {'seq': 9, 'topic': 'menu', 'data': {'name': 'Loading Menu', 'opening': True}},
            {'seq': 10, 'topic': 'scene.cellLoaded', 'data': {'cell': 'RealmLorkhan'}},
        ]
        pre = {'seq': 11, 'topic': 'menu', 'data': {'name': 'Loading Menu', 'opening': False}}
        arrive = {'seq': 12, 'topic': 'scene.cellLoaded',
                  'data': {'cell': 'QASmoke', 'interior': True, 'formID': 0x32AE7}}
        player, marker = '0x00000014', '0x0402A1B9'
        player_identity = {'sessionId': 'run-observer', 'loadGeneration': 1, 'runtimeHandle': 1048576}
        marker_identity = {**player_identity, 'runtimeHandle': 1048577}
        origin = [-2633.919189453125, 1521.9630126953125, 6976.0]
        offset = [-116.080810546875, 14.0369873046875, 0.0]

        def observe(ref, cell, position, identity, sample_id, tick):
            native_id = {'form': ref, 'loadGeneration': identity['loadGeneration'],
                         'runtimeHandle': identity['runtimeHandle']}
            if ref == marker:
                native_id.update(sourcePlugin='Dragonborn.esm', localFormId='0x0002A1B9')
            actor = {'status': 'available', 'deleted': False, 'disabled': False, 'loaded3D': ref == player,
                     'identity': native_id, 'baseForm': '0x00000007' if ref == player else '0x0000003B',
                     'cellForm': cell['cell']['formId'], 'position': position}
            raw = {'ok': True, 'sessionId': identity['sessionId'], 'loadGeneration': identity['loadGeneration'],
                   'sampleId': sample_id, 'producerMonotonicNs': tick, 'refs': [actor],
                   'phase': 'skse_main_thread_task', 'space': 'world', 'units': 'skyrim_engine_units'}
            return {'sampleId': sample_id, 'producerMonotonicNs': tick, 'sample': raw, 'actor': actor}

        source_player = observe(player, source, [500, 5, 100], player_identity, 30, 1_000_000_000)
        marker_reply = observe(marker, scene, origin, marker_identity, 31, 1_050_000_000)
        first = observe(player, scene, [-2750.0, 1536.0, 6976.5], player_identity, 32, 1_100_000_000)
        second = observe(player, scene, [-2749.9, 1536.2, 6976.5], player_identity, 33, 1_350_000_000)
        intent = {'route': recipe, 'status': 'intent', 'runId': RUN_ID, 'game': game, 'worldGenerationBefore': 1,
                  'target': {'reference': marker, 'plugin': 'Dragonborn.esm', 'localId': '02A1B9',
                             'incarnation': marker_identity, 'position': origin},
                  'offsetGameUnits': offset, 'playerIncarnation': player_identity, 'sourceScene': source,
                  'sourceSampleId': source_player['sampleId'],
                  'sourceProducerMonotonicNs': source_player['producerMonotonicNs'], 'samples': [],
                  'dispatchAttempted': False, 'dispatchReturned': False}
        receipt = {**intent, 'status': 'verified', 'dispatchAttempted': True, 'dispatchReturned': True,
                   'samples': [first, second]}
        grip = {'mode': 'cell', 'completed': True, 'beforeGame': game, 'afterGame': game,
                'cursorBefore': 10, 'cursor': 12, 'fromWorld': {'transitionKey': 'initialWorldTransition',
                    'worldGeneration': 1, 'cursor': 10},
                'nativeMarker': receipt, 'cellRequest': {'cell': 'QASmoke', 'cursorBefore': 11},
                'events': [pre, arrive], 'worldGeneration': 2, 'scene': scene, 'menus': menus}

        def tool(name, args, result):
            return {'kind': 'tool', 'tool': name, 'args': args, 'result': result, 'port': port}

        def inspect(ref, sample):
            return tool('inspect', {'kind': 'world_observer', 'refs': [ref]}, sample['sample'])

        def envelope(cursor, *events):
            return {'kind': 'owned-save-lifecycle-envelope', 'transitionKey': 'probeFixtureTransition',
                    'runId': RUN_ID, 'game': game, 'port': port, 'cursorRequested': cursor,
                    'envelope': {'headSeq': events[-1]['seq'] if events else cursor, 'events': list(events)}}

        rows = [
            {'kind': 'phase', 'name': 'probe-fixture-destination'},
            tool('papyrus', {'action': 'call', 'script': 'Game', 'function': 'GetFormFromFile', 'timeoutMs': 6000,
                             'args': [0x02A1B9, 'Dragonborn.esm']},
                 {'called': True, 'returnedType': 'Form', 'returned': {'formId': marker}}),
            inspect(player, source_player), inspect(marker, marker_reply), envelope(10, pre),
            {'kind': 'vr-grip-marker-intent', 'receipt': intent},
            tool('papyrus', {'action': 'call', 'script': 'ObjectReference', 'function': 'MoveTo', 'timeoutMs': 4500,
                             'args': [{'form': marker}, *offset, False], 'self': {'form': player}},
                 {'called': True, 'returnedType': 'None', 'returned': None}),
            envelope(11, arrive),
            tool('inspect', {'kind': 'scene'}, scene), tool('menu', {'action': 'list'}, menus), inspect(player, first),
            envelope(12), tool('inspect', {'kind': 'scene'}, scene), tool('menu', {'action': 'list'}, menus),
            inspect(player, second), envelope(12),
            {'kind': 'vr-grip-marker-verified', 'receipt': receipt}, envelope(12),
            {'kind': 'probe-fixture-world-completed', 'transition': grip},
        ]
        state = {'id': RUN_ID, 'game': game, 'port': port, 'ownedWorldGeneration': 2,
                 'configuration': {'game_edition': 'vr', 'vr_grip_fixture_transition': recipe},
                 'initialWorldTransition': {'beforeGame': game, 'afterGame': game, 'completed': True,
                                            'mode': 'new-game', 'worldGeneration': 1, 'events': events,
                                            'scene': source, 'menus': menus},
                 'newGameStarted': {'events': events, 'saveLoaded': False, 'consoleBootstrap': False,
                                    'initialScene': source},
                 'probeFixtureTransition': {**grip, 'cursor': 14}}
        return state, rows

    def write_journal(self, rows):
        (self.directory / 'steps.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')

    def test_vr_marker_proof_binds_original_dispatch_event_and_two_arrival_lines(self):
        state, rows = self.vr_marker_archive()
        self.write_journal(rows)
        evidence = qualification._world(state, example('vr'), 'vr', directory=self.directory)
        self.assertEqual(evidence['gripTransfer']['destinationEventSequence'], 12)
        self.assertEqual(evidence['gripTransfer']['sourceLines']['move'], 7)
        self.assertEqual(evidence['gripTransfer']['sourceLines']['arrivalSamples'], [11, 15])

    def test_vr_marker_proof_refuses_edited_raw_calls_or_missing_source(self):
        controls = [
            ('typed call', 6, lambda row: row['args']['args'].__setitem__(4, True)),
            ('typed call', 6, lambda row: row.pop('port')),
            ('typed call', 1, lambda row: row.update(port=6553)),
            ('source Player', 2, lambda row: row.update(port=6000)),
            ('ordered original', 10, lambda row: row.update(port=6553)),
            ('ordered original', 10, lambda row: row['result'].update(producerMonotonicNs=5)),
            ('playable QASmoke', 8, lambda row: row.update(result={'playerLoaded': False})),
            ('another run or port', 7, lambda row: row.update(runId='some-other-run')),
            ('event-stream-reset', 15, lambda row: row['envelope'].update(headSeq=99)),
        ]
        for reason, index, edit in controls:
            with self.subTest(reason=reason, index=index):
                state, rows = self.vr_marker_archive()
                rows = [copy.deepcopy(row) for row in rows]
                edit(rows[index])
                self.write_journal(rows)
                with self.assertRaisesRegex(ValueError, reason):
                    qualification._world(state, example('vr'), 'vr', directory=self.directory)

    def test_vr_marker_proof_refuses_interior_event_before_dispatch_and_unstable_arrival(self):
        state, rows = self.vr_marker_archive()
        rows[6:8] = reversed(rows[6:8])
        self.write_journal(rows)
        with self.assertRaisesRegex(ValueError, 'fresh original QASmoke'):
            qualification._world(state, example('vr'), 'vr', directory=self.directory)

        state, rows = self.vr_marker_archive()
        changed = state['probeFixtureTransition']['nativeMarker']['samples'][1]
        changed['producerMonotonicNs'] = changed['sample']['producerMonotonicNs'] = 1_299_999_999
        self.write_journal(rows)
        with self.assertRaisesRegex(ValueError, 'fresh stable Player'):
            qualification._world(state, example('vr'), 'vr', directory=self.directory)

    def test_vr_marker_does_not_qualify_a_console_or_second_native_dispatch(self):
        for duplicate in (False, True):
            with self.subTest(duplicate=duplicate):
                state, rows = self.vr_marker_archive()
                rows.insert(7, copy.deepcopy(rows[6]) if duplicate else {'kind': 'tool', 'tool': 'console',
                            'args': {'action': 'exec', 'command': 'coc QASmoke'}})
                self.write_journal(rows)
                with self.assertRaisesRegex(ValueError, 'one original MoveTo and no console'):
                    qualification._world(state, example('vr'), 'vr', directory=self.directory)

    def test_legacy_vr_archive_without_native_marker_plan_uses_legacy_world_gate(self):
        state, _ = self.vr_marker_archive()
        state['configuration'].pop('vr_grip_fixture_transition')
        state['probeFixtureTransition'].pop('nativeMarker')
        self.assertEqual(qualification._world(state, example('vr'), 'vr'), {'initialCell': 'RealmLorkhan', 'epochs': 2})

    def test_controlled_exit_requires_original_native_log_bytes(self):
        evidence = self.directory / 'evidence'
        evidence.mkdir()
        log = evidence / 'skse64.log'
        log.write_bytes(b'collected game log\n')
        manifest = self.write('evidence/manifest.json', [{'name': log.name, 'kind': 'skse-log',
            'sha256': hashlib.sha256(log.read_bytes()).hexdigest(), 'bytes': log.stat().st_size}])
        state = {'game': GAME, 'restored': True, 'collectionComplete': True,
                 'gracefulGameExit': {'game': GAME, 'command': 'window-close', 'requestAttempted': True,
                   'observedGone': True, 'windowClose': {'requested': True, 'systemCommand': False,
                       'windows': [{'hwnd': 1, 'message': 16, 'accepted': True, 'error': 0}]}},
                 'gameProcessObservations': [{'schemaVersion': 1, 'status': 'exited', 'identityVerified': True,
                   'handleRetained': True, 'exitCodeAvailable': True, 'identity': GAME, 'expectedIdentity': GAME,
                   'exitCode': 0, 'exitCodeHex': '0x00000000'}],
                 'finalCollectionCheckpoint': {'manifestSha256': manifest, 'collectionComplete': True}}
        result = {'restored': True, 'collectionComplete': True, 'outcomes': {'restoration': 'restored',
                  'game': {'status': 'normal_close', 'faultEvidence': []}}}
        self.assertEqual(qualification._shutdown(self.directory, state, result, 'se')['exitCode'], 0)
        log.write_bytes(b'alt bytes same size')
        with self.assertRaisesRegex(ValueError, 'differs from the manifest'):
            qualification._shutdown(self.directory, state, result, 'se')


if __name__ == '__main__':
    unittest.main()
