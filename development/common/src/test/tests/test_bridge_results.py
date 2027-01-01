import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import bridge_save_receipts as receipts, owned_saves


class SaveArchiveTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        directory = Path(root) / 'run'
        directory.mkdir()
        mo2 = Path(root) / 'MO2'
        run = '20270102-003119-538aaf'
        self.source = mo2 / 'profiles' / ('Autotest-' + run) / 'saves'
        self.source.mkdir(parents=True)
        stem = 'Autotest_' + run.replace('-', '_') + '_first'
        self.ess = self.source / (stem + '.ess')
        files = {}
        for ext, raw in [('ess', b'TESV_SAVEGAME1'), ('skse', b'SKSE2')]:
            (self.source / (stem + '.' + ext)).write_bytes(raw)
            files[ext] = dict(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        self.record = dict(stem=stem, completed=True, ownedByAttempt=True, files=files)
        self.state = dict(id=run, ownedSaves={'first': self.record},
                          configuration=dict(mo2=str(mo2), profiles=str(mo2 / 'profiles'), bridge_environment='mo2-environment/1'))
        self.lease = self.state['environmentLease'] = dict(
            leaseId='a' * 32, state='prepared', runId=run, launchOperationId='launch',
            saveDirectory=str(self.source), ownedSaves={'mode': 'devbench-files'},
            checkpointLaunchOperationId='launch', pairs=receipts.completed_pairs(self.state))
        self.session = SimpleNamespace(dir=directory, state=self.state, save=lambda: None)

    def test_portable_proof_and_resumed_collection(self):
        self.assertEqual(receipts.collect(self.session), receipts.collect(self.session))
        receipts.confirm(self.session)
        with self.assertRaises(ValueError):
            receipts.archive_path(self.session.dir, self.state)
        self.lease.update(state='restored', clientReceiptAccepted=True)
        folder = receipts.archive_path(self.session.dir, self.state)
        self.ess.rename(self.ess.with_suffix('.hidden'))
        self.assertEqual(owned_saves.archived_pair(folder, self.record['stem']), self.record['files'])
        self.state['bridgeSaveArchive']['pairs'][0]['essBytes'] += 1
        with self.assertRaises(ValueError):
            receipts.archive_path(self.session.dir, self.state)

    def test_foreign_unconfirmed_or_changed_pair_is_never_published(self):
        for change in (dict(state='restored'), dict(saveDirectory=str(self.session.dir)),
                       dict(leaseId='../escape'), dict(pairs=[]), dict(checkpointLaunchOperationId='other')):
            with self.subTest(change=change), patch.dict(self.lease, change), self.assertRaises(ValueError):
                receipts.collect(self.session)
        with patch.dict(self.record, ownedByAttempt=False), self.assertRaises(ValueError):
            receipts.collect(self.session)
        self.ess.write_bytes(b'TESV_SAVEGAME2')
        with self.assertRaises(ValueError):
            receipts.collect(self.session)
        self.assertFalse((self.session.dir / 'saves').exists())

    def test_interrupted_save_has_a_separate_recovery_copy_and_no_load_proof(self):
        stem = self.record['stem']
        game = dict(pid=111, birth=999)
        request = dict(action='save', name=stem)
        self.record.clear()
        self.record.update(completed=False, ownedByAttempt=True, requestedStem=stem, sourceGame=game,
                           saveRequest=request, saveAcknowledgement=dict(request, queued=True))
        self.state.update(result='failed', game=game, launchLineage=dict(
            operation=dict(operationId='launch'), certificate=dict(finalNative=dict(game=game))))
        with self.assertRaises(ValueError):
            receipts.collect(self.session)
        self.state['manualRecovery'] = {'trigger':'recovery'}
        for fields in [dict(sourceGame=dict(pid=2)), dict(ownedByAttempt=False), dict(saveAcknowledgement={}),
                       dict(requestedStem='another'), dict(saveRequest={})]:
            with patch.dict(self.record, fields), self.assertRaises(ValueError):
                receipts.collect(self.session)
        with patch.dict(self.lease, launchOperationId='other'), self.assertRaises(ValueError):
            receipts.return_pairs(self.state, self.lease['pairs'])
        with patch.dict(self.state, result='passed'), self.assertRaises(ValueError):
            receipts.collect(self.session)
        with self.assertRaises(ValueError):
            receipts.return_pairs(self.state, [])
        self.assertEqual(receipts.collect(self.session)['pairs'], self.lease['pairs'])
        receipts.confirm(self.session)
        self.assertEqual(self.state['bridgeRecoveredSaves']['directory'], 'recovered-saves')
        self.assertNotIn('bridgeSaveArchive', self.state)
        self.assertFalse(self.record['completed'])
        self.lease.update(state='restored', clientReceiptAccepted=True)
        with self.assertRaises(ValueError):
            receipts.archive_path(self.session.dir, self.state)

    def test_never_replace_existing_results(self):
        dest = self.session.dir / 'saves'
        dest.mkdir()
        sentinel = dest / 'keep.txt'
        sentinel.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            receipts.collect(self.session)
        self.assertEqual(sentinel.read_bytes(), b'keep')

    def test_distinct_checkpoints_follow_the_process_that_created_the_pair(self):
        from copy import deepcopy
        def launch(op, pid):
            return dict(operation=dict(operationId=op), certificate=dict(finalNative=dict(game=dict(pid=pid))))
        self.record['sourceGame'] = dict(pid=100)
        self.state.update(launchLineage=launch('initial',100), gameRestartHistory=[dict(launchLineage=launch('launch',200))])
        receipts.collect(self.session)
        self.lease.update(state='restored',clientReceiptAccepted=True, checkpoints=[
            dict(launchOperationId=op, pairs=deepcopy(self.lease['pairs'])) for op in ('initial', 'launch')])
        result = dict(bridgeSaveArchive=self.state['bridgeSaveArchive'],bridgeEnvironment=deepcopy(self.lease))
        receipts.verify_checkpoints(self.state, result)
        for change in (dict(launchOperationId='launch'),dict(pairs=[])):
            with patch.dict(self.lease['checkpoints'][0], change), self.assertRaises(ValueError):
                receipts.verify_checkpoints(self.state,result)
