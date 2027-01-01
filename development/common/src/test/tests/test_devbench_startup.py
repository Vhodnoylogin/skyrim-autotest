"""Offline launch binding, using temporary discovery files and native/API fakes."""
import copy
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import devbench_startup as startup


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.wall, self.clock = 2000000000., 10.
        self.game = {'pid': 42184, 'birth': 134398177452980098,
                     'path': r'D:\SteamLibrary\steamapps\common\SkyrimVR\SkyrimVR.exe'}
        self.session = SimpleNamespace(state={'id': 'owned-run', 'owned': [{'role': 'game', 'identity': copy.deepcopy(self.game)}],
            'launchIntents': {'game': {'at': self.wall - 1, 'directory': r'D:\SteamLibrary\steamapps\common\SkyrimVR'}}})
        self.native = SimpleNamespace(alive=Mock(return_value=True))
        self.health = {'ok': True, 'pid': 42184, 'port': 8921, 'exe': 'SkyrimVR.exe', 'vr': True,
                       'frame': 0, 'lastLifecycle': None, 'lastTaskFrame': -1, 'pendingTasks': 0}
        self.request = Mock(side_effect=lambda *a, **kw: copy.deepcopy(self.health))
        self.selected = {'edition': 'vr', 'executable': 'SkyrimVR.exe'}
        for name, callback in [('time', lambda: self.wall), ('monotonic', lambda: self.clock)]:
            patcher = patch.object(startup.time, name, side_effect=callback)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.path = self.write('runtime.json', {'port': 8921})

    def write(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value), encoding='utf-8')
        os.utime(path, (self.wall - .5, self.wall - .5))
        return path

    def admission(self, paths=None, **changes):
        return startup.Admission(self.session, paths or [self.path], self.selected,
            request=self.request, native=self.native, deadline=changes.get('deadline', 100.))

    def test_retained_vr_r04_zero_frames_wait_then_26_admits_without_session_mutation(self):
        before = copy.deepcopy(self.session.state)
        admission = self.admission()
        self.assertIsNone(admission.poll())
        self.assertIsNone(admission.poll())
        self.health['frame'] = 26
        result = admission.poll()
        self.assertEqual(result['game'], self.game)
        self.assertEqual(result['port'], 8921)
        self.assertEqual([h['frame'] for h in result['evidence']['healthSamples']], [0, 26])
        self.assertEqual(result['evidence']['polls'], [2, 3])
        self.assertEqual(self.session.state, before)
        self.assertTrue(result['evidence']['runtimeFile']['sha256'])

    def test_retained_se_r02_contract_supports_port_only_runtime(self):
        self.game.update(pid=40124, birth=134398188202920220,
                         path=r'D:\SteamLibrary\steamapps\common\Skyrim Special Edition\SkyrimSE.exe')
        self.session.state['owned'][0]['identity'] = copy.deepcopy(self.game)
        self.selected.update(edition='se', executable='SkyrimSE.exe')
        self.health.update(pid=40124, exe='SkyrimSE.exe', vr=False)
        admission = self.admission()
        self.assertIsNone(admission.poll())
        self.health['frame'] = 16
        self.assertEqual(admission.poll()['game'], self.game)

    def test_native_runtime_matches_queued_prepared_and_live_game_without_pinning_one_build(self):
        from skyrim_autotest import bridge_readiness, launch_target
        state = self.session.state
        state['configuration'] = dict(bridge_environment='mo2-environment/1', game_edition='vr',
                                      game=state['launchIntents']['game']['directory'])
        target = dict(edition='vr',game=self.game['path'],gameVersion='1.4.15.0')
        state['launchNotice'] = dict(target=target)
        lease = state['environmentLease'] = dict(gameVersion='1.4.15',game=dict(sha256='a'*64,size=300))
        def start():
            admission = self.admission()
            self.assertIsNone(admission.poll())
            self.health['frame'] += 1
            return admission.poll()
        with patch.object(launch_target,'game_version',return_value='1.4.15.0') as read:
            verified = start()['evidence']['gameVersionProof']
            self.assertEqual((verified['fileVersion'],verified['pid'],verified['birth']),
                             (target['gameVersion'],self.game['pid'],self.game['birth']))
            self.assertEqual(verified['image'],lease['game'])
            for invalid in (None, True, '1.4', '1.4.15.1', '1.4.15.0x'):
                with self.subTest(invalid=invalid), self.assertRaises(bridge_readiness.Blocked):
                    read.return_value = invalid
                    start()
            read.return_value = '1.4.15.0'
            with patch.dict(target,game='D:/other/SkyrimVR.exe'), self.assertRaises(bridge_readiness.Blocked):
                start()
            with patch.dict(lease,game=dict(sha256='a'*64,size=True)), self.assertRaises(bridge_readiness.Blocked):
                start()
            for version in ('1.5.97.0','1.6.1179.0','1.7.104.0'):
                with self.subTest(version=version):
                    self.selected.update(edition='se',executable='SkyrimSE.exe')
                    self.health.update(vr=False,exe='SkyrimSE.exe')
                    state['configuration']['game_edition'] = 'se'
                    path = state['configuration']['game'] + r'\SkyrimSE.exe'
                    state['owned'][0]['identity']['path'] = path
                    target.update(edition='se',game=path,gameVersion=version)
                    lease.update(gameVersion=version)
                    read.return_value = version
                    self.assertEqual(start()['evidence']['gameVersionProof']['fileVersion'],version)

    def test_static_frames_from_two_runtime_sources_do_not_cross_qualify(self):
        other = self.write('other.json', {'port': 8922})
        def read(port, route, **kwargs):
            return dict(self.health, port=port, frame=5 if port == 8921 else 20)
        self.request.side_effect = read
        admission = self.admission([self.path, other])
        for _ in range(3):
            self.assertIsNone(admission.poll())
        failure = admission.failure()
        self.assertEqual(failure['boundary'], 'no-advancing-pair')
        self.assertEqual(failure['counts']['stationaryPairs'], 4)
        self.assertEqual(failure['counts']['boundSamples'], 6)
        self.assertFalse(failure['lastErrors'])

    def test_missing_at_lookup_differs_from_a_file_disappearing_during_validation(self):
        admission = self.admission([self.root / 'absent.json', self.path])
        with patch.object(Path, 'open', side_effect=FileNotFoundError('file disappeared')):
            self.assertIsNone(admission.poll())
        counts = admission.failure()['counts']
        self.assertEqual(counts['candidateReads'], 2)
        self.assertEqual(counts['missing'], 1)
        self.assertEqual(counts['coherentFiles'], 0)
        self.request.assert_not_called()

    def test_vr_prelaunch_files_never_contact_old_endpoint(self):
        other = self.write('old.json', {'port': 8922})
        for path in (self.path, other):
            os.utime(path, (self.wall - 300, self.wall - 300))
        admission = self.admission([self.path, other])
        for _ in range(140):
            self.assertIsNone(admission.poll())
        failure = admission.failure()
        self.assertEqual(failure['polls'], 140)
        self.assertEqual(failure['boundary'], 'only-prelaunch-files')
        self.assertEqual(failure['counts']['predatesLaunch'], 280)
        self.assertEqual(failure['counts']['healthRequests'], 0)
        self.request.assert_not_called()
        os.utime(other, (self.wall + 300, self.wall + 300))
        self.assertIsNone(admission.poll())
        self.assertEqual(admission.failure()['boundary'], 'no-coherent-runtime')
        self.assertEqual(admission.failure()['counts']['futureTimestamp'], 1)
        self.assertEqual(failure['counts']['futureTimestamp'], 0)
        self.request.assert_not_called()

    def test_boundaries_survive_mixed_failure_without_attaching(self):
        before = copy.deepcopy(self.session.state)
        admission = self.admission()
        self.native.alive.return_value = False
        self.assertIsNone(admission.poll())
        self.assertEqual(admission.failure()['boundary'], 'no-health-request')
        self.native.alive.return_value = True
        self.health['pid'] += 1
        self.assertIsNone(admission.poll())
        self.path.unlink()
        self.assertIsNone(admission.poll())
        self.assertEqual(admission.failure()['boundary'], 'no-bound-health')
        self.assertEqual(admission.failure()['counts']['healthRequests'], 1)
        self.assertEqual(self.session.state, before)

    def test_reused_pid_with_changed_birth_needs_its_own_two_observations(self):
        admission = self.admission()
        self.assertIsNone(admission.poll())
        self.session.state['owned'][0]['identity']['birth'] += 1
        self.health['frame'] = 10
        self.assertIsNone(admission.poll())
        self.health['frame'] = 11
        self.assertEqual(admission.poll()['game']['birth'], self.game['birth'] + 1)

    def test_multiple_live_owned_games_refuse_before_or_after_health(self):
        other = dict(self.game, pid=42185)
        self.session.state['owned'].append({'role': 'game', 'identity': other})
        admission = self.admission()
        self.assertIsNone(admission.poll())
        self.request.assert_not_called()
        self.session.state['owned'].pop()
        self.assertIsNone(admission.poll())
        def changed(*args, **kwargs):
            self.session.state['owned'].append({'role': 'game', 'identity': other})
            return dict(self.health, frame=1)
        self.request.side_effect = changed
        self.assertIsNone(admission.poll())

    def test_runtime_generation_change_requires_a_new_pair(self):
        admission = self.admission()
        self.assertIsNone(admission.poll())
        replacement = self.write('replacement.json', {'port': 8921})
        replacement.replace(self.path)
        self.health['frame'] = 10
        self.assertIsNone(admission.poll())
        self.health['frame'] = 11
        self.assertIsNotNone(admission.poll())

    def test_counter_regression_is_not_progress_or_a_fresh_baseline_for_same_binding(self):
        admission = self.admission()
        for frame in (20, 1, 2, 21):
            self.health['frame'] = frame
            self.assertIsNone(admission.poll())
        self.assertIn('regressed', admission.last_errors[0]['error'])
        self.assertEqual(admission.failure()['counts']['frameRegressions'], 1)

    def test_every_health_identity_field_and_frame_are_strictly_typed(self):
        malformed = [('ok', 1), ('ok', False), ('pid', True), ('pid', 9), ('port', True), ('port', 8922),
                     ('exe', 'SkyrimSE.exe'), ('vr', 1), ('vr', False), ('frame', True), ('frame', 1.),
                     ('frame', -1), ('frame', None), ('frame', 2 ** 64)]
        original = copy.deepcopy(self.health)
        for field, value in malformed:
            with self.subTest(field=field, value=value):
                self.health = copy.deepcopy(original)
                admission = self.admission()
                self.assertIsNone(admission.poll())
                self.health[field] = value
                self.assertIsNone(admission.poll())
                self.assertTrue(admission.last_errors)
        for field in ('ok', 'pid', 'port', 'exe', 'vr', 'frame'):
            with self.subTest(missing=field):
                self.health = copy.deepcopy(original)
                del self.health[field]
                self.assertIsNone(self.admission().poll())

    def test_stale_future_or_malformed_file_never_probes_an_endpoint(self):
        for when in (self.wall - 2, self.wall + 1):
            os.utime(self.path, (when, when))
            admission = self.admission()
            self.assertIsNone(admission.poll())
        for value in ({'port': True}, {'port': '8921'}, {'port': 0}, {'port': 65536}, [], {}):
            self.write('runtime.json', value)
            self.assertIsNone(self.admission().poll())
        for raw in ('{"port":8921,"port":8922}', '{"port":', 'x' * (startup.LIMIT + 1)):
            self.path.write_text(raw, encoding='utf-8')
            os.utime(self.path, (self.wall - .5, self.wall - .5))
            self.assertIsNone(self.admission().poll())
        self.request.assert_not_called()

    def test_aliases_are_sampled_once_per_poll_and_never_supply_both_samples(self):
        alias = self.root / 'alias.json'
        os.link(self.path, alias)
        admission = self.admission([self.path, alias, self.path])
        self.assertIsNone(admission.poll())
        self.assertEqual(self.request.call_count, 1)
        self.health['frame'] = 1
        self.assertIsNotNone(admission.poll())
        self.assertEqual(self.request.call_count, 2)

    def test_file_replacement_or_port_change_during_health_invalidates_the_bracket(self):
        admission = self.admission()
        self.assertIsNone(admission.poll())
        def changed(*args, **kwargs):
            replacement = self.write('replacement.json', {'port': 8922})
            replacement.replace(self.path)
            return dict(self.health, frame=2)
        self.request.side_effect = changed
        self.assertIsNone(admission.poll())
        self.assertIn('binding changed', admission.last_errors[0]['error'])

    def test_dead_or_unowned_game_after_health_cannot_attach(self):
        for mutation in (lambda: setattr(self.native.alive, 'return_value', False),
                         lambda: self.session.state['owned'].clear()):
            with self.subTest(mutation=mutation):
                self.session.state['owned'] = [{'role': 'game', 'identity': copy.deepcopy(self.game)}]
                self.native.alive.return_value = True
                self.request.side_effect = lambda *a, **k: dict(self.health)
                admission = self.admission()
                self.assertIsNone(admission.poll())
                def changed(*args, **kwargs):
                    mutation()
                    return dict(self.health, frame=2)
                self.request.side_effect = changed
                self.assertIsNone(admission.poll())

    def test_deadline_is_shared_and_rechecked_after_the_response(self):
        admission = self.admission(deadline=11)
        self.assertIsNone(admission.poll())
        self.assertEqual(self.request.call_args.kwargs['timeout'], 1)
        def late(*args, **kwargs):
            self.clock = 11
            return dict(self.health, frame=1)
        self.request.side_effect = late
        self.assertIsNone(admission.poll())
        calls = self.request.call_count
        self.assertIsNone(admission.poll())
        self.assertEqual(self.request.call_count, calls)

    def test_changed_launch_or_run_and_unavailable_source_break_the_pair(self):
        admission = self.admission()
        self.assertIsNone(admission.poll())
        self.path.write_text('{', encoding='utf-8')
        self.assertIsNone(admission.poll())
        self.write('runtime.json', {'port': 8921})
        self.health['frame'] = 5
        self.assertIsNone(admission.poll())
        self.session.state['launchIntents']['game']['at'] += .1
        self.health['frame'] = 6
        self.assertIsNone(admission.poll())
        self.session.state['id'] = 'another-run'
        self.assertIsNone(admission.poll())

    def test_transport_error_is_bounded_unavailability_not_progress(self):
        admission = self.admission()
        self.assertIsNone(admission.poll())
        self.request.side_effect = OSError('listener unavailable')
        self.assertIsNone(admission.poll())
        self.assertEqual(admission.last_errors[0]['error'], 'listener unavailable')
        self.request.side_effect = lambda *a, **k: dict(self.health, frame=2)
        self.assertIsNone(admission.poll())


if __name__ == '__main__':
    unittest.main()
