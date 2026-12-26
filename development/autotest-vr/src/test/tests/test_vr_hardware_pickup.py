from contextlib import nullcontext
from copy import deepcopy
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from skyrim_autotest import platform_client, platform, runner, vr_hardware, vr_hardware_pickup as pickup, vr_pickup
from test_vr_pickup import BINDING, FIXTURE, snapshot


GAME = {'pid': 4321, 'birth': 50, 'path': 'SkyrimVR.exe'}
WORLD = {'game': GAME, 'worldGeneration': 2, 'runId': 'fixture-run', 'port': 8765}
SERVER = {'pid': 1234, 'birth': 45, 'path': 'vrserver.exe'}
DRIVER = 'lighthouse'
PINS = {'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64}
REQUEST = {'action': pickup.ACTION, 'referenceTag': 'firewood', 'operatorSeconds': 12}
CAPABILITY = {'contract': pickup.CONTRACT, 'action': pickup.INPUT_ACTION,
              'available': True, 'ready': True, 'readOnly': True}
SCHEMA = {
    'type': 'object',
    'properties': {'kind': {'const': 'world_observer'},
                   'refs': {'type': 'array', 'minItems': 2, 'maxItems': 2, 'items': {'type': 'string'}}},
    'required': ['kind', 'refs'], 'additionalProperties': False,
}


def nonce(sequence):
    return format(sequence, '032x')


def input_reply(sequence, *, packet=20, left=0, right=0, correlation=None):
    def device(index):
        return {'index': index, 'valid': True, 'connected': True,
                'driverReported': {'parentDriver': DRIVER, 'serialKey': format(index, '064x'),
                                   'trackingSystemKey': 'a' * 64}}

    readings = {'seq': sequence, 'originCode': 1, 'hmd': device(0), 'left': device(1), 'right': device(2)}
    for role, buttons in (('left', left), ('right', right)):
        readings[role].update(controllerReadSucceeded=True, controller={'pressed': buttons, 'packetNumber': packet})
    begin = 1_000_000 + 100_000 * sequence
    return {'contract': pickup.CONTRACT, 'action': pickup.INPUT_ACTION, 'device': 'vrTrackedSet',
            'source': 'openvr_original_driver_reported', 'nonce': correlation or nonce(sequence),
            'producerPid': GAME['pid'], 'driver': DRIVER, 'idleOverrideGeneration': 4,
            'producerBeginNs': begin, 'producerEndNs': begin + 10_000, 'readings': readings}


def parse(reply, *, correlation=None, previous=None):
    return pickup.input_sample(reply, correlation or reply['nonce'], GAME, DRIVER, previous)


def recording():
    common = {'kind': 'input', 'eventType': 'button', 'userEvent': BINDING['event'],
              'device': BINDING['device'], 'idCode': BINDING['key']}
    events = [dict(common, state=state, seq=sequence, tMs=30 * sequence)
              for sequence, state in enumerate(('down', 'held', 'up'), start=1)]
    return {'meta': {'correlationId': WORLD['runId'], 'activityCounts': {'total': len(events)}},
            'activityEvents': events}


class InputProofTests(unittest.TestCase):
    def test_plan_reserves_exact_modules_for_one_installed_hardware_observation(self):
        step = {'tool': 'platform', 'args': {'operation': 'object.perform', 'request': REQUEST}}
        configuration = {'vr_hardware': {'driver': DRIVER}, 'vr_hardware_pickup': PINS}
        modules = {'devbench.dll': PINS['devbenchSha256'],
                   'skyrimworldobserver.dll': PINS['observerSha256']}
        self.assertEqual(pickup.planned(configuration, {'postSteps': [step]}), modules)
        self.assertEqual(pickup.planned(configuration, {}), {})
        for altered, steps in (({'game_edition': 'se'}, [step]), ({}, [step, step])):
            with self.subTest(altered=altered, steps=len(steps)):
                with self.assertRaisesRegex(ValueError, 'one declared observation'):
                    pickup.planned({**configuration, **altered}, {'steps': steps})
        with self.assertRaisesRegex(ValueError, 'exact DevBench and World Observer'):
            pickup.planned({**configuration, 'vr_hardware_pickup': {}}, {'steps': [step]})

    def test_sample_requires_native_producer_and_driver_parent_for_each_distinct_role(self):
        self.assertEqual(parse(input_reply(1))['hands']['right'], {'pressed': 0, 'packet': 20})
        for changes in ({'producerPid': GAME['pid'] + 1}, {'source': 'virtual_driver'},
                        {'driver': 'driver_b'}, {'producerEndNs': 300_000_000}):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, 'Borrowed, malformed or stale'):
                    parse({**input_reply(1), **changes})
        with self.assertRaisesRegex(ValueError, 'Borrowed, malformed or stale'):
            parse(input_reply(1), correlation=nonce(2))
        for role in pickup.ROLES:
            with self.subTest(role=role):
                sample = input_reply(1)
                sample['readings'][role]['driverReported']['parentDriver'] = 'virtual'
                with self.assertRaisesRegex(ValueError, 'cannot be bound'):
                    parse(sample)
        duplicate = input_reply(1)
        duplicate['readings']['right']['index'] = duplicate['readings']['left']['index']
        with self.assertRaisesRegex(ValueError, 'role identities are ambiguous'):
            parse(duplicate)
        duplicate = input_reply(1)
        duplicate['readings']['right']['driverReported']['serialKey'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'role identities are ambiguous'):
            parse(duplicate)

    def test_each_sample_has_fresh_sequence_nonce_and_stable_role_and_scope(self):
        first = parse(input_reply(1))
        second = parse(input_reply(2), previous=first)
        self.assertGreater(second['sequence'], first['sequence'])
        for field, mutate in (
                ('sequence', lambda raw: raw['readings'].update(seq=1)),
                ('time', lambda raw: raw.update(producerBeginNs=1_100_000)),
                ('nonce', lambda raw: raw.update(nonce=first['nonce'])),
                ('origin', lambda raw: raw['readings'].update(originCode=0)),
                ('override', lambda raw: raw.update(idleOverrideGeneration=5)),
                ('role', lambda raw: raw['readings']['right'].update(index=3)),
                ('serial', lambda raw: raw['readings']['right']['driverReported'].update(serialKey='f' * 64))):
            with self.subTest(field=field):
                changed = input_reply(2)
                mutate(changed)
                with self.assertRaisesRegex(ValueError, 'sample order changed'):
                    parse(changed, previous=first)

    def test_native_neutral_press_release_requires_new_packet_latched_to_the_loaded_hand(self):
        scope = {'driverName': DRIVER, 'world': WORLD}
        neutral = parse(input_reply(1))
        trigger = 1 << BINDING['key']
        for replies, reason in (
                ([input_reply(2, packet=21, right=trigger), input_reply(3, packet=22)], None),
                ([input_reply(2, packet=20, right=trigger)], 'press did not advance'),
                ([input_reply(2, packet=21, right=trigger), input_reply(3, packet=21)], 'release did not advance'),
                ([input_reply(2, packet=21, left=trigger)], 'Unexpected controller button'),
                ([input_reply(2, packet=21, left=trigger, right=trigger)], 'Unexpected controller button')):
            with self.subTest(reason=reason, replies=replies):
                backend = Mock()
                backend.remaining.return_value = 1.0
                scripted = iter(replies)

                def response(tool, request):
                    self.assertEqual((tool, request['device'], request['action'], request['driver']),
                                     ('input', 'vrTrackedSet', pickup.INPUT_ACTION, DRIVER))
                    return {**next(scripted), 'nonce': request['nonce']}

                backend.call.side_effect = response
                with patch.object(pickup.time, 'sleep'), patch.object(pickup, '_cue'):
                    if reason is None:
                        pressed, released = pickup._edges(backend, scope, BINDING, neutral)
                        self.assertEqual((pressed['hands']['right']['packet'], released['hands']['right']['packet']),
                                         (21, 22))
                    else:
                        with self.assertRaisesRegex(ValueError, reason):
                            pickup._edges(backend, scope, BINDING, neutral)

    def test_engine_activation_rejects_competing_input_menu_and_wrong_correlation(self):
        clean = recording()
        self.assertEqual(pickup.engine_edges(clean, BINDING, WORLD['runId']), clean['activityEvents'])
        with self.assertRaisesRegex(ValueError, 'recording belongs to another run'):
            pickup.engine_edges(clean, BINDING, 'other-run')
        for other in ({**clean['activityEvents'][0], 'userEvent': 'Teleport Or Activate'},
                      {**clean['activityEvents'][0], 'device': 'viveSecondary'},
                      {'kind': 'menu'}, {'kind': 'lifecycle'}, {'kind': 'console'}, {'kind': 'cell'}):
            with self.subTest(other=other):
                unordered = [clean['activityEvents'][0], other, *clean['activityEvents'][1:]]
                events = [dict(row, seq=seq, tMs=30 * seq) for seq, row in enumerate(unordered, 1)]
                meta = dict(clean['meta'], activityCounts={'total': len(events)})
                with self.assertRaisesRegex(ValueError, 'uncontested loaded Activate'):
                    pickup.engine_edges(dict(meta=meta, activityEvents=events), BINDING, WORLD['runId'])
        rows = clean['activityEvents']
        for broken in ([rows[0], dict(rows[1], seq=3), dict(rows[2], seq=4)],
                       list(reversed(rows)), [rows[0], rows[1]]):
            with self.subTest(broken=broken):
                with self.assertRaisesRegex(ValueError, 'incomplete or unordered'):
                    pickup.engine_edges(dict(clean, activityEvents=broken), BINDING, WORLD['runId'])


