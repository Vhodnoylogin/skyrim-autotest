"""Verify strict photography using an archived, modeled native owned load."""
from contextlib import contextmanager
import json
from itertools import count
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import photo_archive, qualification_modules, restart_budget, runner, save_archive
from skyrim_autotest import scenarios, se_photography
from test_photo_archive import GAME, Model, _scenario
from test_photography_pose import SESSION
from test_save_archive import CELL, MENUS, RUN, SCENE, step
from test_se_photography import policy_fixture


LOAD_INDEX = 6
LATER_LOAD_INDEX = 12


def _photos(group):
    actions = _scenario(False)['steps']
    for item in actions:
        request = item['args']['request']
        item['name'] = group + '-' + item['name']
        if 'framing' in request:
            request['framing']['comparisonGroup'] = group
        if 'photoId' in request:
            request['photoId'] = group + '-' + request['photoId']
    return actions


class LoadPhotoModel(Model):
    def __init__(self, directory, policy, saves):
        super().__init__(directory, policy, False)
        self.saves = saves
        self.epoch = 6
        self.handle = 42

    def event(self, topic, data):
        self.events.append({'seq': len(self.events) + 1, 'topic': topic, 'data': data})

    def call(self, port, route, args=None, **kwargs):
        if route == 'api/tool/menu':
            return {**MENUS, 'registered': []}
        if route == 'api/tool/papyrus' and args['function'] == 'GetINIString':
            return {'returned': str(self.saves)}
        if route != 'api/tool/game':
            return super().call(port, route, args, **kwargs)
        stem = args['name']
        if args['action'] == 'save':
            (self.saves / (stem + '.ess')).write_bytes(b'TESV_SAVEGAME' + stem.encode('ascii'))
            (self.saves / (stem + '.skse')).write_bytes(b'SKSE' + stem.encode('ascii'))
            self.event('lifecycle', {'event': 'saveGame'})
        elif args['action'] == 'load':
            assert args['dir'] == str(self.saves) and (self.saves / (stem + '.ess')).is_file()
            self.event('lifecycle', {'event': 'preLoadGame'})
            self.epoch += 1
            self.handle += 1
            self.event('lifecycle', {'event': 'postLoadGame', 'success': True})
            self.event('world_observer.lifecycle', {
                'schemaVersion': 1, 'sessionId': SESSION, 'loading': False, 'loadSucceeded': True,
                'loadGeneration': self.epoch, 'producerMonotonicNs': 1050,
            })
            self.event('scene.cellLoaded', {'cell': CELL['editorId']})
        else:
            raise AssertionError(args)
        return {'action': args['action'], 'queued': True, 'name': stem}

    def observer(self, args):
        raw = super().observer(args)
        if 'sampleId' in raw:
            raw['loadGeneration'] = self.epoch
            if not args.get('refs'):
                raw['refs'] = []
            for row in [*raw['refs'], *raw['nodes']]:
                row['identity'].update(loadGeneration=self.epoch, runtimeHandle=self.handle)
        return raw

    def camera_snapshot(self, args):
        raw = super().camera_snapshot(args)
        raw['lifecycleEpoch'] = self.epoch - 5
        if 'sample' in raw:
            raw['sample']['lifecycleEpoch'] = raw['lifecycleEpoch']
            raw['actor']['runtimeHandle'] = self.handle
        return raw


def create_archive(root):
    """Produce original step receipts, images and event envelopes via the real runner."""
    profile = root / ('Autotest-' + RUN)
    saves = profile / 'saves'
    saves.mkdir(parents=True)
    scenario = {'schemaVersion': 1, 'cell': CELL['editorId'],
                'steps': [*_photos('before-load'), step('save_game', 'fixture'),
                          step('load_game', 'fixture'), *_photos('after-load'), step('load_game', 'fixture')]}
    runner.atomic_json(root / 'scenario.json', scenario)
    policy = policy_fixture()
    model = LoadPhotoModel(root, policy, saves)
    configuration = {'game_edition': 'se', 'profiles': str(root), 'allow_owned_save_load': True,
                     'photography': {'captureProvider': 'synthetic', 'distanceGameUnits': 1000,
                                     'maximumPhotos': 4, 'seReadback': policy}}
    readiness = {'contract': 'official-menu-blockedBy', 'nativeMenuFlags': False}
    state = {'id': RUN, 'game': GAME, 'port': 12222, 'gameEdition': 'se', 'configuration': configuration,
             'testProfile': str(profile), 'testProfileName': profile.name, 'preflight': {'profile': 'Original'},
             'ownedSaveDirectory': str(saves), 'gameplayBootstrap': {'completed': True},
             'ownedWorldGeneration': 1, 'scenario': scenario, 'scenarioHash': runner.sha(root / 'scenario.json'),
             'checks': [], 'ownedGameRestartBudget': restart_budget.plan(scenario), 'readinessApi': readiness,
             'syntheticFixture': True}
    state['initialWorldTransition'] = {'mode': 'cell', 'completed': True, 'beforeGame': GAME, 'afterGame': GAME,
        'worldGeneration': 1, 'cursorBefore': 0, 'cursor': len(model.events), 'events': list(model.events),
        'scene': SCENE, 'menus': {**MENUS, 'menuStates': []}}

    def image(backend, game, pin):
        return {'path': 'C:/Synthetic/Data/SKSE/Plugins/' + pin['basename'], 'sha256': pin['sha256'],
                'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
                'basis': qualification_modules._LEGACY_BASIS}

    def ready(session, cell, _, *, lifecycle_poll, deadline):
        assert cell == CELL['editorId']
        lifecycle_poll()

    with patch.object(runner, 'configure'):
        session = runner.Session(root, state)
    session.log('readiness-api-contract', gameplayReady=False, **readiness)
    session.log('initial-world-completed', transition=state['initialWorldTransition'])
    with (patch.object(runner.transport, 'request', side_effect=model.call),
          patch.object(runner.native, 'alive', return_value=True),
          patch('skyrim_autotest.inspect_extension._module', side_effect=image),
          patch('skyrim_autotest.platform.Backend.pause'),
          patch('skyrim_autotest.owned_saves.time', SimpleNamespace(monotonic=count().__next__)),
          patch('skyrim_autotest.bootstrap.wait_gameplay_ready', side_effect=ready),
          patch('skyrim_autotest.load_modal.prepare', return_value={})):
        se_photography.qualify(session, policy, 'synthetic', time.monotonic() + 20)
        scenarios.execute(session, scenario)
    directory = root / 'executor-source'
    directory.mkdir()
    catalogue = {}
    for name in ('runner.py', 'se_motion.py', 'scenario_evidence.py', 'photography.py',
                 'se_photography.py', 'capture_events.py', 'photography_pose.py', 'owned_saves.py'):
        source = Path(runner.__file__).with_name(name)
        shutil.copyfile(source, directory / name)
        catalogue[name] = runner.sha(source)
    retained = root / 'test-profile'
    profile.rename(retained)
    state.update(done=True, executorHashes=catalogue, profileArchive=str(retained))
    session.save()
    runner.atomic_json(root / 'result.json', {'id': RUN, 'result': 'failed', 'restored': True})
    return root


class PhotoWorldArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.archive = create_archive(Path(directory.name))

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

    def test_owned_load_and_each_photo_group_verify_in_its_original_world(self):
        load = save_archive.verify(self.archive, 'steps', LOAD_INDEX)
        self.assertEqual(load['status'], 'verified', load)
        later = save_archive.verify(self.archive, 'steps', LATER_LOAD_INDEX)
        self.assertEqual(later['status'], 'verified', later)
        self.assertEqual(later['load']['worldGeneration'], 3)
        before = photo_archive.verify(self.archive, 'before-load')
        after = photo_archive.verify(self.archive, 'after-load')
        self.assertEqual(before['status'], 'verified', before)
        self.assertEqual(after['status'], 'verified', after)
        self.assertEqual((before['world']['worldGeneration'], after['world']['worldGeneration']), (1, 2))
        self.assertEqual((before['frames'][0]['incarnation']['runtimeHandle'],
                          after['frames'][0]['incarnation']['runtimeHandle']), (42, 43))
        self.assertNotIn('ownedLoad', before)
        self.assertEqual((after['ownedLoad']['ordinal'], after['ownedLoad']['completedLine']),
                         (load['load']['ordinal'], load['load']['completedLine']))
        self.assertEqual((before['terminalRunResult'], after['terminalRunResult']), ('failed', 'failed'))
        self.assertTrue(before['pairedComparison'] and after['pairedComparison'])

    def test_post_load_photo_rejects_missing_original_observer_load_event(self):
        def edit(rows):
            event, = [event for row in rows if row.get('saveAction', {}).get('operation') == 'load'
                      and row.get('loadOrdinal') == 1
                      for event in row['envelope']['events'] if event['topic'] == 'world_observer.lifecycle']
            event['topic'] = 'world_observer.unrelated'

        with self.altered_journal(edit):
            verdict = photo_archive.verify(self.archive, 'after-load')
            self.assertEqual(verdict['status'], 'unverified', verdict)
            self.assertIn('owned-load proof rejected', verdict['reason'])
            self.assertEqual(photo_archive.verify(self.archive, 'before-load')['status'], 'verified')

    def test_post_load_photo_rejects_reused_admission_generation(self):
        def edit(rows):
            row, = [row for row in rows if row['kind'] == 'se-photography-admitted'
                    and row['context']['worldGeneration'] == 2]
            row['context']['worldGeneration'] = 1

        with self.altered_journal(edit):
            verdict = photo_archive.verify(self.archive, 'after-load')
            self.assertEqual(verdict['status'], 'unverified', verdict)
            self.assertIn('provider admission in the exact world', verdict['reason'])

    def test_post_load_photo_rejects_other_owned_load_ordinal(self):
        def edit(rows):
            row, = [row for row in rows if row['kind'] == 'se-photography-admitted'
                    and row['context']['worldGeneration'] == 2]
            row['ownedLoad']['ordinal'] = 2

        with self.altered_journal(edit):
            verdict = photo_archive.verify(self.archive, 'after-load')
            self.assertEqual(verdict['status'], 'unverified', verdict)
            self.assertIn('preceding verified owned load', verdict['reason'])

    def test_post_load_photo_rejects_replaced_original_camera_seed(self):
        def edit(rows):
            snapshot, = [row for row in rows if row.get('tool') == 'inspect'
                         and row.get('args', {}).get('kind') == 'autotest_se_photography'
                         and row['args'].get('action') == 'snapshot' and 'actor' not in row['args']
                         and row.get('scenarioStep', {}).get('index') == LOAD_INDEX + 1]
            snapshot['result']['sample']['lifecycleEpoch'] = 1

        with self.altered_journal(edit):
            verdict = photo_archive.verify(self.archive, 'after-load')
            self.assertEqual(verdict['status'], 'unverified', verdict)
            self.assertIn('Camera re-admission seed differs', verdict['reason'])
