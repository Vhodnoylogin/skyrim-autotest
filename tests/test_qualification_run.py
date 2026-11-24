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
        self.assertEqual(qualification._archived_source_proof(self.directory, pins)['files'], len(modules))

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
