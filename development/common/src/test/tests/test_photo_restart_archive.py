"""Verify photo groups across a modeled, executor-certified SE replacement process."""
from contextlib import contextmanager
from copy import deepcopy
from itertools import count
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import game_restart, owned_saves, photo_archive, qualification_modules
from skyrim_autotest import restart_budget, runner, save_archive, scenarios, se_photography
from test_photo_world_archive import LoadPhotoModel, _photos
from test_photography_pose import SESSION
from test_save_archive import CELL, MENUS, RUN, SCENE, step
from test_se_photography import policy_fixture
from test_vr_restart_binding import _RestartBindingFixture


RESTART_INDEX = 6
LOAD_INDEX = 12
ORIGINAL_PORT = 18700
REPLACEMENT_PORT = 18701
REPLACEMENT_SESSION = 'replacement-observer-session'


class RestartPhotoModel(LoadPhotoModel):
    def __init__(self, root, policy, saves, custody, *, replacement_session):
        super().__init__(root, policy, saves)
        self.custody = custody
        self.replacement_ready = False
        self.session_token = SESSION
        self.replacement_session = replacement_session
        self.old_health_frames = count(200)
        self.loads = []

    @property
    def replacement(self):
        return self.custody.state.get('game') == self.custody.new_game

    def begin_replacement(self):
        self.replacement_ready = True
        self.session_token = self.replacement_session
        self.epoch, self.handle = 5, 41
        self.pose_sample, self.camera_sample, self.render_frame = count(1), count(1), count(2)
        self.events = []
        self.event('lifecycle', {'event': 'dataLoaded'})
        self.event('menu', {'name': 'Main Menu', 'opening': True})

    def event(self, topic, data):
        if topic == 'world_observer.lifecycle':
            data = {**data, 'sessionId': self.session_token}
        super().event(topic, data)

    def observer(self, args):
        return {**super().observer(args), 'sessionId': self.session_token}

    def camera_snapshot(self, args):
        result = super().camera_snapshot(args)
        game = self.custody.state['game']
        result['process'] = {'pid': game['pid'], 'createdFileTime100ns': game['birth'],
                             'identityAvailable': True}
        return result

    def call(self, port, route, args=None, **kwargs):
        custody = self.custody
        if route in ('session', 'ping', 'procs', 'run') or route.startswith('operations?'):
            return custody.request(port, route, args, **kwargs)
        expected = REPLACEMENT_PORT if self.replacement else ORIGINAL_PORT
        if port != expected:
            raise AssertionError(f"Unexpected modeled endpoint {port}, expected {expected} for {route}")
        if self.replacement and not self.replacement_ready:
            self.begin_replacement()
        if route == 'api/health':
            if self.replacement:
                return custody.request(port, route, args, **kwargs)
            return {'ok': True, 'pid': custody.old_game['pid'], 'port': port, 'exe': 'SkyrimSE.exe',
                    'vr': False, 'frame': next(self.old_health_frames)}
        if route == 'api/tool/console':
            return custody.tool('console', args)
        if route == 'api/tool/game' and args.get('action') == 'list':
            marker = args['filter']
            if not self.replacement or not (self.saves / (marker + '.ess')).is_file():
                raise AssertionError('Replacement did not enumerate the exact native mapping probe')
            return {'dir': str(self.saves), 'count': 1, 'returned': 1, 'truncated': False,
                    'metaAvailable': True, 'saves': [{'name': marker, 'meta': {}}]}
        if route == 'api/tool/game' and args.get('action') == 'load':
            self.loads.append(deepcopy(args))
            first = len(self.loads) == 1
            if not self.replacement or ('dir' in args) == first:
                raise AssertionError('Replacement load used the wrong owned save addressing')
            if first:
                self.event('menu', {'name': 'Main Menu', 'opening': False})
                args = {**args, 'dir': str(self.saves)}
        return super().call(port, route, args, **kwargs)


def create_restart_photo_archive(root, *, replacement_session=REPLACEMENT_SESSION):
    """Execute actual photography, launch custody, checkpoint and journal paths without Skyrim."""
    class Custody(_RestartBindingFixture, unittest.TestCase):
        run_id = RUN
        profiles_location = str(root)

    custody = Custody()
    custody.edition = 'se'
    try:
        custody.setUp()
        custody.next_stage_frames = count(25)
        return _record_archive(root, custody, replacement_session=replacement_session)
    finally:
        custody.doCleanups()


