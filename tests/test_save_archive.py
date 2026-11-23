import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from skyrim_autotest import owned_saves, runner, save_archive, scenarios


RUN = '20261123-120000-ab1234'
CELL = {'editorId': 'QASmoke', 'formId': '0x00032AE7'}
SCENE = {'playerLoaded': True, 'cell': CELL}
MENUS = {'messageBoxOpen': False, 'openMenus': []}


def step(action, tag):
    operation = 'input.perform'
    request = {'action': action, 'saveTag': tag, 'scope': 'owned-disposable-profile'}
    if action == 'observe':
        operation = 'world.read'
        request = {'observation': 'lifecycle.state', 'afterSaveTag': tag}
    field = 'save.completed' if action == 'save_game' else 'lifecycle.worldReady'
    return {'name': action + '-' + tag, 'tool': 'platform',
            'args': {'operation': operation, 'request': request},
            'assert': [{'path': field, 'equals': True}]}


def create_archive(root, edition='se'):
    """Run the actual Python entrypoints with an entirely modeled DevBench transport."""
    scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
        step('save_game', 'fixture-a'), step('save_game', 'fixture-b'),
        step('load_game', 'fixture-a'), step('observe', 'fixture-a'), step('load_game', 'fixture-b')]}
    runner.atomic_json(root / 'scenario.json', scenario)
    profile = root / ('Autotest-' + RUN)
    target = profile / 'saves'
    target.mkdir(parents=True)
    game = {'pid': 73, 'birth': 990000, 'path': 'C:/Synthetic/Skyrim' + edition.upper() + '.exe'}
    configured = {'game_edition': edition, 'profiles': str(root), 'allow_owned_save_load': True}
    state = {'id': RUN, 'game': game, 'port': 12345, 'gameEdition': edition,
             'testProfile': str(profile), 'testProfileName': profile.name, 'preflight': {'profile': 'Original'},
             'ownedSaveDirectory': str(target), 'gameplayBootstrap': {'completed': True},
             'ownedWorldGeneration': 1, 'configuration': configured,
             'scenario': scenario, 'scenarioHash': runner.sha(root / 'scenario.json'), 'checks': []}
    clock = type('Clock', (), {'monotonic': lambda _: next(ticks)})()
    ticks = iter(range(1000))
    events = []

    def event(topic, data):
        events.append({'seq': len(events) + 1, 'topic': topic, 'data': data})

    event('scene.cellLoaded', {'cell': 'QASmoke'})
    state['initialWorldTransition'] = {
        'mode': 'cell', 'completed': True, 'beforeGame': game, 'afterGame': game, 'cursorBefore': 0, 'cursor': 1,
        'events': list(events), 'worldGeneration': 1, 'scene': SCENE, 'menus': {**MENUS, 'menuStates': []}}

    def request(port, route, args=None, **kwargs):
        if route == 'api/health':
            return {'pid': game['pid']}
        if route.startswith('api/events?since='):
            cursor = int(route.rsplit('=', 1)[1])
            return {'events': events[cursor:], 'headSeq': len(events)}
        if route == 'api/tool/papyrus' and args['function'] == 'GetINIString':
            return {'returned': str(target)}
        if route == 'api/tool/inspect' and args == {'kind': 'scene'}:
            return SCENE
        if route == 'api/tool/menu':
            if edition == 'se' and args == {'action': 'list'}:
                return {**MENUS, 'registered': []}
            if edition == 'vr' and args == {'action': 'list', 'includeFlags': True}:
                return {**MENUS, 'menuStates': []}
        if route == 'api/tool/game' and args['action'] == 'save':
            stem = args['name']
            (target / (stem + '.ess')).write_bytes(b'TESV_SAVEGAME' + stem.encode('ascii'))
            (target / (stem + '.skse')).write_bytes(b'SKSE' + stem.encode('ascii'))
            event('lifecycle', {'event': 'saveGame'})
        elif route == 'api/tool/game' and args['action'] == 'load':
            if args['dir'] != str(target) or not (target / (args['name'] + '.ess')).is_file():
                raise AssertionError(args)
            event('lifecycle', {'event': 'preLoadGame'})
            event('world_observer.lifecycle', {'phase': 'invalidated'})
            event('lifecycle', {'event': 'postLoadGame'})
            event('scene.cellLoaded', {'cell': 'QASmoke'})
        else:
            raise AssertionError((route, args))
        return {'action': args['action'], 'queued': True, 'name': args['name']}

    def ready(session, cell, _, *, lifecycle_poll, deadline):
        if cell != CELL['editorId']:
            raise AssertionError(cell)
        lifecycle_poll()
        return session.tool('inspect', {'kind': 'scene'}), session.tool('menu', {'action': 'list', 'includeFlags': True})

    with patch.object(runner, 'configure'):
        session = runner.Session(root, state)
    if edition == 'se':
        state['readinessApi'] = {'contract': 'official-menu-blockedBy', 'nativeMenuFlags': False}
        session.log('readiness-api-contract', gameplayReady=False, **state['readinessApi'])
    session.log('initial-world-completed', transition=state['initialWorldTransition'])
    with (patch.object(runner, 'request', side_effect=request),
          patch.object(runner.native, 'alive', return_value=True),
          patch.object(owned_saves, 'time', clock),
          patch('skyrim_autotest.platform.Backend.pause'),
          patch('skyrim_autotest.bootstrap.wait_gameplay_ready', side_effect=ready),
          patch('skyrim_autotest.load_modal.prepare', return_value={})):
        scenarios.execute(session, scenario)

    directory = root / 'executor-source'
    directory.mkdir()
    catalogue = {}
    for name in ('runner.py', 'se_motion.py', 'scenario_evidence.py', 'owned_saves.py'):
        source = Path(owned_saves.__file__).with_name(name)
        shutil.copyfile(source, directory / name)
        catalogue[name] = runner.sha(source)
    archived_profile = root / 'test-profile'
    profile.rename(archived_profile)
    state.update(done=True, profileArchive=str(archived_profile), executorHashes=catalogue)
    session.save()
    # A later failure and its profile recovery do not reclassify earlier selected evidence.
    runner.atomic_json(root / 'result.json', {'id': RUN, 'result': 'failed', 'restored': True})
    return root


class SaveArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.archive = create_archive(Path(fixture.name))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name) / 'archive'
        shutil.copytree(self.archive, self.directory)
        self.journal = self.directory / 'steps.jsonl'

    def mutate_journal(self, edit):
        rows = [json.loads(line) for line in self.journal.read_text(encoding='utf-8').splitlines()]
        edit(rows)
        self.journal.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')

    def test_second_load_begins_in_the_latest_world_and_retains_both_pairs(self):
        first = save_archive.verify(self.directory, 'steps', 2)
        second = save_archive.verify(self.directory, 'steps', 4)
        self.assertEqual(first.get('status'), 'verified', first)
        self.assertEqual(second.get('status'), 'verified', second)
        self.assertEqual((first['load']['worldGeneration'], second['load']['worldGeneration']), (2, 3))
        self.assertEqual(second['save']['sourceWorld']['worldGeneration'], 1)
        self.assertEqual(second['load']['beforeWorld']['worldGeneration'], 2)
        self.assertNotEqual(first['save']['files'], second['save']['files'])

    def test_native_flags_vr(self):
        directory = self.directory / 'vr'
        directory.mkdir()
        create_archive(directory, 'vr')
        proof = save_archive.verify(directory, 'steps', 2)
        self.assertEqual(proof.get('status'), 'verified', proof)
        self.assertEqual(proof['edition'], 'vr')

    def test_co_save_changed_on_disk(self):
        pin = next((self.directory / 'test-profile' / 'saves').glob('*fixture_a.skse'))
        pin.write_bytes(pin.read_bytes() + b'altered')
        proof = save_archive.verify(self.directory, 'steps', 2)
        self.assertEqual(proof.get('status'), 'unverified')
        self.assertIn('bytes differ', proof['reason'])

    def test_duplicate_native_load_anywhere_in_intent_window(self):
        def duplicate(rows):
            index = next(i for i, row in enumerate(rows) if row.get('tool') == 'game'
                         and row['args']['action'] == 'load')
            rows.insert(index + 1, {key: value for key, value in rows[index].items() if key != 'scenarioStep'})
        self.mutate_journal(duplicate)
        proof = save_archive.verify(self.directory, 'steps', 2)
        self.assertEqual(proof.get('status'), 'unverified')
        self.assertIn('one original native load', proof['reason'])

    def test_missing_original_load_envelope(self):
        def remove(rows):
            index = next(i for i, row in enumerate(rows)
                         if row.get('saveAction') == {'operation': 'load', 'tag': 'fixture-a'})
            del rows[index]
        self.mutate_journal(remove)
        proof = save_archive.verify(self.directory, 'steps', 2)
        self.assertEqual(proof.get('status'), 'unverified')
        self.assertIn('envelope', proof['reason'])

    def test_missing_source_world_guard_before_second_load(self):
        def remove(rows):
            index = next(i for i, row in enumerate(rows)
                         if row['kind'] == 'platform-current-world-validated'
                         and row.get('scenarioStep', {}).get('index') == 4)
            del rows[index - 1]  # remove the original envelope, keep its summary guard
        self.mutate_journal(remove)
        proof = save_archive.verify(self.directory, 'steps', 4)
        self.assertEqual(proof.get('status'), 'unverified')
        self.assertIn('world-guard', proof['reason'])
