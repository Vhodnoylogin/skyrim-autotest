"""Offline wait receipts never replace independently measured game passage."""
import copy
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from skyrim_autotest import game_wait, platform, runner, scenarios
from skyrim_autotest.session_guard import HTTPResponseError


GAME = {'pid': 1234, 'birth': 5678, 'exe': r'C:\Fixture\SkyrimSE.exe'}
BLOCKED = 'blocked (see the in-game HUD message just shown)'


def scene(days=100.25, hour=6.0, cell='0x00032AE7'):
    return {'playerLoaded': True, 'cell': {'editorId': 'QASmoke', 'formId': cell},
            'daysPassed': days, 'gameHour': hour}


def registry():
    return {'tools': [{'name': 'wait', 'readOnly': False, 'inputSchema': {
        'type': 'object', 'properties': {'hours': {
            'type': 'integer', 'minimum': 1, 'maximum': 100000}}}}]}


def action(action_id='first-day', hours=24, tolerance=.1):
    return {'operation': 'input.perform', 'request': {
        'action': 'wait_game_hours', 'actionId': action_id,
        'hours': hours, 'toleranceGameHours': tolerance}}


def wait_step(action_id='first-day', hours=24):
    return {'name': action_id, 'tool': 'platform', 'args': action(action_id, hours),
            'timeout': 90, 'assert': [{'path': 'wait.completed', 'equals': True}]}


def read_step(name):
    return {'name': name, 'tool': 'platform', 'args': {
        'operation': 'world.read', 'request': {'observation': 'game.calendar'}},
        'assert': [{'path': 'calendar.daysPassed', 'type': 'number'}]}


class Clock:
    def __init__(self): self.now = 1000.0
    def monotonic(self): return self.now


class FixtureSession:
    # Exercise the real public dispatch, including its health/PID checks.
    tool = runner.Session.tool

    def __init__(self, directory):
        self.dir = Path(directory)
        self.heartbeat_failed = threading.Event()
        self.state = {'id': 'offline-wait-run', 'game': copy.deepcopy(GAME),
                      'configuration': {'game_edition': 'se', 'game': r'C:\Fixture'}, 'port': 31337,
                      'testProfile': 'Fixture', 'ownedWorldGeneration': 7,
                      'gameplayBootstrap': {'completed': True}, 'checks': [],
                      'initialWorldTransition': {'completed': True,
                          'afterGame': copy.deepcopy(GAME), 'worldGeneration': 7, 'cursor': 0},
                      'readinessApi': {'contract': 'official-menu-blockedBy'}}
        self.saved, self.logs = [], []

    def save(self): self.saved.append(copy.deepcopy(self.state))
    def log(self, event, **data): self.logs.append((event, copy.deepcopy(data)))
    def phase(self, name, timeout): self.state['phase'] = name


class Transport:
    """Explicit fixture observations; no provider, process or elapsed-time emulation."""
    def __init__(self, session, clock):
        self.session, self.clock = session, clock
        self.calls, self.waits = [], []
        self.registry = registry()
        self.health = {'pid': GAME['pid'], 'port': 31337, 'vr': False}
        self.scene = scene()
        self.after_scenes = [scene(101.25), scene(102.25)]
        self.menus = {'messageBoxOpen': False, 'openMenus': ['HUD Menu'], 'blockedBy': []}
        self.alive = True
        self.wait_seconds = 0
        self.wait_reply = None
        self.wait_error = None
        self.after_wait = None
        self.after_scene = None
        self.events = {'headSeq': 0, 'events': []}

    def request(self, port, route, body=None, token=None, timeout=12):
        self.calls.append((port, route, copy.deepcopy(body), timeout))
        if route == 'api/tools': return copy.deepcopy(self.registry)
        if route == 'api/health': return copy.deepcopy(self.health)
        if route.startswith('api/events?since='): return copy.deepcopy(self.events)
        if route == 'api/tool/inspect' and body == {'kind': 'scene'}:
            result = copy.deepcopy(self.scene)
            if self.after_scene is not None: self.after_scene()
            return result
        if route == 'api/tool/menu' and body == {'action': 'list'}:
            return copy.deepcopy(self.menus)
        if route == 'api/tool/wait':
            if set(body) != {'hours'}: raise AssertionError('Only native game hours may be dispatched')
            intents = [row for row in self.session.state.get('gameWaitAttempts', {}).values()
                       if row['status'] == 'intent']
            if len(intents) != 1: raise AssertionError('One persisted intent must precede native dispatch')
            persisted = self.session.saved[-1].get('gameWaitAttempts', {})
            if persisted.get(intents[0]['actionId']) != intents[0]:
                raise AssertionError('Wait intent was not durably saved before dispatch')
            self.waits.append((copy.deepcopy(body), timeout, self.clock.now))
            self.clock.now += self.wait_seconds
            if self.after_scenes: self.scene = self.after_scenes.pop(0)
            if self.after_wait is not None: self.after_wait()
            if self.wait_error is not None: raise self.wait_error
            return copy.deepcopy(self.wait_reply if self.wait_reply is not None else
                                 {'completed': True, 'hours': body['hours']})
        raise AssertionError('Unexpected offline request: ' + route)


class GameWaitTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='game-wait-tests-')
        self.addCleanup(self.temporary.cleanup)
        self.clock = Clock()
        self.fresh()
        for target, replacement in (
                ('skyrim_autotest.installation.game_version', lambda _: '1.6.1170.0'),
                ('skyrim_autotest.game_wait.time.monotonic', self.clock.monotonic),
                ('skyrim_autotest.runner.native.alive', lambda game: self.transport.alive),
                ('skyrim_autotest.transport.request', lambda *args, **kw: self.transport.request(*args, **kw))):
            mocked = patch(target, side_effect=replacement)
            mocked.start()
            self.addCleanup(mocked.stop)

    def fresh(self):
        self.session = FixtureSession(self.temporary.name)
        self.transport = Transport(self.session, self.clock)

    def perform(self, request=None, command='command-first', deadline=None):
        self.session.state['activeSemanticCommandId'] = command
        return self.session.tool('platform', request or action(), timeout=12,
                                 deadline=deadline or self.clock.now + 90)

    def assert_no_replay(self, *, unresolved=False):
        count = len(self.transport.waits)
        with self.assertRaisesRegex(ValueError, 'never replay'):
            self.perform()
        with self.assertRaisesRegex(ValueError, 'never replay'):
            self.perform(action('renamed'), command='command-first')
        if unresolved:
            with self.assertRaisesRegex(ValueError, 'never replay'):
                self.perform(action('different-action'), command='different-command')
        self.assertEqual(len(self.transport.waits), count)

    def test_two_distinct_24_hour_waits_use_observed_d0_d1_d2_and_one_request_each(self):
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
            read_step('d0'), wait_step(), read_step('d1'),
            wait_step('second-day'), read_step('d2')]}
        scenarios.validate(scenario)
        game_wait.qualify_scenario(self.session, scenario)
        scenarios.execute(self.session, scenario)
        observations = [row['observation'] for row in self.session.state['checks']]
        self.assertEqual([observations[index]['calendar']['daysPassed'] for index in (0, 2, 4)],
                         [100.25, 101.25, 102.25])
        for index, before, after in ((1, 100.25, 101.25), (3, 101.25, 102.25)):
            measured = observations[index]['wait']
            self.assertEqual((measured['before']['daysPassed'], measured['after']['daysPassed']), (before, after))
            self.assertEqual(measured['elapsedGameHours'], 24)
            self.assertTrue(measured['completed'])
        self.assertEqual([row[0] for row in self.transport.waits], [{'hours': 24}, {'hours': 24}])
        attempts = self.session.state['gameWaitAttempts']
        self.assertEqual({row['status'] for row in attempts.values()}, {'verified'})
        self.assertEqual(len({row['commandId'] for row in attempts.values()}), 2)
        self.assertNotIn('activeSemanticCommandId', self.session.state)
        self.assertEqual(sum(route == 'api/tools' for _, route, _, _ in self.transport.calls), 1)
        self.assertEqual(len(list(self.session.dir.glob('step-*.json'))), 5)

    def use_se_scope(self, *, mode='normal'):
        from skyrim_autotest import se_wait

        class Channel(bytearray):
            def __enter__(self): return self
            def __exit__(self, *_): pass

        channel = Channel(48)
        import struct
        struct.pack_into('<IIQ7I4x', channel, 0, 1, GAME['pid'], GAME['birth'], 83, 0, 0, 7, 1, 0, 0)
        page = memoryview(channel).cast('I')
        self.addCleanup(page.release)
        self.session.state['configuration']['vfs_pins'] = [{
            'path': se_wait.DESTINATION, 'sha256': se_wait.SHA256, 'real': r'C:\Test\AutotestSEWait.dll'}]

        def tick(seconds):
            self.clock.now += seconds
            self.assertGreater(page[6], 0)
            cmd, phase = page[5], page[8]
            if cmd == 1 and phase == 1 and mode != 'stalled-arm':
                page[7] += 1
                page[8] = 6 if mode == 'rejected' else 2
                page[9] = page[10] = 0
            elif cmd == 2 and phase == 2:
                page[8] = 5
            elif cmd == 0 and phase in (4, 5) and mode != 'stalled-release':
                page[8] = 1

        def events():
            self.assertEqual((page[5], page[8]), (1, 2))
            if mode == 'no-stop':
                page[8] = 3
            elif mode != 'refusal':
                page[8] = 8 if mode == 'interrupted' else 4
                page[9], page[10] = 83, 84 if mode == 'worker' else 83
                if mode == 'wrong-sequence': page[7] += 1
                if mode == 'wrong-process': page[1] += 1
                if mode == 'changed-owner': page[4] += 1

        self.transport.after_wait = events
        mocks = (patch('skyrim_autotest.installation.game_version', return_value=se_wait.RUNTIME),
                 patch('skyrim_autotest.mapped_images.collect', return_value={se_wait.DLL.lower(): {}}),
                 patch.object(se_wait, '_mapping', return_value=channel),
                 patch.object(se_wait.time, 'sleep', side_effect=tick))
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)
        return page

    def test_se_wait_requires_one_verified_round_trip_per_native_request(self):
        page = self.use_se_scope()
        self.transport.after_scenes = [scene(100.25 + 1/24, 7), scene(101.25 + 1/24, 7)]
        self.perform(action('hour', 1), 'command-hour')
        self.perform()
        self.assertEqual([q for q, _, _ in self.transport.waits], [{'hours': 1}, {'hours': 24}])
        attempts = self.session.state['gameWaitAttempts']
        for sequence, key in enumerate(('hour', 'first-day'), 8):
            self.assertEqual(attempts[key]['seWait'], {'ownerThread': 83, 'sequence': sequence,
                'startThread': 83, 'stopThread': 83, 'interrupted': False, 'restored': True})
            self.assertEqual(attempts[key]['status'], 'verified')
        self.assertEqual((page[5], page[8]), (0, 1))

    def test_se_scope_refuses_busy_foreign_or_missing_channel_before_sending(self):
        page = self.use_se_scope()
        for index in (0, 1, 2, 4, 5, 8):
            with self.subTest(index=index):
                initial = page[index]
                page[index] = 1 if not initial else 0
                with self.assertRaisesRegex(ValueError, 'SE wait channel'):
                    self.perform()
                self.assertFalse(self.session.state.get('gameWaitAttempts'))
                self.assertFalse(self.transport.waits)
                page[index] = initial

    def test_se_scope_rejects_preexisting_freeze_or_stalled_pump_before_wait(self):
        for mode in ('rejected', 'stalled-arm'):
            with self.subTest(mode=mode):
                self.fresh()
                page = self.use_se_scope(mode=mode)
                with self.assertRaises((ValueError, TimeoutError)):
                    self.perform()
                self.assertFalse(self.transport.waits)
                self.assertEqual(page[5], 0)
                self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['reasonCode'], 'wait-scope-refused')

    def test_se_scope_rejects_an_intervening_request_between_checks(self):
        page = self.use_se_scope()
        game_wait.qualify_scenario(self.session, {'steps': [wait_step()]})
        page[7] += 1
        with self.assertRaisesRegex(ValueError, 'advanced outside'):
            self.perform()
        self.assertFalse(self.transport.waits)
        self.assertEqual(page[5], 0)

    def test_se_scope_pin_or_loaded_image_failure_blocks_the_wait(self):
        self.use_se_scope()
        pin = self.session.state['configuration']['vfs_pins'][0]
        with patch('skyrim_autotest.mapped_images.collect', side_effect=ValueError('wrong loaded image')):
            with self.assertRaisesRegex(ValueError, 'wrong loaded image'):
                self.perform()
            pin['sha256'] = 'a' * 64
            with self.assertRaisesRegex(ValueError, 'Conflicting'):
                self.perform()
            self.session.state['configuration']['vfs_pins'] = [{'path': pin['path'], 'absent': True}]
            with self.assertRaisesRegex(ValueError, 'Conflicting'):
                self.perform()
            self.assertFalse(self.transport.waits)

    def test_se_scope_requires_same_main_thread_and_release_even_given_correct_calendar(self):
        for mode in ('worker', 'no-stop', 'wrong-sequence', 'changed-owner', 'wrong-process', 'stalled-release'):
            with self.subTest(mode=mode):
                self.fresh()
                page = self.use_se_scope(mode=mode)
                with self.assertRaises((ValueError, TimeoutError)):
                    self.perform()
                self.assertEqual(len(self.transport.waits), 1)
                self.assertEqual(page[5], 0)
                entry = self.session.state['gameWaitAttempts']['first-day']
                self.assertEqual(entry['reasonCode'], 'wait-scope-unverified')
                self.assertEqual(entry['receipt'], {'completed': True, 'hours': 24})
                self.assert_no_replay(unresolved=True)

    def test_se_engine_refusal_cancels_only_an_unstarted_scope(self):
        page = self.use_se_scope(mode='refusal')
        self.transport.wait_reply = {'completed': False, 'reason': BLOCKED}
        with self.assertRaisesRegex(ValueError, 'Native game wait refused'):
            self.perform()
        self.assertEqual((page[5], page[8]), (0, 1))
        entry = self.session.state['gameWaitAttempts']['first-day']
        self.assertEqual(entry['status'], 'refused')
        self.assertTrue(entry['seWait']['restored'])

    def test_interruption_overrides_a_matching_receipt_and_exact_calendar(self):
        page = self.use_se_scope(mode='interrupted')
        with self.assertRaisesRegex(ValueError, 'interrupted wait'):
            self.perform()
        self.assertEqual(page[5], 0)
        entry = self.session.state['gameWaitAttempts']['first-day']
        self.assertTrue(entry['seWait']['interrupted'])
        self.assertEqual(entry['status'], 'uncertain')
        self.assert_no_replay(unresolved=True)

    def test_se_scope_timeout_releases_client_request_but_keeps_uncertainty(self):
        page = self.use_se_scope(mode='no-stop')
        self.transport.wait_error = HTTPResponseError(504, 'api/tool/wait', 'queued task abandoned before entry')
        with self.assertRaises(HTTPResponseError):
            self.perform()
        self.assertEqual((page[5], page[8]), (0, 3))
        self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['reasonCode'], 'wait-call-failed')
        self.assert_no_replay(unresolved=True)

    def test_one_then_twenty_four_hours_keep_native_receipts_and_independent_clocks(self):
        self.transport.after_scenes = [scene(100.25 + 1/24, 7), scene(101.25 + 1/24, 7)]
        scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
            wait_step('first-hour', 1), read_step('between'), wait_step('next-day')]}
        game_wait.qualify_scenario(self.session, scenario)
        scenarios.execute(self.session, scenario)
        self.assertEqual([req for req, _, _ in self.transport.waits], [{'hours': 1}, {'hours': 24}])
        for name, hours in [('first-hour', 1), ('next-day', 24)]:
            attempt = self.session.state['gameWaitAttempts'][name]
            self.assertEqual(attempt['status'], 'verified')
            self.assertEqual(attempt['receipt'], {'completed': True, 'hours': hours})
            self.assertAlmostEqual(attempt['observation']['elapsedGameHours'], hours)
            self.assertAlmostEqual(attempt['observation']['clockDisagreementGameHours'], 0)

    def test_wait_poll_504_never_authorizes_replaying_the_hour_request(self):
        self.transport.after_scenes = [scene(100.25 + 1/24, 7), scene(101.25 + 1/24, 7)]
        self.perform(action('first-hour', 1), 'hour')
        self.transport.wait_error = HTTPResponseError(504, 'api/tool/wait',
            'main-thread task did not start within 5000ms; queued task abandoned before entry')
        with self.assertRaises(HTTPResponseError):
            self.perform()
        self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['status'], 'uncertain')
        self.assert_no_replay(unresolved=True)
        self.assertEqual([req for req, _, _ in self.transport.waits], [{'hours': 1}, {'hours': 24}])

    def test_wait_receives_absolute_step_remainder_beyond_twelve_seconds(self):
        self.transport.wait_seconds = 20
        scenario = {'schemaVersion': 1, 'steps': [wait_step()]}
        scenarios.execute(self.session, scenario)
        self.assertEqual(len(self.transport.waits), 1)
        self.assertEqual(self.transport.waits[0][1], 90)
        self.assertGreater(self.transport.waits[0][1], 12)
        self.assertEqual(self.clock.now, 1020)
        self.assertEqual(self.session.state['checks'][0]['result'], 'passed')

    def test_partial_day_crossing_uses_fractional_days_and_wrapped_hour(self):
        self.transport.scene = scene(10 + 23.5 / 24, 23.5)
        self.transport.after_scenes = [scene(11 + .5 / 24, .5)]
        result = self.perform(action(hours=1))['wait']
        self.assertAlmostEqual(result['elapsedGameHours'], 1)
        self.assertAlmostEqual(result['clockDisagreementGameHours'], 0)
        self.assertGreater(result['after']['daysPassed'], 11)
        self.assertLess(result['before']['daysPassed'], 11)
        self.assertEqual(self.transport.waits[0][0], {'hours': 1})

    def test_independently_wrong_day_hour_or_cell_cannot_pass_completion_echo(self):
        for after, reason in ((scene(100.25, 6), 'elapsed-calendar-mismatch'),
                              (scene(100.75, 6), 'elapsed-calendar-mismatch'),
                              (scene(101.25, 10), 'hour-clock-disagreed'),
                              (scene(99.25, 6), 'elapsed-calendar-mismatch'),
                              (scene(101.25, 6, '0x0000003C'), 'cell-changed')):
            with self.subTest(after=after):
                self.fresh()
                self.transport.after_scenes = [after]
                with self.assertRaises(ValueError):
                    self.perform()
                entry = self.session.state['gameWaitAttempts']['first-day']
                self.assertEqual(entry['status'], 'calendar-mismatch')
                self.assertEqual(entry['reasonCode'], reason)
                self.assertFalse(entry['observation']['completed'])
                self.assertTrue(entry['observation']['nativeCompleted'])
                self.assert_no_replay()

    def test_calendar_observation_is_read_only_and_preserves_measured_fields(self):
        result = self.session.tool('platform', {'operation': 'world.read',
                                   'request': {'observation': 'game.calendar'}}, deadline=self.clock.now + 30)
        self.assertEqual(result['calendar']['daysPassed'], 100.25)
        self.assertEqual(result['calendar']['gameHour'], 6)
        self.assertEqual(result['calendar']['cellFormId'], '0x00032AE7')
        self.assertEqual(result['evidence']['game'], GAME)
        self.assertNotIn('gameWaitAttempts', self.session.state)
        self.assertNotIn('gameWaitCapability', self.session.state)
        self.assertFalse(self.transport.waits)
        self.assertTrue(all(route.startswith(('api/health', 'api/events', 'api/tool/inspect', 'api/tool/menu'))
                            for _, route, _, _ in self.transport.calls))

    def test_calendar_read_rejects_mutation_or_options_before_dispatch(self):
        for operation, extra in (('input.perform', {}), ('world.read', {'hours': 24}),
                                 ('world.read', {'action': 'wait_game_hours'}),
                                 ('world.read', {'toleranceGameHours': .1})):
            with self.subTest(operation=operation, extra=extra):
                with self.assertRaises(ValueError):
                    platform.validate({'operation': operation,
                                       'request': {'observation': 'game.calendar', **extra}})
        self.assertFalse(self.transport.calls)

    def test_wait_validates_explicit_bounded_hours_tolerance_and_action_identity(self):
        invalid = ({'hours': True}, {'hours': 0}, {'hours': 1.5}, {'hours': 100001},
                   {'toleranceGameHours': True}, {'toleranceGameHours': float('nan')},
                   {'toleranceGameHours': 0}, {'toleranceGameHours': 12},
                   {'actionId': ''}, {'actionId': 'First'}, {'actionId': 'not safe'},
                   {'settings': {'bSaveOnWait': False}})
        for change in invalid:
            with self.subTest(change=change):
                request = action()
                request['request'].update(change)
                with self.assertRaises(ValueError): platform.validate(request)
        with self.assertRaises(ValueError): platform.validate(action(hours=1, tolerance=1))
        with self.assertRaises(ValueError): platform.validate(dict(action(), operation='world.read'))
        self.assertFalse(self.transport.calls)

    def test_wait_cannot_poll_or_run_without_frozen_command_identity(self):
        step = wait_step()
        step['poll'] = True
        with self.assertRaisesRegex(ValueError, 'Polling'):
            scenarios.validate({'schemaVersion': 1, 'steps': [step]})
        with self.assertRaisesRegex(ValueError, 'frozen scenario step or operator command'):
            self.session.tool('platform', action(), deadline=self.clock.now + 30)
        self.assertFalse(self.transport.waits)

    def test_invalid_calendar_values_fail_before_wait(self):
        for field, value in (('daysPassed', None), ('daysPassed', True), ('daysPassed', float('nan')),
                             ('daysPassed', float('inf')), ('daysPassed', -1), ('daysPassed', 3.5e38),
                             ('gameHour', None), ('gameHour', True), ('gameHour', -1), ('gameHour', 25)):
            with self.subTest(field=field, value=value):
                self.fresh()
                self.transport.scene[field] = value
                with self.assertRaisesRegex(ValueError, 'usable game calendar'): self.perform()
                self.assertFalse(self.transport.waits)

    def test_missing_player_cell_or_menu_readiness_prevents_native_wait(self):
        for change in ('unloaded', 'missing-cell', 'invalid-cell-id', 'blocking', 'unknown-menu', 'message-box'):
            with self.subTest(change=change):
                self.fresh()
                if change == 'unloaded': self.transport.scene['playerLoaded'] = False
                elif change == 'missing-cell': self.transport.scene.pop('cell')
                elif change == 'invalid-cell-id': self.transport.scene['cell']['formId'] = '0x0'
                elif change == 'blocking': self.transport.menus['blockedBy'] = [{'name': 'InventoryMenu'}]
                elif change == 'unknown-menu': self.transport.menus['openMenus'].append('UnknownMenu')
                else: self.transport.menus['messageBoxOpen'] = True
                with self.assertRaises(ValueError): self.perform()
                self.assertFalse(self.transport.waits)
                self.assertFalse(self.session.state.get('gameWaitAttempts'))

    def test_post_wait_readiness_failure_is_uncertain_and_blocks_new_wait(self):
        self.transport.after_wait = lambda: self.transport.menus.update(messageBoxOpen=True)
        with self.assertRaisesRegex(ValueError, 'settled owned gameplay'): self.perform()
        self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['status'], 'uncertain')
        self.assert_no_replay(unresolved=True)

    def test_exact_owned_process_endpoint_run_and_world_cannot_change_during_wait(self):
        for identity in ('process-birth', 'pid', 'port', 'run-id', 'generation', 'dead-process'):
            with self.subTest(identity=identity):
                self.fresh()
                def change():
                    state = self.session.state
                    if identity in ('process-birth', 'pid'):
                        state['game']['birth' if identity == 'process-birth' else 'pid'] += 1
                        state['initialWorldTransition']['afterGame'] = copy.deepcopy(state['game'])
                    elif identity == 'port': state['port'] += 1
                    elif identity == 'run-id': state['id'] = 'replacement-run'
                    elif identity == 'generation':
                        state['ownedWorldGeneration'] += 1
                        state['initialWorldTransition']['worldGeneration'] += 1
                    else: self.transport.alive = False
                self.transport.after_wait = change
                with self.assertRaises(ValueError): self.perform()
                self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['status'], 'uncertain')
                self.assert_no_replay(unresolved=True)

    def test_world_change_between_scene_and_menu_read_invalidates_sample(self):
        def change():
            self.session.state['ownedWorldGeneration'] += 1
            self.session.state['initialWorldTransition']['worldGeneration'] += 1
        self.transport.after_scene = change
        with self.assertRaisesRegex(ValueError, 'exact owned process, endpoint or world'): self.perform()
        self.assertFalse(self.transport.waits)

    def test_native_lifecycle_transition_after_wait_invalidates_world(self):
        def change():
            self.transport.events = {'headSeq': 1, 'events': [
                {'seq': 1, 'topic': 'lifecycle', 'data': {'event': 'preLoadGame'}}]}
        self.transport.after_wait = change
        with self.assertRaisesRegex(ValueError, 'Later world transition'): self.perform()
        self.assertTrue(self.session.state['initialWorldTransition']['worldInvalidated'])
        self.assert_no_replay(unresolved=True)

    def test_bootstrap_profile_and_lifecycle_ownership_are_required(self):
        for change in ('bootstrap', 'profile', 'generation', 'transition'):
            with self.subTest(change=change):
                self.fresh()
                if change == 'bootstrap': self.session.state['gameplayBootstrap']['completed'] = False
                elif change == 'profile': self.session.state['testProfile'] = None
                elif change == 'generation': self.session.state['ownedWorldGeneration'] = 0
                else: self.session.state['initialWorldTransition']['completed'] = False
                with self.assertRaises(ValueError): self.perform()
                self.assertFalse(self.transport.waits)

    def test_started_timeout_or_unknown_error_never_replays_with_new_action_id(self):
        for error in (TimeoutError('native wait transport timed out'), OSError('connection lost')):
            with self.subTest(error=type(error).__name__):
                self.fresh()
                self.transport.wait_error = error
                with self.assertRaises(type(error)): self.perform()
                self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['status'], 'uncertain')
                self.assert_no_replay(unresolved=True)

    def test_completion_received_after_absolute_deadline_is_not_accepted_or_replayed(self):
        self.transport.wait_seconds = 91
        with self.assertRaises(TimeoutError): self.perform(deadline=self.clock.now + 90)
        self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['status'], 'uncertain')
        self.assert_no_replay(unresolved=True)

    def test_false_or_malformed_unproven_receipts_remain_uncertain(self):
        for receipt in ({}, [], {'completed': False, 'reason': 'interrupted'},
                        {'completed': True}, {'completed': True, 'hours': 23},
                        {'completed': True, 'hours': 24.0}, {'completed': 1, 'hours': 24}):
            with self.subTest(receipt=receipt):
                self.fresh()
                self.transport.wait_reply = receipt
                with self.assertRaisesRegex(ValueError, 'matching completion receipt'): self.perform()
                self.assertEqual(self.session.state['gameWaitAttempts']['first-day']['status'], 'uncertain')
                self.assert_no_replay(unresolved=True)

    def test_only_source_proven_before_start_refusals_are_definitive(self):
        for reason in ('no PlayerCharacter', BLOCKED):
            with self.subTest(reason=reason):
                self.fresh()
                self.transport.wait_reply = {'completed': False, 'reason': reason}
                with self.assertRaisesRegex(ValueError, 'Native game wait refused'): self.perform()
                entry = self.session.state['gameWaitAttempts']['first-day']
                self.assertEqual(entry['status'], 'refused')
                self.assertNotIn('observation', entry)
                self.assert_no_replay()

    def test_same_verified_action_or_command_is_not_reissued(self):
        self.perform()
        self.assert_no_replay()

    def test_registry_rejects_non_hours_or_read_only_descriptors(self):
        mutations = [lambda r: r.update(tools=[]),
                     lambda r: r['tools'].append(copy.deepcopy(r['tools'][0])),
                     lambda r: r['tools'][0].update(readOnly=True),
                     lambda r: r['tools'][0]['inputSchema'].update(type='array'),
                     lambda r: r['tools'][0]['inputSchema'].update(required=['ms'])]
        for key, value in (('type', 'number'), ('minimum', True), ('minimum', 0),
                           ('maximum', 0), ('enum', [24]), ('const', 24), ('multipleOf', 2),
                           ('exclusiveMaximum', 25), ('$ref', '#/hours')):
            mutations.append(lambda r, k=key, v=value:
                             r['tools'][0]['inputSchema']['properties']['hours'].update({k: v}))
        for number, mutate in enumerate(mutations):
            with self.subTest(case=number):
                self.fresh()
                mutate(self.transport.registry)
                with self.assertRaisesRegex(ValueError, 'bounded game-time hours'): self.perform()
                self.assertFalse(self.transport.waits)

    def test_registry_bounds_and_exact_health_identity_are_verified_before_wait(self):
        for field, value in (('pid', 9999), ('pid', True), ('port', 31338), ('port', None),
                             ('vr', True), ('vr', 0)):
            with self.subTest(field=field, value=value):
                self.fresh()
                self.transport.health[field] = value
                with self.assertRaises((ValueError, runner.Blocked)): self.perform()
                self.assertFalse(self.transport.waits)
        self.fresh()
        self.transport.registry['tools'][0]['inputSchema']['properties']['hours']['maximum'] = 23
        with self.assertRaisesRegex(ValueError, 'registered DevBench bounds'): self.perform()
        self.assertFalse(self.transport.waits)

    def test_qualification_reads_executable_post_steps_and_reports_unavailable(self):
        scenario = {'kind': 'vr-hand-probe', 'postSteps': [read_step('calendar'), wait_step()]}
        game_wait.qualify_scenario(self.session, scenario)
        admitted = self.session.state['gameWaitCapability']['hours']
        self.assertEqual((admitted['minimum'], admitted['maximum']), (1, 100000))
        self.assertRegex(admitted['schemaSha256'], r'^[0-9a-f]{64}$')
        self.assertFalse(self.transport.waits)
        self.fresh()
        self.transport.registry = {'tools': []}
        with self.assertRaisesRegex(runner.Blocked, 'Game wait capability unavailable'):
            game_wait.qualify_scenario(self.session, scenario)
        self.assertTrue(any(event == 'game-wait-capability-refused' for event, _ in self.session.logs))
        self.assertFalse(self.transport.waits)

    def test_offline_plan_rejects_duplicate_ids_and_ignored_sections(self):
        from skyrim_autotest.editions import validate_scenario
        configuration = {'game_edition': 'se'}
        with self.assertRaisesRegex(ValueError, 'IDs must be unique'):
            validate_scenario(configuration, {'steps': [wait_step(), wait_step()]}, 'none', 'devbench')
        with self.assertRaisesRegex(ValueError, 'scenario does not execute'):
            validate_scenario(configuration, {'kind': 'vr-hand-probe', 'steps': [wait_step()]}, 'none', 'devbench')


if __name__ == '__main__':
    unittest.main()
