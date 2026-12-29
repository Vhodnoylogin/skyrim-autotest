import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from skyrim_autotest import owned_saves, qualification_saves, save_custody, save_protection


class QualificationSaveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.archive = self.root / 'relocated-qualification'
        self.saves = self.archive / 'test-profile' / 'saves'
        self.saves.mkdir(parents=True)
        self.run_id = '20261122-131415-a1b2c3'
        self.stem = 'Autotest_20261122_131415_a1b2c3_cycle_checkpoint'
        (self.saves / (self.stem + '.ess')).write_bytes(b'TESV_SAVEGAME fixture bytes')
        (self.saves / (self.stem + '.skse')).write_bytes(b'SKSE companion fixture bytes')
        profiles = self.root / 'original' / 'profiles'
        test_profile = profiles / ('Autotest-' + self.run_id)
        self.original_directory = test_profile / 'saves'
        self.game_root = self.root / 'original' / 'Skyrim'
        self.documents = self.root / 'Documents' / 'My Games'
        self.state = {'id': self.run_id, 'configuration': {'game_edition': 'se', 'profiles': str(profiles),
                      'game': str(self.game_root), 'skse_logs': str(self.root / 'unrelated-logs')},
                      'preflight': {'profile': 'Source', 'originalBridgeProfile': 'Original'},
                      'scenario': {'requireSaveCustody': True},
                      'ownedSaveDirectory': str(self.original_directory), 'testProfile': str(test_profile),
                      'testProfileName': test_profile.name,
                      'profileArchive': str(self.root / 'old-run-location' / self.run_id / 'test-profile')}
        self.result = {'id': self.run_id, 'outcomes': {'runId': self.run_id, 'originalSaves': 'unchanged'}}
        self.before = self.prepare_inventory('Skyrim Special Edition', profiles, separate_original=True)
        self.final = {'schemaVersion': 1, 'runId': self.run_id, 'status': 'unchanged',
                      'snapshot': copy.deepcopy(self.before['snapshot'])}
        self.sync_receipts()
        self.prepare_checkpoint('SkyrimSE.exe')

    def prepare_inventory(self, edition, profiles, separate_original):
        game_docs = self.documents / edition
        roots = {'source-profile': profiles / 'Source' / 'saves', 'documents-saves': game_docs / 'Saves',
                 'documents-mo2-alias': game_docs / '__MO_Saves'}
        if separate_original:
            roots['original-profile'] = profiles / 'Original' / 'saves'
        roots['source-profile'].mkdir(parents=True, exist_ok=True)
        roots['documents-saves'].mkdir(parents=True)
        (roots['documents-saves'] / 'accounting.vdf').write_bytes(b'synthetic metadata')
        if separate_original:
            (roots['original-profile'] / 'nested').mkdir(parents=True)
            (roots['original-profile'] / 'nested' / 'fixture.ess').write_bytes(b'unrelated synthetic save')
        return {'schemaVersion': 1, 'runId': self.run_id,
                'snapshot': save_custody.snapshot(roots, deadline=time.monotonic() + 5)}

    def sync_receipts(self, *, recompute=True):
        def write(name, value):
            raw = json.dumps(value, indent=2).encode('utf-8')
            (self.archive / name).write_bytes(raw)
            return {'file': name, 'sha256': hashlib.sha256(raw).hexdigest()}

        before = write('original-saves-before.json', self.before)
        self.final['before'] = before
        if recompute:
            self.final['difference'] = save_custody.compare(self.before['snapshot'], self.final['snapshot'])
        after = write('original-saves-final.json', self.final)
        self.state['saveCustody'] = {'status': 'unchanged', 'before': before, 'after': after,
                                     **save_protection._summary(self.final)}
        self.result['saveCustody'] = copy.deepcopy(self.state['saveCustody'])

    def prepare_checkpoint(self, exe):
        game = {'pid': 4242, 'birth': 134000000000000000, 'path': str(self.game_root / exe)}
        identity = {'editorId': 'QASmoke', 'formId': '0x00032AE7'}
        files = owned_saves.pair(self.saves, self.stem)
        record = {'requestedStem': self.stem, 'stem': self.stem, 'completed': True, 'ownedByAttempt': True,
                  'files': files, 'sourceGame': game, 'sourceWorldGeneration': 2, 'eventCursor': 20, 'cell': identity}
        intent = {'game': game, 'saveTag': 'cycle-checkpoint', 'stem': self.stem, 'files': files,
                  'directory': str(self.original_directory), 'destinationCell': identity,
                  'requestAttempted': True, 'acknowledged': True,
                  'receipt': {'queued': True, 'name': self.stem}}
        scene = {'playerLoaded': True, 'cell': identity | {'formType': 'CELL'}}
        transition = {'saveTag': 'cycle-checkpoint', 'ordinal': 1, 'completed': True, 'beforeGame': game,
                      'afterGame': game, 'worldGeneration': 3, 'loadIntent': intent, 'destinationCell': identity,
                      'cursorBefore': 31, 'cursor': 36, 'scene': scene,
                      'events': [{'seq': 33, 'topic': 'lifecycle', 'data': {'event': 'preLoadGame'}},
                                 {'seq': 35, 'topic': 'lifecycle', 'data': {'event': 'postLoadGame', 'loaded': True}}]}
        self.state.update(game=game, ownedSaves={'cycle-checkpoint': copy.deepcopy(record)},
                          ownedLoadTransition=copy.deepcopy(transition), ownedLoadHistory=[copy.deepcopy(transition)],
                          ownedWorldGeneration=3, gameplayBootstrap={'completed': True,
                          'loadedOwnedSave': 'cycle-checkpoint', 'scene': copy.deepcopy(scene),
                          'menus': {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}})
        self.state['ownedLoadTransition']['cursor'] += 1

    def verify(self):
        return qualification_saves.verify(self.archive, self.state, self.result)

    def test_unreadable_checkpoint_has_its_own_refusal(self):
        def unavailable(_directory, _stem, *, allow_pending=True):
            if allow_pending:
                return None
            raise PermissionError('checkpoint sharing violation')

        with patch.object(owned_saves, 'pair', side_effect=unavailable):
            with self.assertRaisesRegex(ValueError, 'pair could not be read: checkpoint sharing violation'):
                self.verify()

    def test_valid_archives_use_relocated_owned_saves_and_distinguish_absence(self):
        self.assertFalse(self.original_directory.exists())
        proof = self.verify()
        self.assertEqual(proof['originalSaves']['status'], 'unchanged')
        self.assertEqual(proof['originalSaves']['roots']['documents-mo2-alias']['afterState'], 'absent')
        self.assertEqual(proof['ownedCheckpoint']['loadEvents'], {'preLoadGame': 33, 'postLoadGame': 35})
        self.assertEqual(proof['ownedCheckpoint']['files'], owned_saves.pair(self.saves, self.stem))

    def test_vr_may_dedupe_the_same_original_and_source_profile(self):
        self.state['configuration']['game_edition'] = 'vr'
        self.state['preflight']['originalBridgeProfile'] = 'Source'
        self.state['preflight']['originalSelectedProfile'] = 'Source'
        self.before = self.prepare_inventory('Skyrim VR', Path(self.state['configuration']['profiles']), False)
        self.final['snapshot'] = copy.deepcopy(self.before['snapshot'])
        self.sync_receipts()
        self.prepare_checkpoint('SkyrimVR.exe')
        self.assertNotIn('original-profile', self.verify()['originalSaves']['roots'])

    def test_cold_vr_protects_the_persisted_profile_as_well_as_the_exclusive_source(self):
        self.state['configuration']['game_edition'] = 'vr'
        self.state['preflight'].update(originalBridgeProfile=None, originalSelectedProfile='Original')
        profiles = Path(self.state['configuration']['profiles'])
        original = self.before['snapshot']['roots']['original-profile']
        self.before = self.prepare_inventory('Skyrim VR', profiles, separate_original=False)
        self.before['snapshot']['roots']['original-profile'] = original
        self.final['snapshot'] = copy.deepcopy(self.before['snapshot'])
        self.sync_receipts()
        self.prepare_checkpoint('SkyrimVR.exe')
        self.assertIn('original-profile', self.verify()['originalSaves']['roots'])
        for substitute in (None, profiles / 'Unrelated' / 'saves'):
            with self.subTest(substitute=substitute):
                roots = self.before['snapshot']['roots']
                if substitute is None:
                    del roots['original-profile']
                else:
                    roots['original-profile'] = {**original, 'path': str(substitute)}
                self.final['snapshot'] = copy.deepcopy(self.before['snapshot'])
                self.sync_receipts()
                with self.assertRaisesRegex(ValueError, 'persisted MO2 profile at preflight'):
                    self.verify()

    def test_state_result_and_raw_bytes_must_link_to_exact_receipts(self):
        self.result['saveCustody']['after']['sha256'] = 'a' * 64
        with self.assertRaisesRegex(ValueError, 'jointly verified'):
            self.verify()
        self.result['saveCustody'] = copy.deepcopy(self.state['saveCustody'])
        with (self.archive / 'original-saves-before.json').open('ab') as stream:
            stream.write(b'\n')
        with self.assertRaisesRegex(ValueError, 'hash changed'):
            self.verify()

    def test_rehashed_receipts_cannot_claim_another_run_or_forge_unchanged(self):
        self.final['runId'] = 'another-run'
        self.sync_receipts()
        with self.assertRaisesRegex(ValueError, 'wrong schema or run ID'):
            self.verify()
        self.final['runId'] = self.run_id
        alias = self.final['snapshot']['roots']['documents-mo2-alias']
        alias['state'] = 'directory'
        self.sync_receipts(recompute=False)
        with self.assertRaisesRegex(ValueError, 'unchanged inventory'):
            self.verify()

    def test_receipts_reject_ambiguous_duplicate_json_keys_even_if_pinned(self):
        path = self.archive / 'original-saves-before.json'
        raw = path.read_bytes().replace(b'{', b'{"runId":"foreign",', 1)
        path.write_bytes(raw)
        self.state['saveCustody']['before']['sha256'] = hashlib.sha256(raw).hexdigest()
        self.result['saveCustody'] = copy.deepcopy(self.state['saveCustody'])
        with self.assertRaisesRegex(ValueError, 'duplicate JSON keys'):
            self.verify()

    def test_rehashed_wrong_scope_or_invalid_file_record_cannot_pass(self):
        self.before['snapshot']['roots']['documents-saves']['files']['accounting.vdf']['bytes'] = True
        self.final['snapshot'] = copy.deepcopy(self.before['snapshot'])
        self.sync_receipts()
        with self.assertRaisesRegex(ValueError, 'size or timestamp'):
            self.verify()
        for value in (self.before, self.final):
            value['snapshot']['roots']['documents-saves']['files']['accounting.vdf']['bytes'] = 1
            value['snapshot']['roots']['documents-mo2-alias']['path'] = str(self.root / '__MO_Saves')
        self.sync_receipts()
        with self.assertRaisesRegex(ValueError, 'Documents scope'):
            self.verify()

    def test_checkpoint_requires_real_matching_bytes_and_exact_file_headers(self):
        ess = self.saves / (self.stem + '.ess')
        ess.write_bytes(b'TESV_SAVEGAME substituted bytes')
        with self.assertRaisesRegex(ValueError, 'Archived checkpoint bytes'):
            self.verify()
        ess.write_bytes(b'wrong file header')
        pin = self.state['ownedSaves']['cycle-checkpoint']['files']['ess']
        pin.update(bytes=ess.stat().st_size, sha256=hashlib.sha256(ess.read_bytes()).hexdigest())
        with self.assertRaisesRegex(ValueError, 'header invalid'):
            self.verify()

    def test_checkpoint_refuses_hardlinked_archive_evidence(self):
        ess = self.saves / (self.stem + '.ess')
        foreign = self.root / 'different-archive.ess'
        ess.rename(foreign)
        os.link(foreign, ess)
        with self.assertRaisesRegex(ValueError, 'one regular file'):
            self.verify()

    def test_checkpoint_refuses_reparse_archive_evidence(self):
        ess = self.saves / (self.stem + '.ess')
        foreign = self.root / 'different-archive.ess'
        ess.rename(foreign)
        try:
            ess.symlink_to(foreign)
        except OSError as error:
            self.skipTest(f'File symlink creation unavailable: {error.winerror if os.name == "nt" else error.errno}')
        with self.assertRaisesRegex(ValueError, 'link or reparse point'):
            self.verify()

    def test_load_must_be_acknowledged_and_match_one_native_lifecycle(self):
        for transition in (self.state['ownedLoadTransition'], *self.state['ownedLoadHistory']):
            transition['loadIntent']['receipt']['name'] = 'a-different-checkpoint'
        with self.assertRaisesRegex(ValueError, 'acknowledgement'):
            self.verify()
        for transition in (self.state['ownedLoadTransition'], *self.state['ownedLoadHistory']):
            transition['loadIntent']['receipt']['name'] = self.stem
            transition['events'][1]['data']['success'] = False
        with self.assertRaisesRegex(ValueError, 'failed owned load'):
            self.verify()

    def test_archive_rejects_load_attempt_without_explicit_success(self):
        for loaded in (False, 1, None, 'true'):
            with self.subTest(loaded=loaded):
                for transition in (self.state['ownedLoadTransition'], *self.state['ownedLoadHistory']):
                    transition['events'][1]['data'].update(loaded=loaded, success=True)
                with self.assertRaisesRegex(ValueError, 'postLoadGame.loaded'):
                    self.verify()

    def test_load_must_keep_exact_process_next_generation_and_observed_cell(self):
        for transition in (self.state['ownedLoadTransition'], *self.state['ownedLoadHistory']):
            transition['afterGame']['birth'] += 1
        with self.assertRaisesRegex(ValueError, 'same-process'):
            self.verify()
        self.prepare_checkpoint('SkyrimSE.exe')
        self.state['ownedWorldGeneration'] += 1
        with self.assertRaisesRegex(ValueError, 'next world generation'):
            self.verify()
        self.prepare_checkpoint('SkyrimSE.exe')
        for transition in (self.state['ownedLoadTransition'], *self.state['ownedLoadHistory']):
            transition['scene']['cell']['formId'] = '0x00032AE6'
        self.state['gameplayBootstrap']['scene']['cell']['formId'] = '0x00032AE6'
        with self.assertRaisesRegex(ValueError, 'exact saved cell'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
