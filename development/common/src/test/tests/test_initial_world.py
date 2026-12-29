"""Initial native world continuity must work without spawning a probe or reloading."""
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import bootstrap, fixture_files, platform, runner
from skyrim_autotest.initial_world import InitialWorld


SCENE = dict(playerLoaded=True, cell=dict(editorId='QASmoke'))
MENUS = dict(messageBoxOpen=False, openMenus=[], menuStates=[])


def event(seq, name):
    data = {'event': name}
    if name == 'postLoadGame':
        data['loaded'] = True
    return dict(seq=seq, topic='lifecycle', data=data)


def fixture_at(profile):
    fixture = {'saveStem': 'pinned'}
    saves = profile / 'saves'
    saves.mkdir()
    for extension, content in (('ess', b'TESV_SAVEGAME baseline'), ('skse', b'SKSE baseline')):
        (saves / ('pinned.' + extension)).write_bytes(content)
        fixture[extension + 'Sha256'] = sha256(content).hexdigest()
    return fixture


class Session:
    def __init__(self):
        self.state = dict(game=dict(pid=17, birth=3, path='SkyrimVR.exe'), gameEdition='vr', port=1,
                          scenario=dict(cell='QASmoke'), probeObjectLive=False)
        self.save = Mock()
        self.log = Mock()
        self.phase = Mock()
        self.capture_probe_cursor = Mock(return_value=10)
        self.tool = Mock(side_effect=lambda name,args,**kwargs: {'queued':True,'name':args['name']} if name=='game' and args.get('action')=='load' else {})
        self.wait_task_queue = Mock()


class FixtureFilesTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.source, self.destination = (Path(folder) / name for name in ('fixture', 'saves'))
        for path in (self.source, self.destination):
            path.mkdir()
        self.contents = {'ess': b'TESV_SAVEGAME original fixture', 'skse': b'SKSE original fixture'}
        self.fixture = {'saveStem': 'pinned'}
        for extension, contents in self.contents.items():
            path = self.source / ('pinned.' + extension)
            path.write_bytes(contents)
            os.utime(path, (1700000000, 1700000000))
            self.fixture[extension + 'Sha256'] = sha256(contents).hexdigest()

    def test_the_bytes_publish_from_the_verified_stream_even_if_the_source_is_replaced(self):
        path = self.source / 'pinned.ess'
        original_open = Path.open

        @contextmanager
        def replace_after_read(*args, **kwargs):
            with original_open(path, *args, **kwargs) as stream:
                yield stream
            path.write_bytes(b'different ESS')

        def open_fixture(source, mode='r', *args, **kwargs):
            if source == path and mode == 'rb':
                return replace_after_read(mode, *args, **kwargs)
            return original_open(source, mode, *args, **kwargs)

        with patch.object(Path, 'open', open_fixture), patch.object(fixture_files, '_CHUNK_SIZE', 3):
            fixture_files.stage(self.source, self.destination, 'pinned', self.fixture)
        self.assertEqual(path.read_bytes(), b'different ESS')
        self.assertEqual(sorted(p.name for p in self.destination.iterdir()), ['pinned.ess', 'pinned.skse'])
        for extension, contents in self.contents.items():
            staged = self.destination / ('pinned.' + extension)
            self.assertEqual(staged.read_bytes(), contents)
            self.assertEqual(staged.stat().st_mtime, 1700000000)
        fixture_files.verify(self.destination, 'pinned', self.fixture)

    def test_a_changed_cosave_prevents_publishing_either_file(self):
        (self.source / 'pinned.skse').write_bytes(b'a different cosave')
        with self.assertRaisesRegex(ValueError, 'Save fixture hash mismatch: skse'):
            fixture_files.stage(self.source, self.destination, 'pinned', self.fixture)
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_pre_dispatch_verification_requires_the_current_owned_file_bytes(self):
        fixture_files.stage(self.source, self.destination, 'pinned', self.fixture)
        (self.destination / 'pinned.ess').write_bytes(b'altered after setup')
        with self.assertRaisesRegex(ValueError, 'Owned fixture save hash mismatch: ess'):
            fixture_files.verify(self.destination, 'pinned', self.fixture)


