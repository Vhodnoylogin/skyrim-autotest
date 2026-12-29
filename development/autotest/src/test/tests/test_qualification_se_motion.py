"""Replay an actual SE executor movement journal using synthetic native transport."""

import copy
import hashlib
from importlib.resources import files
import json
import math
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from skyrim_autotest import (api_contract, inspect_extension, motion_archive, qualification_se_motion, qualification_steps,
                             runner, scenario_evidence, scenarios, se_gameplay, se_motion)


RUN = '20261123-000000-abc123'
GAME = {'pid': 314, 'birth': 159265, 'path': r'C:\Synthetic\SkyrimSE.exe'}
CELL = '0x00032AE7'
WORLD = {'runId': RUN, 'game': GAME, 'port': 8800, 'worldGeneration': 1}
GENERATION, SCANCODE = 53, 17
IMAGE = {'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
         'basis': 'unique loaded module path and stable disk image'}
HOST = {**IMAGE, 'path': r'C:\Synthetic\DevBench.dll', 'sha256': 'a' * 64}
OBSERVER = {**IMAGE, 'path': r'C:\Synthetic\AutotestSELocomotionObserver.dll', 'sha256': 'b' * 64}
MODULES = {'game': GAME, 'worldGeneration': 1,
           'images': {'devbench.dll': HOST, se_motion.DLL.casefold(): OBSERVER}}
CONFIG = {'game_edition': 'se', 'se_motion': {'devbenchSha256': HOST['sha256'],
                                            'locomotionSha256': OBSERVER['sha256']}}
MOVEMENT = next(step for step in json.loads(files('skyrim_autotest').joinpath(
    'examples', 'se-full-cycle.scenario.json').read_bytes())['steps']
                if step['args'].get('request', {}).get('action') == 'move-hold')


class Clock:
    def __init__(self):
        self.now = 40.

    def monotonic(self):
        return self.now

    def monotonic_ns(self):
        return round(self.now * 1_000_000_000)


class Backend:
    def __init__(self, session, deadline):
        self.s, self.end = session, deadline

    def remaining(self):
        available = self.end - self.s.clock.now
        if available <= 0:
            raise TimeoutError('Synthetic operation exhausted its deadline')
        return available

    def pause(self, delay):
        if delay >= self.remaining():
            raise TimeoutError('Synthetic pause exhausted its deadline')
        self.s.clock.now += delay

    def call(self, tool, args):
        return self.s.tool(tool, args, timeout=min(12., self.remaining()), deadline=self.end)