def _record_archive(root, custody, *, replacement_session):
    profile = root / custody.state['testProfileName']
    saves = profile / 'saves'
    saves.mkdir(parents=True)
    scenario = {'schemaVersion': 1, 'cell': CELL['editorId'],
                'steps': [*_photos('before-restart'), step('save_game', 'fixture'),
                          step('restart_game', 'fixture'), *_photos('after-restart'),
                          step('load_game', 'fixture'), *_photos('after-load')]}
    runner.atomic_json(root / 'scenario.json', scenario)
    policy = policy_fixture()
    model = RestartPhotoModel(root, policy, saves, custody, replacement_session=replacement_session)
    readiness = {'contract': 'official-menu-blockedBy', 'nativeMenuFlags': False}
    configuration = {**custody.state['configuration'],
                     'photography': {'captureProvider': 'synthetic', 'distanceGameUnits': 1000,
                                     'maximumPhotos': 6, 'seReadback': policy}}
    state = {**custody.state, 'gameEdition': 'se', 'configuration': configuration,
             'testProfile': str(profile), 'preflight': {'profile': 'Original'},
             'ownedSaveDirectory': str(saves), 'gameplayBootstrap': {'completed': True},
             'ownedWorldGeneration': 1, 'scenario': scenario, 'scenarioHash': runner.sha(root / 'scenario.json'),
             'checks': [], 'ownedGameRestartBudget': restart_budget.plan(scenario),
             'readinessApi': readiness, 'syntheticFixture': True}
    game = custody.old_game
    state['initialWorldTransition'] = {'mode': 'cell', 'completed': True, 'beforeGame': game, 'afterGame': game,
        'worldGeneration': 1, 'cursorBefore': 0, 'cursor': len(model.events), 'events': list(model.events),
        'scene': SCENE, 'menus': {**MENUS, 'menuStates': []}}

    def image(backend, game, pin):
        return {'path': 'C:/Synthetic/Data/SKSE/Plugins/' + pin['basename'], 'sha256': pin['sha256'],
                'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
                'basis': qualification_modules._LEGACY_BASIS}

    def ready(session, cell, _, *, lifecycle_poll, deadline):
        assert cell == CELL['editorId']
        lifecycle_poll()

    real_restart = game_restart.start

    def restart(backend):
        custody.state = custody.session.state = backend.s.state
        custody.session.log = backend.s.log
        custody.session.tool = backend.s.tool
        custody.backend.call = backend.call
        custody.backend.end = backend.end

        def save():
            custody.save()
            backend.s.save()

        custody.session.save = save
        return real_restart(custody.backend)

    with patch.object(runner, 'configure'):
        session = runner.Session(root, state)
    custody.state = custody.session.state = session.state
    session.log('readiness-api-contract', gameplayReady=False, **readiness)
    session.log('initial-world-completed', transition=state['initialWorldTransition'])
    with (patch.object(runner.transport, 'request', side_effect=model.call),
          patch.object(game_restart, 'start', side_effect=restart),
          patch.object(owned_saves, 'time', SimpleNamespace(monotonic=count().__next__)),
          patch('skyrim_autotest.inspect_extension._module', side_effect=image),
          patch('skyrim_autotest.platform.Backend.pause'),
          patch('skyrim_autotest.bootstrap.wait_gameplay_ready', side_effect=ready),
          patch('skyrim_autotest.load_modal.prepare', return_value={})):
        se_photography.qualify(session, policy, 'synthetic', time.monotonic() + 20)
        scenarios.execute(session, scenario)

    assert len(custody.launches()) == 1 and len(model.loads) == 2
    directory = root / 'executor-source'
    directory.mkdir()
    catalogue = {}
    for name in ('runner.py', 'se_motion.py', 'scenario_evidence.py', 'photography.py',
                 'se_photography.py', 'capture_events.py', 'photography_pose.py', 'owned_saves.py',
                 'game_restart.py', 'launch_lineage.py', 'devbench_startup.py', 'restart_budget.py'):
        source = Path(runner.__file__).with_name(name)
        shutil.copyfile(source, directory / name)
        catalogue[name] = runner.sha(source)
    retained = root / 'test-profile'
    profile.rename(retained)
    state.update(done=True, executorHashes=catalogue, profileArchive=str(retained))
    session.save()
    runner.atomic_json(root / 'result.json', {'id': RUN, 'result': 'failed', 'restored': True})
    return root


class PhotoRestartArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.archive = create_restart_photo_archive(Path(directory.name))

    @contextmanager
    def altered_journal(self, edit):
        journal = self.archive / 'steps.jsonl'
        original = journal.read_bytes()
        rows = [json.loads(line) for line in original.splitlines()]
        edit(rows)
        try:
            journal.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
            yield
        finally:
            journal.write_bytes(original)

    def test_photo_groups_bind_to_their_process_listener_and_actor_incarnation(self):
        restart = save_archive.verify(self.archive, 'steps', RESTART_INDEX)
        warm = save_archive.verify(self.archive, 'steps', LOAD_INDEX)
        self.assertEqual(restart['status'], 'verified', restart)
        self.assertEqual(warm['status'], 'verified', warm)
        self.assertIn('restart', restart['load'])
        self.assertNotIn('restart', warm['load'])
        before = photo_archive.verify(self.archive, 'before-restart')
        after = photo_archive.verify(self.archive, 'after-restart')
        last = photo_archive.verify(self.archive, 'after-load')
        for proof in (before, after, last):
            self.assertEqual(proof['status'], 'verified', proof)
            self.assertEqual(len(proof['photographs']), 2)
            self.assertTrue(proof['pairedComparison'])
            self.assertEqual(proof['terminalRunResult'], 'failed')
            self.assertFalse(proof['renderedContentVerified'])
        self.assertEqual([proof['world']['port'] for proof in (before, after, last)],
                         [ORIGINAL_PORT, REPLACEMENT_PORT, REPLACEMENT_PORT])
        self.assertEqual([proof['world']['worldGeneration'] for proof in (before, after, last)], [1, 2, 3])
        self.assertNotEqual(before['world']['game'], after['world']['game'])
        self.assertEqual(after['world']['game'], last['world']['game'])
        self.assertEqual(before['frames'][0]['incarnation']['runtimeHandle'],
                         after['frames'][0]['incarnation']['runtimeHandle'])
        self.assertEqual([proof['frames'][0]['incarnation']['sessionId'] for proof in (before, after, last)],
                         [SESSION, REPLACEMENT_SESSION, REPLACEMENT_SESSION])
        self.assertNotIn('ownedLoad', before)
        self.assertEqual(after['ownedLoad']['ordinal'], restart['load']['ordinal'])
        self.assertEqual(last['ownedLoad']['ordinal'], warm['load']['ordinal'])
        self.assertEqual(after['ownedLoad']['restartOrdinal'], 1)
        self.assertEqual(last['ownedLoad']['restartOrdinal'], 1)

    def test_replacement_photos_refuse_altered_restart_evidence(self):
        def edit(rows):
            row, = [row for row in rows if row['kind'] == 'devbench-startup-admitted'
                    and row.get('restartOrdinal') == 1]
            row['port'] = ORIGINAL_PORT

        with self.altered_journal(edit):
            for group in ('after-restart', 'after-load'):
                with self.subTest(group=group):
                    verdict = photo_archive.verify(self.archive, group)
                    self.assertEqual(verdict['status'], 'unverified', verdict)
            self.assertEqual(photo_archive.verify(self.archive, 'before-restart')['status'], 'verified')

    def test_replacement_photos_refuse_replayed_original_observer_session(self):
        def edit(rows):
            row, = [row for row in rows if row.get('tool') == 'inspect'
                    and row.get('args', {}).get('kind') == 'world_observer'
                    and row['args'].get('action') == 'snapshot' and 'refs' not in row['args']
                    and row.get('scenarioStep', {}).get('index') == RESTART_INDEX + 1]
            row['result']['sessionId'] = SESSION

        with self.altered_journal(edit):
            verdict = photo_archive.verify(self.archive, 'after-restart')
            self.assertEqual(verdict['status'], 'unverified', verdict)
            self.assertIn('session', verdict['reason'])

    def test_reused_observer_session_blocks_the_first_replacement_camera_write(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, 'fresh native photography provider sessions'):
                create_restart_photo_archive(root, replacement_session=SESSION)
            rows = [json.loads(line) for line in (root / 'steps.jsonl').read_bytes().splitlines()]

        completed, = [index for index, row in enumerate(rows) if row['kind'] == 'owned-load-completed'
                      and row['transition'].get('restartRequested') is True]
        self.assertTrue(any(row['kind'] == 'se-photography-admission-refused'
                            and row.get('context', {}).get('port') == REPLACEMENT_PORT for row in rows[completed + 1:]))
        self.assertFalse(any(row.get('tool') == 'camera' and row['args'].get('action') in ('freecam', 'drive')
                             for row in rows[completed + 1:]))