class InitialWorldTests(unittest.TestCase):
    def test_actual_fixture_bootstrap_then_guard_without_probe_save_or_second_load(self):
        s = Session()
        profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
        fixture = fixture_at(profile)
        s.state.update(fixture=fixture.copy(), testProfile=str(profile))
        calls = []
        def native_request(port, path, **kwargs):
            calls.append(path)
            if len(calls) == 1:
                return dict(headSeq=12, events=[event(11, 'preLoadGame'), event(12, 'postLoadGame')])
            return dict(headSeq=12, events=[])
        with patch.object(bootstrap, 'prepare_startup_screen'), \
             patch.object(bootstrap, 'wait_gameplay_ready', return_value=(SCENE, MENUS)), \
             patch.object(bootstrap.startup_world, 'guard_fixture_modal', return_value=False), \
             patch.object(bootstrap.startup_world, 'wait_test_cell', return_value=SCENE), \
             patch.object(runner.transport, 'request', side_effect=native_request):
            bootstrap.prepare_gameplay(s, dict(cell='QASmoke', fixture=fixture))
            platform.Backend(s, time.monotonic()+10).guard_world()
        self.assertEqual(s.state['ownedWorldGeneration'], 1)
        self.assertTrue(s.state['initialWorldTransition']['completed'])
        self.assertFalse(s.state['probeObjectLive'])
        self.assertNotIn('ownedLoadTransition', s.state)
        self.assertEqual(s.state['initialWorldTransition']['events'],
                         [event(11, 'preLoadGame'), event(12, 'postLoadGame')])
        s.tool.assert_called_once_with('game', dict(action='load', name='pinned'))
        self.assertTrue(any(c.kwargs.get('transition', {}).get('completed')
                            for c in s.log.call_args_list if c.args == ('initial-world-completed',)))

    def test_strict_fixture_checks_the_owned_folder_before_committing_an_intent(self):
        for status in ('missing', 'unknown', 'clean'):
            s = Session()
            profile = Path(self.enterContext(tempfile.TemporaryDirectory()))
            fixture = fixture_at(profile)
            s.state.update(fixture=fixture.copy(), testProfile=str(profile), configuration={},
                           devbenchFeatures=dict(game=s.state['game'], port=1, savePlugins=True))
            check = dict(status=status, missingCount=0, missingPlugins=[])
            listing = dict(count=1, returned=1, truncated=False, dir=str(profile / 'saves'),
                           saves=[dict(name='pinned', pluginCheck=check)])
            s.tool.side_effect = [listing, dict(queued=True, name='pinned', action='load', pluginCheck=check)]
            transition = Mock(record={'cursorBefore': 0, 'events': [event(1, 'preLoadGame'), event(2, 'postLoadGame')]})
            transition.fixture_loaded.return_value = True
            with self.subTest(status=status), patch.object(bootstrap, 'wait_gameplay_ready', return_value=(SCENE, MENUS)):
                if status == 'clean':
                    bootstrap.load_pinned_fixture(s, fixture, transition)
                    self.assertTrue(s.state['initialFixtureLoadIntent']['acknowledged'])
                    self.assertEqual(s.tool.call_count, 2)
                    s.tool.assert_called_with('game', dict(action='load', name='pinned', requirePlugins=True))
                else:
                    with self.assertRaisesRegex(ValueError, status):
                        bootstrap.load_pinned_fixture(s, fixture, transition)
                    self.assertNotIn('initialFixtureLoadIntent', s.state)
                    self.assertEqual(s.tool.call_count, 1)
            self.assertEqual(s.tool.call_args_list[0].args, ('game', dict(action='list', filter='pinned',
                                                                          limit=2, checkPlugins=True)))

    def test_changed_owned_save_blocks_the_load_before_the_durable_intent(self):
        for edition, probe in (('se', False), ('vr', False), ('vr', True)):
            with self.subTest(edition=edition, probe=probe), tempfile.TemporaryDirectory() as directory:
                s = Session()
                profile = Path(directory)
                fixture = fixture_at(profile)
                s.state.update(gameEdition=edition, fixture=fixture.copy(), testProfile=str(profile))
                (profile / 'saves/pinned.skse').write_bytes(b'SKSE changed inside owned profile')
                with self.assertRaisesRegex(ValueError, 'fixture save .*mismatch|fixture save pair differs'):
                    bootstrap.load_pinned_fixture(s, fixture, Mock(), probe_fixture=probe)
                self.assertNotIn('initialFixtureLoadIntent', s.state)
                self.assertNotIn('probeFixtureLoadIntent', s.state)
                s.tool.assert_not_called()

    def test_mobility_grip_prepares_qasmoke_after_the_existing_world(self):
        for pinned in (False, True):
            with self.subTest(pinned=pinned), tempfile.TemporaryDirectory() as directory:
                s = Session()
                realm = dict(playerLoaded=True, cell=dict(editorId='RealmLorkhan'))
                scenario = dict(kind='vr-mobility-probe', cell='RealmLorkhan', physicalGrab=True)
                initial = dict(completed=True, afterGame=s.state['game'], cursor=10, worldGeneration=1,
                               scene=realm, menus=MENUS)
                s.state.update(scenario=scenario, gameplayBootstrap=dict(completed=True, scene=realm, menus=MENUS,
                               loadedFixture=pinned), initialWorldTransition=initial, ownedWorldGeneration=1)
                if pinned:
                    profile = Path(directory)
                    fixture = fixture_at(profile)
                    scenario['fixture'] = fixture
                    s.state.update(fixture=fixture.copy(), testProfile=str(profile))
                native_events = []

                def native_request(port, path, **kwargs):
                    last = (s.state.get('probeFixtureTransition') or initial)['cursor']
                    return dict(headSeq=native_events[-1]['seq'] if native_events else 10,
                                events=[row for row in native_events if row['seq'] > last])

                def call(name, args, **kwargs):
                    if name == 'game':
                        native_events.extend([event(11, 'preLoadGame'), event(12, 'postLoadGame')])
                        return {'queued':True, 'name':args['name']}
                    if name == 'console':
                        serial = native_events[-1]['seq'] if native_events else 10
                        native_events.append(dict(seq=serial+1, topic='scene.cellLoaded', data=dict(cell='QASmoke')))
                    return {}

                s.tool.side_effect = call
                with patch.object(runner.transport, 'request', side_effect=native_request), \
                     patch.object(bootstrap.startup_world, 'guard_fixture_modal', return_value=False), \
                     patch.object(bootstrap.startup_world, 'wait_test_cell', return_value=SCENE), \
                     patch.object(bootstrap, 'wait_gameplay_ready', side_effect=lambda _s,cell,new,**k: (SCENE if cell else realm, MENUS)):
                    self.assertEqual(bootstrap.prepare_vr_grip_cell(s, scenario), 'QASmoke')
                    self.assertEqual(bootstrap.vr_probe.require_probe_world(s, {'cell':'QASmoke'}), SCENE)
                    with self.assertRaisesRegex(ValueError, 'once'):
                        bootstrap.prepare_vr_grip_cell(s, scenario)
                mutations = [(call.args[0], call.args[1]) for call in s.tool.call_args_list if call.args[0] in ('game', 'console')]
                loads = [('game', {'action':'load', 'name':'pinned'})] if pinned else []
                self.assertEqual(mutations, loads + [('console', {'action':'exec', 'command':'coc QASmoke'})])
                self.assertEqual(s.state['ownedWorldGeneration'], 2)
                self.assertEqual(s.state['initialWorldTransition']['worldGeneration'], 1)
                self.assertEqual(s.state['probeFixtureTransition']['scene'], SCENE)
                self.assertEqual(s.state['probeFixtureTransition']['fromWorld'], {
                    'transitionKey': 'initialWorldTransition', 'worldGeneration': 1, 'cursor': 10})
                s.capture_probe_cursor.assert_not_called()

    def test_grip_transfer_does_not_rebase_over_an_unobserved_load(self):
        s = Session()
        scene = dict(playerLoaded=True, cell=dict(editorId='RealmLorkhan'))
        scenario = dict(kind='vr-mobility-probe', cell='RealmLorkhan', physicalGrab=True)
        s.state.update(scenario=scenario, gameplayBootstrap=dict(completed=True, scene=scene, menus=MENUS),
                       initialWorldTransition=dict(completed=True, afterGame=s.state['game'], worldGeneration=1, cursor=10),
                       ownedWorldGeneration=1)
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=11, events=[event(11, 'preLoadGame')])) as request, \
             self.assertRaisesRegex(ValueError, 'Later world transition'):
            bootstrap.prepare_vr_grip_cell(s, scenario)
        self.assertEqual(request.call_args.args[1], 'api/events?since=10')
        s.capture_probe_cursor.assert_not_called()
        s.tool.assert_not_called()
        self.assertTrue(s.state['initialWorldTransition']['worldInvalidated'])

    def test_probe_transfer_rejects_earlier_cell_events_and_cannot_fall_back_to_initial_world(self):
        s = Session()
        realm = dict(playerLoaded=True, cell=dict(editorId='RealmLorkhan'))
        scenario = dict(kind='vr-mobility-probe', cell='RealmLorkhan', physicalGrab=True)
        s.state.update(scenario=scenario, gameplayBootstrap=dict(completed=True, scene=realm, menus=MENUS),
                       initialWorldTransition=dict(completed=True, afterGame=s.state['game'], worldGeneration=1, cursor=10),
                       ownedWorldGeneration=1)
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=10, events=[])), \
             patch.object(bootstrap.startup_world, 'guard_fixture_modal', return_value=False), \
             patch.object(bootstrap.startup_world, 'wait_test_cell', return_value=SCENE), \
             patch.object(bootstrap, 'wait_gameplay_ready', return_value=(SCENE, MENUS)):
            with self.assertRaisesRegex(ValueError, 'fresh native destination event'):
                bootstrap.prepare_vr_grip_cell(s, scenario)
            with self.assertRaisesRegex(ValueError, 'world generation'):
                platform.Backend(s, time.monotonic()+10).guard_world()
        s.tool.assert_called_once_with('console', {'action':'exec', 'command':'coc QASmoke'})
        self.assertFalse(s.state['probeFixtureTransition']['completed'])

    def prepared(self):
        s = Session()
        w = InitialWorld(s, 'fixture')
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=12, events=[
                event(11, 'preLoadGame'), event(12, 'postLoadGame')])):
            w.complete(SCENE, MENUS)
        s.state['gameplayBootstrap'] = dict(completed=True)
        return s, w

    def test_fixture_requires_native_boolean_loaded_even_with_a_playable_old_scene(self):
        for data in ({}, {'success': True}, {'loaded': False}, {'loaded': None}, {'loaded': 1},
                     {'loaded': 'true'}, {'loaded': True, 'success': False}):
            with self.subTest(data=data):
                session = Session()
                world = InitialWorld(session, 'fixture')
                post = dict(seq=12, topic='lifecycle', data=dict(event='postLoadGame', **data))
                with patch.object(runner.transport, 'request', return_value=dict(
                        headSeq=12, events=[event(11, 'preLoadGame'), post])), self.assertRaisesRegex(
                        ValueError, 'postLoadGame.loaded'):
                    world.complete(SCENE, MENUS)
                self.assertFalse(world.record['completed'])
                self.assertFalse(session.state.get('ownedWorldGeneration'))

    def test_fixture_reconciles_a_split_pair_and_does_not_hide_a_later_load(self):
        session = Session()
        world = InitialWorld(session, 'fixture')
        replies = [dict(headSeq=11, events=[event(11, 'preLoadGame')]),
                   dict(headSeq=12, events=[event(12, 'postLoadGame')]),
                   dict(headSeq=13, events=[event(13, 'preLoadGame')])]
        with patch.object(runner.transport, 'request', side_effect=replies):
            self.assertFalse(world.fixture_loaded())
            self.assertTrue(world.fixture_loaded())
            with self.assertRaisesRegex(ValueError, 'Repeated load'):
                world.complete(SCENE, MENUS)
        self.assertFalse(world.record['completed'])

    def test_late_load_gap_reset_or_incomplete_transition_cannot_be_accepted(self):
        replies = [dict(headSeq=11, events=[event(11, 'postLoadGame')]),
                   dict(headSeq=13, events=[event(13, 'preLoadGame')]),
                   dict(headSeq=9, events=[]),
                   dict(headSeq=11, events=[event(11, 'preLoadGame')]),
                   dict(headSeq=14, events=[event(11, 'preLoadGame'), event(12, 'postLoadGame'),
                                          event(13, 'preLoadGame'), event(14, 'postLoadGame')])]
        for reply in replies:
            with self.subTest(reply=reply):
                s = Session(); w = InitialWorld(s, 'fixture')
                with patch.object(runner.transport, 'request', return_value=reply), self.assertRaises(ValueError):
                    w.complete(SCENE, MENUS)
                self.assertFalse(s.state['initialWorldTransition']['completed'])
                self.assertNotIn('ownedWorldGeneration', s.state)

    def test_later_event_invalidates_initial_guard_permanently(self):
        s, w = self.prepared()
        b = platform.Backend(s, time.monotonic()+10)
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=13, events=[event(13, 'preLoadGame')])), \
             self.assertRaisesRegex(ValueError, 'Later world'):
            b.guard_world()
        self.assertTrue(w.record['worldInvalidated'])
        with patch.object(runner.transport, 'request') as request, self.assertRaises(ValueError):
            b.guard_world()
        request.assert_not_called()

    def test_incomplete_later_owned_load_never_falls_back_to_valid_initial_world(self):
        s, _ = self.prepared()
        s.state['ownedLoadTransition'] = dict(completed=False)
        with patch.object(runner.transport, 'request') as request, self.assertRaises(ValueError):
            platform.Backend(s, time.monotonic()+10).guard_world()
        request.assert_not_called()

    def test_exact_process_epoch_and_native_readiness_are_required(self):
        for change in (lambda s:s.state['game'].update(birth=4),
                       lambda s:s.state.update(ownedWorldGeneration=2),
                       lambda s:s.state['gameplayBootstrap'].update(completed=False)):
            s, _ = self.prepared(); change(s)
            with patch.object(runner.transport, 'request') as request, self.assertRaises(ValueError):
                platform.Backend(s, time.monotonic()+10).guard_world()
            request.assert_not_called()
        s = Session(); w = InitialWorld(s, 'fixture')
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=12, events=[
                event(11, 'preLoadGame'), event(12, 'postLoadGame')])), self.assertRaises(ValueError):
            w.complete(SCENE, dict(messageBoxOpen=True, openMenus=[], menuStates=[]))
        self.assertNotIn('ownedWorldGeneration', s.state)

    def test_cell_and_new_game_require_their_actual_native_transition_proofs(self):
        s = Session(); w = InitialWorld(s, 'cell')
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=10, events=[])), self.assertRaises(ValueError):
            w.complete(SCENE, MENUS)
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=11, events=[
                dict(seq=11, topic='scene.cellLoaded', data=dict(cell='QASmoke'))])):
            w.complete(SCENE, MENUS)
        self.assertEqual(s.state['ownedWorldGeneration'], 1)
        s = Session(); w = InitialWorld(s, 'new-game')
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=10, events=[])), self.assertRaises(ValueError):
            w.complete(SCENE, MENUS)

    def test_new_game_accepts_only_the_same_contiguous_native_menu_cell_proof(self):
        s = Session(); w = InitialWorld(s, 'new-game')
        fresh = [dict(seq=11, topic='menu', data=dict(name='Main Menu', opening=False)),
                 dict(seq=12, topic='menu', data=dict(name='Loading Menu', opening=True)),
                 dict(seq=13, topic='scene.cellLoaded', data=dict(cell='QASmoke'))]
        s.state['newGameStarted'] = dict(saveLoaded=False, consoleBootstrap=False,
                                         events=fresh, initialScene=SCENE)
        with patch.object(runner.transport, 'request', return_value=dict(headSeq=13, events=fresh)):
            w.complete(SCENE, MENUS)
        with self.assertRaisesRegex(ValueError, 'no replay'):
            w.complete(SCENE, MENUS)
        with self.assertRaisesRegex(ValueError, 'no replay'):
            InitialWorld(s, 'new-game')


if __name__ == '__main__': unittest.main()
