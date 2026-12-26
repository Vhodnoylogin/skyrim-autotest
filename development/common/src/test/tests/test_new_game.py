"""New-game readiness must use a verified NEW item and a fresh lifecycle."""
import unittest
from unittest.mock import patch

from skyrim_autotest import bootstrap, runner, scenarios


class Clock:
    now = 0
    def monotonic(self): return self.now
    def sleep(self, seconds): self.now += seconds


class Session:
    def __init__(self, selected=1):
        self.state = {'port': 1, 'id': 'owned-test-run'}
        self.calls = []; self.logs = []
        self.mode = 'Main'
        self.selected = selected
        self.started = False
    def phase(self, *args): pass
    def save(self): pass
    def log(self, kind, **details): self.logs.append({'kind': kind, **details})
    def tool(self, name, args, **kwargs):
        self.calls.append((name, args))
        if name == 'menu': return {'openMenus': ['RaceSex Menu'] if self.started else ['Main Menu']}
        if name == 'inspect':
            return {'playerLoaded':True,'cell':{'editorId':'RealmLorkhan'}} if args.get('kind')=='scene' else {'frame':10}
        if name != 'papyrus': raise AssertionError(name)
        if args['action'] == 'describe':
            return {'name': 'UI', 'globalFunctions': [
                {'name': function, 'params': [{'type': t} for t in types]}
                for function, types in {
                    'GetInt': ['String', 'String'], 'GetString': ['String', 'String'],
                    'GetBool': ['String', 'String'], 'SetInt': ['String', 'String', 'Int'],
                    'InvokeInt': ['String', 'String', 'Int'],
                    'InvokeBool': ['String', 'String', 'Bool']}.items()]}
        function = args['function']
        path = args['args'][1]
        if function == 'GetString':
            value = self.mode if path.endswith('strCurrentState') else '$NEW'
        elif function == 'GetInt':
            value = 1 if path.endswith('length') or 'entryList' in path else self.selected
        elif function == 'GetBool': value = False
        elif function == 'SetInt': value = None
        elif function == 'InvokeInt': self.mode = 'MainConfirm'; value = None
        elif function == 'InvokeBool': self.started = True; value = None
        else: raise AssertionError(function)
        return {'returned': value}


