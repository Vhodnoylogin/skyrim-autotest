from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from skyrim_autotest.run_review import summarize
from skyrim_autotest.restart_budget import digest
from test_save_archive import staged_vfs_proof


def inspect_abandonment_error():
    message = ('main-thread task did not start within 5000ms; queued task abandoned '
               '(169 frames elapsed -- main thread busy)')
    return ('HTTP 504 api/tool/inspect: ' + json.dumps({'code': 504, 'error': message})
            + ' {"Content-Type": "application/json"}')


class RunReviewTests(unittest.TestCase):
    def setUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.ledger = Path(self.scratch.name) / 'steps.jsonl'
        self.game = {'pid': 47, 'birth': 123, 'path': 'SkyrimVR.exe'}
        self.exit = {'schemaVersion': 1, 'status': 'exited', 'handleRetained': True,
                     'exitCodeAvailable': True, 'identityVerified': True, 'identity': self.game,
                     'expectedIdentity': self.game, 'exitCode': 0xC0000005, 'exitCodeHex': '0xC0000005',
                     'stage': 'owned-processes-ended'}

    def append(self, *rows):
        with self.ledger.open('a', encoding='utf-8') as stream:
            for row in rows:
                stream.write(json.dumps(row) + '\n')

    def test_exit_cannot_override_the_preserved_scenario_result(self):
        self.ledger.touch()
        review = summarize({'id': 'run', 'game': self.game, 'result': 'failed', 'scenarioResult': 'passed',
                            'checks': [{'result': 'passed'}], 'gameProcessObservations': [self.exit],
                            'collectionComplete': True, 'restored': True}, self.ledger)
        self.assertEqual((review['scenarioResult'], review['result']), ('passed', 'failed'))
        self.assertEqual(review['nativeExit']['hex'], '0xC0000005')
        self.assertEqual(review['checks'], {'passed': 1})
        self.assertEqual([row['area'] for row in review['improvementCandidates']], ['shutdown'])

    def test_failed_checks_identify_scenario_assertions_without_raw_observations(self):
        self.ledger.touch()
        review = summarize({'checks': [
            {'name': 'Relocation', 'result': 'failed', 'observation': 'raw-data'},
            {'name': 'World ready', 'result': 'passed'},
            {'result': 'failed'},
            {'name': 'Provider response', 'result': 'failed', 'reason': 'raw-reason'},
        ]}, self.ledger)
        self.assertEqual(review['checks'], {'failed': 3, 'passed': 1})
        self.assertEqual(review['failedChecks'], ['Relocation', 'Provider response'])
        self.assertNotIn('raw-', json.dumps(review))

    def test_engine_hit_summary_reports_matched_and_unavailable_outcomes(self):
        event = {'causeForm': '0x00000014', 'targetForm': '0xFF000876', 'sourceForm': '0x0001397E',
                 'projectileForm': '0x00000000', 'flags': 0}
        verified = {'kind': 'engine-hit-verified', 'event': {**event, 'qpcTicks': 60}, 'captureId': 'private'}
        self.append({'kind': 'phase', 'name': 'scenario'}, verified,
                    {**verified, 'event': {**event, 'flags': True}},
                    {'kind': 'engine-hit-unavailable', 'reason': 'private'})
        review = summarize({}, self.ledger)
        self.assertEqual(review['execution']['engineHitOutcomes'], [
            {'phase': 'scenario', 'status': 'matched', **event},
            {'phase': 'scenario', 'status': 'unavailable'},
        ])
        self.assertNotIn('private', json.dumps(review))

    def test_attack_summary_distinguishes_delivery_state_health_and_empty_capture(self):
        row = {'kind': 'se-attack-observation', 'schemaVersion': 1, 'fightingControls': 'enabled',
               'input': 'accepted', 'player': {'status': 'transition-unobserved',
                                               'samples': [{'attackState': 0, 'beforeQpc': 300, 'afterQpc': 310}]},
               'health': {'status': 'window-no-observed-loss', 'sampleCount': 4},
               'nativeCapture': {'status': 'empty', 'recordCount': 0}, 'opaque': 'private'}
        self.append({'kind': 'phase', 'name': 'attack'}, row, {**row, 'input': 'uncertain'},
                    {**row, 'nativeCapture': {'status': 'empty', 'recordCount': True}},
                    {**row, 'player': {**row['player'], 'status': 'melee-state-sampled'}})
        review = summarize({}, self.ledger)
        self.assertEqual(review['execution']['seAttackObservations'], [
            {'phase': 'attack', 'line': 2, 'fightingControls': 'enabled', 'input': 'accepted',
             'playerAttackState': 'transition-unobserved', 'playerSampleCount': 1,
             'targetHealth': 'window-no-observed-loss', 'targetSampleCount': 4,
             'nativeCapture': 'empty', 'capturedRecords': 0},
        ])
        self.assertNotIn('private', json.dumps(review))

    def test_steamvr_admission_does_not_count_as_skse_dispatch_or_gameplay(self):
        self.ledger.touch()
        state = {'id': 'vr', 'preflight': {'vrStartup': {'monitorLog': 'private'}},
                 'launchIntents': {'vr': {'directory': 'private'}}, 'result': 'blocked'}
        self.assertEqual(summarize(state, self.ledger)['vrStartup'], {
            'roomProofRecorded': False, 'skseDispatch': 'not-reserved', 'gameplayReady': False})
        state['vrStartupAdmission'] = {'proof': {'calibrationState': 201, 'records': ['private']}}
        state['vrSkseDispatch'] = {'outcome': 'not-sent', 'reason': 'private'}
        report = summarize(state, self.ledger)
        self.assertEqual(report['vrStartup'], {
            'roomProofRecorded': True, 'skseDispatch': 'not-sent', 'gameplayReady': False})
        self.assertIsNone(report['scenarioResult'])
        self.assertNotIn('private', json.dumps(report))

        state['vrSkseDispatch'].update(predispatchRefusal='bridge-target', prelaunchTarget={'context': 'private'})
        report = summarize(state, self.ledger)
        self.assertEqual(report['vrStartup']['skseDispatchRefusal'], 'bridge-target')
        self.assertTrue(report['vrStartup']['bridgeTargetVerified'])
        self.assertNotIn('private', json.dumps(report))

    def test_process_and_provider_startup_are_distinct_from_gameplay(self):
        self.ledger.touch()
        state = {'id': 'vr', 'launchLineage': {'runId': 'vr', 'status': 'admitted', 'certificate': 'private'},
                 'devbenchStartup': {'healthSamples': [{'frame': 0}, {'frame': 26}], 'runtimeFile': 'private'}}
        review = summarize(state, self.ledger)
        self.assertEqual(review['processStartup'], {'vrProcessBinding': 'admitted', 'devbenchFrames': [0, 26],
                                                   'devbenchFailedPolls': None, 'restorationDeferred': False,
                                                   'gameplayReady': False})
        self.assertNotIn('private', json.dumps(review))

    def test_restart_review_keeps_provider_attachment_and_recovery_separate_from_load(self):
        self.ledger.touch()
        state = {'id': 'vr', 'gameRestartHistory': [
            {'ordinal': 1, 'stage': 'loading', 'skseDispatch': {'outcome': 'response-observed'},
             'launchLineage': {'runId': 'vr', 'status': 'admitted', 'certificate': 'private'},
             'devbenchStartup': {'healthSamples': [{'frame': 0}, {'frame': 18}]}},
            {'ordinal': 2, 'stage': 'launching', 'skseDispatch': {'outcome': 'unknown'}}],
            'startupRecoveryUncertainty': {'outcome': 'unknown', 'restorationDeferred': True, 'restartOrdinal': 2}}
        review = summarize(state, self.ledger)
        self.assertEqual(review['processRestarts'], [
            {'ordinal': 1, 'stage': 'loading', 'skseDispatch': 'response-observed', 'vrProcessBinding': 'admitted',
             'devbenchFrames': [0, 18], 'restorationDeferred': False, 'gameplayReady': False},
            {'ordinal': 2, 'stage': 'launching', 'skseDispatch': 'unknown', 'vrProcessBinding': None,
             'devbenchFrames': None, 'restorationDeferred': True, 'gameplayReady': False}])
        self.assertNotIn('private', json.dumps(review))

    def test_se_dispatch_without_receipt_is_visible_before_any_game_attaches(self):
        state = {'id': 'se', 'configuration': {'game_edition': 'se'}, 'seSkseDispatch': {'outcome': 'unknown'},
                 'startupRecoveryUncertainty': {'restorationDeferred': True}}
        startup = summarize(state, self.ledger)['processStartup']
        self.assertEqual(startup, {'seProcessBinding': None, 'skseDispatch': 'unknown', 'devbenchFrames': None,
                                   'devbenchFailedPolls': None, 'restorationDeferred': True, 'gameplayReady': False})

    def test_vfs_projection_is_bound_to_dispatch_and_keeps_winner_paths_private(self):
        self.ledger.touch()
        for edition, scope in (('se', 'processStartup'), ('vr', 'vrStartup'), ('se', 'processRestarts')):
            with self.subTest(edition=edition, scope=scope):
                state = {'id': 'run', 'configuration': {'game_edition': edition},
                         'testProfile': r'C:\PrivateVfsProfileRoot\Autotest-run'}
                context = {'profile': 'Autotest-run', 'profilesPath': r'C:\PrivateVfsProfileRoot',
                           'serverBootId': 'boot-fixture', 'instanceId': 'instance-fixture'}
                target = {'runId': state['id'], 'operationId': 'reserved-op', 'bridgePort': 9876,
                          'observedAt': 100.0, 'context': context}
                proof = staged_vfs_proof(state, target)
                dispatch = {'outcome': 'response-observed', 'correlation': {'callerRunId': state['id'],
                             'operationId': target['operationId']}, 'prelaunchTarget': target,
                            'prelaunchVfsRequired': True, 'prelaunchVfs': proof}
                if scope == 'processRestarts':
                    state['gameRestartHistory'] = [{'ordinal': 1, 'stage': 'loading', 'skseDispatch': dispatch}]
                else:
                    state[edition + 'SkseDispatch'] = dispatch

                def startup():
                    review = summarize(state, self.ledger)
                    self.assertNotIn('privatevfs', json.dumps(review).lower())
                    return review[scope][0] if scope == 'processRestarts' else review[scope]

                accepted = startup()
                self.assertTrue(accepted['bridgeVfsRequired'])
                self.assertTrue(accepted['bridgeVfsVerified'])
                self.assertEqual(accepted['bridgeVfsFileCount'], 1)

                dispatch['correlation']['operationId'] = 'other-reservation'
                unbound = startup()
                self.assertFalse(unbound['bridgeVfsVerified'])
                self.assertNotIn('bridgeVfsFileCount', unbound)

                dispatch.pop('prelaunchVfs')
                dispatch.update(outcome='not-sent', predispatchRefusal='bridge-vfs', reason='PrivateVfs diagnostic')
                refused = startup()
                self.assertFalse(refused['bridgeVfsVerified'])
                self.assertEqual(refused['skseDispatch'], 'not-sent')
                self.assertEqual(refused['skseDispatchRefusal'], 'bridge-vfs')

    def test_vfs_absence_conflict_requires_one_original_bound_journal_row(self):
        path = 'Example/Excluded.txt'
        state = {'id': 'run', 'configuration': {'game_edition': 'vr'},
                 'testProfile': r'C:\PrivateVfsProfileRoot\Autotest-run'}
        context = {'profile': 'Autotest-run', 'profilesPath': r'C:\PrivateVfsProfileRoot',
                   'serverBootId': 'boot-fixture', 'instanceId': 'instance-fixture'}
        manager = {'pid': 123, 'birth': 450, 'path': r'C:\MO2\ModOrganizer.exe'}
        target = {'runId': state['id'], 'operationId': 'reserved-op', 'bridgePort': 9876,
                  'observedAt': 100.0, 'context': context, 'manager': manager}
        snapshot = staged_vfs_proof(state, target)['observation']['snapshot']
        plan = [{'path': path, 'absent': True}]
        state['configuration'].pop('staged_plugins')
        state['configuration']['vfs_pins'] = plan
        conflict = {'path': path, 'status': 'archive-member', 'winner': 'Example Mod', 'origins': ['Example Mod'],
                    'real': None, 'archive': 'Example.bsa', 'sha256': None}
        proof = {'schemaVersion': 1, 'runId': state['id'], 'operationId': target['operationId'],
                 'bridgePort': target['bridgePort'], 'observedAt': 100.5, 'planSha256': digest(plan),
                 'snapshot': snapshot, 'files': [conflict]}
        dispatch = {'outcome': 'not-sent', 'predispatchRefusal': 'bridge-vfs', 'prelaunchVfsRequired': True,
                    'correlation': {'callerRunId': state['id'], 'operationId': target['operationId'], 'manager': manager,
                                    **{key: context[key] for key in ('serverBootId', 'instanceId', 'profile')}},
                    'prelaunchTarget': target, 'prelaunchVfsRefusal': proof}
        state['gameRestartHistory'] = [{'ordinal': 1, 'stage': 'launching', 'skseDispatch': dispatch}]

        def projected():
            return summarize(state, self.ledger)['processRestarts'][0]

        event = {'kind': 'skse-predispatch-vfs-refused', 'at': 101.0, **proof}
        self.assertNotIn('bridgeVfsRefusal', projected())
        self.append({**event, 'at': 99.0})
        self.assertNotIn('bridgeVfsRefusal', projected())
        self.ledger.write_text('', encoding='utf-8')
        self.append(event)
        self.assertEqual(projected()['bridgeVfsRefusal'], {
            'reasonCode': 'required-vfs-path-present', 'operationId': target['operationId'], 'sourceLine': 1,
            'conflicts': [{'path': path, 'winner': 'Example Mod', 'archive': 'Example.bsa'}],
        })
        dispatch['correlation']['serverBootId'] = 'other-boot'
        self.assertNotIn('bridgeVfsRefusal', projected())
        dispatch['correlation']['serverBootId'] = context['serverBootId']
        conflict['winner'] = 'Forged Mod'
        self.assertNotIn('bridgeVfsRefusal', projected())
        conflict['winner'] = 'Example Mod'
        dispatch['outcome'] = 'response-observed'
        self.assertNotIn('bridgeVfsRefusal', projected())
        dispatch['outcome'] = 'not-sent'
        self.append(event)
        self.assertNotIn('bridgeVfsRefusal', projected())

    def test_profile_startup_projects_the_typed_refusal_into_both_reports(self):
        from skyrim_autotest.runner import Session

        state = {'id': 'se', 'configuration': {'game_edition': 'se'}, 'result': 'failed', 'restored': True,
                 'windowsFault': None, 'executionStages': [{'name': 'launch', 'status': 'failed'}],
                 'rootBuilderPassive': {'profileStartup': {'verification': 'rejected-plugin-order-drift',
                                                         'changedOrderFiles': ['loadorder.txt', 'private']},
                                        'postBootProfileChange': {'coldModlistSha256': '0' * 64,
                                                                  'postBootModlistSha256': '1' * 64,
                                                                  'files': {'modlist.txt': {'sha256': '1' * 64,
                                                                                            'path': 'private'}},
                                                                  'errors': {'loadorder.txt': 'private'}}}}
        session = Session.__new__(Session)
        session.dir = self.ledger.parent
        session.state = state
        session.report()
        review = json.loads((session.dir / 'run-review.json').read_bytes())
        result = json.loads((session.dir / 'result.json').read_bytes())
        report = (session.dir / 'report.md').read_text(encoding='utf-8')
        profile = {'verification': 'rejected-plugin-order-drift', 'changedOrderFiles': ['loadorder.txt'],
                   'recording': 'incomplete', 'recordingErrors': ['loadorder.txt'],
                   'coldModlistSha256': '0' * 64, 'postBootModlistSha256': '1' * 64,
                   'postBootFileSha256': {'modlist.txt': '1' * 64}}
        self.assertEqual(review['profileStartup'], profile)
        self.assertEqual(result['profileStartup'], profile)
        self.assertEqual(result['outcomes']['subject'], {'status': 'not_started', 'verdict': None})
        self.assertEqual(result['outcomes']['restoration'], 'restored')
        self.assertIn('rejected-plugin-order-drift', report)
        self.assertNotIn('private', json.dumps(review))

    def test_profile_startup_preserves_proven_registration_and_recorded_absence(self):
        record = {'profileStartup': {'verification': 'accepted-disabled-registrations'},
                  'effectiveSettingsProof': {'registeredDisabledMods': ['Proven installed directory']},
                  'postBootProfileChange': {
                      'files': {'modlist.txt': {'sha256': '1' * 64}, 'plugins.txt': {'sha256': '2' * 64}},
                      'absentFiles': ['loadorder.txt'], 'errors': {},
                      'modlistDelta': {'addedRowCount': 1, 'originalRowsUnchanged': True,
                                       'addedRows': [{'marker': '-', 'name': 'Proven installed directory'}]}}}
        state = {'rootBuilderPassive': record}
        profile = summarize(state, self.ledger)['profileStartup']
        self.assertEqual(profile['recording'], 'complete')
        self.assertEqual(profile['absentOrderFiles'], ['loadorder.txt'])
        self.assertEqual(profile['registeredDisabledMods'], ['Proven installed directory'])
        self.assertEqual(profile['modlistDelta'], record['postBootProfileChange']['modlistDelta'])

        record['postBootProfileChange']['errors']['modlistDelta'] = 'read error'
        profile = summarize(state, self.ledger)['profileStartup']
        self.assertEqual(profile['verification'], 'accepted-disabled-registrations')
        self.assertEqual(profile['recording'], 'incomplete')

    def test_profile_startup_does_not_infer_archive_provenance_from_observed_rows(self):
        self.assertNotIn('profileStartup', summarize({}, self.ledger))
        record = {'postBootProfileChange': {'files': {}, 'errors': {}, 'modlistDelta': {
            'addedRows': [{'marker': '-', 'name': 'Observed only'}]}}}
        state = {'rootBuilderPassive': record}
        legacy = summarize(state, self.ledger)['profileStartup']
        self.assertEqual(legacy['verification'], 'unclassified')
        self.assertEqual(legacy['modlistDelta']['addedRows'][0]['name'], 'Observed only')
        self.assertNotIn('registeredDisabledMods', legacy)

        record['profileStartup'] = {'verification': 'rejected-profile-evidence'}
        self.assertEqual(summarize(state, self.ledger)['profileStartup']['verification'], 'rejected-profile-evidence')

    def test_recognizes_typed_papyrus_refusal_without_copying_provider_payload(self):
        request = {'kind': 'tool', 'tool': 'papyrus',
                   'args': {'action': 'call', 'script': 'DiagnosticWitness', 'function': 'Read',
                            'args': ['private-argument']}}
        refused = {'schemaVersion': 1, 'status': 'refused', 'reason': 'thread-mismatch', 'actor': 'private-actor'}

        def row(reply, **overrides):
            return {**request, 'result': {'called': True, 'returnedType': 'string',
                                          'returned': json.dumps(reply), **overrides}}

        self.append({'kind': 'phase', 'name': 'read-writer'}, row(refused), row(refused),
                    row({**refused, 'status': 'collecting'}), row({**refused, 'reason': 'private prose'}),
                    row({**refused, 'schemaVersion': True}), row(refused, called=False),
                    row(refused, returnedType='int'), row(refused, returned='{'),
                    row(refused, returned='{"schemaVersion":' + '1' * 5000 + '}'))
        review = summarize({'result': 'failed', 'restored': True}, self.ledger)
        self.assertEqual(review['execution']['nativePapyrusRefusals'], [
            {'phase': 'read-writer', 'script': 'DiagnosticWitness', 'function': 'Read',
             'reasonCode': 'thread-mismatch', 'count': 2},
        ])
        self.assertEqual(review['execution']['toolErrors'], [])
        self.assertEqual([row['trigger'] for row in review['improvementCandidates']], ['typed-papyrus-refusal'])
        self.assertNotIn('private', json.dumps(review))

    def test_shutdown_summary_distinguishes_queue_receipt_window_close_and_exit(self):
        self.append({'kind': 'owned-game-window-close', 'requested': True, 'accepted': True,
                     'private': 'window details'})
        grace = {'game': self.game, 'command': 'qqq', 'requestAttempted': True, 'observedGone': False,
                 'requestAcknowledgement': {'queued': True, 'command': 'qqq', 'private': 'raw output'}}
        state = {'game': self.game, 'gracefulGameExit': grace, 'gameProcessObservations': [self.exit]}
        review = summarize(state, self.ledger)
        self.assertEqual(review['gracefulExit'], {'route': 'qqq', 'requestAttempted': True,
                                                'queueAcknowledged': True, 'observedGone': False,
                                                'waitObservation': None})
        self.assertEqual(review['execution']['ownedGameWindowClose'], [{'requested': True, 'accepted': True}])
        self.assertEqual(review['nativeExit']['code'], 0xC0000005)
        self.assertNotIn('private', json.dumps(review))
        grace['requestAcknowledgement']['command'] = 'other'
        self.assertIsNone(summarize(state, self.ledger)['gracefulExit']['queueAcknowledged'])
        grace['game'] = dict(self.game, birth=999)
        self.assertIsNone(summarize(state, self.ledger)['gracefulExit'])

    def test_archived_shutdown_console_receipt_preserves_scenario_exit_and_restoration(self):
        self.append({'kind': 'phase', 'name': 'stop-and-restore'},
                    {'kind': 'tool', 'tool': 'console', 'args': {'action': 'exec', 'command': 'qqq'},
                     'result': {'capturing': False, 'command': 'qqq', 'queued': True, 'raw': 'private-data'}})
        state = {'game': self.game, 'result': 'failed', 'scenarioResult': 'passed',
                 'gameProcessObservations': [self.exit], 'restored': True}
        review = summarize(state, self.ledger)
        self.assertEqual(review['execution']['shutdownConsoleRequests'],
                         {'acknowledged': 1, 'notQueued': 0, 'unknown': 0})
        self.assertIsNone(review['gracefulExit'])
        self.assertEqual((review['result'], review['scenarioResult'], review['restored']), ('failed', 'passed', True))
        self.assertEqual(review['nativeExit']['hex'], '0xC0000005')
        self.assertNotIn('private-data', json.dumps(review))

    def test_shutdown_console_receipts_require_exact_request_phase_and_typed_response(self):
        args = {'action': 'exec', 'command': 'qqq'}
        request = {'kind': 'tool', 'tool': 'console', 'args': args}
        receipt = {'command': 'qqq', 'queued': True}
        self.append({**request, 'result': receipt},
                    {'kind': 'phase', 'name': 'stop-and-restore'},
                    {**request, 'args': {**args, 'command': 'other'}, 'result': receipt},
                    {**request, 'args': {**args, 'action': 'help'}, 'result': receipt},
                    {**request, 'result': {'command': 'qqq', 'queued': False}},
                    {**request, 'result': {'command': 'qqq', 'queued': 1}},
                    {**request, 'result': {'command': 'other', 'queued': True}},
                    {**request, 'result': {**receipt, 'isError': True}},
                    {**request, 'kind': 'tool-error', 'error': 'HTTP 504', 'result': receipt},
                    {'kind': 'phase', 'name': 'archive'},
                    {**request, 'result': receipt})
        self.assertEqual(summarize({}, self.ledger)['execution']['shutdownConsoleRequests'],
                         {'acknowledged': 0, 'notQueued': 1, 'unknown': 4})

    def test_quit_wait_duration_requires_a_consistent_finished_bracket(self):
        self.ledger.touch()
        grace = {'game': self.game, 'command': 'qqq', 'requestAttempted': True, 'observedGone': True,
                 'startedMonotonic': 100, 'deadlineMonotonic': 110, 'waitFinishedMonotonic': 106.5}
        state = {'game': self.game, 'gracefulGameExit': grace}
        def observation():
            return summarize(state, self.ledger)['gracefulExit']['waitObservation']

        self.assertEqual(observation(), {'elapsedSeconds': 6.5, 'graceSeconds': 10,
                                         'processGoneByDeadline': True})
        grace['waitFinishedMonotonic'] = 111.0
        self.assertFalse(observation()['processGoneByDeadline'])
        grace['waitFinishedMonotonic'] = 99.0
        self.assertIsNone(observation())

    def test_payloads_stay_in_raw_log_and_error_counts_use_observed_phase(self):
        self.append({'kind': 'phase', 'name': 'wait-devbench'},
                    {'kind': 'tool-error', 'tool': 'inspect', 'args': {'private': 'payload'},
                     'error': 'HTTP 504 api/tool/inspect: private-response'},
                    {'kind': 'tool-error', 'tool': 'inspect', 'error': 'HTTP 504 retry'},
                    {'kind': 'phase', 'name': 'stop-and-restore'},
                    {'kind': 'mo2-launch', 'result': {'started': False, 'token': 'private-token'}})
        review = summarize({'configuration': {'game_edition': 'se'}, 'restored': True}, self.ledger)
        self.assertEqual(review['gameEdition'], 'se')
        self.assertEqual(review['execution']['toolErrors'], [
            {'tool': 'inspect', 'phase': 'wait-devbench', 'httpStatus': 504, 'count': 2},
        ])
        self.assertEqual({row['area'] for row in review['improvementCandidates']}, {'transport', 'launch'})
        self.assertNotIn('private-', json.dumps(review))

    def test_registry_refusal_retains_phase_without_reclassifying_the_run(self):
        error = ('HTTP 404 api/tool/npc_persistence: '
                 '{"code":404,"error":"unknown tool \'npc_persistence\' (not registered in this game; '
                 'see inspect kind=registrants)"} {"Content-Type": "application/json"}')
        refused = {'kind': 'tool-error', 'tool': 'npc_persistence',
                   'args': {'action': 'identity', 'reference': 'private-form'}, 'error': error}
        self.append({'kind': 'phase', 'name': 'qualify-declared-capabilities'},
                    {'kind': 'devbench-capability', 'tool': 'npc_persistence', 'action': 'identity',
                     'stage': 'before-scenario', 'outcome': 'incompatible-schema', 'mismatchedFields': ['base']},
                    {'kind': 'phase', 'name': 'fixture-setup'}, refused,
                    {**refused, 'tool': 'inspect'}, {**refused, 'error': error.replace('unknown tool', 'failed tool')},
                    {'kind': 'exception', 'exceptionType': 'HTTPResponseError'},
                    {'kind': 'phase', 'name': 'stop-and-restore'})
        result = summarize({'result': 'failed', 'scenarioResult': None, 'restored': True}, self.ledger)
        self.assertEqual(result['execution']['devbenchCapabilities'], [
            {'phase': 'qualify-declared-capabilities', 'tool': 'npc_persistence', 'action': 'identity',
             'stage': 'before-scenario', 'outcome': 'incompatible-schema', 'mismatchedFields': ['base']},
            {'phase': 'fixture-setup', 'tool': 'npc_persistence', 'action': 'identity',
             'stage': 'tool-call', 'outcome': 'tool-not-registered', 'mismatchedFields': []},
        ])
        self.assertEqual(result['execution']['failures'][0]['phase'], 'fixture-setup')
        self.assertEqual((result['result'], result['scenarioResult'], result['restored']), ('failed', None, True))
        self.assertNotIn('private-form', json.dumps(result))

    def test_execution_failure_retains_phase_without_trace_or_cleanup(self):
        self.append({'kind': 'phase', 'name': 'subject-measurement'},
                    {'kind': 'exception', 'exceptionType': 'RuntimeError', 'trace': 'private-result'},
                    {'kind': 'phase', 'name': 'stop-and-restore'},
                    {'kind': 'cleanup-error', 'trace': 'private-cleanup'})
        review = summarize({'result': 'failed', 'scenarioResult': 'failed', 'restored': True}, self.ledger)
        self.assertEqual(review['execution']['failures'], [
            {'phase': 'subject-measurement', 'disposition': 'failed', 'exceptionType': 'RuntimeError'},
        ])
        self.assertNotIn('private-', json.dumps(review))

    def test_game_wait_review_separates_observed_elapsed_from_unknown_completion(self):
        self.append({'kind': 'phase', 'name': 'scenario: first rest'},
                    {'kind': 'game-wait-outcome', 'status': 'verified', 'reasonCode': 'elapsed-time-observed',
                     'requestedGameHours': 24, 'elapsedGameHours': 24.01, 'private': 'private-scene'},
                    {'kind': 'phase', 'name': 'scenario: second rest'},
                    {'kind': 'game-wait-outcome', 'status': 'uncertain', 'reasonCode': 'wait-call-failed',
                     'requestedGameHours': 24, 'elapsedGameHours': 24},
                    {'kind': 'game-wait-outcome', 'status': 'verified', 'reasonCode': 'elapsed-time-observed',
                     'requestedGameHours': 24, 'elapsedGameHours': True},
                    {'kind': 'phase', 'name': 'stop-and-restore'})
        review = summarize({'result': 'failed', 'restored': True}, self.ledger)
        self.assertEqual(review['execution']['gameWaitOutcomes'], [
            {'phase': 'scenario: first rest', 'status': 'verified', 'reasonCode': 'elapsed-time-observed',
             'requestedGameHours': 24, 'elapsedGameHours': 24.01},
            {'phase': 'scenario: second rest', 'status': 'uncertain', 'reasonCode': 'wait-call-failed',
             'requestedGameHours': 24, 'elapsedGameHours': None},
        ])
        self.assertEqual((review['result'], review['restored']), ('failed', True))
        self.assertNotIn('private-scene', json.dumps(review))

    def test_old_exception_and_new_block_keep_independent_observations(self):
        self.append({'kind': 'exception', 'trace': 'private-result'},
                    {'kind': 'phase', 'name': 'wait-devbench'},
                    {'kind': 'execution-blocked', 'exceptionType': 'Blocked'})
        self.assertEqual(summarize({}, self.ledger)['execution']['failures'], [
            {'phase': None, 'disposition': 'failed', 'exceptionType': None},
            {'phase': 'wait-devbench', 'disposition': 'blocked', 'exceptionType': 'Blocked'},
        ])

    def test_scenario_gate_keeps_reason_and_phase_without_changing_any_verdict(self):
        gate = {'kind': 'scenario-gate', 'name': 'active-force-admission', 'disposition': 'blocked',
                'reasonCode': 'passive-baseline-not-stationary', 'required': True}
        self.append({'kind': 'phase', 'name': 'subject'}, {**gate, 'raw': 'private-data'},
                    {'kind': 'phase', 'name': 'stop-and-restore'},
                    {**gate, 'name': 'retirement', 'disposition': 'passed', 'reasonCode': 'retired', 'required': False})
        clean = {**self.exit, 'exitCode': 0, 'exitCodeHex': '0x00000000'}
        state = {'game': self.game, 'result': 'failed', 'scenarioResult': 'failed', 'restored': True,
                 'collectionComplete': True, 'gameProcessObservations': [clean]}
        review = summarize(state, self.ledger)
        self.assertEqual(review['execution']['scenarioGates'], [
            {'phase': 'subject', 'name': 'active-force-admission', 'disposition': 'blocked',
             'reasonCode': 'passive-baseline-not-stationary', 'required': True},
            {'phase': 'stop-and-restore', 'name': 'retirement', 'disposition': 'passed',
             'reasonCode': 'retired', 'required': False},
        ])
        self.assertEqual((review['result'], review['scenarioResult'], review['restored']), ('failed', 'failed', True))
        self.assertEqual(review['nativeExit']['code'], 0)
        self.assertIsNone(summarize({'result': 'failed'}, self.ledger)['scenarioResult'])
        self.assertNotIn('private-data', json.dumps(review))

    def test_scenario_gate_requires_typed_disposition_reason_and_required_flag(self):
        gate = {'kind': 'scenario-gate', 'name': 'admission', 'disposition': 'unavailable',
                'reasonCode': 'missing-observation', 'required': False}
        self.append(gate, *({**gate, **invalid} for invalid in (
            {'required': 1}, {'disposition': 'unexpected'}, {'reasonCode': 'detail with spaces'},
            {'reasonCode': None}, {'name': ''}, {'name': 'a' * 97},
        )))
        self.assertEqual(summarize({}, self.ledger)['execution']['scenarioGates'], [
            {'phase': None, 'name': 'admission', 'disposition': 'unavailable',
             'reasonCode': 'missing-observation', 'required': False},
        ])

    def test_observer_availability_keeps_source_domain_separate_from_successful_snapshot(self):
        args = {'kind': 'world_observer', 'action': 'snapshot'}
        unavailable = {'status': 'unavailable', 'reason': 'private-data'}
        result = {'schemaVersion': 1, 'ok': True, 'phase': 'skse_main_thread_task', 'quality': 'complete',
                  'physics': unavailable, 'render': unavailable}
        receipt = {'kind': 'tool', 'tool': 'inspect', 'args': args, 'result': result}
        self.append({'kind': 'phase', 'name': 'world'}, receipt, receipt,
                    {**receipt, 'args': {'kind': 'world_observer', 'physics': {'refs': ['0x14']}},
                     'result': {**result, 'quality': 'partial', 'physics': {'status': 'partial'}}},
                    {'kind': 'phase', 'name': 'subject'}, receipt)
        state = {'result': 'passed', 'scenarioResult': 'passed', 'restored': True}
        review = summarize(state, self.ledger)
        self.assertEqual(review['execution']['worldObserverAvailability'], [
            {'phase': 'world', 'domain': 'physics', 'status': 'unavailable', 'requested': False, 'count': 2},
            {'phase': 'world', 'domain': 'render', 'status': 'unavailable', 'requested': False, 'count': 3},
            {'phase': 'world', 'domain': 'physics', 'status': 'partial', 'requested': True, 'count': 1},
            {'phase': 'subject', 'domain': 'physics', 'status': 'unavailable', 'requested': False, 'count': 1},
            {'phase': 'subject', 'domain': 'render', 'status': 'unavailable', 'requested': False, 'count': 1},
        ])
        self.assertEqual((review['result'], review['scenarioResult']), ('passed', 'passed'))
        self.assertEqual(review['improvementCandidates'], [])
        self.assertNotIn('private-data', json.dumps(review))

    def test_observer_availability_accepts_only_typed_successful_snapshot_domains(self):
        args = {'kind': 'world_observer', 'physics': {'refs': ['0x14']}}
        result = {'schemaVersion': 1, 'ok': True, 'phase': 'skse_main_thread_task',
                  'physics': {'status': 'available'}, 'render': {'status': 'wrong'}}
        receipt = {'kind': 'tool', 'tool': 'inspect', 'args': args, 'result': result}
        self.append(receipt, {**receipt, 'kind': 'tool-error'}, {**receipt, 'tool': 'papyrus'},
                    {**receipt, 'args': {**args, 'action': 'capabilities'}},
                    *({**receipt, 'result': {**result, **invalid}} for invalid in (
                        {'schemaVersion': True}, {'schemaVersion': 2}, {'ok': 1}, {'ok': False},
                        {'phase': 'unverified_phase'}, {'physics': []},
                    )))
        self.assertEqual(summarize({}, self.ledger)['execution']['worldObserverAvailability'], [
            {'phase': None, 'domain': 'physics', 'status': 'available', 'requested': True, 'count': 1},
        ])

    def test_observer_reference_3d_keeps_the_loaded_actor_and_unloaded_fixture_separate(self):
        player = {'identity': {'form': '0x00000014'}, 'status': 'available', 'loaded3D': True}
        fixture = {'identity': {'form': '0xFF000871'}, 'status': 'available', 'loaded3D': False}
        extra = {**fixture, 'identity': {'form': '0xFF000872'}}
        args = {'kind': 'world_observer', 'action': 'snapshot', 'refs': ['0x14', '0xff000871']}
        result = {'schemaVersion': 1, 'ok': True, 'phase': 'skse_main_thread_task', 'refs': [player, fixture, extra]}
        receipt = {'kind': 'tool', 'tool': 'inspect', 'args': args, 'result': result}
        self.append({'kind': 'phase', 'name': 'fixture'}, receipt, receipt,
                    {**receipt, 'result': {**result, 'refs': [fixture, fixture]}},
                    {**receipt, 'result': {**result, 'refs': [
                        {**fixture, 'loaded3D': 1}, {**player, 'status': 'unavailable'}]}},
                    {'kind': 'phase', 'name': 'later'},
                    {**receipt, 'result': {**result, 'refs': [{**fixture, 'loaded3D': True}]}})
        self.assertEqual(summarize({}, self.ledger)['execution']['worldObserverReference3D'], [
            {'phase': 'fixture', 'reference': '0x00000014', 'loaded3D': True, 'count': 2},
            {'phase': 'fixture', 'reference': '0xFF000871', 'loaded3D': False, 'count': 2},
            {'phase': 'later', 'reference': '0xFF000871', 'loaded3D': True, 'count': 1},
        ])

    def test_capture_receipts_preserve_flags_without_disclosing_names_or_certifying_images(self):
        args = {'kind': 'native', 'checkpointId': 'private-checkpoint'}
        native = {'kind': 'screenshot', 'provider': 'native', 'checkpointId': 'private-checkpoint',
                  'ok': True, 'sceneMismatch': False, 'inconclusive': True, 'uiExcluded': False,
                  'captureElapsedMs': 277, 'frame': 9379, 'path': 'private-path.png'}
        receipt = {'kind': 'tool', 'tool': 'capture', 'args': args, 'result': native}
        extension = {**native, 'provider': 'private-provider', 'sceneMismatch': True,
                     'uiExcluded': True, 'captureElapsedMs': False}
        self.append({'kind': 'phase', 'name': 'photos'}, receipt,
                    {'kind': 'phase', 'name': 'comparison'},
                    {**receipt, 'args': {**args, 'kind': 'private-provider'}, 'result': extension})
        review = summarize({'result': 'failed', 'scenarioResult': 'passed'}, self.ledger)
        self.assertEqual(review['execution']['captureReceipts'], [
            {'phase': 'photos', 'method': 'native', 'ok': True, 'sceneMismatch': False,
             'inconclusive': True, 'uiExcluded': False, 'captureElapsedMs': 277},
            {'phase': 'comparison', 'method': 'extension', 'ok': True, 'sceneMismatch': True,
             'inconclusive': True, 'uiExcluded': True, 'captureElapsedMs': None},
        ])
        self.assertEqual((review['result'], review['scenarioResult']), ('failed', 'passed'))
        self.assertNotIn('private-', json.dumps(review))
        self.assertNotIn('9379', json.dumps(review))

    def test_capture_receipts_require_matching_typed_single_image_reply(self):
        result = {'kind': 'screenshot', 'provider': 'native', 'checkpointId': 'capture',
                  'ok': True, 'sceneMismatch': False, 'inconclusive': True, 'uiExcluded': False}
        receipt = {'kind': 'tool', 'tool': 'capture', 'args': {'kind': 'native'}, 'result': result}
        self.append({**receipt, 'args': {'kind': 'auto', 'allowNative': True}},
                    {**receipt, 'kind': 'tool-error'}, {**receipt, 'tool': 'inspect'},
                    *({**receipt, 'args': args} for args in (
                        {'kind': 'native', 'action': 'status'}, {'kind': 'auto'},
                        {'kind': 'providers'}, {'kind': 'native', 'checkpointId': 'different'},
                    )),
                    *({**receipt, 'result': {**result, **invalid}} for invalid in (
                        {'ok': False}, {'ok': 1}, {'kind': 'burst'}, {'sceneMismatch': 0},
                        {'provider': 'different-provider'}, {'checkpointId': None},
                    )))
        self.assertEqual(summarize({}, self.ledger)['execution']['captureReceipts'], [
            {'phase': None, 'method': 'native', 'ok': True, 'sceneMismatch': False,
             'inconclusive': True, 'uiExcluded': False, 'captureElapsedMs': None},
        ])

    def test_capture_operation_intervals_keep_errors_without_assigning_exposure(self):
        timing = {'schemaVersion': 1, 'status': 'measured', 'clock': 'windows-qpc',
                  'qpcFrequency': 10000000, 'requestQpc': 2000000, 'responseQpc': 5000000}
        receipt = {'kind': 'tool', 'tool': 'capture', 'captureOperationInterval': timing,
                   'clientRequestId': 'private-request', 'result': {'frame': 9379, 'ok': True}}
        self.append({'kind': 'phase', 'name': 'photos'}, receipt,
                    {**receipt, 'kind': 'tool-error', 'error': 'HTTP 404 api/tool/capture: private-details'},
                    {**receipt, 'result': {'ok': False}},
                    {**receipt, 'captureOperationInterval': {'schemaVersion': 1, 'status': 'unavailable'}},
                    {**receipt, 'tool': 'inspect'},
                    {**receipt, 'captureOperationInterval': None},
                    *({**receipt, 'captureOperationInterval': {**timing, **invalid}} for invalid in (
                        {'schemaVersion': True}, {'qpcFrequency': 0}, {'requestQpc': True},
                        {'responseQpc': 1}, {'responseQpc': 2**63}, {'clock': 'private-clock'},
                        {'status': 'estimated'},
                    )))
        review = summarize({'result': 'failed', 'scenarioResult': 'passed'}, self.ledger)
        clocks = {key: timing[key] for key in ('clock', 'qpcFrequency', 'requestQpc', 'responseQpc')}
        self.assertEqual(review['execution']['captureOperationIntervals'], [
            {'phase': 'photos', 'status': 'measured', 'outcome': outcome, **clocks}
            for outcome in ('reply', 'request-error', 'rejected-reply')
        ] + [{'phase': 'photos', 'status': 'unavailable', 'outcome': 'reply'}])
        self.assertEqual(review['execution']['captureReceipts'], [])
        self.assertEqual((review['result'], review['scenarioResult']), ('failed', 'passed'))
        self.assertNotIn('private-', json.dumps(review))
        self.assertNotIn('9379', json.dumps(review))

    def test_file_driver_receipts_follow_commands_and_keep_frames_private(self):
        a, b = 'a' * 32, 'b' * 32
        def event(action, **result):
            return {'kind': 'driver', 'action': action, 'frame': {'left': 'private-geometry'},
                    'result': {'protocolVersion': 2, **result}}

        self.append({'kind': 'phase', 'name': 'near'},
                    event('publish', published=True, publication={'version': 2, 'command': a, 'sequence': 11}),
                    event('status', command=a, sequence=10, acknowledgedByDriver=True),
                    event('status', command=a, sequence=11, acknowledgedByDriver=False),
                    {'kind': 'phase', 'name': 'far'},
                    event('release', published=True, publication={'version': 2, 'command': b, 'sequence': 16}),
                    event('status', command=b, sequence=15, acknowledgedByDriver=True),
                    event('status', command=a, sequence=12, acknowledgedByDriver=True),
                    event('status', command=a, sequence=13, acknowledgedByDriver=True))
        review = summarize({}, self.ledger)
        self.assertEqual(review['execution']['driver'], [
            {'phase': 'near', 'operation': 'publish', 'count': 1},
            {'phase': 'near', 'operation': 'status', 'count': 2},
            {'phase': 'far', 'operation': 'release', 'count': 1},
            {'phase': 'far', 'operation': 'status', 'count': 3},
            {'phase': 'near', 'operation': 'acknowledged', 'count': 1},
            {'phase': 'far', 'operation': 'acknowledgement-unobserved', 'count': 1},
        ])
        self.assertEqual(review['execution']['driverAcknowledgementTiming'], [])
        for private in (a, b, 'private-geometry'):
            self.assertNotIn(private, json.dumps(review))

    def test_driver_uses_first_timed_receipt_and_separates_ambiguous_writes(self):
        good, duplicate = 'a' * 32, 'b' * 32

        def write(command, sequence):
            return {'kind': 'driver', 'action': 'publish', 'result': {
                'protocolVersion': 2, 'published': True, 'publication': {
                    'version': 2, 'command': command, 'sequence': sequence, 'publishedTickMs': 100}}}

        def acknowledge(command, sequence, tick):
            return {'kind': 'driver', 'action': 'status', 'result': {
                'protocolVersion': 2, 'command': command, 'sequence': sequence,
                'acknowledgedByDriver': True, 'observedTickMs': tick}}

        self.append({'kind': 'phase', 'name': 'tracking'}, write(good, 10),
                    acknowledge(good, 9, 105), acknowledge(good, 10, 99),
                    acknowledge(good, 10, 114), acknowledge(good, 11, 125),
                    write(duplicate, 12), acknowledge(duplicate, 12, 130), write(duplicate, 13),
                    write('invalid', 14), write('c' * 32, 15), acknowledge('c' * 32, 16, 883))
        log = summarize({}, self.ledger)['execution']
        self.assertEqual(log['driver'], [
            {'phase': 'tracking', 'operation': 'publish', 'count': 5},
            {'phase': 'tracking', 'operation': 'status', 'count': 6},
            {'phase': 'tracking', 'operation': 'uncorrelated', 'count': 3},
            {'phase': 'tracking', 'operation': 'acknowledged', 'count': 2},
        ])
        self.assertEqual(log['driverAcknowledgementTiming'], [
            {'phase': 'tracking', 'exactSequence': True, 'samples': 1, 'minMs': 14, 'maxMs': 14},
            {'phase': 'tracking', 'exactSequence': False, 'samples': 1, 'minMs': 783, 'maxMs': 783},
        ])

    def test_known_clean_run_does_not_manufacture_a_suggestion(self):
        self.append({'kind': 'mo2-launch', 'result': {'started': True, 'applied': True}})
        normal = dict(self.exit, exitCode=0, exitCodeHex='0x00000000')
        review = summarize({'game': self.game, 'gameProcessObservations': [normal], 'result': 'passed',
                            'collectionComplete': True, 'restored': True}, self.ledger)
        self.assertEqual(review['nativeExit']['code'], 0)
        self.assertEqual(review['execution']['bridgeStartAcknowledgements'], 1)
        self.assertEqual(review['improvementCandidates'], [])

    def bridge_receipts(self):
        boot, launch_id = 'private-boot', 'private-boot:private-launch'
        start = {'kind': 'mo2-launch', 'result': {'started': True, 'applied': True,
                                                 'serverBootId': boot, 'operationRecordId': launch_id}}
        child = {'pid': self.game['pid'], 'creationTime': self.game['birth'], 'path': self.game['path'],
                 'alive': True, 'exit': None}
        launch = {'operationRecordId': launch_id, 'gameChildren': [child],
                  'gameAlive': True, 'gameExitStatus': 'running', 'gameExit': None}
        operation = {'route': '/run', 'id': launch_id, 'serverBootId': boot,
                     'state': 'succeeded', 'terminal': True, 'launch': launch}
        observation = {'kind': 'private-vr-bridge-observation', 'at': 1795250649.8944087,
                       'location': 'game-ended-manager-still-available',
                       'observation': {'serverBootId': boot, 'game': self.game, 'operation': operation}}
        return start, observation

    def test_bridge_child_status_and_clock_are_independent_of_launch_and_native_exit(self):
        start, running = self.bridge_receipts()
        self.append(start, {'kind': 'phase', 'name': 'stop-and-restore'}, running)
        exit_row = {**self.exit, 'firstExitObservedAtUtc': '2026-11-21T08:44:12.514Z',
                    'observedAtUtc': '2026-11-21T08:44:22.722Z'}
        state = {'game': self.game, 'gameProcessObservations': [exit_row]}
        review = summarize(state, self.ledger)
        expected = {'phase': 'stop-and-restore', 'operationState': 'succeeded', 'operationTerminal': True,
                    'gameExitStatus': 'running', 'gameExitCode': None, 'msFromFirstNativeExitObservation': -2620}
        self.assertEqual(review['execution']['bridgeGameObservations'], [expected])
        self.assertEqual(review['nativeExit']['code'], 0xC0000005)
        self.assertNotIn('private-', json.dumps(review))
        self.assertNotIn(running['location'], json.dumps(review))
        self.assertEqual(review['improvementCandidates'][0]['trigger'], 'verified-nonzero-exit')

        running.update(kind='mo2-bridge-observation', at=1795250653.014)
        launch = running['observation']['operation']['launch']
        launch.update(gameExitStatus='observed', gameAlive=False, gameExit=0)
        launch['gameChildren'][0].update(alive=False, exit=0)
        self.append(running)
        review = summarize(state, self.ledger)
        self.assertEqual(review['execution']['bridgeGameObservations'], [expected, {
            **expected, 'gameExitStatus': 'observed', 'gameExitCode': 0, 'msFromFirstNativeExitObservation': 500}])
        self.assertEqual(review['nativeExit']['code'], 0xC0000005)
        observations = summarize({'game': self.game}, self.ledger)['execution']['bridgeGameObservations']
        self.assertIsNone(observations[0]['msFromFirstNativeExitObservation'])

    def test_bridge_child_projection_requires_linked_launch_and_exact_child(self):
        start, row = self.bridge_receipts()
        self.append(row, start)
        observation = row['observation']
        operation, boot = observation['operation'], observation['serverBootId']
        observation['serverBootId'] = 'other-boot'
        self.append(row)
        observation['serverBootId'] = boot
        launch = operation['launch']
        child = launch['gameChildren'][0]
        for key, invalid in (('pid', self.game['pid'] + 1), ('creationTime', float(self.game['birth'])),
                             ('path', 'Other.exe'), ('alive', 1)):
            original = child[key]
            child[key] = invalid
            self.append(row)
            child[key] = original
        launch['gameChildren'].append(child)
        self.append(row)
        self.assertEqual(summarize({'game': self.game}, self.ledger)['execution']['bridgeGameObservations'], [])

    def test_native_window_retains_producer_shortfall_and_gap_independently(self):
        result = {'kind': 'native-sampling-window', 'name': 'contact-dwell', 'samples': 8,
                  'producerSpanNs': 1_499_969_400, 'minSpanNs': 1_500_000_000,
                  'maxGapNs': 235_876_700, 'maxAllowedGapNs': 900_000_000, 'raw': 'private-pose'}
        self.append({'kind': 'phase', 'name': 'subject'}, result,
                    {**result, 'producerSpanNs': 1_500_000_000},
                    {**result, 'producerSpanNs': 1_700_000_000, 'maxGapNs': 901_000_000},
                    {**result, 'samples': True}, {**result, 'maxGapNs': 9_000_000_000})
        review = summarize({'scenarioResult': 'failed'}, self.ledger)
        windows = review['execution']['nativeSamplingWindows']
        self.assertEqual([row['meetsDeclaredTiming'] for row in windows], [False, True, False])
        self.assertEqual(windows[0]['minSpanNs'] - windows[0]['producerSpanNs'], 30_600)
        self.assertEqual(windows[0]['phase'], 'subject')
        self.assertEqual(review['scenarioResult'], 'failed')
        self.assertEqual(review['improvementCandidates'][0]['trigger'], 'declared-native-window-timing-missed')
        self.assertNotIn('private-pose', json.dumps(review))

    def test_task_queue_recovery_and_declared_abandonment_use_recorded_events(self):
        self.append({'kind': 'phase', 'name': 'wait-task-queue'},
                    {'kind': 'task-queue-not-ready'}, {'kind': 'task-queue-not-ready'},
                    {'kind': 'task-queue-ready'},
                    {'kind': 'phase', 'name': 'gameplay-new-game-menu'},
                    {'kind': 'tool-error', 'tool': 'gfx', 'error': 'HTTP 504 timeout'},
                    {'kind': 'common-readiness-abandoned-read', 'tool': 'gfx', 'args': {'private': 'payload'}})
        log = summarize({}, self.ledger)['execution']
        self.assertEqual(log['taskQueue'], {'waitingObservations': 2, 'readyObservations': 1, 'recoveredWaits': 1})
        self.assertEqual(log['abandonedStartupReads'], [
            {'phase': 'gameplay-new-game-menu', 'tool': 'gfx', 'count': 1},
        ])

    def test_new_phase_does_not_confirm_recovery_for_an_unrelated_wait(self):
        self.append({'kind': 'phase', 'name': 'old'}, {'kind': 'task-queue-not-ready'},
                    {'kind': 'phase', 'name': 'new'}, {'kind': 'task-queue-ready'})
        self.assertEqual(summarize({}, self.ledger)['execution']['taskQueue']['recoveredWaits'], 0)

    def test_only_explicit_same_request_links_a_gateway_disposition(self):
        self.append({'kind': 'phase', 'name': 'menu'},
                    {'kind': 'tool-error', 'tool': 'gfx', 'error': 'HTTP 504', 'clientRequestId': 'a'},
                    {'kind': 'common-readiness-abandoned-read', 'tool': 'gfx', 'clientRequestId': 'a'},
                    {'kind': 'tool-error', 'tool': 'gfx', 'error': 'HTTP 504', 'clientRequestId': 'b'},
                    {'kind': 'phase', 'name': 'other'},
                    {'kind': 'common-readiness-abandoned-read', 'tool': 'gfx', 'clientRequestId': 'b'},
                    {'kind': 'tool-error', 'tool': 'gfx', 'error': 'HTTP 504'},
                    {'kind': 'common-readiness-abandoned-read', 'tool': 'gfx'})
        review = summarize({}, self.ledger)
        self.assertEqual(review['execution']['gatewayDispositions'],
                         {'abandonedBeforeStart': 1, 'dispatchedCompletionUnknown': 0, 'unresolved': 2})
        self.assertEqual(review['improvementCandidates'][0]['area'], 'transport')

    def test_known_disposition_needs_no_generic_gateway_suggestion(self):
        self.append({'kind': 'tool-error', 'tool': 'gfx', 'error': 'HTTP 504', 'clientRequestId': 'a'},
                    {'kind': 'common-readiness-abandoned-read', 'tool': 'gfx', 'clientRequestId': 'a'})
        self.assertEqual(summarize({}, self.ledger)['improvementCandidates'], [])

    def test_forwarded_platform_error_does_not_count_as_an_extra_gateway_request(self):
        error = 'HTTP 504 api/tool/inspect: engine busy'
        self.append({'kind': 'tool-error', 'tool': 'inspect', 'error': error, 'clientRequestId': 'leaf'},
                    {'kind': 'tool-error', 'tool': 'platform', 'error': error})
        log = summarize({}, self.ledger)['execution']
        self.assertEqual(len(log['toolErrors']), 2)
        self.assertEqual(log['gatewayDispositions'],
                         {'abandonedBeforeStart': 0, 'dispatchedCompletionUnknown': 0, 'unresolved': 1})

    def test_direct_inspect_abandonment_and_queue_recovery_have_separate_counts(self):
        error = inspect_abandonment_error()
        self.append({'kind': 'phase', 'name': 'wait-task-queue'},
                    {'kind': 'tool-error', 'tool': 'inspect', 'args': {'kind': 'state'}, 'error': error},
                    {'kind': 'task-queue-not-ready', 'error': error},
                    {'kind': 'task-queue-ready'})
        review = summarize({}, self.ledger)
        self.assertEqual(review['execution']['gatewayDispositions'],
                         {'abandonedBeforeStart': 1, 'dispatchedCompletionUnknown': 0, 'unresolved': 0})
        self.assertEqual(review['execution']['taskQueue']['recoveredWaits'], 1)
        self.assertEqual(review['execution']['abandonedStartupReads'], [])
        self.assertEqual(review['improvementCandidates'], [])

    def test_direct_inspect_abandonment_counts_once_with_matching_decision_and_forwarded_error(self):
        error = inspect_abandonment_error()
        self.append({'kind': 'phase', 'name': 'menu'},
                    {'kind': 'tool-error', 'tool': 'inspect', 'args': {'kind': 'scene'},
                     'error': error, 'clientRequestId': 'same'},
                    {'kind': 'common-readiness-abandoned-read', 'tool': 'inspect', 'clientRequestId': 'same'},
                    {'kind': 'tool-error', 'tool': 'platform', 'error': error})
        log = summarize({}, self.ledger)['execution']
        self.assertEqual(log['gatewayDispositions'],
                         {'abandonedBeforeStart': 1, 'dispatchedCompletionUnknown': 0, 'unresolved': 0})
        self.assertEqual(log['abandonedStartupReads'], [{'phase': 'menu', 'tool': 'inspect', 'count': 1}])
        self.assertEqual(len(log['toolErrors']), 2)

    def test_inspect_errors_require_the_direct_provider_receipt_and_known_request(self):
        known = inspect_abandonment_error()
        for args, error in (
            ({'kind': 'state'}, 'HTTP 504 api/tool/inspect: generic timeout'),
            ({'kind': 'state'}, known.replace('api/tool/inspect:', '')),
            ({'kind': 'state'}, known.replace('"code": 504', '"code": 500')),
            ({'kind': 'state'}, known.replace('did not start', 'did not finish')),
            ({'kind': 'refs'}, known),
        ):
            self.append({'kind': 'tool-error', 'tool': 'inspect', 'args': args, 'error': error})
        self.assertEqual(summarize({}, self.ledger)['execution']['gatewayDispositions'],
                         {'abandonedBeforeStart': 0, 'dispatchedCompletionUnknown': 0, 'unresolved': 5})

    def test_one_confirmed_dispatch_preserves_unknown_completion_and_payload_privacy(self):
        args = {'action': 'call', 'script': 'PRIVATE_SCRIPT', 'function': 'Begin', 'timeoutMs': 2600}
        message = ("papyrus call 'PRIVATE_SCRIPT.Begin' was dispatched but did not complete within 2600ms "
                   "(latent call or VM stalled?); it may still run, so check its effect before calling again"
                   "; omitted args filled: PRIVATE_PAYLOAD")
        error = 'HTTP 504 api/tool/papyrus: ' + json.dumps({'code': 504, 'error': message})
        self.append({'kind': 'phase', 'name': 'scenario'},
                    {'kind': 'tool-error', 'tool': 'papyrus', 'error': error + ' {"PRIVATE_HEADER": "private"}',
                     'args': args, 'clientRequestId': 'leaf'},
                    {'kind': 'tool-error', 'tool': 'platform', 'error': error})
        review = summarize({'result': 'failed', 'scenarioResult': 'failed', 'restored': True}, self.ledger)
        self.assertEqual(review['execution']['gatewayDispositions'],
                         {'abandonedBeforeStart': 0, 'dispatchedCompletionUnknown': 1, 'unresolved': 0})
        self.assertEqual([row['trigger'] for row in review['improvementCandidates']],
                         ['dispatched-tool-completion-unknown'])
        self.assertNotIn('PRIVATE_', json.dumps(review))

    def test_unproven_or_foreign_dispatch_stays_unresolved(self):
        args = {'action': 'call', 'script': 'Other', 'function': 'Begin'}
        known = ("papyrus call 'Other.Begin' was dispatched but did not complete within 3000ms "
                 "(latent call or VM stalled?); it may still run, so check its effect before calling again")
        for message, request in (
            ("papyrus call 'Other.Begin' was not dispatched within 3000ms "
             "(main thread busy?); it may still be dispatched later", args),
            (known.replace("'Other.Begin'", "'Different.Begin'"), args),
            (known, {**args, 'timeoutMs': 2600}),
            (known, {**args, 'action': 'describe'}),
        ):
            self.append({'kind': 'tool-error', 'tool': 'papyrus',
                         'error': 'HTTP 504 api/tool/papyrus: ' + json.dumps({'code': 504, 'error': message}),
                         'args': request})
        self.assertEqual(summarize({}, self.ledger)['execution']['gatewayDispositions'],
                         {'abandonedBeforeStart': 0, 'dispatchedCompletionUnknown': 0, 'unresolved': 4})

    def test_collection_rows_preserve_phase_and_recovery_without_replacing_verdict(self):
        error = {'path': 'PRIVATE_PATH', 'error': 'PRIVATE_DETAIL', 'segment': 'before-restart-1'}
        final = {'kind': 'evidence-collected', 'segment': None, 'complete': False,
                 'artifacts': [{'name': 'PRIVATE_ARTIFACT'}], 'errors': []}
        preservation = {'kind': 'recovery-collection-preserved', 'checkpoint': {'manifestSha256': 'a' * 64},
                        'legacyCheckpointUnavailable': False, 'complete': False, 'errors': [error]}
        self.append({'kind': 'phase', 'name': 'scenario'},
                    {'kind': 'collect-error', **error},
                    {**final, 'segment': 'before-restart-1', 'artifacts': [], 'errors': [error]},
                    {'kind': 'phase', 'name': 'stop-and-restore'},
                    final, final, preservation, preservation)
        review = summarize({'id': 'run', 'result': 'failed', 'scenarioResult': 'passed',
                            'collectionComplete': False, 'restored': True, 'phase': 'unused'}, self.ledger)
        self.assertEqual(review['runId'], 'run')
        self.assertEqual((review['scenarioResult'], review['result'], review['restored']), ('passed', 'failed', True))
        self.assertIs(review['collectionComplete'], False)
        final_expected = {'phase': 'stop-and-restore', 'event': final['kind'], 'valid': True, 'segment': 'final',
                          'completeSoFar': False, 'artifactCount': 1, 'segmentErrorCount': 0}
        preserved = {'phase': 'stop-and-restore', 'event': preservation['kind'], 'valid': True, 'segment': 'final',
                     'completeSoFar': False, 'recordedErrorCount': 1,
                     'checkpointRecorded': True, 'manifestDigestRecorded': True}
        self.assertEqual(review['execution']['collectionEvents'], [
            {'line': 2, 'phase': 'scenario', 'event': 'collect-error', 'valid': True,
             'segment': 'before-restart-1', 'collectorException': False},
            {'line': 3, 'phase': 'scenario', 'event': final['kind'], 'valid': True, 'segment': 'before-restart-1',
             'completeSoFar': False, 'artifactCount': 0, 'segmentErrorCount': 1},
            {'line': 5, **final_expected}, {'line': 6, **final_expected},
            {'line': 7, **preserved}, {'line': 8, **preserved},
        ])
        self.assertNotIn('PRIVATE_', json.dumps(review))

    def test_collection_legacy_missing_and_malformed_evidence_are_distinct(self):
        self.ledger.touch()
        self.assertEqual(summarize({}, self.ledger)['execution']['collectionEvents'], [])
        self.append({'kind': 'evidence-collected', 'segment': None, 'complete': 1, 'artifacts': [], 'errors': []},
                    {'kind': 'phase', 'name': 'stop-and-restore'},
                    {'kind': 'collect-error', 'restorationStillRequired': True, 'error': 'PRIVATE_DETAIL'},
                    {'kind': 'collect-error', 'segment': 'PRIVATE_PATH', 'path': 'x', 'error': 'x'},
                    {'kind': 'recovery-collection-preserved', 'checkpoint': {}, 'legacyCheckpointUnavailable': True,
                     'complete': None, 'errors': []})
        review = summarize({}, self.ledger)
        self.assertEqual(review['execution']['collectionEvents'], [
            {'line': 1, 'phase': None, 'event': 'evidence-collected', 'valid': False},
            {'line': 3, 'phase': 'stop-and-restore', 'event': 'collect-error', 'valid': True,
             'segment': 'final', 'collectorException': True},
            {'line': 4, 'phase': 'stop-and-restore', 'event': 'collect-error', 'valid': False},
            {'line': 5, 'phase': 'stop-and-restore', 'event': 'recovery-collection-preserved', 'valid': True,
             'segment': 'final', 'completeSoFar': None, 'recordedErrorCount': 0,
             'checkpointRecorded': False, 'manifestDigestRecorded': False},
        ])
        self.assertNotIn('PRIVATE_', json.dumps(review))

    def test_missing_or_damaged_log_and_foreign_exit_remain_distinct(self):
        passport = {'game': dict(self.game, pid=99), 'gameProcessObservations': [self.exit]}
        missing = summarize(passport, self.ledger)
        self.assertFalse(missing['execution']['available'])
        self.assertIsNone(missing['execution']['captureReceipts'])
        self.assertIsNone(missing['execution']['worldObserverAvailability'])
        self.assertIsNone(missing['execution']['worldObserverReference3D'])
        self.assertIsNone(missing['execution']['scenarioGates'])
        self.assertIsNone(missing['execution']['bridgeGameObservations'])
        self.assertIsNone(missing['execution']['shutdownConsoleRequests'])
        self.assertIsNone(missing['execution']['collectionEvents'])
        self.assertIsNone(missing['nativeExit'])
        self.ledger.write_text('invalid\n42\n', encoding='utf-8')
        damaged = summarize(dict(passport, restored=False), self.ledger)
        self.assertEqual(damaged['execution']['malformedRows'], 2)
        self.assertEqual({row['area'] for row in damaged['improvementCandidates']}, {'evidence', 'recovery'})