class Session:
    """Inert native envelopes and time, with the executor's actual step correlation."""

    def __init__(self, directory):
        self.dir = directory
        self.scene = {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': CELL}}
        self.state = {'id': RUN, 'game': GAME, 'port': WORLD['port'], 'ownedWorldGeneration': 1, 'checks': [],
                      'configuration': copy.deepcopy(CONFIG), 'initialWorldTransition': {
                          'afterGame': GAME, 'worldGeneration': 1, 'scene': self.scene}}
        self.clock = Clock()
        self.journal = []
        self.lease = None
        self.sample_count = self.post_count = 0
        self.released_position = None
        self.generation = GENERATION - 1
        self.swimming = False
        self.report_guards = False
        self.world_event_read = False
        self.world_cursor = 2

    def save(self):
        pass

    def log(self, kind, **values):
        row = {'at': self.clock.now + 1_795_000_000, 'kind': kind, **values}
        scope = scenario_evidence.journal_context(self)
        if scope is not None:
            row['scenarioStep'] = scope
        self.journal.append(copy.deepcopy(row))

    def phase(self, name, seconds):
        self.state['phase'] = name
        self.log('phase', name=name, deadline=self.clock.now + seconds)

    def world(self, backend):
        if self.report_guards:
            previous, events = self.world_cursor, []
            if self.generation == GENERATION and self.lease is None and not self.world_event_read:
                self.world_event_read = True
                self.world_cursor += 1
                events = [{'seq': self.world_cursor, 'topic': 'lifecycle', 'data': {'event': 'saveGame'}}]
                # A separate reader may collect an event already seen by the owned-world reader.
                self.log('owned-save-lifecycle-envelope', runId=RUN, game=GAME, cursorRequested=previous,
                         loadOrdinal=None, restartOrdinal=None, envelope={'headSeq': self.world_cursor, 'events': events})
            self.log('owned-save-lifecycle-envelope', runId=RUN, game=GAME, cursorRequested=previous,
                     loadOrdinal=None, restartOrdinal=None, transitionKey='initialWorldTransition',
                     envelope={'headSeq': self.world_cursor, 'events': events})
            self.log('platform-current-world-validated', game=GAME, generation=1, cursor=self.world_cursor,
                     basis='initialWorldTransition and contiguous native lifecycle; old probe remains invalid')
        return WORLD

    def input(self, args):
        action = args['action']
        response = {'contract': se_gameplay.INPUT_CONTRACT, 'device': 'keyboard'}
        if action == 'capabilities':
            return {**response, 'capabilities': {'keyboard': {'version': 1, 'available': True, 'ready': True,
                    'injection': 'Skyrim.BSInputEventQueue', 'encoding': 'DirectInputScanCode',
                    'actions': ['down', 'up'], 'maximumMaxHoldMs': 60_000, 'fencedHold': se_motion.FENCE,
                    'keys': [{'scancode': SCANCODE, 'engineDevice': 'keyboard'}]}}}
        if action == 'status':
            held = []
            if self.lease:
                owner, code, begin, limit = self.lease
                elapsed = math.floor((self.clock.now - begin) * 1000)
                held.append({'owner': owner, 'scancode': code, 'generation': self.generation,
                             'heldForMs': elapsed, 'remainingMs': limit - elapsed})
            return {**response, 'ready': True, 'held': held}
        owner, code = args['owner'], args['key']
        if action == 'down' and self.lease is None:
            self.generation += 1
            self.lease = owner, code, self.clock.now, args['maxHoldMs']
        elif action == 'up' and self.lease is not None and args['expectedGeneration'] == self.generation:
            self.released_position = (self.clock.now - self.lease[2]) * 25
            self.lease = None
            self.post_count = 0
        else:
            raise AssertionError(f'Unexpected synthetic input {args!r}')
        return {**response, 'action': action, 'owner': owner, 'scancode': code, 'generation': self.generation,
                'accepted': True, 'pending': False, 'released': action == 'up', 'frame': int(self.clock.now * 90)}

    def inspect(self, args):
        kind = args['kind']
        if kind == 'scene':
            return self.scene
        if kind == 'extensions':
            return {'extensions': [{'kind': se_motion.PROVIDER,
                    'descriptor': {'readOnly': True, 'inputSchema': se_motion._export(OBSERVER['sha256'])['inputSchema']}}]}
        if kind != se_motion.PROVIDER:
            raise AssertionError(f'Unexpected synthetic inspect request {args!r}')
        native = {'ok': True, 'schemaVersion': 2, 'contract': 'owned-snapshot-v2', 'provider': kind,
                  'providerVersion': '1.0.0', 'lifecycleEpoch': 3, 'readOnly': True,
                  'process': {'identityAvailable': True, 'pid': GAME['pid'], 'createdFileTime100ns': GAME['birth']},
                  'protocol': se_motion.PROTOCOL, 'edition': 'se', 'runtimeVersion': se_motion.RUNTIME}
        if args['action'] == 'capabilities':
            return {**native, 'actions': ['capabilities', 'snapshot']}
        self.sample_count += 1
        if self.lease:
            x = (self.clock.now - self.lease[2]) * 25
            moving = True
        elif self.released_position is not None:
            # Authentic stop loop may need additional reads before two stable samples.
            x = self.released_position + (0., 5., 9., 10.)[min(self.post_count, 3)]
            moving = self.post_count == 0
            self.post_count += 1
        else:
            x, moving = 0., False
        return {**native, 'available': True, 'units': 'skyrim_engine_units',
                'sample': {'lifecycleEpoch': 3, 'sequence': self.sample_count, 'clock': 'steady_clock',
                           'phase': 'skse_main_thread_task', 'producerMonotonicNs': 19_000_000_000_000 + self.clock.monotonic_ns(),
                           'requestNonce': args['requestNonce']},
                'player': {'formId': '0x00000014', 'baseFormId': '0x00000007', 'runtimeHandle': 42,
                           'loaded3D': True, 'position': [x, 2., 3.]},
                'cell': {'formId': self.scene['cell']['formId'], 'worldspaceFormId': '0x00000000'},
                'locomotion': {'moving': moving, 'swimming': self.swimming},
                'ui': {'paused': False, 'blockingMenu': False, 'freezeTime': False}}

    def tool(self, name, args, *, timeout, deadline):
        self.clock.now += .01
        if name == 'platform':
            result = se_motion.perform(Backend(self, deadline), args['request'])
        elif name == 'inspect':
            result = self.inspect(args)
        elif name == 'input':
            result = self.input(args)
        elif name == 'menu':
            result = {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}
        elif name == 'papyrus':
            script = args['script']
            function, params, kind, value = ({'Game': ('IsMovementControlsEnabled', [], 'bool', True),
                                             'Input': ('GetMappedKey', ['string', 'int'], 'int', SCANCODE)}[script])
            if args['action'] == 'describe':
                result = {'name': script, 'globalFunctions': [{'name': function, 'native': True,
                          'params': [{'type': param} for param in params], 'returnType': kind}]}
            else:
                result = {'called': True, 'returnedType': kind, 'returned': value}
        else:
            raise AssertionError(f'Unexpected synthetic tool {name}')
        self.log('tool', tool=name, args=args, result=result)
        return result


class MovementQualificationTests(unittest.TestCase):
    def official_menus(self, session):
        """Exercise the real readiness selection and runner's actual wire adaptation."""
        original_tool = session.tool
        session.heartbeat_failed = Event()
        requests = []

        def request(port, route, args=None, **kwargs):
            if route == 'api/health':
                return {'pid': GAME['pid']}
            if route == 'api/tool/menu' and args == {'action': 'list'}:
                requests.append(copy.deepcopy(args))
                return {'messageBoxOpen': False, 'openMenus': [], 'registered': []}
            raise AssertionError((route, args))

        def tool(name, args, *, timeout=12, deadline=None):
            if name != 'menu':
                return original_tool(name, args, timeout=timeout, deadline=deadline)
            with patch.object(runner.transport, 'request', side_effect=request), patch.object(runner.native, 'alive', return_value=True):
                return runner.Session.tool(session, name, args, timeout=timeout)

        session.tool = tool
        descriptor = {'tools': [
            {'name': 'menu', 'inputSchema': {'properties': {'action': {'type': 'string'}}}},
            {'name': 'notice', 'inputSchema': {'properties': {'action': {'enum': ['list']}}}},
            {'name': 'gfx', 'inputSchema': {'properties': {'op': {'enum': ['get', 'set', 'call']}, **{
                key: {'type': kind} for key, kind in (('menu', 'string'), ('path', 'string'), ('args', 'array'))}}}},
        ]}
        with patch.object(runner.transport, 'request', return_value=descriptor):
            api_contract.qualify_readiness(session)
        return requests

    def execute(self, session, scenario):
        registry = {'tools': [{'name': 'input', 'inputSchema': {
            'properties': {'expectedGeneration': {'type': 'integer', 'minimum': 1}}}}]}
        with (patch.object(runner.transport, 'request', return_value=registry),
              patch.object(inspect_extension, '_module', side_effect=lambda backend, game, pin: (
                  MODULES['images'][pin['basename'].casefold()])),
              patch.object(se_motion, '_world', side_effect=session.world),
              patch.object(se_gameplay, '_guard'),
              patch.object(se_motion, 'PlatformClient', Backend),
              patch.object(se_motion, 'time', session.clock),
              patch.object(scenarios, 'time', session.clock),
              patch.object(scenario_evidence, 'time', session.clock)):
            se_motion.qualify_scenario(session, scenario)
            scenarios.execute(session, scenario)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.directory = directory
        session = Session(directory)
        scenario = {'schemaVersion': 1, 'steps': [MOVEMENT]}
        self.collect(session, scenario)

    def collect(self, session, scenario):
        directory = session.dir
        self.execute(session, scenario)
        self.state = session.state
        self.state['ownedWorldGeneration'] = 2  # The canonical run later loads its owned checkpoint.
        self.journal = session.journal
        journal_path = directory / 'steps.jsonl'
        journal_path.write_bytes(b''.join((json.dumps(row) + '\n').encode('utf-8') for row in self.journal))
        self.slots = qualification_steps._read_receipts(directory, 'steps', [MOVEMENT], RUN)
        self.slot, = self.slots
        self.slot['motionRows'] = []
        self.admissions = []
        qualification_steps._read_journal(journal_path, self.slots, se_admissions=self.admissions)
        qualification_steps._verify_journal_result(self.slot)

    def verify(self):
        qualification_se_motion.verify(self.slots, self.state, MODULES, self.admissions)
        return self.slot['proof']['nativeMovement']

    def action(self, action):
        return next((line, row) for line, row in self.slot['motionRows']
                    if row.get('tool') == 'input' and row['args']['action'] == action)

    def alter_summary(self):
        record = self.slot['raw']
        self.state['seMotionAttempts'][record['actionId']] = copy.deepcopy(record)

    def test_qualification_replays_the_original_fenced_hold_and_last_two_stop_samples(self):
        proof = self.verify()
        self.assertGreaterEqual(proof['distanceGameUnits'], 20)
        self.assertGreaterEqual(proof['qualifiedSampleCount'], 3)
        self.assertEqual(proof['leaseGeneration'], GENERATION)
        self.assertEqual(proof['downLine'], self.action('down')[0])
        self.assertEqual(proof['upLine'], self.action('up')[0])
        self.assertEqual(self.journal[proof['neutralLine'] - 1]['result']['held'], [])
        after = [(line, row) for line, row in self.slot['motionRows'] if line > proof['neutralLine']
                 and row.get('tool') == 'inspect' and row['args'].get('kind') == se_motion.PROVIDER]
        self.assertEqual(len(after), 4)
        self.assertEqual(proof['settledLines'], [line for line, _ in after[-2:]])
        coverage = proof['sampledMovement']
        self.assertGreater(coverage['sampledMovementNs'], 0)
        self.assertGreaterEqual(coverage['acknowledgementToReleaseRequestNs'],
                                se_motion.hold_duration_ns(MOVEMENT['args']['request']['durationSeconds']))
        self.assertFalse(coverage['continuousMovementProven'])

    def test_qualification_replays_the_selected_official_plain_menu_list(self):
        directory = self.directory / 'official-menus'
        directory.mkdir()
        session = Session(directory)
        requests = self.official_menus(session)
        self.collect(session, {'schemaVersion': 1, 'steps': [MOVEMENT]})
        proof = self.verify()
        menu, = [row for _, row in self.slot['motionRows'] if row.get('tool') == 'menu']
        self.assertEqual(menu['args'], {'action': 'list'})
        self.assertEqual(menu['result']['menuObservationContract'], 'official-menu-blockedBy')
        self.assertEqual(requests, [{'action': 'list'}, {'action': 'list'}])
        self.assertGreater(proof['sampledMovement']['sampledMovementNs'], 0)
        self.assertEqual(len([row for _, row in self.admissions if row['kind'] == 'readiness-api-contract']), 1)

    def test_official_plain_list_needs_original_adapter_projection_and_prior_readiness(self):
        directory = self.directory / 'official-negative-controls'
        directory.mkdir()
        session = Session(directory)
        self.official_menus(session)
        self.collect(session, {'schemaVersion': 1, 'steps': [MOVEMENT]})
        original = copy.deepcopy((self.slot, self.state, self.admissions))
        for change in ('no contract', 'no adapter', 'extra argument', 'flags false', 'no admission',
                       'wrong admission', 'later admission', 'scoped admission', 'duplicate admission', 'wrong state',
                       'blocking menu', 'blockedBy'):
            with self.subTest(change=change):
                self.slot, self.state, self.admissions = copy.deepcopy(original)
                self.slots[:] = [self.slot]
                menu_line, menu = next((line, row) for line, row in self.slot['motionRows'] if row.get('tool') == 'menu')
                selected = next(i for i, (_, row) in enumerate(self.admissions) if row['kind'] == 'readiness-api-contract')
                selected_line, admission = self.admissions[selected]
                if change == 'no contract':
                    menu['result'].pop('menuObservationContract')
                elif change == 'no adapter':
                    menu['result'].pop('adapterWarnings')
                elif change == 'extra argument':
                    menu['args']['name'] = 'HUD Menu'
                elif change == 'flags false':
                    menu['args']['includeFlags'] = False
                elif change == 'no admission':
                    self.admissions.pop(selected)
                elif change == 'wrong admission':
                    admission['nativeMenuFlags'] = True
                elif change == 'later admission':
                    self.admissions[selected] = menu_line + 1, admission
                elif change == 'scoped admission':
                    admission['scenarioStep'] = copy.deepcopy(menu['scenarioStep'])
                elif change == 'duplicate admission':
                    self.admissions.append((selected_line + 1, copy.deepcopy(admission)))
                elif change == 'wrong state':
                    self.state['readinessApi']['nativeMenuFlags'] = True
                elif change == 'blocking menu':
                    menu['result']['openMenus'] = ['InventoryMenu']
                else:
                    menu['result']['blockedBy'] = [{'name': 'MessageBoxMenu'}]
                with self.assertRaises(ValueError):
                    self.verify()

    def test_native_flag_readiness_cannot_be_downgraded_to_an_official_projection(self):
        menu = next(row for _, row in self.slot['motionRows'] if row.get('tool') == 'menu')
        menu['result']['menuObservationContract'] = 'official-menu-blockedBy'
        with self.assertRaisesRegex(ValueError, 'native menu flags were replaced'):
            self.verify()

    def test_native_flag_readiness_still_rejects_a_pausing_menu(self):
        menu = next(row for _, row in self.slot['motionRows'] if row.get('tool') == 'menu')
        menu['result']['openMenus'] = ['InventoryMenu']
        menu['result']['menuStates'] = [{'name': 'InventoryMenu', 'available': True, 'alwaysOpen': False,
                                        'pausesGame': True, 'modal': False, 'usesCursor': True,
                                        'usesMenuContext': True, 'freezeFramePause': False}]
        with self.assertRaisesRegex(ValueError, 'gameplay readiness reads'):
            self.verify()

    def test_refuses_shortened_host_hold_even_with_consistent_edited_coverage(self):
        record = self.slot['raw']
        duration = se_motion.hold_duration_ns(record['requestedDurationSeconds'])
        record['upIntentHostNs'] = record['downAcknowledgedHostNs'] + duration - 1
        edited = se_motion.sampled_movement(record)
        record['sampledMovement'] = edited
        self.alter_summary()
        marker = next(row for _, row in self.slot['motionRows'] if row.get('kind') == 'se-motion-sampled-coverage')
        marker['sampledMovement'] = edited
        with self.assertRaisesRegex(ValueError, 'ended before its requested'):
            self.verify()

    def test_refuses_coverage_that_disagrees_with_unchanged_native_samples(self):
        record = self.slot['raw']
        record['sampledMovement']['sampledMovementNs'] += 1
        self.alter_summary()
        marker = next(row for _, row in self.slot['motionRows'] if row.get('kind') == 'se-motion-sampled-coverage')
        marker['sampledMovement'] = copy.deepcopy(record['sampledMovement'])
        with self.assertRaisesRegex(ValueError, 'coverage differs'):
            self.verify()

    def test_sampled_minimum_refuses_after_release_and_preserves_partial_evidence(self):
        directory = self.directory / 'insufficient-coverage'
        directory.mkdir()
        step = copy.deepcopy(MOVEMENT)
        request = step['args']['request']
        request['minimumSampledMovementSeconds'] = request['durationSeconds']
        session = Session(directory)
        with self.assertRaisesRegex(ValueError, 'below the declared minimum'):
            self.execute(session, {'schemaVersion': 1, 'steps': [step]})
        record = session.state['seMotionAttempts'][request['actionId']]
        self.assertTrue(record['keyboardNeutral'])
        self.assertTrue(record['upReceipt']['released'])
        self.assertEqual(record['status'], 'released')
        self.assertGreater(record['sampledMovement']['sampledMovementNs'], 0)
        self.assertLess(record['sampledMovement']['sampledMovementNs'], se_motion.hold_duration_ns(request['durationSeconds']))
        self.assertEqual([row['args']['action'] for row in session.journal if row.get('tool') == 'input'
                          and row['args']['action'] in ('down', 'up')], ['down', 'up'])

    def test_refuses_lost_original_admission_or_foreign_extra_input_mutation(self):
        original = self.admissions
        self.admissions = [entry for entry in original if entry[1].get('kind') != 'se-motion-input-registry']
        with self.assertRaisesRegex(ValueError, 'input registry'):
            self.verify()
        self.admissions = original
        row = next(row for _, row in self.slot['motionRows'] if row.get('tool') == 'papyrus'
                   and row['args']['action'] == 'describe')
        row.update(tool='input', args={'action': 'tap', 'key': SCANCODE})
        with self.assertRaisesRegex(ValueError, 'unrelated input mutation'):
            self.verify()

    def test_release_requires_down_generation_even_with_consistent_edited_summary(self):
        _, release = self.action('up')
        release['args']['expectedGeneration'] += 1
        self.slot['raw']['upRequest'] = copy.deepcopy(release['args'])
        self.alter_summary()
        with self.assertRaisesRegex(ValueError, 'exact native generation'):
            self.verify()

    def test_requires_original_order_and_fresh_nonce_inside_each_lease_bracket(self):
        original = self.slot['motionRows']
        press = self.action('down')[0]
        position = next(i for i, (line, row) in enumerate(original) if line > press
                        and row.get('tool') == 'inspect' and row['args'].get('kind') == se_motion.PROVIDER)
        swapped = original.copy()
        a, before = swapped[position - 1]
        b, sample = swapped[position]
        swapped[position - 1:position + 1] = [(a, sample), (b, before)]
        self.slot['motionRows'] = swapped
        with self.assertRaisesRegex(ValueError, 'brackets are out of order'):
            self.verify()
        self.slot['motionRows'] = original
        duplicate = next(row for line, row in original[position + 1:] if row.get('tool') == 'inspect'
                         and row['args'].get('kind') == se_motion.PROVIDER)
        duplicate['args']['requestNonce'] = duplicate['result']['sample']['requestNonce'] = sample['args']['requestNonce']
        with self.assertRaisesRegex(ValueError, 'replayed nonce'):
            self.verify()

    def test_native_lease_cannot_grow_between_brackets_even_when_both_reads_agree(self):
        held = self.slot['raw']['heldSamples']
        press, release = self.action('down')[0], self.action('up')[0]
        statuses = [row['result'] for line, row in self.slot['motionRows'] if press < line < release
                    and row.get('tool') == 'input' and row['args']['action'] == 'status']
        for index, side in enumerate(('Before', 'After'), 2):
            remaining = held[0]['leaseAfterRemainingMs'] + 1
            status = statuses[index]
            status['held'][0].update(remainingMs=remaining,
                                     heldForMs=self.slot['raw']['downRequest']['maxHoldMs'] - remaining)
            held[1][f'lease{side}RemainingMs'] = remaining
            held[1][f'lease{side}Status'] = copy.deepcopy(status)
        markers = [row for _, row in self.slot['motionRows'] if row['kind'] == 'se-motion-held-sample']
        markers[1]['sample'] = copy.deepcopy(held[1])
        self.alter_summary()
        with self.assertRaisesRegex(ValueError, 'lease grew'):
            self.verify()

    def test_neutral_release_and_two_fresh_stationary_samples_are_independent(self):
        original = copy.deepcopy(self.slot)
        for corruption, message in (('key remains held', 'neutral keyboard'), ('stale clock', 'clock did not advance'),
                                    ('moving', 'two original consecutive stable samples'),
                                    ('drift', 'two original consecutive stable samples')):
            with self.subTest(corruption=corruption):
                self.slot = copy.deepcopy(original)
                self.slots[:] = [self.slot]
                release = self.action('up')[0]
                later = [(line, row) for line, row in self.slot['motionRows'] if line > release]
                record = self.slot['raw']
                if corruption == 'key remains held':
                    neutral = next(row for _, row in later if row.get('tool') == 'input' and row['args']['action'] == 'status')
                    neutral['result'] = copy.deepcopy(record['heldSamples'][-1]['leaseAfterStatus'])
                    record['releaseKeyboardStatus'] = copy.deepcopy(neutral['result'])
                else:
                    raw = [row['result'] for _, row in later if row.get('tool') == 'inspect'
                           and row['args'].get('kind') == se_motion.PROVIDER]
                    final, summary = raw[-1], record['settled'][-1]
                    if corruption == 'stale clock':
                        final['sample']['producerMonotonicNs'] = summary['producerNs'] = raw[-2]['sample']['producerMonotonicNs']
                    elif corruption == 'moving':
                        final['locomotion']['moving'] = summary['moving'] = True
                    else:
                        final['player']['position'][0] = summary['position'][0] = raw[-2]['player']['position'][0] + 4
                self.alter_summary()
                with self.assertRaisesRegex(ValueError, message):
                    self.verify()

    def test_recomputes_movement_from_native_positions_when_all_summary_copies_are_changed(self):
        claimed = self.slot['raw']['movement']
        claimed['distanceGameUnits'] += 20
        marker = next(row for _, row in self.slot['motionRows'] if row['kind'] == 'se-motion-completed')
        marker['movement'] = copy.deepcopy(claimed)
        self.alter_summary()
        with self.assertRaisesRegex(ValueError, 'summary differs'):
            self.verify()

    def test_offline_archive_replays_two_swim_holds_in_the_declared_noncanonical_cell(self):
        self.archive_two_swim_holds(official=False)

    def test_offline_archive_replays_the_official_adapter_with_the_same_world_guards(self):
        self.archive_two_swim_holds(official=True)

    def archive_two_swim_holds(self, *, official):
        directory = self.directory / 'synthetic-water'
        directory.mkdir()
        session = Session(directory)
        session.report_guards = session.swimming = True
        if official:
            self.official_menus(session)
        session.scene['cell'] = {'editorId': 'SyntheticWater', 'formId': '0x00012345'}
        initial = session.state['initialWorldTransition']
        initial.update(completed=True, beforeGame=GAME, mode='fixture', cursorBefore=0, cursor=2,
                       events=[{'seq': 1, 'topic': 'lifecycle', 'data': {'event': 'preLoadGame'}},
                               {'seq': 2, 'topic': 'lifecycle', 'data': {'event': 'postLoadGame', 'loaded': True}}],
                       menus={'messageBoxOpen': False, 'openMenus': [], 'menuStates': []})
        session.log('initial-world-completed', transition=initial)
        steps = []
        for direction in ('forward', 'back'):
            step = copy.deepcopy(MOVEMENT)
            step['args']['request'].update(actionId='synthetic-' + direction, direction=direction, locomotion='swimming')
            steps.append(step)
        scenario = {'schemaVersion': 1, 'cell': 'SyntheticWater', 'steps': steps, 'fixture': {
            'saveStem': 'synthetic', 'essSha256': 'c' * 64, 'skseSha256': 'd' * 64}}
        scenario_bytes = json.dumps(scenario).encode('utf-8')
        (directory / 'scenario.json').write_bytes(scenario_bytes)
        session.state.update(scenario=scenario, scenarioHash=hashlib.sha256(scenario_bytes).hexdigest(), gameEdition='se')
        session.state['configuration'].update(overwrite=r'C:\Synthetic\Overwrite', staged_plugins=[
            {'destination': r'SKSE\Plugins\DevBench.dll', 'sha256': HOST['sha256']}])
        session.state['stagedPlugins'] = [{'destination': r'C:\Synthetic\Overwrite\SKSE\Plugins\DevBench.dll',
                                           'sha256': HOST['sha256']}]
        source = directory / 'executor-source'
        source.mkdir()
        session.state['executorHashes'] = {}
        for name in ('runner.py', 'se_motion.py', 'scenario_evidence.py'):
            raw = (Path(se_motion.__file__).parent / name).read_bytes()
            (source / name).write_bytes(raw)
            session.state['executorHashes'][name] = hashlib.sha256(raw).hexdigest()
        self.execute(session, scenario)
        initial['cursor'] = session.world_cursor
        session.state['done'] = True
        (directory / 'state.json').write_text(json.dumps(session.state), encoding='utf-8')
        result = {key: session.state[key] for key in ('id', 'seMotionAttempts', 'seMotionCapability')}
        (directory / 'result.json').write_text(json.dumps(result), encoding='utf-8')
        journal = directory / 'steps.jsonl'

        def write(rows):
            journal.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')

        write(session.journal)
        proof = motion_archive.verify(directory)
        self.assertEqual(proof['status'], 'verified', proof)
        self.assertEqual(proof['cell']['editorId'], 'SyntheticWater')
        self.assertEqual(proof['lifecycle']['cursorAfter'], 3)
        self.assertEqual(len(proof['holds']), 2)
        first, second = (row['nativeMovement'] for row in proof['holds'])
        self.assertEqual(first['leaseGeneration'] + 1, second['leaseGeneration'])
        self.assertLess(first['worldGuards'][1], second['worldGuards'][0])
        self.assertEqual(proof['sampledMovementNs'], sum(row['sampledMovement']['sampledMovementNs'] for row in (first, second)))
        self.assertFalse(proof['continuousMovementProven'])

        if official:
            write([row for row in session.journal if row['kind'] != 'readiness-api-contract'])
            self.assertIn('official movement readiness contract', motion_archive.verify(directory)['reason'])
            rows = copy.deepcopy(session.journal)
            scoped_menu = next(row for row in rows if row.get('tool') == 'menu' and 'scenarioStep' in row)
            scoped_menu.pop('scenarioStep')
            write(rows)
            self.assertIn('movement dispatch menus', motion_archive.verify(directory)['reason'])

        rows = copy.deepcopy(session.journal)
        frozen = rows[second['baselineLine'] - 1]
        old_nonce = rows[first['baselineLine'] - 1]['args']['requestNonce']
        frozen['args']['requestNonce'] = frozen['result']['sample']['requestNonce'] = old_nonce
        write(rows)
        self.assertIn('replayed nonce', motion_archive.verify(directory)['reason'])

        write([row for row in session.journal if row['kind'] != 'se-motion-capability'])
        self.assertIn('movement admission', motion_archive.verify(directory)['reason'])

        rows = copy.deepcopy(session.journal)
        crossing = next(row['envelope']['events'][0] for row in rows
                        if row.get('transitionKey') == 'initialWorldTransition' and row['envelope']['events'])
        crossing.update(topic='scene.cellLoaded', data={'cell': 'Other'})
        write(rows)
        self.assertIn('load or cell transition', motion_archive.verify(directory)['reason'])

        rows = copy.deepcopy(session.journal)
        scoped = rows[second['downLine'] - 1]
        rows.insert(second['downLine'], {'at': scoped['at'], 'kind': 'tool', 'tool': 'console',
                                       'args': {'action': 'exec', 'command': 'player.getpos x'},
                                       'result': {}, 'scenarioStep': scoped['scenarioStep']})
        write(rows)
        self.assertIn('unrelated tool call', motion_archive.verify(directory)['reason'])