class NewGameTests(unittest.TestCase):
    def test_late_world_modal_is_described_and_cannot_be_gameplay_ready(self):
        class LateSession:
            state = {}
            def __init__(self): self.open = False; self.logs = []
            def phase(self, *args): pass
            def save(self): pass
            def log(self, name, **values): self.logs.append((name, values))
            def tool(self, name, args, **kwargs):
                if name == 'inspect': return {'cell': {'editorId': 'RealmLorkhan'}}
                if name == 'console': return {}
                if name == 'menu' and args['action'] == 'list':
                    return {'messageBoxOpen': self.open, 'openMenus': ['HUD Menu']}
                if name == 'menu' and args['action'] == 'describe':
                    return {'bodyText': 'Unknown world initialization choice', 'buttons': ['Yes', 'No']}
                raise AssertionError('Unexpected mutation: ' + name)
        session = LateSession()
        def loaded(*args):
            session.open = True
            return {'playerLoaded': True, 'cell': {'editorId': 'RealmLorkhan'}}
        with patch('skyrim_autotest.initial_world.InitialWorld'), patch.object(bootstrap.startup_world, 'wait_test_cell', side_effect=loaded):
            with self.assertRaisesRegex(AssertionError, 'unclassified modal'):
                bootstrap.prepare_gameplay(session, {'cell': 'RealmLorkhan'})
        self.assertNotIn('gameplayBootstrap', session.state)
        modal = [values for name, values in session.logs if name == 'fixture-modal'][-1]
        self.assertEqual(modal['result']['buttons'], ['Yes', 'No'])
        self.assertEqual(session.logs[-1][0], 'startup-waiting-for-input')

    def test_new_game_rejects_a_save_fixture(self):
        with self.assertRaisesRegex(ValueError, 'New Game cannot load a save fixture'):
            scenarios.validate({'schemaVersion': 1, 'startMode': 'new-game',
                                'cell': 'RealmLorkhan', 'fixture': {'saveStem': 'anything'}})

    def test_explicit_cellless_new_game_is_valid_but_probes_need_a_cell(self):
        scenario = {'schemaVersion': 1, 'startMode': 'new-game',
                    'steps': [{'name': 'ready frame', 'tool': 'inspect', 'args': {'kind': 'scene'},
                               'assert': [{'path': 'playerLoaded', 'equals': True}]}]}
        scenarios.validate(scenario)
        for kind in scenarios.VR_PROBE_KINDS:
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'probe needs a safe cell'):
                scenarios.validate(dict(scenario, kind=kind, steps=[]))

    def test_vr_batch_reads_three_frames_and_only_writes_through_papyrus(self):
        class Batched(Session):
            def tool(self, name, args, **kwargs):
                if name != 'gfx':
                    return super().tool(name, args, **kwargs)
                self.calls.append((name, args))
                def value(v): return {'ok': True, 'truncated': False, 'value': v}
                if args['op'] == 'get':
                    return value(self.mode)
                entry = {'index': 1.0, 'text': '$NEW', 'disabled': False}
                selected = dict(entry, index=self.selected)
                return {'ok': True, 'results': list(map(value, (1.0, [entry], selected, self.mode)))}

        for index in (1, 7):
            s = Batched(selected=index)
            s.state['devbenchFeatures'] = {'game': None, 'port': 1, 'gfxBatch': True}
            with patch.object(runner.transport, 'request', return_value={'events': []}), patch.object(bootstrap, 'wait_new_game_transition') as wait:
                if index == 1:
                    bootstrap.start_new_game(s, 'QASmoke')
                    wait.assert_called_once()
                else:
                    with self.assertRaises(ValueError):
                        bootstrap.start_new_game(s, 'QASmoke')
                    wait.assert_not_called()
            self.assertEqual([a['op'] for n, a in s.calls if n == 'gfx'], ['get', 'batch'] * (3 if index == 1 else 2))
            self.assertEqual([a['function'] for n, a in s.calls if n == 'papyrus' and 'function' in a],
                             ['SetInt', 'InvokeInt', 'InvokeBool'] if index == 1 else ['SetInt'])

    def test_wrong_selection_never_confirms_or_starts_new_world(self):
        session = Session(selected=7)
        with self.assertRaisesRegex(AssertionError, 'selection changed'):
            bootstrap.start_new_game(session, 'RealmLorkhan')
        self.assertFalse(session.started)
        self.assertFalse(any(args.get('function', '').startswith('Invoke')
                             for _, args in session.calls))

    def test_request_must_produce_fresh_new_game_not_an_old_event(self):
        session = Session(); clock = Clock()
        old = {'events': [{'topic': 'lifecycle', 'data': {'event': 'newGame'},
                           'seq': 1, 'frame': 10}]}
        with patch.object(runner.transport, 'request', return_value=old), \
                patch.object(bootstrap.time, 'monotonic', clock.monotonic), \
                patch.object(bootstrap.time, 'sleep', clock.sleep):
            with self.assertRaisesRegex(AssertionError, 'fresh world transition'):
                bootstrap.start_new_game(session, 'RealmLorkhan')
        self.assertNotIn('newGameStarted', session.state)
        self.assertEqual(sum(args.get('function') == 'InvokeBool'
                             for _, args in session.calls), 1)

    def test_verified_new_game_never_loads_a_save_or_uses_console_bootstrap(self):
        session = Session(); clock = Clock()
        events = {'events': [
            {'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': False}, 'seq': 2, 'frame': 11},
            {'topic': 'menu', 'data': {'name': 'Loading Menu', 'opening': True}, 'seq': 3, 'frame': 11},
            {'topic': 'scene.cellLoaded', 'data': {'cell': 'RealmLorkhan'}, 'seq': 4, 'frame': 12}]}
        with patch.object(runner.transport, 'request', side_effect=[{'events': []}, events]), \
                patch.object(bootstrap.time, 'monotonic', clock.monotonic), \
                patch.object(bootstrap.time, 'sleep', clock.sleep):
            bootstrap.start_new_game(session, 'QASmoke')
        self.assertTrue(session.state['newGameStarted']['events'])
        check = session.state['checks'][0]
        self.assertEqual(check['provenance'], {'schemaVersion': 1, 'component': 'skyrim-autotest',
            'stage': 'bootstrap', 'role': 'tooling', 'runId': 'owned-test-run',
            'checkId': 'new-game-world-transition'})
        evidence = [e for e in session.logs if e['kind'] == 'executor-check']
        self.assertEqual(evidence, [{'kind': 'executor-check', **{k: check[k]
                                    for k in ('name', 'result', 'provenance')}}])
        self.assertEqual(session.state['newGameStarted']['initialScene']['cell']['editorId'],'RealmLorkhan')
        self.assertEqual(session.state['newGameStarted']['requestedFixtureCell'],'QASmoke')
        self.assertFalse(session.state['newGameStarted']['saveLoaded'])
        self.assertFalse(session.state['newGameStarted']['lifecycleNewGameObserved'])
        self.assertFalse(any(name in ('game', 'console') for name, _ in session.calls))

    def test_cell_event_alone_or_wrong_world_does_not_establish_new_game(self):
        for cell, include_menus in [('RealmLorkhan', False), ('Other', True)]:
            session = Session(); clock = Clock()
            events = [{'topic': 'scene.cellLoaded', 'data': {'cell': cell}, 'seq': 4, 'frame': 12}]
            if include_menus:
                events = [
                    {'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': False}, 'seq': 2, 'frame': 11},
                    {'topic': 'menu', 'data': {'name': 'Loading Menu', 'opening': True}, 'seq': 3, 'frame': 11}, *events]
            with self.subTest(cell=cell), patch.object(runner.transport, 'request', side_effect=lambda *a: {
                    'events': events if session.started else []}), \
                    patch.object(bootstrap.time, 'monotonic', clock.monotonic), \
                    patch.object(bootstrap.time, 'sleep', clock.sleep):
                with self.assertRaisesRegex(AssertionError, 'fresh world transition'):
                    bootstrap.start_new_game(session, 'RealmLorkhan')
            self.assertNotIn('newGameStarted', session.state)

    def test_delayed_startup_modal_is_collected_without_a_second_button(self):
        class CalibrationSession:
            state = {'inputBackend': 'driver', 'driverBackend': 'file'}
            def __init__(self): self.lists = 0; self.actions = []
            def phase(self, *args): pass
            def log(self, *args, **kwargs): pass
            def tool(self, name, args, **kwargs):
                if name == 'inspect': return {'cell': {'editorId': 'VRPlayroom01'}}
                if name == 'driver': self.actions.append(args['action']); return {}
                if not self.actions:
                    return {'openMenus':['CalibrationOptionMenu'],'messageBoxOpen':False}
                self.lists += 1
                return {'openMenus': ['CalibrationOptionMenu'] if self.lists < 2 else ['Main Menu'],
                        'messageBoxOpen': self.lists == 1}
        session = CalibrationSession()
        with patch.object(bootstrap.time, 'sleep'), \
                patch.object(bootstrap.startup_world, 'guard_fixture_modal') as modal:
            self.assertTrue(bootstrap.advance_calibration(session))
        modal.assert_called_once()
        self.assertIs(modal.call_args.args[0].session,session)
        self.assertEqual(session.actions, ['publish', 'status', 'release'])


if __name__ == '__main__': unittest.main()