class ScopeProofTests(unittest.TestCase):
    def setUp(self):
        self.driver = {'sha256': 'd' * 64}
        self.api = {'sha256': 'e' * 64}
        self.images = {'devbench.dll': {'sha256': PINS['devbenchSha256']},
                       'skyrimworldobserver.dll': {'sha256': PINS['observerSha256']}}
        self.state = {
            'driverBackend': 'hardware', 'configuration': {'vr_hardware': {'driver': DRIVER}},
            'vrHardwareGameOpenVR': {'vrserver': SERVER, 'gameOpenVR': self.api},
            'vrSkseDispatch': {'dispatchHardwareProof': {'driver': self.driver}},
        }
        self.backend = Mock(s=SimpleNamespace(state=self.state), end=60)
        self.backend.remaining.return_value = 8.0
        route = {'driver': {'path': 'driver.dll'}, 'openvrApi': {'path': 'game-api.dll'},
                 'runtimeApi': {'path': 'runtime-api.dll'}}
        self.review = self.enterContext(patch.object(vr_hardware, 'review',
                                                     return_value={'gameOpenVRProofRecorded': True}))
        self.enterContext(patch.object(vr_hardware, 'recheck_route', return_value=route))
        self.image = self.enterContext(patch.object(vr_hardware, '_image', side_effect=[self.driver, self.api]))
        self.scene = self.enterContext(patch.object(vr_hardware, 'read_scene',
                                                    return_value={'headsetConnected': True, 'scenePid': GAME['pid']}))
        self.collect = self.enterContext(patch.object(pickup.mapped_images, 'collect', return_value=self.images))
        self.world = self.enterContext(patch.object(pickup, 'owned_world', return_value=WORLD))
        self.identity = self.enterContext(patch.object(pickup.native, 'identity', return_value=SERVER))
        self.pins = pickup.module_pins(PINS)

    def test_scope_requires_exact_game_process_server_scene_and_mapped_providers(self):
        scope = pickup._scope(self.backend, self.pins)
        self.assertEqual(scope, {'world': WORLD, 'server': SERVER, 'driver': self.driver, 'gameOpenVR': self.api,
                                 'scene': self.scene.return_value, 'providers': self.images, 'driverName': DRIVER})
        self.image.assert_has_calls([call(SERVER, {'path': 'driver.dll'}, 60, absent=(vr_hardware.NULL,)),
                                     call(GAME, {'path': 'game-api.dll'}, 60)])
        self.collect.assert_called_once_with(GAME, self.pins, 60)
        self.identity.assert_called_once_with(SERVER['pid'])
        self.assertEqual(self.world.call_count, 2)

    def test_unadmitted_hardware_or_foreign_scene_cannot_take_provider_evidence(self):
        self.review.return_value['gameOpenVRProofRecorded'] = False
        with self.assertRaisesRegex(ValueError, 'needs the admitted installed SteamVR scene'):
            pickup._scope(self.backend, self.pins)
        self.image.assert_not_called()
        self.review.return_value['gameOpenVRProofRecorded'] = True
        self.scene.return_value['scenePid'] = GAME['pid'] + 1
        with self.assertRaisesRegex(ValueError, 'lost the owned SteamVR scene'):
            pickup._scope(self.backend, self.pins)
        self.collect.assert_not_called()

    def test_changed_driver_mapping_fails_before_using_scene_or_providers(self):
        self.image.side_effect = [{'sha256': '0' * 64}]
        with self.assertRaisesRegex(ValueError, 'driver mapping changed'):
            pickup._scope(self.backend, self.pins)
        self.scene.assert_not_called()
        self.collect.assert_not_called()

    def test_replaced_server_refuses_scope_after_collecting_observations(self):
        self.identity.return_value = dict(SERVER, birth=60)
        with self.assertRaisesRegex(ValueError, 'SteamVR process or OpenVR mapping changed'):
            pickup._scope(self.backend, self.pins)


