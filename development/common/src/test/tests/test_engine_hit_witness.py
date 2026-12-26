"""Offline hit-capture contracts and the real SE attack route; no native queries."""
import copy
from contextlib import ExitStack
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import engine_hit_witness as hit, se_gameplay, se_look
from skyrim_autotest.platform import Backend


GAME = {'pid': 41, 'birth': 300, 'path': r'C:\Synthetic\SkyrimSE.exe'}
WORLD = {'game': GAME, 'worldGeneration': 2, 'runId': 'offline-hit', 'port': 8920}
PLAYER_HANDLE, TARGET_HANDLE = 1048576, 1048577
TARGET, BASE, WEAPON = '0xFF000D08', '0x000A2C91', '0x00012EB7'
IMAGE = {'path': r'C:\Synthetic\devbench.dll', 'sha256': 'a' * 64}
INCARNATION = {'sessionId': 'owned-observer', 'loadGeneration': 2, 'runtimeHandle': TARGET_HANDLE}
PLAYER_INCARNATION = dict(INCARNATION, runtimeHandle=PLAYER_HANDLE)
INPUT = {'device': 'keyboard', 'action': 'tap', 'key': 42,
         'owner': 'autotest-offline-hit', 'durationMs': 50}


def envelope(action):
    return {'contract': hit.CONTRACT, 'action': action, 'pid': GAME['pid'],
            'processCreatedFileTime100ns': GAME['birth'], 'worldEpoch': 2}


def arm(capture='capture-one'):
    return {**envelope('arm'), 'captureId': capture,
            'player': {'form': hit.PLAYER, 'handle': PLAYER_HANDLE},
            'target': {'form': TARGET, 'handle': TARGET_HANDLE},
            'qpcFrequency': 1000, 'armedQpc': 100, 'deadlineQpc': 4100}


def event(sequence=1, tick=160, **values):
    return {'sequence': sequence, 'qpcTicks': tick, 'causeForm': hit.PLAYER,
            'targetForm': TARGET, 'sourceForm': WEAPON, 'projectileForm': '0x00000000',
            'flags': 0, **values}


def finish(armed=None, records=None):
    result = copy.deepcopy(armed or arm())
    result.update(action='finish', closedQpc=200, expired=False, lossCount=0,
                  records=[event()] if records is None else records)
    return result


def registry():
    return {'tools': [{'name': hit.TOOL, 'readOnly': False, 'inputSchema': {
        'type': 'object', 'properties': {
            'action': {'type': 'string', 'enum': ['capabilities', 'arm', 'finish']},
            'captureId': {'type': 'string'}, 'targetRef': {'type': 'string'},
            'maximumMs': {'type': 'integer', 'minimum': 100, 'maximum': hit.MAX_WINDOW_MS}}}}]}


