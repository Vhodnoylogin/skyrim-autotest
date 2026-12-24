"""Offline comparison with preserved synthetic Bridge state and journal bytes."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from skyrim_autotest import launch_lineage, launch_vfs, restart_budget, vfs_compare


LEFT = '20261124-120000-ab1234'
RIGHT = '20261124-120001-cd5678'
PLUGIN = 'SKSE/Plugins/Example.dll'


def pin(path=PLUGIN, byte='a', real=r'D:\Installed\Example.dll'):
    return {'path': path, 'sha256': byte * 64, 'real': real}


def write_archive(directory, state, journal):
    (directory / 'state.json').write_text(json.dumps(state, indent=2), encoding='utf-8')
    (directory / 'steps.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in journal), encoding='utf-8')


def archive(directory, run_id, pins, *, edition='se', restart=False, legacy=False, outcome='response-observed'):
    directory.mkdir()
    game = f'D:/Games/Skyrim{edition.upper()}'
    manager = {'pid': 51, 'birth': 123000000, 'path': r'C:\MO2\ModOrganizer.exe'}
    operation = 'autotest-' + run_id[-6:] + '0' * 26
    profile = 'Autotest-' + run_id
    configuration = {'game_edition': edition, 'game': game, 'mo2_exe': manager['path'], 'mods': r'C:\MO2\mods',
                     'profiles': r'C:\MO2\profiles', 'bridge_port': 8941}
    state = {'id': run_id, 'done': True, 'gameEdition': edition, 'configuration': configuration,
             'testProfileName': profile, 'testProfile': 'C:\\MO2\\profiles\\' + profile,
             'owned': [{'role': 'mo2', 'identity': manager}], 'launchIntents': {'game': {'at': 100., 'directory': game}}}
    if legacy:
        configuration.update(overwrite=r'C:\MO2\overwrite', staged_plugins=[{'destination': PLUGIN, 'sha256': 'a' * 64}])
        state['stagedPlugins'] = [{'destination': r'C:\MO2\overwrite\SKSE\Plugins\Example.dll', 'sha256': 'a' * 64}]
    else:
        configuration['vfs_pins'] = pins
    cfg = launch_lineage._configuration(state)
    context = {'serverBootId': 'archive-boot', 'instanceId': 'owned-instance', 'mo2Pid': manager['pid'],
               'profilesPath': cfg['profiles'], 'profile': profile, 'game': f'Skyrim{edition.upper()}', 'modsPath': cfg['mods']}
    if edition == 'se':
        context['bridgeVersion'] = '2.3.7'
    correlation = {'callerRunId': run_id, 'operationId': operation, 'serverBootId': context['serverBootId'],
                   'instanceId': context['instanceId'], 'manager': manager, 'profile': profile}
    target = {'runId': run_id, 'bridgePort': cfg['bridgePort'], 'manager': manager, 'context': context,
              'bridgeVersion': '2.3.7', 'operationId': operation, 'observedAt': 101.}
    entries = launch_vfs.plan(state)
    boundary = {'serverBootId': context['serverBootId'], 'instanceId': context['instanceId'], 'profile': profile,
                'profilePath': state['testProfile'], 'modCount': 2, 'modOrderSha256': '9' * 64,
                'pluginCount': 1, 'pluginOrderSha256': '8' * 64, 'bridgeMutation': {'generation': 3, 'active': False}}
    snapshot = {'state': 'no-observed-divergence', 'observations': {'before': boundary, 'after': deepcopy(boundary)},
                'nativeAtomic': False, 'diskAtomic': False, 'externalWritersTracked': False,
                'unobservedIntermediateChangesPossible': True, 'mappingRechecked': True}
    files = [{'path': entry['path'], 'status': 'not-found', 'winner': None, 'origins': [],
              'real': None, 'sha256': None, 'archive': None} if entry.get('absent') is True else
             {**entry, 'status': 'verified', 'winner': 'Test', 'origins': ['Test'], 'archive': None}
             for entry in entries]
    proof = {'schemaVersion': 1, 'runId': run_id, 'operationId': operation, 'bridgePort': cfg['bridgePort'],
             'observedAt': 102., 'planSha256': restart_budget.digest(entries), 'entries': entries,
             'observation': {'profile': profile, 'count': len(entries), 'complete': True, 'snapshot': snapshot, 'files': files}}
    reserved = {'at': 100., 'outcome': 'unknown', 'correlation': correlation,
                'prelaunchTargetRequired': True, 'prelaunchVfsRequired': True}
    if restart:
        reserved['ordinal'] = 1
    dispatch = {**reserved, 'outcome': outcome, 'prelaunchTarget': target, 'prelaunchVfs': proof}
    directory_scope = {}
    journal = []
    if restart:
        step = {'name': 'Restart owned save', 'tool': 'platform', 'args': {'operation': 'input.perform',
                'request': {'action': 'restart_game', 'saveTag': 'fixture', 'scope': 'owned-disposable-profile'}}}
        scenario = {'schemaVersion': 1, 'steps': [step]}
        plan = restart_budget.plan(scenario)
        planned, = plan['slots']
        state.update(scenario=scenario, ownedGameRestartBudget=plan, ownedGameRestartCount=1)
        history = {'ordinal': 1, 'startedAt': 99., 'expiresAt': 160., 'plannedStep': planned, 'skseDispatch': dispatch}
        state['gameRestartHistory'] = [history]
        directory_scope = {'scenarioStep': {'section': 'steps', 'index': 0, 'receiptId': '7' * 32, 'requestAttempt': 1}}
        journal.append({'kind': 'owned-game-restart-dispatch-reserved', 'at': 100., 'dispatch': reserved,
                        'plannedStep': planned, **directory_scope})
    else:
        state[edition + 'SkseDispatch'] = dispatch
    journal.extend(({'kind': 'skse-predispatch-bridge-verified', 'at': 102.5, **directory_scope, **target},
                    {'kind': 'skse-predispatch-vfs-verified', 'at': 103., **directory_scope, **proof}))
    if outcome == 'not-sent':
        dispatch['predispatchRefusal'] = 'deadline'
        journal.append({'kind': 'skse-predispatch-bridge-refused', 'at': 104., 'gate': 'deadline',
                        'operationId': operation, **directory_scope})
    elif outcome != 'unknown':
        loader = {'pid': 73, 'birth': 125000000, 'path': game + '/' + ('skse64_loader.exe' if edition == 'se' else 'sksevr_loader.exe')}
        launched = {'callerRunId': run_id, 'operationId': operation, 'operationRecordId': context['serverBootId'] + ':' + '5' * 32}
        key = context['serverBootId'] + ':p1'
        receipt = {'serverBootId': context['serverBootId'], 'binary': 'SKSE', 'op': 'run', 'key': key, **launched,
                   'started': True, 'applied': True, 'processHandleOwned': True, 'pid': loader['pid'],
                   'process': {'role': 'loader', 'evidence': 'startApplicationHandle', 'pid': loader['pid'],
                               'creationTime': loader['birth'], 'path': loader['path']}}
        if outcome == 'response-observed':
            journal.append({'kind': 'owned-game-restart-launch' if restart else 'mo2-launch',
                            'at': 104., 'result': receipt, **directory_scope})
        lineage = {'schemaVersion': 1, 'status': 'recorded', 'runId': run_id, 'configuration': cfg, 'intent': state['launchIntents']['game'],
                   'context': context, 'manager': manager, 'loader': loader, 'key': key, 'operation': launched}
        if outcome == 'operation-readback':
            lineage['receiptSource'] = 'bridge-operation-status'
        journal.append({'kind': 'launch-lineage-recorded', 'at': 105., 'loader': loader, 'key': key,
                        'context': context, **(directory_scope if outcome == 'response-observed' else {})})
        if restart:
            lineage['restartOrdinal'] = 1
            history['launchLineage'] = lineage
        else:
            state['launchLineage'] = lineage
        if outcome == 'operation-readback':
            journal.append({'kind': 'launch-recovery-observation', 'at': 106., 'outcome': 'closed-processes-bound',
                            'operationId': operation, **({'restartOrdinal': 1} if restart else {})})
    write_archive(directory, state, journal)
    return state, journal


class VfsCompareTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.left, self.right = root / 'left', root / 'right'

    def test_case_insensitive_scope_and_independent_content_and_winner_changes(self):
        other = 'SKSE/Plugins/Other.dll'
        archive(self.left, LEFT, [pin(other, real=r'D:\Installed\Other.dll'), pin(),
                                  pin('Meshes/left.nif', real=r'D:\Installed\left.nif')])
        archive(self.right, RIGHT, [pin(PLUGIN.lower(), 'a', r'D:\AnotherSource\Example.dll'),
                                    pin('Meshes/right.nif', real=r'D:\Installed\right.nif'),
                                    pin(other, 'b', 'd:/installed/Other.dll')], edition='vr')
        result = vfs_compare.compare(self.left, self.right)
        self.assertEqual(result['status'], 'verified', result)
        self.assertEqual([row['presence'] for row in result['paths']], ['only-left', 'only-right', 'both', 'both'])
        example, other = result['paths'][2:]
        self.assertFalse(example['contentChanged'])
        self.assertTrue(example['physicalWinnerChanged'])
        self.assertTrue(other['contentChanged'])
        self.assertFalse(other['physicalWinnerChanged'])

    def test_legacy_staged_v1_proof_and_whole_archive_fingerprints(self):
        archive(self.left, LEFT, [], legacy=True)
        first = vfs_compare.compare(self.left, self.left)
        self.assertEqual(first['status'], 'verified', first)
        self.assertFalse(first['paths'][0]['contentChanged'])
        self.assertFalse(first['paths'][0]['physicalWinnerChanged'])
        for name, filename in (('stateSha256', 'state.json'), ('journalSha256', 'steps.jsonl')):
            self.assertEqual(first['left'][name], hashlib.sha256((self.left / filename).read_bytes()).hexdigest())
        journal = self.left / 'steps.jsonl'
        journal.write_bytes(journal.read_bytes() + b'{"kind":"unrelated archival event"}\n')
        final = vfs_compare.compare(self.left, self.left)
        self.assertEqual(final['status'], 'verified', final)
        self.assertNotEqual(first['left']['journalSha256'], final['left']['journalSha256'])
        self.assertEqual(first['paths'], final['paths'])

    def test_verified_absence_is_distinct_from_present_and_undeclared(self):
        absent = {'path': PLUGIN, 'absent': True}
        archive(self.left, LEFT, [absent, {'path': 'Meshes/UnobservedOnRight.nif', 'absent': True}])
        archive(self.right, RIGHT, [pin()])
        comparison = vfs_compare.compare(self.left, self.right)
        self.assertEqual(comparison['status'], 'verified', comparison)
        undeclared, present = comparison['paths']
        self.assertEqual(undeclared['presence'], 'only-left')
        self.assertIsNone(undeclared['right'])
        self.assertIs(undeclared['left']['absent'], True)
        self.assertEqual(present['presence'], 'both')
        self.assertTrue(present['mappingChanged'])
        self.assertNotIn('contentChanged', present)
        self.assertNotIn('physicalWinnerChanged', present)
        same = vfs_compare.compare(self.left, self.left)
        self.assertEqual(same['status'], 'verified', same)
        self.assertTrue(all(row['mappingChanged'] is False for row in same['paths']))

    def test_distinct_restart_scope_and_readback_recovery(self):
        archive(self.left, LEFT, [pin()], restart=True, outcome='operation-readback')
        archive(self.right, RIGHT, [pin()], outcome='not-sent')
        result = vfs_compare.compare(self.left, self.right, left_restart_ordinal=1)
        self.assertEqual(result['status'], 'verified', result)
        self.assertEqual(result['left']['skseDispatch'], 'operation-readback')
        self.assertEqual(result['right']['skseDispatch'], 'not-sent')
        self.assertIn('recovery', result['left']['sourceLines'])
        self.assertIn('reservation', result['left']['sourceLines'])
        self.assertIn('refusal', result['right']['sourceLines'])
        missing = vfs_compare.compare(self.left, self.right, left_restart_ordinal=2)
        self.assertEqual(missing['status'], 'unverified', missing)
        self.assertNotIn('paths', missing)

    def test_missing_duplicate_late_or_wrong_scope_original_vfs_row_is_refused(self):
        state, rows = archive(self.left, LEFT, [pin()])
        archive(self.right, RIGHT, [pin()])
        target, vfs, launched, lineage = rows
        variants = [([target, launched, lineage], 'Missing original'),
                    ([target, vfs, vfs, launched, lineage], 'Duplicate original'),
                    ([target, launched, vfs, lineage], 'launch reply differs'),
                    ([target, {**vfs, 'scenarioStep': {}}, launched, lineage], 'different journal scope')]
        for journal, reason in variants:
            with self.subTest(reason=reason):
                write_archive(self.left, state, journal)
                result = vfs_compare.compare(self.left, self.right)
                self.assertEqual(result['status'], 'unverified', result)
                self.assertIn(reason, result['left']['reason'])
                self.assertEqual(result['right']['status'], 'verified')
                self.assertNotIn('paths', result)

    def test_self_consistent_tampering_and_malformed_input_fail_closed(self):
        state, journal = archive(self.left, LEFT, [pin()])
        archive(self.right, RIGHT, [pin()])
        proof = state['seSkseDispatch']['prelaunchVfs']
        proof['observation']['files'][0]['real'] = r'D:\PrivateEntry\SECRETMARKER.dll'
        journal[1].update(proof)
        write_archive(self.left, state, journal)
        result = vfs_compare.compare(self.left, self.right)
        self.assertEqual(result['status'], 'unverified', result)
        self.assertIn('reserved plan or Bridge snapshot', result['left']['reason'])
        self.assertNotIn('SECRETMARKER', json.dumps(result))

        (self.left / 'state.json').write_bytes(b'{"id":1,"id":2}')
        malformed = vfs_compare.compare(self.left, self.right)
        self.assertEqual(malformed['status'], 'unverified', malformed)
        self.assertIn('duplicate JSON key', malformed['left']['reason'])
        (self.left / 'state.json').unlink()
        missing = vfs_compare.compare(self.left, self.right)
        self.assertEqual(missing['status'], 'unverified', missing)
        self.assertIn('Could not read', missing['left']['reason'])

    def test_previous_archive_without_vfs_evidence_is_refused(self):
        state, journal = archive(self.left, LEFT, [pin()])
        archive(self.right, RIGHT, [pin()])
        state['seSkseDispatch'].pop('prelaunchVfs')
        state['seSkseDispatch'].pop('prelaunchVfsRequired')
        write_archive(self.left, state, [journal[0], *journal[2:]])
        result = vfs_compare.compare(self.left, self.right)
        self.assertEqual(result['status'], 'unverified', result)
        self.assertIn('No original', result['left']['reason'])