class ReferenceEffectTests(unittest.TestCase):
    def test_unloaded_unchanged_reference_is_not_retired(self):
        before = vr_pickup.reference_sample(snapshot(1), WORLD, FIXTURE, pickup.BASE)
        unloaded = snapshot(2)
        unloaded['refs'][1]['loaded3D'] = False
        observed = vr_pickup.reference_sample(unloaded, WORLD, FIXTURE, pickup.BASE, before)
        self.assertFalse(observed['itemInWorld'])
        self.assertFalse(pickup.reference_retired(observed))

        backend = Mock()
        backend.pap.return_value = 6
        retired = deepcopy(unloaded)
        retired.update(sampleId=3, producerMonotonicNs=1003)
        retired['refs'][1]['disabled'] = True
        backend.call.side_effect = [unloaded, retired]
        backend.remaining.return_value = 1.0
        with patch.object(platform_client, 'owned_world', return_value=WORLD), patch.object(pickup.time, 'sleep'):
            count, final = pickup._effect(backend, FIXTURE, before, 5)
        self.assertEqual(count, 6)
        self.assertEqual(final['raw'], retired)
        self.assertEqual(backend.call.call_count, 2)

    def test_verified_unresolved_reference_is_retired_but_observer_error_is_not(self):
        before = vr_pickup.reference_sample(snapshot(1), WORLD, FIXTURE, pickup.BASE)
        missing = snapshot(2, absent=True)
        sample = vr_pickup.reference_sample(missing, WORLD, FIXTURE, pickup.BASE, before)
        self.assertTrue(pickup.reference_retired(sample))
        missing['refs'][1]['reason'] = 'Provider unavailable'
        with self.assertRaisesRegex(ValueError, 'absence is unverified'):
            vr_pickup.reference_sample(missing, WORLD, FIXTURE, pickup.BASE, before)


