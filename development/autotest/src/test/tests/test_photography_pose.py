"""Offline exercise of the actual World Observer ABI path used by photo pose."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import inspect_extension, photography_pose


REFERENCE = '0xFF004243'
GAME = {'pid': 56, 'birth': 150, 'path': 'C:/synthetic/SkyrimSE.exe'}
SESSION = 'owned-observer-run'
INCARNATION = {'sessionId': SESSION, 'loadGeneration': 6, 'runtimeHandle': 12029}
BONES = ['NPC R Hand [RHnd]', 'NPC L Foot [Lft ]']
POLICY = {'bones': BONES, 'translationTolerance': .5, 'rotationTolerance': .01, 'scaleTolerance': .01}
ROOT = {'sampledRootToken': 81, 'firstPerson': False,
        'identityBasis': 'sampled_pointer_and_handle_changes_no_object_retention',
        'unobservedAddressReuseDetectable': False, 'loadedResourcePathsAvailable': False}
TRANSFORM = {'translation': [1., 2., 3.], 'rotationRowMajor': [1., 0., 0., 0., 1., 0., 0., 0., 1.], 'scale': 1.}
IMAGE = {'path': 'C:/synthetic/SkyrimWorldObserver.dll', 'sha256': 'a' * 64}


def fixture_response(sequence=1, clock=1100):
    identity = {'form': REFERENCE, 'loadGeneration': 6, 'runtimeHandle': 12029}
    return deepcopy({'schemaVersion': 1, 'observerVersion': '0.3.1-se104-candidate', 'ok': True,
                     'quality': 'complete', 'sessionId': SESSION, 'loadGeneration': 6, 'sampleId': sequence,
                     'producerFrame': None, 'producerMonotonicNs': clock, 'phase': 'skse_main_thread_task',
                     'units': 'skyrim_engine_units', 'space': 'world',
                     'coherence': {'mode': 'single_main_thread_task', 'physics': 'not_sampled',
                                   'render': 'not_synchronized'},
                     'refs': [{'status': 'available', 'identity': identity, 'rootIdentity': ROOT, 'loaded3D': True,
                               'disabled': False, 'deleted': False, 'position': [1., 2., 3.],
                               'anglesRadians': [0., 0., 0.], 'scale': 1., 'sceneTransform': TRANSFORM}],
                     'nodes': [{'status': 'available', 'identity': identity, 'rootIdentity': ROOT, 'form': REFERENCE,
                                'name': bone, 'firstPerson': False, 'local': TRANSFORM, 'world': TRANSFORM,
                                'worldBound': {'center': [1., 2., 3.], 'radius': 1.},
                                'sceneCollisionObjectPresent': False}
                               for bone in BONES]})


def fixture_export():
    form = {'type': 'string', 'pattern': '^0x[0-9a-fA-F]{1,8}$'}
    request = {'type': 'object', 'additionalProperties': False, 'required': ['ref', 'name'],
               'properties': {'ref': form, 'name': {'type': 'string'}, 'firstPerson': {'type': 'boolean'}}}
    schema = {'type': 'object', 'additionalProperties': False, 'properties': {
        'kind': {'const': 'world_observer'}, 'action': {'enum': ['capabilities', 'snapshot']},
        'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
        'refs': {'type': 'array', 'maxItems': 16, 'items': form},
        'nodes': {'type': 'array', 'maxItems': 64, 'items': request},
    }}
    return {'kind': inspect_extension.KIND, 'provider': 'world_observer', 'providerVersion': '0.3.1-se104-candidate',
            'providerModule': {'basename': 'SkyrimWorldObserver.dll', 'sha256': IMAGE['sha256']}, 'inputSchema': schema,
            'inputs': ['refs', 'nodes'], 'responseContract': 'world-observer-v1',
            'resultTypes': {'nodes': 'array'}}


class PhotographyPoseTests(unittest.TestCase):
    def setUp(self):
        self.lifecycle = {'seq': 20, 'topic': 'world_observer.lifecycle', 'data': {
            'schemaVersion': 1, 'sessionId': SESSION, 'loading': False, 'loadGeneration': 6, 'producerMonotonicNs': 1000}}
        self.state = {'game': GAME, 'ownedWorldGeneration': 1, 'initialWorldTransition': {
            'completed': True, 'afterGame': GAME, 'worldGeneration': 1, 'events': [self.lifecycle]}}
        self.backend = SimpleNamespace(
            s=SimpleNamespace(state=self.state, save=Mock()), remaining=lambda: 4.0,
            guard_world=Mock(return_value=[]), call=Mock())
        self.export = fixture_export()
        inspect_extension.validate_export(self.export)
        self.admission = {'module': IMAGE, 'session': SESSION, 'inputSchemaSha256': 'b' * 64}
        module = patch.object(inspect_extension, '_module', return_value=IMAGE)
        module.start()
        self.addCleanup(module.stop)

    def observe(self, reply=None, incarnation=INCARNATION):
        self.backend.call.return_value = fixture_response() if reply is None else reply
        return photography_pose.sample(self.backend, REFERENCE, incarnation, POLICY,
                                       export=self.export, admission=self.admission)

    def test_policy_fits_the_exact_bounded_observer_request(self):
        result = photography_pose.configuration(POLICY)
        self.assertEqual(result, POLICY)
        self.assertIsNot(result['bones'], BONES)
        for change in ({'bones': BONES * 2}, {'bones': ['\0']}, {'bones': ['Z' * 129]}, {'bones': []},
                       {'rotationTolerance': 3}, {'scaleTolerance': True}, {'translationTolerance': float('nan')}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                photography_pose.configuration({**POLICY, **change})

    def test_one_request_samples_reference_and_exact_third_person_bones(self):
        result = self.observe()
        self.backend.call.assert_called_once_with('inspect', {'kind': 'world_observer', 'action': 'snapshot',
            'timeoutMs': 3000, 'refs': [REFERENCE],
            'nodes': [{'ref': REFERENCE, 'name': bone, 'firstPerson': False} for bone in BONES]})
        self.assertEqual(self.backend.guard_world.call_count, 2)
        self.assertEqual(result['rootIdentity'], ROOT)
        self.assertEqual(set(result['bones']), set(BONES))
        self.assertFalse(result['renderSynchronized'])
        self.assertEqual(result['sample']['observerLifecycleSequence'], 20)
        self.assertEqual(self.state['testExtensionReadCursors']['world_observer'], result['sample'])

    def test_reject_wrong_actor_handle_that_was_returned_by_every_row(self):
        with self.assertRaisesRegex(ValueError, 'different disposable actor incarnation'):
            self.observe(incarnation={**INCARNATION, 'runtimeHandle': 8888})
        with self.assertRaisesRegex(ValueError, 'exact native actor incarnation'):
            self.observe(incarnation={**INCARNATION, 'runtimeHandle': True})

    def test_reject_missing_wrong_or_reordered_bone_rows(self):
        for rows in ([], list(reversed(fixture_response()['nodes']))):
            with self.subTest(rows=len(rows)), self.assertRaisesRegex(ValueError, 'rows|name or tree'):
                self.observe(dict(fixture_response(), nodes=rows))
        reply = fixture_response()
        reply['nodes'][0]['firstPerson'] = True
        with self.assertRaisesRegex(ValueError, 'name or tree'):
            self.observe(reply)

    def test_reject_missing_or_different_root_identity(self):
        reply = fixture_response()
        reply['refs'][0].pop('rootIdentity')
        with self.assertRaisesRegex(ValueError, 'skeleton root identity unavailable'):
            self.observe(reply)
        reply = fixture_response()
        reply['nodes'][0]['rootIdentity'] = {**ROOT, 'sampledRootToken': ROOT['sampledRootToken'] + 1}
        with self.assertRaisesRegex(ValueError, 'same sampled scene root'):
            self.observe(reply)
        reply = fixture_response()
        reply['nodes'][0]['rootIdentity'] = {**ROOT, 'identityBasis': 'different native token policy'}
        with self.assertRaisesRegex(ValueError, 'different sampled skeleton'):
            self.observe(reply)

    def test_reject_incomplete_or_untyped_native_transforms(self):
        for field, value in (('translation', [0., 0.]), ('rotationRowMajor', [1.] * 8), ('scale', True)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'finite .*native node world'):
                reply = fixture_response()
                reply['nodes'][0]['world'] = {**TRANSFORM, field: value}
                self.observe(reply)
        with self.assertRaisesRegex(ValueError, 'Complete sampled SE skeleton'):
            self.observe(dict(fixture_response(), quality='partial'))

    def test_same_epoch_requires_increasing_sequence_and_monotonic_clock(self):
        first = self.observe()
        for duplicate in (fixture_response(), fixture_response(sequence=2, clock=1099)):
            with self.assertRaisesRegex(ValueError, 'snapshot replay'):
                self.observe(duplicate)
        self.assertEqual(self.state['testExtensionReadCursors']['world_observer'], first['sample'])
        second = self.observe(fixture_response(sequence=2))
        self.assertTrue(photography_pose.matches(second, first, POLICY))

    def test_refuses_snapshot_without_current_native_lifecycle(self):
        self.state['initialWorldTransition']['events'] = []
        with self.assertRaisesRegex(ValueError, 'current native lifecycle epoch'):
            self.observe()
        self.assertNotIn('testExtensionReadCursors', self.state)

    def test_retains_late_initial_lifecycle_from_the_world_guard(self):
        self.state['initialWorldTransition']['events'] = []
        self.backend.guard_world.side_effect = [[], [self.lifecycle]]
        self.assertEqual(self.observe()['sample']['observerLifecycleSequence'], 20)
        self.assertEqual(self.state['initialWorldTransition']['observerLifecycleEvents'], [self.lifecycle])

    def test_pose_comparison_respects_world_local_scale_and_root_identity(self):
        first = self.observe()
        second = self.observe(fixture_response(sequence=2))
        self.assertTrue(photography_pose.matches(first, second, POLICY))
        modifications = (('world', 'translation', [1.4, 2.4, 3.]),
                         ('local', 'rotationRowMajor', [1., .02, 0., 0., 1., 0., 0., 0., 1.]),
                         ('local', 'scale', 1.02))
        for space, field, value in modifications:
            with self.subTest(space=space, field=field):
                changed = deepcopy(second)
                changed['bones'][BONES[0]][space][field] = value
                self.assertFalse(photography_pose.matches(first, changed, POLICY))
        changed = deepcopy(second)
        changed['rootIdentity']['sampledRootToken'] += 1
        self.assertFalse(photography_pose.matches(first, changed, POLICY))


if __name__ == '__main__':
    unittest.main()