class Harness:
    """An owned in-memory session with all transport and native APIs replaced."""

    def __init__(self):
        self.session = Mock()
        self.session.state = {'id': WORLD['runId'], 'game': copy.deepcopy(GAME),
                              'ownedWorldGeneration': WORLD['worldGeneration'], 'port': WORLD['port'],
                              'configuration': {'game_edition': 'se',
                                                'engine_hit_witness': {'devbenchSha256': IMAGE['sha256']}},
                              'testProfile': 'synthetic-owned', 'gameplayBootstrap': {'completed': True},
                              'activeSemanticCommandId': 'scenario-one'}
        self.saved = []
        self.session.save.side_effect = lambda: self.saved.append(copy.deepcopy(self.session.state))
        self.session.tool.side_effect = self.transport
        self.backend = Backend(self.session, time.monotonic() + 15)
        self.backend.guard_world = Mock()
        self.backend.pause = Mock()
        self.backend.reference_incarnation = Mock(side_effect=self.incarnation)
        self.calls, self.armed = [], None
        self.input_error = self.arm_error = self.finish_error = None
        self.records = [event()]
        self.health_reads = 0
        self.health_after = 900.0
        self.clock = 150
        self.stack = ExitStack()

    def __enter__(self):
        self.stack.enter_context(patch.object(hit.native, 'alive', return_value=True))
        self.stack.enter_context(patch.object(hit.native, 'qpc_frequency', return_value=1000))
        self.stack.enter_context(patch.object(hit.native, 'qpc_ticks', side_effect=lambda: self.clock))
        self.stack.enter_context(patch.object(hit, '_image', return_value=copy.deepcopy(IMAGE)))
        self.stack.enter_context(patch.object(Backend, 'guard_world'))
        # Discovery has its own decoder tests; capture tests never use its GETs.
        if hasattr(hit, '_registry'):
            self.stack.enter_context(patch.object(hit, '_registry'))
        return self

    def __exit__(self, *args):
        return self.stack.__exit__(*args)

    def incarnation(self, reference):
        return copy.deepcopy(PLAYER_INCARNATION if reference == hit.PLAYER else INCARNATION)

    def transport(self, tool, args, **kwargs):
        self.calls.append((tool, copy.deepcopy(args)))
        if tool == hit.TOOL:
            if args['action'] == 'capabilities':
                return {**envelope('capabilities'), 'installed': True, 'loading': False,
                        'maxWindowMs': hit.MAX_WINDOW_MS, 'capacity': hit.CAPACITY}
            if args['action'] == 'arm':
                if self.arm_error:
                    raise self.arm_error
                self.armed = arm(args['captureId'])
                return copy.deepcopy(self.armed)
            if args['action'] == 'finish':
                if self.finish_error:
                    raise self.finish_error
                self.clock = 210
                return finish(self.armed, copy.deepcopy(self.records))
        if tool == 'input':
            if args['action'] == 'capabilities':
                return {'contract': se_gameplay.INPUT_CONTRACT, 'capabilities': {'keyboard': {
                    'version': 1, 'available': True, 'ready': True,
                    'injection': 'Skyrim.BSInputEventQueue', 'encoding': 'DirectInputScanCode',
                    'actions': ['tap'], 'keys': [{'scancode': 42}]}}}
            if args['action'] == 'status':
                return {'contract': se_gameplay.INPUT_CONTRACT, 'ready': True, 'held': []}
            if args['action'] == 'tap':
                if self.input_error:
                    raise self.input_error
                edge = {'generation': 1, 'owner': args['owner'], 'accepted': True,
                        'pending': False, 'scancode': args['key']}
                return {'contract': se_gameplay.INPUT_CONTRACT, 'action': 'tap',
                        'scancode': args['key'], 'down': edge, 'up': {**edge, 'released': True}}
        if tool == 'inspect' and args.get('kind') == 'player':
            return {'playerLoaded': True, 'actorValues': {'health': {'current': 1000.0}},
                    'hands': {'weaponState': 'drawn'},
                    'equipped': {'right': {'formId': WEAPON, 'formType': 'WEAP'}, 'left': None, 'ammo': None}}
        if tool == 'inspect' and args.get('kind') == 'refs':
            self.health_reads += 1
            return {'refs': [{'formId': TARGET, 'base': {'formId': BASE}, 'actor': {
                'health': 1000.0 if self.health_reads <= 2 else self.health_after,
                'alive': True, 'loaded3D': True}}]}
        raise AssertionError(('Unexpected offline transport', tool, args))

    def captures(self):
        return [args['action'] for tool, args in self.calls if tool == hit.TOOL]

    def pulses(self):
        return [args for tool, args in self.calls if tool == 'input' and args.get('action') == 'tap']

    def capture(self):
        return hit.Capture(self.backend, TARGET, copy.deepcopy(INCARNATION), WEAPON)