class ObserveTests(unittest.TestCase):
    def setUp(self):
        self.state = {'configuration': {'vr_hardware_pickup': PINS}}
        self.session = SimpleNamespace(state=self.state, log=Mock(), save=Mock(), tool=Mock())
        self.backend = platform.Backend(self.session, time.monotonic() + 15)
        self.enterContext(patch.object(platform.Backend, 'tagged', return_value=FIXTURE))
        self.enterContext(patch('skyrim_autotest.vr_hardware_pickup.fence_devbench', return_value=nullcontext()))
        self.enterContext(patch.object(platform_client, 'owned_world', return_value=WORLD))
        self.enterContext(patch.object(pickup, '_cue'))
        self.enterContext(patch.object(pickup.time, 'sleep'))
        scope = {'world': WORLD, 'server': SERVER, 'driver': {}, 'gameOpenVR': {}, 'providers': {},
                 'scene': {'scenePid': GAME['pid']}, 'driverName': DRIVER}
        self.scope = self.enterContext(patch.object(pickup, '_scope', return_value=scope))
        self.start = self.enterContext(patch.object(pickup.input_activity, 'start'))
        self.recording = recording()
        self.finish = self.enterContext(patch.object(pickup.input_activity, 'finish', return_value=self.recording))
        self.settings = {'bActivateWithBothWands:VRInput': False, 'bImmediatelyGrabObjectOnActivate:VR': False}

        selected = snapshot(1)
        selected['vrPicking'].update(
            nodes={role: {'status': 'available', 'world': {'translation': position}}
                   for role, position in (('primaryAim', [0, 0, 0]), ('rightWand', [1, 0, 0]),
                                          ('leftWand', [30, 0, 0]))},
            gameplayBindings={'status': 'available', 'context': 'gameplay',
                              'devices': {'vivePrimary': {'Activate': [BINDING['mapping']]}}})
        self.snapshots = iter((selected, snapshot(2, absent=True)))
        self.counts = iter((5, 5, 6))
        trigger = 1 << BINDING['key']
        self.samples = iter((input_reply(1), input_reply(2, packet=21, right=trigger), input_reply(3, packet=22)))
        self.session.tool.side_effect = self.response

    def response(self, tool, request, **limits):
        self.assertGreater(limits['deadline'], time.monotonic())
        if tool == 'papyrus':
            args = {key: value for key, value in request.items() if key != 'timeoutMs'}
            if request['script'] == 'Utility':
                setting, = args['args']
                self.assertEqual(args, {'action': 'call', 'script': 'Utility', 'function': 'GetINIBool',
                                        'args': [setting]})
                return {'returned': self.settings[setting]}
            self.assertEqual(args, {
                'action': 'call', 'script': 'ObjectReference', 'function': 'GetItemCount',
                'args': [{'form': pickup.BASE}], 'self': {'form': '0x14'}})
            return {'returned': next(self.counts)}
        if (tool, request) == ('inspect', {'kind': 'extensions'}):
            return {'extensions': [{'kind': 'world_observer', 'descriptor': {'readOnly': True, 'inputSchema': SCHEMA}}]}
        if tool == 'inspect':
            self.assertEqual(request, {'kind': 'world_observer', 'refs': ['0x00000014', FIXTURE]})
            return next(self.snapshots)
        if (tool, request) == ('input', {'action': 'capabilities'}):
            return {'capabilities': {'vrTrackedSet': {'driverProvenance': CAPABILITY}}}
        self.assertEqual((tool, request['action'], request['device'], request['driver']),
                         ('input', pickup.INPUT_ACTION, 'vrTrackedSet', DRIVER))
        self.assertEqual(set(request), {'action', 'device', 'driver', 'nonce'})
        return {**next(self.samples), 'nonce': request['nonce']}

    def assert_unscored(self):
        evidence = self.state['vrHardwarePickup']
        self.assertNotEqual(evidence['status'], 'observed')
        self.assertTrue({'engineEdges', 'afterCount', 'retiredReference', 'finalScope'}.isdisjoint(evidence))
        self.assertNotIn('vr-hardware-pickup-observed', [row.args[0] for row in self.session.log.call_args_list])

    def test_observe_requires_independent_streams_before_attesting_and_cannot_rearm(self):
        result = pickup.observe(self.backend, REQUEST)
        self.assertEqual(result, {'status': 'observed', 'reference': FIXTURE, 'beforeCount': 5,
                                  'afterCount': 6, 'role': 'right', 'driver': DRIVER})
        self.start.assert_called_once_with(self.session)
        self.finish.assert_called_once_with(self.session, require_complete=True)
        self.assertEqual(self.scope.call_count, 2)
        evidence = self.state['vrHardwarePickup']
        self.assertEqual(evidence['engineEdges'], self.recording['activityEvents'])
        self.assertEqual(len({evidence[key]['nonce'] for key in ('neutral', 'press', 'release')}), 3)
        self.assertEqual(evidence['settings'], {'bothWands': False, 'immediateGrab': False, 'selectionRole': 'right'})
        self.assertTrue(pickup.reference_retired(evidence['retiredReference']))
        with self.assertRaisesRegex(ValueError, 'already attempted'):
            pickup.observe(self.backend, REQUEST)

    def test_complete_native_edges_without_engine_receipt_leave_no_success_evidence(self):
        self.recording['activityEvents'].pop()
        self.recording['meta']['activityCounts']['total'] = 2
        with self.assertRaisesRegex(ValueError, 'uncontested loaded Activate'):
            pickup.observe(self.backend, REQUEST)
        self.assert_unscored()
        self.finish.assert_called_once_with(self.session, require_complete=True)

    def test_immediate_grab_is_refused_before_recording(self):
        self.settings['bImmediatelyGrabObjectOnActivate:VR'] = True
        with self.assertRaisesRegex(ValueError, 'immediate grab disabled'):
            pickup.observe(self.backend, REQUEST)
        self.assert_unscored()
        self.start.assert_not_called()

    def test_secondary_button_may_activate_primary_aim_when_both_wands_disabled(self):
        selected, absent = self.snapshots
        selected['vrPicking']['gameplayBindings']['devices']['viveSecondary'] = (
            selected['vrPicking']['gameplayBindings']['devices'].pop('vivePrimary'))
        self.snapshots = iter((selected, absent))
        for event in self.recording['activityEvents']:
            event['device'] = 'viveSecondary'
        self.samples = iter((input_reply(1), input_reply(2, packet=21, left=1 << BINDING['key']),
                             input_reply(3, packet=22)))
        self.assertEqual(pickup.observe(self.backend, REQUEST)['role'], 'left')
        self.assertEqual(self.state['vrHardwarePickup']['settings']['selectionRole'], 'right')

    def test_native_failure_finishes_owned_recorder_and_leaves_no_success_evidence(self):
        self.samples = iter((input_reply(1), input_reply(2, packet=21, left=1 << BINDING['key'])))
        with self.assertRaisesRegex(ValueError, 'Unexpected controller button'):
            pickup.observe(self.backend, REQUEST)
        self.assert_unscored()
        self.finish.assert_called_once_with(self.session, require_complete=True)

    def test_observed_engine_and_reference_effect_without_final_scope_leave_no_success_evidence(self):
        before = self.scope.return_value
        self.scope.side_effect = [before, dict(before, world=dict(WORLD, worldGeneration=3))]
        with self.assertRaisesRegex(ValueError, 'scope changed'):
            pickup.observe(self.backend, REQUEST)
        self.assert_unscored()


if __name__ == '__main__':
    unittest.main()
