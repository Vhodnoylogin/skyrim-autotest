"""Offline candidate leases; fake native evidence never launches an application."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import polygon as m
from qualification_full_cycle import CONTRACT, testing_for


FAKE_RUNNER = '''
import json, os
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
def processes():
 rows=[{'name':'python.exe','pid':os.getpid()}]
 if os.environ.get('OFFLINE_FOREIGN_GAME'): rows.append({'name':'SkyrimVR.exe','pid':100})
 if os.environ.get('OFFLINE_UNKNOWN_PID'):
  rows.append({'name':os.environ.get('OFFLINE_UNKNOWN_NAME','python.exe'),'pid':int(os.environ['OFFLINE_UNKNOWN_PID'])})
 return rows
native=SimpleNamespace(processes=processes, identity=lambda pid: {'pid':pid,'birth':1,'path':'offline-worker'} if pid==os.getpid() else None, alive=lambda ident:bool(os.environ.get('OFFLINE_NATIVE_ALIVE')), SessionMutex=nullcontext)
GAME_NAMES={'skyrimvr.exe','skyrimse.exe','sksevr_loader.exe','skse64_loader.exe'}
VR_ACTIVE_NAMES={'vrserver.exe','vrwebhelper.exe'}
P=SimpleNamespace()
def configure(config):
 global C
 C=config
 P.mo2_ini=Path(config['ini'])
def request(port,route,*args,**kwargs):
 if route=='run' and C.get('offlineWireMarker'):
  Path(C['offlineWireMarker']).write_text('transport entered')
  if C.get('offlineWireError'): raise ValueError('Offline failure after transport entry')
 return {}
def recover(): pass
def run(profile,scenario_file,**kwargs):
 scenario=json.loads(Path(scenario_file).read_text())
 if scenario.get('offlineLateHold'):
  import sqlite3
  with sqlite3.connect(scenario['offlineLateHold']) as con:
   con.execute("INSERT INTO pipeline_holds VALUES('foreign-hold','Offline late hold')")
 if scenario.get('offlineExpireBeforeRequest'):
  import qualification
  qualification.time=SimpleNamespace(time=lambda:1e12)
 try:
  if not scenario.get('zeroStart'): request(1,'run')
 except Exception as error:
  if C.get('offlineDispatchError'):
   exception_type=type(error)
   Path(C['offlineDispatchError']).write_text(exception_type.__module__+'.'+exception_type.__name__)
  raise
 if scenario.get('secondLaunch'): request(1,'run')
 run=Path(C['runtime'])/'runs'/'offline'
 run.mkdir(parents=True)
 archive=run/'test-profile'
 archive.mkdir()
 (archive/'settings.ini').write_text('preserved')
 game={'pid':42,'birth':43,'path':'offline-game'}
 state={'id':'offline','runner':native.identity(os.getpid()),'order':kwargs['order'],'done':True,'restored':True,'restoreErrors':[],
  'profileArchive':str(archive),'testProfile':str(run/'removed-profile'),
  'owned':[{'role':'game','identity':game}],'game':game,'ownedGameRestartCount':0}
 if scenario.get('offlineVRRetirement'):
  vr={'pid':23276,'birth':50,'path':'C:/SteamVR/vrwebhelper.exe'}
  proof={'schemaVersion':1,'status':'exited','handleRetained':True,'identityVerified':True,
         'identity':vr,'expectedIdentity':vr}
  retirement={'identity':vr,'reason':'exact-exit','proof':proof,
              'initialExitObservation':proof,'confirmationExitObservation':proof}
  state['owned'].append({'role':'vr','identity':vr})
  state['vrProcessCustody']={'retired':[retirement]}
  event={'kind':'vr-exact-identity-retired','retirement':retirement,'replacementNotOwned':True}
  if scenario['offlineVRRetirement']=='mismatch':
   event['retirement']={**retirement,'identity':{**vr,'birth':51}}
  if scenario['offlineVRRetirement']!='missing-journal':
   (run/'steps.jsonl').write_text(json.dumps(event)+'\\n')
 if scenario.get('zeroStart'):
  state.update(owned=[],game=None,launchIntents={'vr':{}})
  if scenario.get('ambiguousIntent'): state['launchIntents']['game']={}
 (run/'state.json').write_text(json.dumps(state))
 checks=[{'name':'tool-check','result':'failed' if scenario.get('failCheck') else 'passed'}]
 checks.extend({'name':step['name'],'result':'observed'} for step in scenario['steps'] if step.get('observe'))
 outcome='failed' if scenario.get('failExecution') else 'passed'
 if scenario.get('blocked') or scenario.get('zeroStart'):
  outcome='blocked'
  checks=[]
 (run/'result.json').write_text(json.dumps({'id':'offline','restored':True,'restoreErrors':[],'result':outcome,'checks':checks,
  'collectionComplete':not scenario.get('incompleteCollection')}))
 return scenario.get('returncode',int(outcome!='passed'))
'''


class QualificationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.p = m.Polygon(self.root)
        self.candidate = self.root / 'candidate'
        pkg = self.candidate / 'skyrim_autotest'
        pkg.mkdir(parents=True)
        (pkg / '__init__.py').write_text('')
        (pkg / 'runner.py').write_text(FAKE_RUNNER)
        (pkg / 'config.py').write_text('import json\nfrom pathlib import Path\ndef load(p): return json.loads(Path(p).read_text())\n')
        (pkg / 'scenarios.py').write_text('def validate(s): return None\n')
        (pkg / 'restart_budget.py').write_text("def plan(s): return {'maximum':0}\n")
        self.ini = self.root / 'mo2.ini'
        self.ini.write_text('selected_profile=Core\n')
        self.host = {'executor': str(self.root / 'old-executor'), 'other': 'preserved'}
        m.write(self.p.local / 'config.json', self.host)
        self.config = {'runtime': str(self.root / 'runtime'), 'ini': str(self.ini)}
        self.scenario = {'schemaVersion': 1, 'steps': [{'name': 'tool-check', 'tool': 'inspect',
                          'args': {'kind': 'state'}, 'assert': [{'path': 'ready', 'equals': True}]}]}
        m.write(self.root / 'config.json', self.config)
        m.write(self.root / 'scenario.json', self.scenario)
        self.order = {'schemaVersion': 1, 'id': 'tool-order', 'mode': 'automatic', 'sourceThreadId': 'root',
                      'sourceChat': 'autotest', 'subject': 'Executor qualification', 'purpose': 'Tool checks',
                      'profile': 'Core', 'config': 'config.json', 'scenario': 'scenario.json', 'inputs': [],
                      'collect': ['tool evidence'], 'testing': {'start': {'kind': 'check', 'name': 'tool-check'},
                                  'checks': [{'name': 'tool-check', 'role': 'subject'}]}}
        m.write(self.root / 'order.json', self.order)
        self.owner = self.root / 'owner.txt'
        self.owner.write_text('One tool qualification start only')
        m.write(self.root / 'accounting.json', {'cumulativeActualGameStarts': 10, 'verifiedBy': 'offline', 'reason': 'Offline fixture'})
        self.request = {'schemaVersion': 1, 'kind': 'tool-qualification', 'id': 'candidate-one',
                        'order': 'order.json', 'executor': str(self.candidate), 'maximumActualGameStarts': 1,
                        'maximumWallSeconds': 900, 'deadlineUtc': time.time()+1800,
                        'cumulativeActualGameStartsBefore': 10, 'verifiedBy': 'offline', 'reason': 'Offline only',
                        'launchAccounting': {'path': 'accounting.json', 'sha256': m.digest(self.root/'accounting.json')},
                        'ownerAuthorization': {'threadId': 'root', 'messageId': 'human',
                         'path': str(self.owner), 'sha256': m.digest(self.owner), 'verifiedBy': 'offline',
                         'quote': self.owner.read_text()}}
        self.path = self.root / 'qualification.json'

    def register(self):
        m.write(self.path, self.request)
        return self.p.register_qualification(self.path)

    def test_single_candidate_execution_preserves_host_and_retains_old_queue_barrier(self):
        self.register()
        self.assertTrue(self.p.qualification_check('candidate-one')['validated'])
        packet = self.p.qualification_run('candidate-one')
        self.assertEqual(packet['actualGameStarts'], 1)
        self.assertEqual(packet['cumulativeActualGameStartsAfter'], 11)
        self.assertFalse(packet['globalProviderQualified'])
        self.assertEqual(m.read(self.p.local/'config.json'), self.host)
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)
        self.assertIsNone(self.p.claim())
        self.assertFalse(self.p.pending())
        with self.assertRaisesRegex(ValueError, 'only once'):
            self.p.qualification_run('candidate-one')

    def test_hold_added_during_setup_refuses_first_skse_request(self):
        self.scenario['offlineLateHold'] = str(self.p.db)
        m.write(self.root / 'scenario.json', self.scenario)
        self.register()
        packet = self.p.qualification_run('candidate-one')
        folder = self.p.local / 'qualifications/candidate-one'
        self.assertEqual(packet['status'], 'running')
        self.assertFalse((folder / 'launch-intent.json').exists())
        self.assertIn('requires its own exclusive lease and no other holds',
                      (folder / 'executor.log').read_text(encoding='utf-8'))
        self.assertEqual({row['id'] for row in self.p.pipeline_status()['holds']},
                         {'foreign-hold', 'qualification-candidate-one'})

    def typed_dispatch_fixture(self, *, transport_error=False):
        path = self.candidate / 'skyrim_autotest/launch_receipts.py'
        path.write_text('class DispatchNotSent(RuntimeError): pass\n', encoding='utf-8')
        marker = self.root / 'wire-post.txt'
        observed = self.root / 'request-error.txt'
        self.config.update(offlineWireMarker=str(marker), offlineWireError=transport_error,
                           offlineDispatchError=str(observed))
        m.write(self.root / 'config.json', self.config)
        return marker, observed

    def test_expired_lease_is_typed_before_transport_entry(self):
        marker, observed = self.typed_dispatch_fixture()
        self.scenario['offlineExpireBeforeRequest'] = True
        m.write(self.root / 'scenario.json', self.scenario)
        self.register()
        self.p.qualification_run('candidate-one')
        folder = self.p.local / 'qualifications/candidate-one'
        self.assertFalse(marker.exists())
        self.assertFalse((folder / 'launch-intent.json').exists())
        self.assertEqual(observed.read_text(encoding='utf-8'), 'skyrim_autotest.launch_receipts.DispatchNotSent')
        self.assertIn('Qualification launch budget exhausted', (folder / 'executor.log').read_text(encoding='utf-8'))

    def test_error_from_original_transport_is_not_typed_as_unsent(self):
        marker, observed = self.typed_dispatch_fixture(transport_error=True)
        self.register()
        self.p.qualification_run('candidate-one')
        folder = self.p.local / 'qualifications/candidate-one'
        self.assertEqual(marker.read_text(encoding='utf-8'), 'transport entered')
        self.assertTrue((folder / 'launch-intent.json').exists())
        self.assertEqual(observed.read_text(encoding='utf-8'), 'builtins.ValueError')
        self.assertIn('Offline failure after transport entry', (folder / 'executor.log').read_text(encoding='utf-8'))

    def test_registration_binds_the_exact_order_bytes_it_parsed(self):
        original_digest = m.digest
        order_path = self.root / 'order.json'

        def drift(path):
            return 'f' * 64 if Path(path) == order_path else original_digest(path)

        with patch.object(m, 'digest', side_effect=drift):
            with self.assertRaisesRegex(ValueError, 'Qualification input changed'):
                self.register()
        with self.assertRaisesRegex(ValueError, 'Unknown qualification'):
            self.p.qualification_show('candidate-one')

    def test_registration_does_not_rebaseline_a_changed_order_input(self):
        original_digest = m.digest
        profile_file = self.root / 'modlist.txt'
        profile_file.write_bytes(b'+Approved\n')
        self.order['inputs'] = [{'path': profile_file.name, 'sha256': original_digest(profile_file)}]
        m.write(self.root / 'order.json', self.order)

        def drift(path):
            observed = original_digest(path)
            if Path(path) == profile_file:
                profile_file.write_bytes(b'+Changed\n')
            return observed

        with patch.object(m, 'digest', side_effect=drift):
            self.register()
        with self.assertRaisesRegex(ValueError, 'Qualification pin changed'):
            self.p.qualification_verify(self.p.qualification_show('candidate-one'))

    def test_full_cycle_checks_named_profile_and_collects_exact_bytes(self):
        self.request['scenarioContract'] = CONTRACT
        self.config.update(game_edition='se', profiles=str(self.root / 'profiles'),
                           mo2_ini=str(self.root / 'ModOrganizer.ini'))
        self.order['profile'] = 'Off-active source'
        profile = Path(self.config['profiles']) / self.order['profile']
        profile.mkdir(parents=True)
        required = [Path(self.config['mo2_ini']),
                    *(profile / name for name in ('modlist.txt', 'plugins.txt', 'loadorder.txt'))]
        for path in required:
            path.write_text('fixture\n', encoding='utf-8')
        self.order['inputs'] = [{'path': str(path), 'sha256': m.digest(path)} for path in required]
        self.order['profileSelection'] = {'mode': 'exclusive', 'authority': 'owner',
                                         'reason': 'Offline fixture',
                                         'ownerAuthorization': dict(self.request['ownerAuthorization'], messageId='other')}
        self.order['testing'] = testing_for(self.config, self.scenario)
        scenario_bytes = json.dumps(self.scenario, indent=3).replace('\n', '\r\n').encode('ascii') + b'\r\n'
        (self.root / 'scenario.json').write_bytes(scenario_bytes)
        m.write(self.root / 'config.json', self.config)
        m.write(self.root / 'order.json', self.order)
        with self.assertRaisesRegex(ValueError, 'same direct owner evidence'):
            self.register()
        self.order['profileSelection']['ownerAuthorization'] = self.request['ownerAuthorization']
        m.write(self.root / 'order.json', self.order)
        (self.candidate / 'run.py').write_text('''import json, sys
assert sys.argv[3:6] == ['config-check', '--qualification', '--profile']
assert sys.argv[6:8] == ['Off-active source', '--scenario']
print(json.dumps({'configurationValid': True, 'scenarioValid': True, 'reservedRestarts': 0,
                  'qualificationInputs': {'edition': 'se'},
                  'qualificationProfile': {'edition': 'se', 'profile': 'Off-active source'}}))
''', encoding='utf-8')
        from qualification_full_cycle import _scenario_digest
        # The fake executor has one harmless step. The contract's production
        # three-scenario allowlist is tested separately on the canonical shapes.
        with patch.dict('qualification_full_cycle.CANONICAL_SCENARIOS', se={_scenario_digest(self.scenario)}):
            self.register()
        self.assertTrue(self.p.qualification_check('candidate-one')['validated'])
        packet = self.p.qualification_run('candidate-one')
        folder = self.p.local / 'qualifications/candidate-one'
        self.assertEqual((folder / 'scenario.json').read_bytes(), scenario_bytes)
        self.assertIn('qualificationProfile', m.read(folder / 'qualification-inputs.json'))
        self.assertEqual(m.read(folder / 'profile-selection.json')['sourceProfile'], 'Off-active source')
        self.assertEqual(m.read(packet['fullCycleVerification']['path'])['qualification'], 'not-qualified')
        row = self.p.qualification_show('candidate-one')
        self.assertFalse(self.p.qualification_successful_result(json.loads(row['request']), packet))
        self.assertEqual(packet['actualGameStarts'], 1)
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)

    def test_full_cycle_verdict_is_bound_to_run_and_frozen_scenario(self):
        run = self.root / '20261122-145454-00f234'
        original = 'a' * 64
        plan = {'scenarioContract': CONTRACT, 'configuration': {'game_edition': 'vr'},
                'scenarioSha256': original}
        proof_names = ('executor-build', 'run-lifecycle', 'owned-launch', 'playable-world',
                       'loaded-modules', 'declared-gameplay', 'vr-physical-gameplay',
                       'owned-and-original-saves', 'shutdown-and-restoration')
        proof = {'schemaVersion': 1, 'edition': 'vr', 'qualification': 'verified', 'runId': run.name,
                 'scenarioSha256': original, 'checks': [{'name': name, 'status': 'verified'} for name in proof_names]}
        review = self.root / 'full-cycle-verification.json'
        m.write(review, proof)
        pin = {'path': str(review), 'sha256': m.digest(review)}
        packet = {'runDirectory': str(run), 'fullCycleVerification': pin, 'files': [pin],
                  'executionOutcome': 'passed', 'actualGameStarts': 1, 'restored': True,
                  'testResult': {'testingStarted': True, 'coverage': {'checks': [
                      {'name': 'controller jump changes height', 'role': 'unknown', 'status': 'unavailable'}]}}}
        with patch('qualification_full_cycle.scenario_variant', return_value='base'):
            self.assertTrue(self.p.qualification_successful_result(plan, packet))
            self.assertFalse(self.p.qualification_successful_result(dict(plan, scenarioSha256='b' * 64), packet))
            self.assertFalse(self.p.qualification_successful_result(plan, dict(packet, runDirectory=str(run) + 'e')))
            m.write(review, dict(proof, runId='20261122-145454-000000'))
            self.assertFalse(self.p.qualification_successful_result(plan, packet))

    def test_timed_full_cycle_release_joins_original_dispatch_pins(self):
        from qualification_full_cycle import _scenario_digest, TIMED_VARIANT

        run = self.root / '20261122-145454-00f234'
        original = 'a' * 64
        profiles = self.root / 'MO2' / 'profiles'
        source = profiles / self.order['profile']
        ini = self.root / 'MO2' / 'ModOrganizer.ini'
        order_hashes = {name: 'd' * 64 for name in ('modlist.txt', 'plugins.txt', 'loadorder.txt')}
        order = {**self.order, 'inputs': [{'path': str(source / name), 'sha256': digest}
                                         for name, digest in order_hashes.items()]
                 + [{'path': str(ini), 'sha256': 'e' * 64}]}
        plan = {'scenarioContract': CONTRACT, 'scenario': self.scenario,
                'configuration': {'game_edition': 'se', 'profiles': str(profiles), 'mo2_ini': str(ini)},
                'order': str(self.root / 'order.json'), 'orderData': order, 'scenarioSha256': original}
        profile = {'edition': 'se', 'profile': order['profile'], 'sourcePath': str(source),
                   'sourceHashes': order_hashes, 'moduleSha256': {'devbench.dll': 'f' * 64}}
        review_path = self.root / 'full-cycle-verification.json'
        inputs_path = self.root / 'qualification-inputs.json'
        fields = {'configurationSha256': 'b' * 64, 'scenarioPlanSha256': _scenario_digest(self.scenario),
                  'scenarioBytesSha256': original, 'executorSourceSha256': 'c' * 64}
        names = ('executor-build', 'run-lifecycle', 'owned-launch', 'playable-world',
                 'loaded-modules', 'declared-gameplay', 'inventory-movie-admission',
                 'owned-and-original-saves', 'shutdown-and-restoration', 'prelaunch-vfs', 'native-timed-example')
        review = {'schemaVersion': 1, 'edition': 'se', 'qualification': 'verified', 'runId': run.name,
                  'scenarioSha256': original, 'variant': TIMED_VARIANT,
                  'checks': [{'name': name, 'status': 'verified'} for name in names]}
        for extra_pins in ({}, {'qualificationProfileSha256': _scenario_digest(profile)}):
            verified_fields = [*fields, *extra_pins]
            inputs = {'schemaVersion': 1, **fields, **extra_pins}
            m.write(inputs_path, {'runInputPins': inputs, 'qualificationProfile': profile})
            inputs_pin = {'path': str(inputs_path), 'sha256': m.digest(inputs_path)}
            for overrides, observed_fields, accepted in (
                    ({}, verified_fields, True), ({'configurationSha256': 'e' * 64}, verified_fields, False),
                    ({}, verified_fields[:-1], False)):
                with self.subTest(extra_pins=extra_pins, overrides=overrides, observed_fields=observed_fields):
                    m.write(review_path, {**review, 'checks': [*review['checks'], {
                        'name': 'dispatch-inputs', 'status': 'verified',
                        'evidence': {**inputs, **overrides, 'verifiedFields': observed_fields}}]})
                    review_pin = {'path': str(review_path), 'sha256': m.digest(review_path)}
                    packet = {'runDirectory': str(run), 'fullCycleVerification': review_pin, 'fullCycleInputs': inputs_pin,
                              'files': [review_pin, inputs_pin], 'executionOutcome': 'passed', 'actualGameStarts': 1,
                              'restored': True, 'testResult': {'testingStarted': True}}
                    with patch.dict('qualification_full_cycle._TIMED_SCENARIOS', se={_scenario_digest(self.scenario)}):
                        self.assertEqual(self.p.qualification_successful_result(plan, packet), accepted)
                        self.assertFalse(self.p.qualification_successful_result(plan, dict(packet, files=[review_pin])))

    def unknown_accounting_fixture(self):
        prior = self.root / 'prior-packet.json'
        m.write(prior, {'schemaVersion': 1, 'kind': 'tool-qualification-result',
                       'id': 'prior-ended', 'actualGameStarts': 1,
                       'cumulativeActualGameStartsBefore': None,
                       'cumulativeActualGameStartsAfter': None, 'files': []})
        reference = {'path': str(prior), 'sha256': m.digest(prior)}
        with self.p.connect() as con:
            con.execute("INSERT INTO qualifications VALUES('prior-ended','{}','recorded',NULL,?)",
                        (json.dumps(reference),))
        self.request['cumulativeActualGameStartsBefore'] = None
        review = {'cumulativeActualGameStarts': None, 'verifiedBy': 'offline-reviewer',
                  'reason': 'Prior cumulative history is unresolved; one new start is independently bounded',
                  'accountingStatus': 'historical_unknown', 'historyPins': [reference]}
        self.write_accounting(review)
        return review, prior

    def write_accounting(self, review):
        m.write(self.root / 'accounting.json', review)
        self.request['launchAccounting']['sha256'] = m.digest(self.root / 'accounting.json')

    def test_unknown_history_preserves_null_cumulative_and_exact_current_start(self):
        _, prior = self.unknown_accounting_fixture()
        self.register()
        packet = self.p.qualification_run('candidate-one')
        self.assertEqual(packet['actualGameStarts'], 1)
        self.assertIsNone(packet['cumulativeActualGameStartsBefore'])
        self.assertIsNone(packet['cumulativeActualGameStartsAfter'])
        self.assertIn({'path': str(prior), 'sha256': m.digest(prior)}, packet['files'])
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)
        self.assertEqual(self.p.qualification_collect('candidate-one'), packet)
        prior.write_text('{}')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            self.p.qualification_collect('candidate-one')

    def test_unknown_history_never_becomes_zero_before_native_admission(self):
        self.unknown_accounting_fixture()
        self.register()
        with patch('qualification.subprocess.run', side_effect=subprocess.TimeoutExpired('child', 900)):
            packet = self.p.qualification_run('candidate-one')
        self.assertEqual(packet['actualGameStarts'], 0)
        self.assertIsNone(packet['cumulativeActualGameStartsBefore'])
        self.assertIsNone(packet['cumulativeActualGameStartsAfter'])
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)

    def test_unknown_accounting_requires_explicit_null_and_nonempty_reviewed_history(self):
        review, _ = self.unknown_accounting_fixture()
        for key in ('cumulativeActualGameStarts', 'accountingStatus', 'historyPins', 'reason'):
            with self.subTest(key=key):
                changed = dict(review)
                del changed[key]
                self.write_accounting(changed)
                with self.assertRaises(ValueError):
                    self.register()
        self.write_accounting(review)
        del self.request['cumulativeActualGameStartsBefore']
        with self.assertRaisesRegex(ValueError, 'baseline required'):
            self.register()

    def test_unknown_accounting_rejects_false_known_unregistered_and_duplicate_history(self):
        review, prior = self.unknown_accounting_fixture()
        original = prior.read_bytes()
        for variant in ('known', 'unregistered', 'duplicate', 'bad-hash'):
            with self.subTest(variant=variant):
                prior.write_bytes(original)
                changed = json.loads(json.dumps(review))
                with self.p.connect() as con:
                    con.execute("UPDATE qualifications SET packet=? WHERE id='prior-ended'",
                                (json.dumps(review['historyPins'][0]),))
                if variant in ('known', 'unregistered'):
                    data = m.read(prior)
                    if variant == 'known':
                        data['cumulativeActualGameStartsAfter'] = 11
                    else:
                        data['id'] = 'not-registered'
                    m.write(prior, data)
                    changed['historyPins'][0]['sha256'] = m.digest(prior)
                    with self.p.connect() as con:
                        con.execute("UPDATE qualifications SET packet=? WHERE id='prior-ended'",
                                    (json.dumps(changed['historyPins'][0]),))
                elif variant == 'duplicate':
                    changed['historyPins'] *= 2
                else:
                    changed['historyPins'][0]['sha256'] = '0'*64
                self.write_accounting(changed)
                with self.assertRaises(ValueError):
                    self.register()

    def test_unknown_history_is_frozen_before_dispatch_and_does_not_add_launch_budget(self):
        _, prior = self.unknown_accounting_fixture()
        self.scenario['secondLaunch'] = True
        m.write(self.root / 'scenario.json', self.scenario)
        self.register()
        original = prior.read_bytes()
        prior.write_bytes(original + b' ')
        with self.assertRaisesRegex(ValueError, 'pin changed'):
            self.p.qualification_run('candidate-one')
        prior.write_bytes(original)
        packet = self.p.qualification_run('candidate-one')
        self.assertEqual(packet['status'], 'running')
        self.assertIn('launch budget exhausted',
                      (self.p.local / 'qualifications/candidate-one/executor.log').read_text())

    def test_successful_current_qualification_can_finish_without_rewriting_unknown_history(self):
        self.unknown_accounting_fixture()
        packet = self.release_fixture()
        self.assertIsNone(packet['cumulativeActualGameStartsAfter'])
        self.assertEqual(self.release()['status'], 'released')
        self.assertIsNone(self.p.qualification_collect('candidate-one')['cumulativeActualGameStartsAfter'])
        self.assertIsNone(m.read(self.root / 'prior-packet.json')['cumulativeActualGameStartsAfter'])

    def test_invalid_known_accounting_types_remain_rejected(self):
        for baseline in (-1, False, '0', 0.0):
            with self.subTest(baseline=baseline):
                self.request['cumulativeActualGameStartsBefore'] = baseline
                with self.assertRaisesRegex(ValueError, 'baseline required'):
                    self.register()

    def test_existing_hold_survives_registration_and_blocks_dispatch(self):
        self.p.hold_pipeline('old', 'Recovery review')
        self.register()
        with self.assertRaisesRegex(ValueError, 'no other holds'):
            self.p.qualification_run('candidate-one')
        self.assertEqual(self.p.qualification_show('candidate-one')['status'], 'prepared')
        self.assertEqual(len(self.p.pipeline_status()['holds']), 2)

    def test_immutable_candidate_config_scenario_owner_and_host_pins(self):
        for index, file in enumerate(['candidate/skyrim_autotest/runner.py', 'config.json', 'scenario.json', 'owner.txt', 'local/skyrim-polygon/config.json']):
            with self.subTest(file=file):
                if index == 0:
                    self.register()
                path = self.root / file
                before = path.read_bytes()
                path.write_bytes(before+b' ')
                with self.assertRaises(ValueError):
                    self.p.qualification_run('candidate-one')
                path.write_bytes(before)
        (self.candidate / 'new.py').write_text('# inventory drift')
        with self.assertRaisesRegex(ValueError, 'inventory changed'):
            self.p.qualification_run('candidate-one')

    def test_registration_is_idempotent_and_rejects_changed_request(self):
        self.register()
        self.assertTrue(self.p.register_qualification(self.path)['duplicate'])
        self.request['reason'] = 'Changed'
        with self.assertRaisesRegex(ValueError, 'immutable'):
            self.register()

    def test_live_owner_blocks_registration(self):
        with self.p.connect() as con:
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES('live','automatic','s','o','running',1,'{}')")
        with self.assertRaisesRegex(ValueError, 'Recover existing owner'):
            self.register()

    def test_restarts_and_mod_workflows_are_not_accepted(self):
        self.scenario['steps'][0]['args'] = {'operation': 'input.perform', 'request': {'action': 'restart_game'}}
        m.write(self.root/'scenario.json', self.scenario)
        with self.assertRaisesRegex(ValueError, 'forbids restarts'):
            self.register()
        self.order['schemaVersion'] = 2
        m.write(self.root/'order.json', self.order)
        with self.assertRaisesRegex(ValueError, 'Dedicated schema1'):
            self.register()

    def test_expired_authority_does_not_claim(self):
        self.register()
        with patch('time.time', return_value=self.request['deadlineUtc']+1):
            with self.assertRaisesRegex(ValueError, 'deadline'):
                self.p.qualification_run('candidate-one')

    def test_child_crash_without_native_evidence_retains_uncertainty(self):
        self.register()
        with self.p.connect() as con:
            con.execute("UPDATE qualifications SET status='running',expires=?", (time.time()+900,))
            con.execute("INSERT INTO attempts VALUES('qualification-candidate-one',1)")
        folder = self.p.local/'qualifications/candidate-one'
        m.write(folder/'child-exit.json', {'returncode': 2})
        self.assertEqual(self.p.qualification_collect('candidate-one')['status'], 'running')
        self.assertEqual(self.p.qualification_show('candidate-one')['status'], 'running')
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)

    def test_parent_timeout_does_not_dispatch_a_second_attempt(self):
        self.register()
        with patch('qualification.subprocess.run', side_effect=subprocess.TimeoutExpired('child', 900)):
            packet = self.p.qualification_run('candidate-one')
        self.assertEqual(packet['actualGameStarts'], 0)  # no child/native admission in fixture
        self.assertFalse(packet['testingStarted'])
        with self.assertRaisesRegex(ValueError, 'only once'):
            self.p.qualification_run('candidate-one')

    def test_bridge_launch_guard_blocks_a_second_launch(self):
        self.scenario['secondLaunch'] = True
        m.write(self.root/'scenario.json', self.scenario)
        self.register()
        packet = self.p.qualification_run('candidate-one')
        self.assertEqual(packet['status'], 'running')  # failed child; never invent zero/coverage
        log = self.p.local/'qualifications/candidate-one/executor.log'
        self.assertIn('launch budget exhausted', log.read_text())

    def test_lease_cannot_be_cleared_before_final_collection(self):
        self.register()
        clearance = {'holdId': 'qualification-candidate-one', 'installationSettled': True,
                     'ownerAuthorization': self.request['ownerAuthorization']}
        m.write(self.root/'clearance.json', clearance)
        with self.assertRaisesRegex(ValueError, 'proven completion'):
            self.p.clear_pipeline('qualification-candidate-one', self.root/'clearance.json')

    def test_clearing_old_hold_keeps_released_old_jobs_behind_qualification_lease(self):
        with self.p.connect() as con:
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES('old','automatic','old','other','queued',1,'{}')")
            con.execute("INSERT INTO released_orders VALUES('old','old-release')")
        self.p.hold_pipeline('old-hold', 'False prelaunch hold')
        self.register()
        m.write(self.root/'clear.json', {'holdId': 'old-hold', 'installationSettled': True,
                    'ownerAuthorization': self.request['ownerAuthorization']})
        self.p.clear_pipeline('old-hold', self.root/'clear.json')
        self.assertIsNone(self.p.claim())
        self.p.qualification_run('candidate-one')
        self.assertIsNone(self.p.claim())
        self.assertEqual(self.p.get('old')['status'], 'queued')

    def test_collection_verifies_retained_result_and_manifest(self):
        self.register()
        original = self.p.qualification_run('candidate-one')
        self.assertEqual(self.p.qualification_collect('candidate-one'), original)
        Path(original['runDirectory'], 'result.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            self.p.qualification_collect('candidate-one')

    def test_recovery_retains_unknown_worker_and_live_restoration(self):
        self.register()
        with self.p.connect() as con:
            con.execute("UPDATE qualifications SET status='running',expires=?", (time.time()+900,))
        result = self.p.qualification_recover('candidate-one')
        self.assertEqual(result['status'], 'running')
        self.assertIn('Unproven worker completion', result['reason'])

    def test_unrestored_native_run_cannot_release_lease(self):
        self.register()
        packet = self.p.qualification_run('candidate-one')
        state_file = Path(packet['runDirectory'])/'state.json'
        state = m.read(state_file)
        state['restored'] = False
        m.write(state_file, state)
        with self.p.connect() as con:
            con.execute("UPDATE qualifications SET status='running',packet=NULL")
        self.assertIn('restoration unproven', self.p.qualification_collect('candidate-one')['reason'])
        self.assertIsNone(self.p.claim())

    def release_fixture(self):
        self.register()
        packet = self.p.qualification_run('candidate-one')
        self.review_path = self.root / 'technical-review.json'
        self.review = {'schemaVersion': 1, 'kind': 'tool-qualification-release',
                       'qualificationId': 'candidate-one', 'packetSha256': json.loads(self.p.qualification_show('candidate-one')['packet'])['sha256'],
                       'verifiedBy': 'offline-operator', 'summary': 'Reviewed exact successful native packet',
                       'successfulResultReviewed': True, 'collectionReviewed': True,
                       'nativeCompletionReviewed': True, 'restorationReviewed': True, 'archiveReviewed': True}
        m.write(self.review_path, self.review)
        return packet

    def release(self):
        return self.p.qualification_release('candidate-one', self.review_path)

    def test_explicit_success_release_needs_no_new_owner_clearance_or_launch(self):
        self.release_fixture()
        with self.p.connect() as con:
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES('old','automatic','old','other','queued',1,'{}')")
        released = self.release()
        self.assertEqual(released['status'], 'released')
        self.assertFalse(released['globalProviderQualified'])
        self.assertFalse(self.p.pipeline_status()['holds'])
        self.assertIsNone(self.p.claim())  # unreleased ordinary work remains unreleased
        self.assertEqual(self.p.get('old')['status'], 'queued')
        self.assertTrue(self.release()['duplicate'])
        self.assertEqual(self.p.qualification_show('candidate-one')['status'], 'released')
        with self.assertRaisesRegex(ValueError, 'only once'):
            self.p.qualification_run('candidate-one')

    def test_release_preserves_waiting_ordinary_work_and_its_existing_authorization(self):
        self.release_fixture()
        with self.p.connect() as con:
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES('old','automatic','old','other','queued',1,'{}')")
            con.execute("INSERT INTO released_orders VALUES('old','old-release')")
        self.assertIsNone(self.p.claim())
        self.assertEqual(self.release()['status'], 'released')
        self.assertEqual(self.p.get('old')['status'], 'queued')
        with self.p.connect() as con:
            self.assertEqual(con.execute("SELECT release_id FROM released_orders WHERE id='old'").fetchone()[0],
                             'old-release')
        self.assertEqual(self.p.claim()['id'], 'old')

    def test_release_refuses_another_active_owner(self):
        self.release_fixture()
        with self.p.connect() as con:
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES('old','automatic','old','other','running',1,'{}')")
        with self.assertRaisesRegex(ValueError, 'Another shared owner'):
            self.release()
        self.assertEqual(self.p.get('old')['status'], 'running')
        self.assertEqual(self.p.qualification_show('candidate-one')['status'], 'recorded')

    def test_release_preserves_the_lease_for_exact_operator_bound_admission(self):
        self.release_fixture()
        with self.p.connect() as con:
            con.execute("INSERT INTO jobs(id,mode,subject,origin,status,submitted,request) VALUES('bound','automatic','bound','other','queued',1,'{}')")
            con.execute("INSERT INTO operator_platform_bindings VALUES('bound','bound',?,'binding.json','hash')",
                        (json.dumps({'qualificationId': 'candidate-one'}),))
        with self.assertRaisesRegex(ValueError, 'exact operator-bound order still requires'):
            self.release()
        self.assertEqual(self.p.qualification_show('candidate-one')['status'], 'recorded')

    def test_release_refuses_other_holds_without_removing_either(self):
        self.release_fixture()
        self.p.hold_pipeline('real-recovery', 'Uncertain restoration elsewhere')
        with self.assertRaisesRegex(ValueError, 'no other holds'):
            self.release()
        self.assertEqual(len(self.p.pipeline_status()['holds']), 2)

    def test_release_refuses_live_exact_worker_or_foreign_game(self):
        self.release_fixture()
        for flag, message in [('OFFLINE_NATIVE_ALIVE', 'still alive'), ('OFFLINE_FOREIGN_GAME', 'Current game/loader')]:
            with self.subTest(flag=flag), patch.dict(os.environ, {flag: '1'}):
                with self.assertRaisesRegex(ValueError, message):
                    self.release()
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)

    def test_release_refuses_listed_worker_with_unknown_identity(self):
        self.release_fixture()
        worker = m.read(self.p.local/'qualifications/candidate-one/worker.json')['identity']
        with patch.dict(os.environ, {'OFFLINE_UNKNOWN_PID': str(worker['pid'])}):
            with self.assertRaisesRegex(ValueError, 'identity is unknown'):
                self.release()

    def vr_exit_fixture(self, retirement='valid'):
        self.scenario['offlineVRRetirement'] = retirement
        m.write(self.root/'scenario.json', self.scenario)
        return self.release_fixture()

    def test_release_uses_pinned_vr_retirement_when_foreign_service_reuses_pid(self):
        packet = self.vr_exit_fixture()
        with patch.dict(os.environ, {'OFFLINE_UNKNOWN_PID': '23276', 'OFFLINE_UNKNOWN_NAME': 'steamservice.exe'}):
            self.assertEqual(self.release()['status'], 'released')
        self.assertEqual(self.p.qualification_collect('candidate-one'), packet)
        self.assertFalse(self.p.pipeline_status()['holds'])

    def test_release_refuses_potential_current_vr_or_mo2_at_retired_pid(self):
        self.vr_exit_fixture()
        for name in ('vrwebhelper.exe', 'vrserver.exe', 'ModOrganizer.exe'):
            with self.subTest(name=name), patch.dict(os.environ, {'OFFLINE_UNKNOWN_PID': '23276',
                                                                  'OFFLINE_UNKNOWN_NAME': name}):
                with self.assertRaisesRegex(ValueError, 'identity is unknown'):
                    self.release()
        self.assertEqual(self.p.qualification_show('candidate-one')['status'], 'recorded')

    def test_release_refuses_retirement_without_original_journal(self):
        self.vr_exit_fixture('missing-journal')
        with patch.dict(os.environ, {'OFFLINE_UNKNOWN_PID': '23276', 'OFFLINE_UNKNOWN_NAME': 'steamservice.exe'}):
            with self.assertRaisesRegex(ValueError, 'identity is unknown'):
                self.release()

    def test_release_refuses_retirement_for_different_journal_birth(self):
        self.vr_exit_fixture('mismatch')
        with patch.dict(os.environ, {'OFFLINE_UNKNOWN_PID': '23276', 'OFFLINE_UNKNOWN_NAME': 'steamservice.exe'}):
            with self.assertRaisesRegex(ValueError, 'identity is unknown'):
                self.release()

    def test_release_refuses_changed_retirement_journal(self):
        packet = self.vr_exit_fixture()
        (Path(packet['runDirectory'])/'steps.jsonl').write_text('{}\n')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            self.release()

    def test_release_refuses_changed_archive_or_packet_hash(self):
        packet = self.release_fixture()
        self.review['packetSha256'] = '0'*64
        m.write(self.review_path, self.review)
        with self.assertRaisesRegex(ValueError, 'exact registered final packet hash'):
            self.release()
        self.review['packetSha256'] = json.loads(self.p.qualification_show('candidate-one')['packet'])['sha256']
        m.write(self.review_path, self.review)
        (Path(packet['runDirectory'])/'test-profile/new-save.ess').write_text('unreviewed')
        with self.assertRaisesRegex(ValueError, 'archive/removal differs'):
            self.release()

    def test_release_refuses_unsuccessful_checks_and_incomplete_manual_review(self):
        self.scenario['failCheck'] = True
        m.write(self.root/'scenario.json', self.scenario)
        self.release_fixture()
        with self.assertRaisesRegex(ValueError, 'factually successful'):
            self.release()
        self.review['collectionReviewed'] = False
        m.write(self.review_path, self.review)
        with self.assertRaisesRegex(ValueError, 'technical completion review'):
            self.release()

    def set_reviewed_outcome(self, outcome):
        self.review.pop('successfulResultReviewed', None)
        self.review['reviewedExecutionOutcome'] = outcome
        self.review['summary'] = 'Reviewed the terminal native result and restoration'
        m.write(self.review_path, self.review)

    def test_restored_failed_run_releases_without_reclassifying_or_rerunning(self):
        self.scenario.update(failExecution=True, failCheck=True)
        m.write(self.root/'scenario.json', self.scenario)
        packet = self.release_fixture()
        self.assertEqual(packet['executionOutcome'], 'failed')
        self.set_reviewed_outcome('failed')
        self.assertEqual(self.release()['status'], 'released')
        self.assertTrue(self.release()['duplicate'])
        self.assertFalse(self.p.pipeline_status()['holds'])
        self.assertEqual(self.p.qualification_collect('candidate-one'), packet)
        with self.assertRaisesRegex(ValueError, 'only once'):
            self.p.qualification_run('candidate-one')

    def test_series_does_not_steal_a_foreign_hold(self):
        m.write(self.path, self.request)
        with self.p.connect() as con:
            con.execute("INSERT INTO pipeline_holds VALUES('foreign','fixture')")
        with self.assertRaisesRegex(ValueError, 'Competing work'):
            self.p.register_qualification(self.path, series=True)
        self.assertEqual([h['id'] for h in self.p.pipeline_status()['holds']], ['foreign'])

    def test_blocked_one_start_releases_with_matching_review(self):
        self.scenario.update(blocked=True)
        m.write(self.root/'scenario.json', self.scenario)
        packet = self.release_fixture()
        self.set_reviewed_outcome('blocked')
        self.assertEqual(self.release()['status'], 'released')
        self.assertEqual(self.p.qualification_collect('candidate-one'), packet)

    def test_zero_start_requires_exact_review_and_keeps_outcome(self):
        self.scenario.update(zeroStart=True)
        m.write(self.root/'scenario.json', self.scenario)
        packet = self.release_fixture()
        self.assertEqual(packet['actualGameStarts'], 0)
        self.set_reviewed_outcome('blocked')
        with self.assertRaisesRegex(ValueError, 'zero-start'):
            self.release()
        self.review.update(reviewedActualGameStarts=0)
        m.write(self.review_path, self.review)
        self.assertEqual(self.release()['status'], 'released')
        self.assertEqual(self.p.qualification_collect('candidate-one'), packet)
        self.assertFalse(self.p.pipeline_status()['holds'])

    def test_zero_start_with_game_intent_remains_uncertain(self):
        self.scenario.update(zeroStart=True, ambiguousIntent=True)
        m.write(self.root/'scenario.json', self.scenario)
        self.release_fixture()
        self.review.update(reviewedActualGameStarts=0)
        self.set_reviewed_outcome('blocked')
        with self.assertRaisesRegex(ValueError, 'zero-start'):
            self.release()
        self.assertTrue(self.p.pipeline_status()['holds'])

    def test_reviewed_native_pass_can_release_with_a_failed_assertion(self):
        self.scenario['failCheck'] = True
        m.write(self.root/'scenario.json', self.scenario)
        packet = self.release_fixture()
        row = self.p.qualification_show('candidate-one')
        self.assertFalse(self.p.qualification_successful_result(json.loads(row['request']), packet))
        self.set_reviewed_outcome('passed')
        self.assertEqual(self.release()['status'], 'released')
        self.assertEqual(self.p.qualification_collect('candidate-one'), packet)

    def test_failed_run_with_wrong_review_or_unexpected_child_exit_keeps_lease(self):
        self.scenario.update(failExecution=True, returncode=2)
        m.write(self.root/'scenario.json', self.scenario)
        self.release_fixture()
        self.set_reviewed_outcome('passed')
        with self.assertRaisesRegex(ValueError, 'recorded execution outcome'):
            self.release()
        self.set_reviewed_outcome('failed')
        with self.assertRaisesRegex(ValueError, 'Exact child exit'):
            self.release()
        self.assertEqual(self.p.qualification_show('candidate-one')['status'], 'recorded')
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)

    def test_failed_run_with_incomplete_collection_keeps_lease(self):
        self.scenario.update(failExecution=True, incompleteCollection=True)
        m.write(self.root/'scenario.json', self.scenario)
        packet = self.release_fixture()
        self.assertTrue(packet['collectionFindings'])
        self.set_reviewed_outcome('failed')
        with self.assertRaisesRegex(ValueError, 'fully collected/restored'):
            self.release()
        self.assertEqual(len(self.p.pipeline_status()['holds']), 1)

    def test_release_refuses_other_unfinished_native_state(self):
        self.release_fixture()
        m.write(self.root/'runtime/runs/foreign/state.json', {'done': False})
        with self.assertRaisesRegex(ValueError, 'Unfinished native session'):
            self.release()

    def test_declared_tool_observation_can_finish_without_relabeling_coverage(self):
        self.scenario['steps'].append({'name': 'tool-discovery', 'tool': 'inspect', 'args': {'kind': 'state'}, 'observe': True})
        self.order['testing']['checks'].append({'name': 'tool-discovery', 'role': 'tooling'})
        m.write(self.root/'scenario.json', self.scenario)
        m.write(self.root/'order.json', self.order)
        packet = self.release_fixture()
        self.assertEqual(packet['testResult']['outcome'], 'incomplete')
        self.assertEqual(self.release()['status'], 'released')
        self.assertEqual(self.p.qualification_collect('candidate-one'), packet)

    def test_observation_never_satisfies_a_subject_assertion_for_release(self):
        self.scenario['steps'].append({'name': 'subject-observation', 'tool': 'inspect', 'args': {'kind': 'state'}, 'observe': True})
        self.order['testing']['checks'].append({'name': 'subject-observation', 'role': 'subject'})
        m.write(self.root/'scenario.json', self.scenario)
        m.write(self.root/'order.json', self.order)
        self.release_fixture()
        with self.assertRaisesRegex(ValueError, 'factually successful'):
            self.release()


if __name__ == '__main__':
    unittest.main()