class EngineHitRecordTests(unittest.TestCase):
    def test_exact_record_and_all_bit_flags_are_observed_not_requested(self):
        for flags in (0, 1, 2, 4, 8, 15, 255):
            with self.subTest(flags=flags):
                result = hit._matched_event(finish(records=[event(flags=flags)]), arm(), WORLD, 150, 210, WEAPON)
                self.assertEqual(result['flags'], flags)
                for name, mask in hit.FLAGS.items():
                    self.assertIs(result[name], bool(flags & mask))
                self.assertEqual(result['sourceForm'], WEAPON)

    def test_other_weapon_or_hit_before_the_pulse_is_not_the_requested_hit(self):
        for rows in ([event(sourceForm='0x0001397E')], [event(tick=149)], []):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, 'unique matching'):
                hit._matched_event(finish(records=rows), arm(), WORLD, 150, 210, WEAPON)

    def test_one_matching_hit_can_follow_an_unrelated_weapon_record(self):
        result = hit._matched_event(finish(records=[event(tick=140, sourceForm='0x0001397E'),
                                                  event(sequence=2, tick=160)]),
                                    arm(), WORLD, 150, 210, WEAPON)
        self.assertEqual(result['sequence'], 2)

    def test_foreign_expired_dropped_and_clock_bounds_are_rejected(self):
        mutations = {
            'foreign-pid': lambda r: r.update(pid=42),
            'foreign-birth': lambda r: r.update(processCreatedFileTime100ns=301),
            'foreign-world': lambda r: r.update(worldEpoch=3),
            'different-capture': lambda r: r.update(captureId='another'),
            'expired': lambda r: r.update(expired=True),
            'loss': lambda r: r.update(lossCount=1),
            'wrong-target-handle': lambda r: r['target'].update(handle=TARGET_HANDLE + 1),
            'wrong-player-handle': lambda r: r['player'].update(handle=PLAYER_HANDLE + 1),
            'wrong-frequency': lambda r: r.update(qpcFrequency=2000),
            'closed-before-pulse': lambda r: r.update(closedQpc=149),
            'closed-after-return': lambda r: r.update(closedQpc=211),
            'closed-after-lease': lambda r: r.update(closedQpc=4101),
            'wrong-cause': lambda r: r['records'][0].update(causeForm='0xFF000D09'),
            'wrong-target': lambda r: r['records'][0].update(targetForm='0xFF000D09'),
            'event-before-arm': lambda r: r['records'][0].update(qpcTicks=99),
            'event-after-close': lambda r: r['records'][0].update(qpcTicks=201),
            'flags-out-of-range': lambda r: r['records'][0].update(flags=256),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                reply = finish()
                mutate(reply)
                with self.assertRaises(ValueError):
                    hit._matched_event(reply, arm(), WORLD, 150, 210, WEAPON)

    def test_reversed_repeated_sequences_and_ambiguous_matching_hits_are_rejected(self):
        cases = [[event(sequence=2), event(sequence=1, tick=170)],
                 [event(), event(tick=170)],
                 [event(tick=170), event(sequence=2, tick=160)],
                 [event(), event(sequence=2, tick=170)]]
        for rows in cases:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                hit._matched_event(finish(records=rows), arm(), WORLD, 150, 210, WEAPON)

    def test_boolean_forms_handles_flags_and_timestamps_never_coerce_to_integers(self):
        mutations = [lambda r: r.update(pid=True), lambda r: r.update(worldEpoch=False),
                     lambda r: r.update(lossCount=False), lambda r: r.update(closedQpc=True),
                     lambda r: r['player'].update(handle=True), lambda r: r['target'].update(handle=True),
                     lambda r: r['records'][0].update(sequence=True),
                     lambda r: r['records'][0].update(qpcTicks=True),
                     lambda r: r['records'][0].update(flags=False)]
        mutations.extend(lambda r, key=key: r['records'][0].update({key: True})
                         for key in ('causeForm', 'targetForm', 'sourceForm', 'projectileForm'))
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                reply = finish()
                mutate(reply)
                with self.assertRaises(ValueError):
                    hit._matched_event(reply, arm(), WORLD, 150, 210, WEAPON)

    def test_arm_rejects_wrong_handles_frequency_epoch_and_unbounded_qpc_lease(self):
        admission = {'worldEpoch': 2}
        mutations = [lambda r: r.update(worldEpoch=3), lambda r: r.update(qpcFrequency=2000),
                     lambda r: r.update(armedQpc=True), lambda r: r.update(deadlineQpc=100),
                     lambda r: r.update(deadlineQpc=5102), lambda r: r['target'].update(handle=True),
                     lambda r: r['target'].update(form='0xFF000D09'),
                     lambda r: r['player'].update(handle=PLAYER_HANDLE + 1)]
        with patch.object(hit.native, 'qpc_frequency', return_value=1000):
            hit._validate_arm(arm(), WORLD, admission, 'capture-one', PLAYER_HANDLE, TARGET, TARGET_HANDLE, 5000)
            for index, mutate in enumerate(mutations):
                with self.subTest(index=index):
                    reply = arm()
                    mutate(reply)
                    with self.assertRaises(ValueError):
                        hit._validate_arm(reply, WORLD, admission, 'capture-one', PLAYER_HANDLE,
                                          TARGET, TARGET_HANDLE, 5000)


class EngineHitCaptureTests(unittest.TestCase):
    def test_diagnostic_close_preserves_empty_loss_free_window_without_replay(self):
        with Harness() as h:
            capture = h.capture()
            capture.pulse(copy.deepcopy(INPUT))
            self.assertEqual(capture.close_observation(), {'status': 'unavailable'})
            h.records = []
            capture.retain_failed_evidence(TimeoutError('Health window ended'))
            self.assertEqual(capture.close_observation(), {'status': 'empty', 'recordCount': 0})
            self.assertEqual(capture.record['finishReturnedQpc'], 210)
            capture.record['finish']['lossCount'] = 1
            self.assertEqual(capture.close_observation(), {'status': 'unusable'})
            self.assertEqual(h.captures(), ['capabilities', 'arm', 'finish'])
            self.assertEqual(h.pulses(), [INPUT])

    def test_success_retains_raw_pulse_and_qpc_record_under_one_durable_command(self):
        with Harness() as h:
            capture = h.capture()
            pulse = capture.pulse(copy.deepcopy(INPUT))
            result = capture.finish()
            self.assertEqual(h.pulses(), [INPUT])
            self.assertEqual(h.captures(), ['capabilities', 'arm', 'finish'])
            saved = h.session.state['engineHitAttempts']['scenario-one']
            self.assertEqual(saved['status'], 'verified')
            self.assertEqual(saved['inputReceipt'], pulse)
            self.assertEqual(saved['finish']['records'][0], event())
            self.assertEqual(result['event']['sourceForm'], WEAPON)
            self.assertEqual(result['pulseStartQpc'], 150)
            statuses = [s['engineHitAttempts']['scenario-one']['status'] for s in h.saved
                        if 'scenario-one' in s.get('engineHitAttempts', {})]
            self.assertEqual(statuses, ['intent', 'armed', 'input-attempted', 'input-attempted',
                                        'uncertain', 'verified'])
            with self.assertRaisesRegex(ValueError, 'never replay'):
                h.capture()

    def test_lost_arm_or_input_acknowledgement_is_durable_and_not_replayed(self):
        for stage in ('arm', 'input'):
            with self.subTest(stage=stage), Harness() as h:
                setattr(h, stage + '_error', TimeoutError(stage + ' outcome unknown'))
                capture = h.capture()
                with self.assertRaisesRegex(TimeoutError, 'outcome unknown') as error:
                    capture.pulse(INPUT)
                capture.retain_failed_evidence(error.exception)
                self.assertEqual(h.session.state['engineHitAttempts']['scenario-one']['status'], 'uncertain')
                self.assertEqual(len(h.pulses()), int(stage == 'input'))
                with self.assertRaisesRegex(ValueError, 'never replay'):
                    h.capture()
                h.session.state['activeSemanticCommandId'] = 'another-command'
                with self.assertRaisesRegex(ValueError, 'unresolved'):
                    h.capture()
                self.assertEqual(h.captures().count('arm'), 1)

    def test_lost_finish_acknowledgement_cannot_be_closed_or_dispatched_again(self):
        with Harness() as h:
            capture = h.capture()
            capture.pulse(INPUT)
            h.finish_error = TimeoutError('finish outcome unknown')
            with self.assertRaisesRegex(TimeoutError, 'outcome unknown') as error:
                capture.finish()
            capture.retain_failed_evidence(error.exception)
            with self.assertRaisesRegex(ValueError, 'unclosed verified arm'):
                capture.finish()
            self.assertEqual(h.captures().count('finish'), 1)
            self.assertEqual(h.session.state['engineHitAttempts']['scenario-one']['status'], 'uncertain')

    def test_same_capture_instance_cannot_rearm_after_uncertain_input(self):
        with Harness() as h:
            capture = h.capture()
            h.input_error = TimeoutError('input outcome unknown')
            with self.assertRaises(TimeoutError):
                capture.pulse(INPUT)
            h.input_error = None
            before = copy.deepcopy(h.session.state['engineHitAttempts'])
            with self.assertRaisesRegex(ValueError, 'replay|attempted|once|uncertain'):
                capture.pulse(INPUT)
            self.assertEqual(h.session.state['engineHitAttempts'], before)
            self.assertEqual(h.captures().count('arm'), 1)
            self.assertEqual(len(h.pulses()), 1)

    def test_preconstructed_capture_cannot_bypass_a_later_unresolved_attempt(self):
        with Harness() as h:
            first, second = h.capture(), h.capture()
            h.input_error = TimeoutError('input outcome unknown')
            with self.assertRaises(TimeoutError):
                first.pulse(INPUT)
            h.input_error = None
            before = copy.deepcopy(h.session.state['engineHitAttempts'])
            with self.assertRaisesRegex(ValueError, 'replay|attempted|once|uncertain') as error:
                second.pulse(INPUT)
            second.retain_failed_evidence(error.exception)
            self.assertEqual(h.session.state['engineHitAttempts'], before)
            self.assertEqual(h.captures().count('arm'), 1)
            self.assertEqual(len(h.pulses()), 1)

    def test_cross_world_or_changed_actor_refuses_before_arm_or_input(self):
        for field, value in [('sessionId', 'foreign'), ('loadGeneration', 3), ('runtimeHandle', TARGET_HANDLE + 1)]:
            with self.subTest(field=field), Harness() as h:
                capture = h.capture()
                target = dict(INCARNATION, **{field: value})
                h.backend.reference_incarnation.side_effect = lambda ref: copy.deepcopy(
                    PLAYER_INCARNATION if ref == hit.PLAYER else target)
                with self.assertRaises(ValueError):
                    capture.pulse(INPUT)
                self.assertNotIn('arm', h.captures())
                self.assertEqual(h.pulses(), [])

    def test_insufficient_or_expired_capture_window_never_sends_input(self):
        with Harness() as h:
            capture = h.capture()
            h.backend.end = time.monotonic() + .1
            with self.assertRaisesRegex(TimeoutError, 'Insufficient time'):
                capture.pulse(INPUT)
            self.assertNotIn('arm', h.captures())
        with Harness() as h:
            capture = h.capture()
            h.clock = 4100
            with self.assertRaisesRegex(TimeoutError, 'lease elapsed'):
                capture.pulse(INPUT)
            self.assertEqual(h.pulses(), [])
            self.assertEqual(h.session.state['engineHitAttempts']['scenario-one']['status'], 'uncertain')

    def test_capture_expiring_during_final_native_target_readback_never_sends_input(self):
        with Harness() as h:
            capture = h.capture()

            def expire_during_readback(backend):
                self.assertLess(backend.remaining(), 3.95)
                h.clock = h.armed['deadlineQpc']
                return {'target': TARGET}

            with self.assertRaisesRegex(TimeoutError, 'lease elapsed') as error:
                capture.pulse(INPUT, target_guard=expire_during_readback)
            capture.retain_failed_evidence(error.exception)
            self.assertEqual(h.pulses(), [])
            self.assertEqual(h.captures(), ['capabilities', 'arm', 'finish'])
            self.assertIsNone(capture.pulse_start)
            with self.assertRaisesRegex(ValueError, 'never replay'):
                capture.pulse(INPUT, target_guard=expire_during_readback)

    def test_wrong_weapon_health_does_not_make_native_capture_verified(self):
        with Harness() as h:
            h.records = [event(sourceForm='0x0001397E')]
            capture = h.capture()
            capture.pulse(INPUT)
            with self.assertRaisesRegex(ValueError, 'unique matching'):
                capture.finish()
            self.assertEqual(h.session.state['engineHitAttempts']['scenario-one']['status'], 'uncertain')
            self.assertEqual(len(h.pulses()), 1)


class EngineHitAdmissionTests(unittest.TestCase):
    def test_published_registry_is_checked_without_issuing_a_capture(self):
        from skyrim_autotest import runner
        backend = Mock()
        backend.remaining.return_value = 10
        with patch.object(runner.transport, 'request', return_value=registry()) as get:
            result = hit._registry(backend, WORLD)
        self.assertRegex(result, r'^[0-9a-f]{64}$')
        get.assert_called_once_with(8920, 'api/tools', timeout=3)
        backend.call.assert_not_called()

    def test_missing_ambiguous_readonly_or_incompatible_registry_is_refused(self):
        from skyrim_autotest import runner
        mutations = [lambda r: r.update(tools=[]),
                     lambda r: r['tools'].append(copy.deepcopy(r['tools'][0])),
                     lambda r: r['tools'][0].update(readOnly=True),
                     lambda r: r['tools'][0]['inputSchema']['properties']['captureId'].update(type='integer'),
                     lambda r: r['tools'][0]['inputSchema']['properties']['action'].update(enum=['arm', 'finish']),
                     lambda r: r['tools'][0]['inputSchema']['properties']['maximumMs'].update(minimum=True),
                     lambda r: r['tools'][0]['inputSchema']['properties']['maximumMs'].update(maximum=6000)]
        for index, mutate in enumerate(mutations):
            with self.subTest(index=index):
                value = registry()
                mutate(value)
                backend = Mock()
                backend.remaining.return_value = 10
                with patch.object(runner.transport, 'request', return_value=value), self.assertRaises(ValueError):
                    hit._registry(backend, WORLD)
                backend.call.assert_not_called()

    def test_policy_and_planning_require_exact_pin_and_supported_scenario(self):
        request = {'domain': 'se-gameplay', 'action': 'attack', 'actorTag': 'target',
                   'durationSeconds': .05, 'requireEngineHit': True}
        scenario = {'steps': [{'tool': 'platform', 'args': {'operation': 'input.perform', 'request': request}}]}
        configuration = {'game_edition': 'se', 'engine_hit_witness': {'devbenchSha256': IMAGE['sha256']}}
        self.assertTrue(hit.planned(scenario, configuration))
        self.assertFalse(hit.planned({'steps': []}, {}))
        legacy = copy.deepcopy(scenario)
        legacy['steps'][0]['args']['request'].pop('requireEngineHit')
        self.assertFalse(hit.planned(legacy, {}))
        for bad in (None, {}, {'devbenchSha256': True}, {'devbenchSha256': 'A' * 64},
                    {'devbenchSha256': IMAGE['sha256'], 'allowFallback': True}):
            with self.subTest(policy=bad), self.assertRaises(ValueError):
                hit.policy(bad)
        for edition in ('vr', None):
            with self.subTest(edition=edition), self.assertRaises(ValueError):
                hit.planned(scenario, {'game_edition': edition, 'engine_hit_witness': configuration['engine_hit_witness']})
        for kind in ('vr-hand-probe', 'vr-mobility-probe'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                hit.planned({**scenario, 'kind': kind}, configuration)
        with self.assertRaisesRegex(ValueError, 'standard SE attack'):
            hit.planned({'postSteps': scenario['steps']}, configuration)

    def test_capability_failure_blocks_at_admission_before_attack(self):
        from skyrim_autotest.runner import Blocked
        session = Mock()
        session.state = {'configuration': {'game_edition': 'se',
                                          'engine_hit_witness': {'devbenchSha256': IMAGE['sha256']}}}
        scenario = {'steps': [{'tool': 'platform', 'args': {'operation': 'input.perform', 'request': {
            'domain': 'se-gameplay', 'action': 'attack', 'requireEngineHit': True}}}]}
        with (patch.object(hit, '_world', return_value=WORLD),
              patch.object(hit, '_admit', side_effect=ValueError('provider not installed')),
              self.assertRaisesRegex(Blocked, 'provider not installed')):
            hit.qualify_scenario(session, scenario)
        session.phase.assert_called_once_with('qualify-engine-hit-witness', 15)
        session.tool.assert_not_called()


class EngineHitSEAttackTests(unittest.TestCase):
    CELL = '0x00032AE7'

    def run_attack(self, h, *, require_hit=True, native_guard=None, fighting=True, baseline=0,
                   post_state=2, post_error=None, health_error=None, health_polls=1, post_in_window=True):
        row = {'reference': TARGET, 'base': BASE, 'incarnation': copy.deepcopy(INCARNATION)}
        request = {'domain': 'se-gameplay', 'action': 'attack', 'actorTag': 'target', 'durationSeconds': .05}
        if require_hit:
            request['requireEngineHit'] = True
        if native_guard is not None:
            request['nativeAim'] = True

        def bounded_health_wait(backend, sample, accepted):
            value = sample()
            if not accepted(value):
                raise TimeoutError('Independent health observation did not show damage')
            return value

        h.clock = 90
        now = time.monotonic()
        delivered_late = False

        def transport(tool, args, **kwargs):
            nonlocal delivered_late
            if tool == 'inspect' and args == {'kind': 'refs', 'formId': hit.PLAYER}:
                h.calls.append((tool, copy.deepcopy(args)))
                sent = bool(h.pulses())
                if sent and post_error is not None:
                    raise post_error
                if sent and not post_in_window:
                    h.clock += 700
                    delivered_late = True
                h.clock += 1
                return {'count': 1, 'refs': [{
                    'formId': hit.PLAYER, 'formType': 'ACHR', 'cell': {'formId': self.CELL},
                    'actor': {'attackState': post_state if sent else baseline, 'loaded3D': True, 'alive': True},
                }]}
            if tool == 'inspect' and args == {'kind': 'refs', 'formId': TARGET} and h.pulses() and health_error:
                raise health_error
            response = h.transport(tool, args, **kwargs)
            if tool == hit.TOOL and args['action'] == 'arm':
                h.clock = 150
            if tool == 'input' and args['action'] == 'tap':
                h.clock = 155
            if tool == hit.TOOL and args['action'] == 'finish' and delivered_late:
                h.clock = 950
                response['closedQpc'] = 900
            return response

        def pap(_, script, function, *args, **kwargs):
            if (script, function) == ('Game', 'IsFightingControlsEnabled'):
                h.calls.append(('papyrus', {'function': function}))
                if isinstance(fighting, Exception):
                    raise fighting
                return fighting
            return 42

        def pause(_):
            if h.health_reads >= 2 + health_polls:
                raise TimeoutError('End of offline health window')

        legacy_guard_error = AssertionError('native aim fell back to Papyrus crosshair') if native_guard else None
        h.session.tool.side_effect = transport
        with (patch.object(se_gameplay, '_guard'),
              patch.object(se_gameplay, '_ready', return_value=({'cell': {'formId': self.CELL}}, False)),
              patch.object(se_gameplay, '_entry', return_value=row),
              patch.object(se_gameplay, '_crosshair', side_effect=legacy_guard_error),
              patch.object(se_look, 'require_selection', side_effect=native_guard),
              patch.object(se_gameplay, '_pap', side_effect=pap),
              patch.object(Backend, 'pause', side_effect=pause),
              patch.object(time, 'monotonic', side_effect=lambda: now + (.7 if delivered_late else 0)),
              patch.object(se_gameplay, '_wait', side_effect=bounded_health_wait)):
            return se_gameplay.perform(h.backend, request), row

    def observation(self, h):
        matching = [call.kwargs for call in h.session.log.call_args_list
                    if call.args == ('se-attack-observation',)]
        self.assertEqual(len(matching), 1)
        return matching[0]

    def test_attack_opt_in_requires_literal_true_and_admits_the_native_aim_provider(self):
        request = {'domain': 'se-gameplay', 'action': 'attack', 'actorTag': 'target', 'durationSeconds': .05,
                   'requireEngineHit': True, 'nativeAim': True}
        self.assertTrue(se_gameplay.validate('input.perform', request))
        scenario = {'steps': [{'tool': 'platform', 'args': {'operation': 'input.perform', 'request': request}}]}
        self.assertTrue(se_look.planned(scenario, {'game_edition': 'se', 'se_look': {
            'devbenchSha256': 'a' * 64, 'observerSha256': 'b' * 64}}))
        for value in (False, None, 1, 'true'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'nativeAim:true'):
                se_gameplay.validate('input.perform', dict(request, nativeAim=value))

    def test_native_aim_checks_exact_target_at_both_boundaries_with_or_without_hit_capture(self):
        for require_hit in (True, False):
            with self.subTest(require_hit=require_hit), Harness() as h:
                readbacks = []

                def observe(backend, row):
                    self.assertEqual((row['reference'], row['incarnation']), (TARGET, INCARNATION))
                    readbacks.append({'target': TARGET, 'runtimeHandle': TARGET_HANDLE, 'sequence': len(readbacks) + 1})
                    h.calls.append(('native-target', {'action': 'sample'}))
                    if len(readbacks) == 1:
                        self.assertIs(backend, h.backend)
                        self.assertNotIn('arm', h.captures())
                    elif require_hit:
                        self.assertEqual(h.captures(), ['capabilities', 'arm'])
                        self.assertLess(backend.end, h.backend.end)
                    return readbacks[-1]

                result, _ = self.run_attack(h, require_hit=require_hit, native_guard=observe)
                self.assertEqual(len(readbacks), 2)
                self.assertEqual(h.pulses(), [INPUT])
                self.assertEqual(result['combat']['matchedPlayerHitObserved'], require_hit)
                tap = h.calls.index(('input', INPUT))
                self.assertEqual(h.calls[tap - 1], ('native-target', {'action': 'sample'}))
                if require_hit:
                    saved = h.session.state['engineHitAttempts']['scenario-one']
                    self.assertEqual(saved['nativeTargetReadback'], readbacks[1])

    def test_changed_native_target_after_arming_records_uncertainty_without_pulse_or_replay(self):
        with Harness() as h:
            guard = Mock(side_effect=[{'target': TARGET}, ValueError('changed native target')])
            with self.assertRaisesRegex(ValueError, 'changed native target'):
                self.run_attack(h, native_guard=guard)
            self.assertEqual(guard.call_count, 2)
            self.assertEqual(h.pulses(), [])
            self.assertEqual(h.captures(), ['capabilities', 'arm', 'finish'])
            saved = h.session.state['engineHitAttempts']['scenario-one']
            self.assertEqual(saved['status'], 'uncertain')
            self.assertNotIn('inputReceipt', saved)
            with self.assertRaisesRegex(ValueError, 'never replay'):
                h.capture()

    def test_real_attack_path_keeps_raw_input_native_hit_and_health_independent(self):
        with Harness() as h:
            result, row = self.run_attack(h)
            combat = result['combat']
            self.assertTrue(row['attackAttempted'])
            self.assertEqual(combat['healthBeforePoints'], 1000.0)
            self.assertEqual(combat['healthAfterPoints'], 900.0)
            self.assertEqual(combat['healthDeltaPoints'], -100.0)
            self.assertTrue(combat['matchedPlayerHitObserved'])
            self.assertEqual(combat['engineHit']['event']['sourceForm'], WEAPON)
            self.assertEqual(result['inputReceipt']['down']['owner'], INPUT['owner'])
            self.assertEqual(h.pulses(), [INPUT])
            self.assertEqual(h.health_reads, 3)
            observed = self.observation(h)
            self.assertEqual((observed['schemaVersion'], observed['fightingControls'], observed['input']),
                             (1, 'enabled', 'accepted'))
            self.assertEqual(observed['player'], {
                'status': 'melee-state-sampled',
                'baseline': {'attackState': 0, 'beforeQpc': 90, 'afterQpc': 91},
                'samples': [{'attackState': 2, 'beforeQpc': 155, 'afterQpc': 156}],
                'qpcFrequency': 1000,
            })
            self.assertEqual(observed['health'], {'status': 'loss-observed', 'beforePoints': 1000.0,
                                                 'lastPoints': 900.0, 'sampleCount': 1})
            self.assertEqual(observed['nativeCapture'], {'status': 'records', 'recordCount': 1})
            self.assertEqual(h.session.log.call_args_list[-2].args, ('se-attack-observation',))

    def test_fighting_guard_requires_literal_true_before_arming_or_input(self):
        for fighting, status in ((False, 'disabled'), (1, 'unavailable'),
                                 (TimeoutError('Typed function unavailable'), 'unavailable')):
            with self.subTest(fighting=fighting), Harness() as h:
                with self.assertRaises((ValueError, TimeoutError)):
                    self.run_attack(h, fighting=fighting)
                self.assertEqual(h.captures(), ['capabilities'])
                self.assertEqual(h.pulses(), [])
                self.assertFalse(h.session.state.get('engineHitAttempts'))
                observed = self.observation(h)
                self.assertEqual(observed['fightingControls'], status)
                self.assertEqual(observed['player']['status'], 'unobserved')
                self.assertEqual(observed['input'], 'not-sent')
                self.assertEqual(observed['nativeCapture'], {'status': 'unavailable'})

    def test_busy_or_malformed_player_baseline_refuses_before_arming(self):
        for baseline, status in ((3, 'baseline-busy'), (True, 'unavailable'), (7, 'unavailable')):
            with self.subTest(baseline=baseline), Harness() as h:
                with self.assertRaises(ValueError):
                    self.run_attack(h, baseline=baseline)
                self.assertEqual(h.captures(), ['capabilities'])
                self.assertEqual(h.pulses(), [])
                self.assertEqual(self.observation(h)['player']['status'], status)

    def test_unobserved_or_unavailable_player_phase_cannot_veto_proven_attack(self):
        for post_state, post_error, status in ((0, None, 'transition-unobserved'),
                                               (6, None, 'transition-unobserved'),
                                               (2, TimeoutError('Player read timed out'), 'unavailable')):
            with self.subTest(post_state=post_state, status=status), Harness() as h:
                result, _ = self.run_attack(h, post_state=post_state, post_error=post_error)
                self.assertTrue(result['combat']['matchedPlayerHitObserved'])
                self.assertEqual(self.observation(h)['player']['status'], status)
                self.assertEqual(h.pulses(), [INPUT])

    def test_out_of_window_player_phase_does_not_count_as_attack_observation(self):
        with Harness() as h:
            result, _ = self.run_attack(h, post_in_window=False)
            self.assertTrue(result['combat']['matchedPlayerHitObserved'])
            self.assertEqual(self.observation(h)['player']['status'], 'unavailable')
            self.assertEqual(self.observation(h)['player']['samples'], [])
            self.assertEqual(h.pulses(), [INPUT])

    def test_uncertain_input_keeps_native_close_unavailable_as_attack_evidence(self):
        with Harness() as h:
            h.input_error = TimeoutError('Input acknowledgement timed out')
            with self.assertRaisesRegex(TimeoutError, 'Input acknowledgement timed out'):
                self.run_attack(h)
            observed = self.observation(h)
            self.assertEqual(observed['input'], 'uncertain')
            self.assertEqual(observed['player']['samples'], [])
            self.assertEqual(observed['nativeCapture'], {'status': 'unavailable'})
            self.assertEqual(h.captures().count('finish'), 1)
            self.assertEqual(h.pulses(), [INPUT])

    def test_empty_capture_and_unchanged_health_are_separate_with_a_bounded_player_sample(self):
        with Harness() as h:
            h.health_after = 1000.0
            h.records = []
            with self.assertRaisesRegex(TimeoutError, 'Independent health'):
                self.run_attack(h, post_state=0, health_polls=8)
            observed = self.observation(h)
            self.assertEqual(observed['player']['status'], 'transition-unobserved')
            self.assertEqual(len(observed['player']['samples']), 6)
            self.assertEqual(observed['health']['sampleCount'], 8)
            self.assertEqual(observed['health']['status'], 'window-no-observed-loss')
            self.assertEqual(observed['nativeCapture'], {'status': 'empty', 'recordCount': 0})
            self.assertEqual(h.captures().count('finish'), 1)
            self.assertEqual(h.pulses(), [INPUT])

    def test_provider_health_timeout_does_not_assert_unchanged_health(self):
        with Harness() as h:
            with self.assertRaisesRegex(TimeoutError, 'Provider health read timed out'):
                self.run_attack(h, health_error=TimeoutError('Provider health read timed out'))
            observed = self.observation(h)
            self.assertEqual(observed['health']['status'], 'unavailable')
            self.assertIsNone(observed['health']['lastPoints'])
            self.assertEqual(h.captures().count('finish'), 1)
            self.assertEqual(h.pulses(), [INPUT])

    def test_native_hit_without_independent_health_loss_fails_and_is_never_replayed(self):
        with Harness() as h:
            h.health_after = 1000.0
            with self.assertRaisesRegex(TimeoutError, 'Independent health'):
                self.run_attack(h)
            self.assertEqual(len(h.pulses()), 1)
            self.assertEqual(h.captures().count('finish'), 1)
            self.assertEqual(h.session.state['engineHitAttempts']['scenario-one']['status'], 'uncertain')
            with self.assertRaisesRegex(ValueError, 'never replay'):
                h.capture()

    def test_health_loss_with_another_weapon_does_not_pass_attack_witness(self):
        with Harness() as h:
            h.records = [event(sourceForm='0x0001397E')]
            with self.assertRaisesRegex(ValueError, 'unique matching'):
                self.run_attack(h)
            self.assertEqual(h.health_reads, 3)
            self.assertEqual(len(h.pulses()), 1)
            self.assertEqual(h.captures().count('finish'), 1)

    def test_legacy_attack_does_not_silently_require_or_claim_a_native_hit(self):
        with Harness() as h:
            result, _ = self.run_attack(h, require_hit=False)
            self.assertFalse(result['combat']['matchedPlayerHitObserved'])
            self.assertNotIn('engineHit', result['combat'])
            self.assertEqual(h.captures(), [])
            self.assertEqual(len(h.pulses()), 1)


if __name__ == '__main__':
    unittest.main()
