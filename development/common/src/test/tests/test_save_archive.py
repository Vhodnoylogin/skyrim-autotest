import copy
import json
from itertools import count
import ntpath
import os
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skyrim_autotest import game_restart, launch_vfs, owned_saves, qualification_modules, restart_budget, runner, save_archive, scenarios
from skyrim_autotest.restart_budget import digest
from skyrim_autotest.scenario_evidence import journal_context
from test_vr_restart_binding import _RestartBindingFixture


RUN = '20261123-120000-ab1234'
CELL = {'editorId': 'QASmoke', 'formId': '0x00032AE7'}
SCENE = {'playerLoaded': True, 'cell': CELL}
MENUS = {'messageBoxOpen': False, 'openMenus': []}
PROVIDER = 'fixture_readback'
READ_ARGS = {'kind': PROVIDER, 'actorFormId': '0x00000014'}
SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': list(READ_ARGS),
          'properties': {'kind': {'const': PROVIDER}, 'actorFormId': {'type': 'string'}}}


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


def create_archive(root, edition='se', *, with_readback=False, restart_model=None, strict=False):
    """Run the actual Python entrypoints with an entirely modeled DevBench transport."""
    scenario = {'schemaVersion': 1, 'cell': 'QASmoke', 'steps': [
        step('save_game', 'fixture-a'), step('save_game', 'fixture-b'),
        step('load_game', 'fixture-a'), step('observe', 'fixture-a'),
        step('restart_game' if restart_model else 'load_game', 'fixture-b')]}
    if with_readback:
        for index, generation in ((4, 2), (6, 3)):
            scenario['steps'].insert(index, {'name': 'inspect generation ' + str(generation), 'tool': 'inspect',
                                            'poll': True, 'args': READ_ARGS,
                                            'assert': [{'path': 'ready', 'equals': True},
                                                       {'path': 'generation', 'equals': generation}]})
    runner.atomic_json(root / 'scenario.json', scenario)
    profile = root / (restart_model.state['testProfileName'] if restart_model else 'Autotest-' + RUN)
    target = profile / 'saves'
    target.mkdir(parents=True)
    game = restart_model.old_game if restart_model else {
        'pid': 73, 'birth': 990000, 'path': 'C:/Synthetic/Skyrim' + edition.upper() + '.exe'}
    origin = restart_model.state if restart_model else {}
    configured = {**origin.get('configuration', {}), 'game_edition': edition, 'profiles': str(root),
                  'allow_owned_save_load': True}
    if with_readback:
        configured['inspect_dependencies'] = {PROVIDER: {
            'inputSchemaSha256': digest(SCHEMA), 'modules': {'DevBench.dll': 'a' * 64, 'FixtureReader.dll': 'b' * 64},
            'probe': {'args': {'actorFormId': READ_ARGS['actorFormId']}, 'equals': {'available': True}}}}
    state = {**origin, 'id': RUN, 'game': game, 'port': origin.get('port', 12345), 'gameEdition': edition,
             'testProfile': str(profile), 'testProfileName': profile.name, 'preflight': {'profile': 'Original'},
             'ownedSaveDirectory': str(target), 'gameplayBootstrap': {'completed': True},
             'ownedWorldGeneration': 1, 'configuration': configured,
             'scenario': scenario, 'scenarioHash': runner.sha(root / 'scenario.json'), 'checks': []}
    state['ownedGameRestartBudget'] = restart_budget.plan(scenario)
    clean = {'status': 'clean', 'missingCount': 0, 'missingPlugins': []}
    if strict:
        state['devbenchFeatures'] = {'game': game.copy(), 'port': state['port'], 'savePlugins': True}
    clock = type('Clock', (), {'monotonic': lambda _: next(ticks)})()
    ticks = iter(range(1000))
    events = []
    replacement = [
        {'seq': 1, 'topic': 'lifecycle', 'data': {'event': 'dataLoaded'}},
        {'seq': 2, 'topic': 'menu', 'data': {'name': 'Main Menu', 'opening': True}},
    ]

    def stream():
        return replacement if restart_model and state.get('game') == restart_model.new_game else events

    def event(topic, data):
        timeline = stream()
        timeline.append({'seq': len(timeline) + 1, 'topic': topic, 'data': data})

    event('scene.cellLoaded', {'cell': 'QASmoke'})
    state['initialWorldTransition'] = {
        'mode': 'cell', 'completed': True, 'beforeGame': game, 'afterGame': game, 'cursorBefore': 0, 'cursor': 1,
        'events': list(events), 'worldGeneration': 1, 'scene': SCENE, 'menus': {**MENUS, 'menuStates': []}}

    def request(port, route, args=None, **kwargs):
        if restart_model and (route in ('session', 'ping', 'procs', 'run') or route.startswith('operations?')):
            return restart_model.request(port, route, args, **kwargs)
        if route == 'api/health':
            if restart_model and state.get('game') == restart_model.new_game:
                return restart_model.request(port, route, args, **kwargs)
            return {'pid': state['game']['pid']}
        if route.startswith('api/events?since='):
            cursor = int(route.rsplit('=', 1)[1])
            timeline = stream()
            return {'events': timeline[cursor:], 'headSeq': len(timeline)}
        if restart_model and route == 'api/tool/console':
            return restart_model.tool('console', args)
        if route == 'api/tool/papyrus' and args['function'] == 'GetINIString':
            return {'returned': str(target)}
        if route == 'api/tool/inspect' and args == {'kind': 'scene'}:
            return SCENE
        if restart_model and route == 'api/tool/inspect' and args == {'kind': 'state'}:
            return {}
        if with_readback and route == 'api/tool/inspect' and args == {'kind': 'extensions'}:
            return {'extensions': [{'kind': PROVIDER, 'descriptor': {'inputSchema': SCHEMA, 'readOnly': True}}]}
        if with_readback and route == 'api/tool/inspect' and args == READ_ARGS:
            scope = journal_context(session)
            return {'available': True, 'actorFormId': args['actorFormId'],
                    'generation': state['ownedWorldGeneration'], 'ready': bool(scope and scope['requestAttempt'] > 1)}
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
        elif route == 'api/tool/game' and args['action'] == 'list':
            stem = args['filter']
            if not (target / (stem + '.ess')).is_file():
                raise AssertionError(args)
            if strict:
                if args != dict(action='list', filter=stem, limit=2, checkPlugins=True):
                    raise AssertionError(args)
                return dict(dir=str(target), count=1, returned=1, truncated=False,
                            saves=[dict(name=stem, pluginCheck=clean)])
            return {'dir': str(target), 'count': 1, 'returned': 1, 'truncated': False,
                    'metaAvailable': True, 'saves': [{'name': stem, 'meta': {}}]}
        elif route == 'api/tool/game' and args['action'] == 'load':
            direct = not strict and not (edition == 'se' and stream() is replacement)
            if strict and args != dict(action='load', name=args['name'], requirePlugins=True):
                raise AssertionError(args)
            if ('dir' in args) is not direct or args.get('dir', str(target)) != str(target) or not (
                    target / (args['name'] + '.ess')).is_file():
                raise AssertionError(args)
            event('lifecycle', {'event': 'preLoadGame'})
            event('world_observer.lifecycle', {'phase': 'invalidated'})
            event('lifecycle', {'event': 'postLoadGame', 'loaded': True})
            event('scene.cellLoaded', {'cell': 'QASmoke'})
        else:
            raise AssertionError((route, args))
        return {'action': args['action'], 'queued': True, 'name': args['name'],
                **({'pluginCheck': clean} if strict and args['action'] == 'load' else {})}

    def ready(session, cell, _, *, lifecycle_poll, deadline):
        if cell != CELL['editorId']:
            raise AssertionError(cell)
        lifecycle_poll()
        return session.tool('inspect', {'kind': 'scene'}), session.tool('menu', {'action': 'list', 'includeFlags': True})

    def image(backend, game, pin):
        return {'path': 'C:/Synthetic/Data/SKSE/Plugins/' + pin['basename'], 'sha256': pin['sha256'],
                'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
                'basis': qualification_modules._LEGACY_BASIS}

    start = game_restart.start

    def restart(backend):
        model = restart_model
        model.state = model.session.state = backend.s.state
        model.session.log = backend.s.log
        model.session.tool = backend.s.tool
        model.backend.call = backend.call
        model.backend.end = backend.end

        def save():
            model.save()
            backend.s.save()
        model.session.save = save
        return start(model.backend)

    with patch.object(runner, 'configure'):
        session = runner.Session(root, state)
    if edition == 'se':
        state['readinessApi'] = {'contract': 'official-menu-blockedBy', 'nativeMenuFlags': False}
        session.log('readiness-api-contract', gameplayReady=False, **state['readinessApi'])
    session.log('initial-world-completed', transition=state['initialWorldTransition'])
    with (patch.object(runner.transport, 'request', side_effect=request),
          patch.object(runner.native, 'alive', side_effect=restart_model.alive if restart_model else lambda _: True),
          patch.object(game_restart, 'start', side_effect=restart),
          patch.object(owned_saves, 'time', clock),
          patch.object(scenarios, 'time', SimpleNamespace(monotonic=time.monotonic, sleep=lambda _: None)),
          patch('skyrim_autotest.inspect_extension._module', side_effect=image),
          patch('skyrim_autotest.platform.Backend.pause'),
          patch('skyrim_autotest.bootstrap.wait_gameplay_ready', side_effect=ready),
          patch('skyrim_autotest.load_modal.prepare', return_value={})):
        scenarios.execute(session, scenario)

    directory = root / 'executor-source'
    directory.mkdir()
    catalogue = {}
    platform = 'vr_driver.py' if edition == 'vr' else 'se_motion.py'
    for name in ('runner.py', platform, 'scenario_evidence.py', 'owned_saves.py',
                 'initial_world.py', 'inspect_dependencies.py', 'scenarios.py',
                 'game_restart.py', 'launch_lineage.py', 'devbench_startup.py', 'restart_budget.py'):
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


def create_restart_archive(root, edition):
    class Model(_RestartBindingFixture, unittest.TestCase):
        run_id = RUN
        profiles_location = str(root)

    model = Model()
    model.edition = edition
    try:
        model.setUp()
        model.next_stage_frames = count(25)
        return create_archive(root, edition, with_readback=True, restart_model=model)
    finally:
        model.doCleanups()


def staged_vfs_proof(state, target):
    """An offline original Bridge success for one staged DLL and its owned profile."""
    destination, sha = 'SKSE/Plugins/ReplayOnly.dll', 'a' * 64
    overwrite = r'C:\PrivateVfsBacking\Overwrite'
    state['configuration'].update(overwrite=overwrite, staged_plugins=[{'destination': destination, 'sha256': sha}])
    state['stagedPlugins'] = [{'destination': ntpath.join(overwrite, destination), 'sha256': sha}]
    entries = launch_vfs.plan(state)
    profile = target['context']
    observation = {key: profile[key] for key in ('serverBootId', 'instanceId', 'profile')}
    observation.update(profilePath=state['testProfile'], modCount=1, pluginCount=1, modOrderSha256='b' * 64,
                       pluginOrderSha256='c' * 64, bridgeMutation={'generation': 2, 'active': False})
    snapshot = {'state': 'no-observed-divergence', 'observations': {'before': observation, 'after': copy.deepcopy(observation)},
                'nativeAtomic': False, 'diskAtomic': False, 'externalWritersTracked': False,
                'unobservedIntermediateChangesPossible': True, 'mappingRechecked': True}
    rows = [{**entry, 'winner': 'Overwrite', 'origins': ['Overwrite'], 'status': 'verified', 'archive': None}
            for entry in entries]
    return {'schemaVersion': 1, **{key: target[key] for key in ('runId', 'operationId', 'bridgePort', 'observedAt')},
            'entries': entries, 'planSha256': digest(entries),
            'observation': {'profile': profile['profile'], 'count': len(rows), 'complete': True,
                            'snapshot': snapshot, 'files': rows}}


class ArchiveTestCase(unittest.TestCase):
    with_readback = False

    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.archive = create_archive(Path(fixture.name), with_readback=cls.with_readback)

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

    def receipt_path(self, index):
        path, = self.directory.glob(f'scenario-step-steps-{index:03d}-*.receipt.json')
        return path

    def assert_receipt_issue(self, proof, code, kind, index, name, tool, *, action=None, count):
        self.assertEqual(proof.get('status'), 'unverified', proof)
        self.assertEqual(proof.get('runId'), RUN)
        self.assertIn('receiptIssue', proof)
        issue = proof['receiptIssue']
        self.assertEqual(issue['code'], code, proof)
        self.assertEqual(issue['kind'], kind)
        self.assertEqual(issue['step'], {'section': 'steps', 'index': index, 'name': name, 'tool': tool,
                                         **({'action': action} if action is not None else {})})
        self.assertEqual(issue['expectedPattern'], f'scenario-step-steps-{index:03d}-*.receipt.json')
        self.assertEqual(issue['count'], count)
        self.assertNotIn('save', proof)
        self.assertNotIn('load', proof)


class SaveArchiveTests(ArchiveTestCase):
    def test_two_strict_loads_require_the_original_clean_list_and_queued_receipt(self):
        root = self.directory / 'strict'
        root.mkdir()
        create_archive(root, strict=True)
        for index in (2, 4):
            proof = save_archive.verify(root, 'steps', index)
            self.assertEqual(proof['status'], 'verified', proof)
        self.journal = root / 'steps.jsonl'
        def damage(rows):
            listing = next(row for row in rows if row.get('args', {}).get('checkPlugins'))
            listing['result']['saves'][0]['pluginCheck']['status'] = 'unknown'
        self.mutate_journal(damage)
        self.assertEqual(save_archive.verify(root, 'steps', 2)['status'], 'unverified')
        self.assertEqual(save_archive.verify(root, 'steps', 4)['status'], 'verified')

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
        self.assertNotIn('receiptIssue', proof)

    @unittest.skipUnless(os.name == 'nt', 'Windows file sharing semantics')
    def test_exclusively_open_ess_is_unreadable_not_changed(self):
        import ctypes
        from ctypes import wintypes

        pin = next((self.directory / 'test-profile' / 'saves').glob('*fixture_a.ess'))
        original = owned_saves.pair(pin.parent, pin.stem)
        self.assertEqual(save_archive.verify(self.directory, 'steps', 2)['status'], 'verified')
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        handle = create(str(pin), 0x80000000, 0, None, 3, 0x80, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value, ctypes.get_last_error())
        try:
            self.assertIsNone(owned_saves.pair(pin.parent, pin.stem))
            proof = save_archive.verify(self.directory, 'steps', 2)
            self.assertEqual(proof['status'], 'unverified')
            self.assertIn('pair could not be read', proof['reason'])
            self.assertIn('[WinError 32]', proof['reason'])
            self.assertIn(pin.name, proof['reason'])
            self.assertNotIn('bytes differ', proof['reason'])
        finally:
            close(handle)
        self.assertEqual(owned_saves.pair(pin.parent, pin.stem), original)
        self.assertEqual(save_archive.verify(self.directory, 'steps', 2)['status'], 'verified')

    def test_duplicate_native_load_anywhere_in_intent_window(self):
        def duplicate(rows):
            index = next(i for i, row in enumerate(rows) if row.get('tool') == 'game'
                         and row['args']['action'] == 'load')
            rows.insert(index + 1, {key: value for key, value in rows[index].items() if key != 'scenarioStep'})
        self.mutate_journal(duplicate)
        proof = save_archive.verify(self.directory, 'steps', 2)
        self.assertEqual(proof.get('status'), 'unverified')
        self.assertIn('one original native load', proof['reason'])

    def test_contradictory_post_load_event_cannot_be_overridden_by_playable_scene(self):
        def fail(rows):
            for row in rows:
                for event in row.get('envelope', {}).get('events', []):
                    if event.get('data', {}).get('event') == 'postLoadGame':
                        event['data'].update(loaded=False, success=True)
        self.mutate_journal(fail)
        proof = save_archive.verify(self.directory, 'steps', 2)
        self.assertEqual(proof.get('status'), 'unverified')
        self.assertIn('postLoadGame.loaded', proof['reason'])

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


class InspectReadbackArchiveTests(ArchiveTestCase):
    with_readback = True

    def test_missing_receipt_distinguishes_declared_save_load_and_readback(self):
        for kind, index, name, tool, action in (
            ('save', 0, 'save_game-fixture-a', 'platform', 'save_game'),
            ('load', 2, 'load_game-fixture-a', 'platform', 'load_game'),
            ('readback', 4, 'inspect generation 2', 'inspect', None),
        ):
            with self.subTest(kind=kind):
                path = self.receipt_path(index)
                held = path.rename(path.with_suffix('.held'))
                try:
                    proof = save_archive.verify(self.directory, 'steps', 2, 4)
                finally:
                    held.rename(path)
                self.assert_receipt_issue(proof, 'missing', kind, index, name, tool, action=action, count=0)

    def test_original_load_receipt_must_be_unique(self):
        path = self.receipt_path(2)
        duplicate = path.with_name(f'scenario-step-steps-002-{0:032x}.receipt.json')
        shutil.copyfile(path, duplicate)
        proof = save_archive.verify(self.directory, 'steps', 2, 4)
        self.assert_receipt_issue(proof, 'multiple', 'load', 2, 'load_game-fixture-a', 'platform',
                                  action='load_game', count=2)

    def test_started_failed_and_interrupted_readback_receipts_cannot_confirm_load_evidence(self):
        receipt = self.receipt_path(4)
        original = json.loads(receipt.read_bytes())
        for status in ('started', 'failed', 'interrupted'):
            with self.subTest(status=status):
                changed = {key: value for key, value in original.items()
                           if key not in ('response', 'pollSummary', 'finishedMonotonicNs', 'requestAttempts')}
                changed['status'] = status
                if status != 'started':
                    changed.update(finishedMonotonicNs=original['finishedMonotonicNs'], requestAttempts=1,
                                   failure={'exceptionType': 'TimeoutError', 'reason': 'synthetic readback timeout'})
                runner.atomic_json(receipt, changed)
                proof = save_archive.verify(self.directory, 'steps', 2, 4)
                self.assert_receipt_issue(proof, 'incomplete', 'readback', 4, 'inspect generation 2', 'inspect',
                                          count=1)

    def test_tampered_response_bytes_are_invalid_receipt_evidence(self):
        receipt = json.loads(self.receipt_path(2).read_bytes())
        response = self.directory / receipt['response']['file']
        response.write_bytes(response.read_bytes() + b'\n')
        proof = save_archive.verify(self.directory, 'steps', 2, 4)
        self.assert_receipt_issue(proof, 'invalid', 'load', 2, 'load_game-fixture-a', 'platform',
                                  action='load_game', count=1)

    def test_unreadable_linked_response_keeps_the_original_receipt_identity(self):
        path = self.receipt_path(2)
        receipt = json.loads(path.read_bytes())
        (self.directory / receipt['response']['file']).unlink()
        proof = save_archive.verify(self.directory, 'steps', 2, 4)
        self.assert_receipt_issue(proof, 'unreadable', 'load', 2, 'load_game-fixture-a', 'platform',
                                  action='load_game', count=1)
        self.assertEqual(proof['receiptIssue']['receiptFile'], path.name)

    def test_two_readbacks_use_each_worlds_original_admission_and_accepted_attempt(self):
        first = save_archive.verify(self.directory, 'steps', 2, 4)
        second = save_archive.verify(self.directory, 'steps', 5, 6)
        self.assertEqual(first.get('status'), 'verified', first)
        self.assertEqual(second.get('status'), 'verified', second)
        self.assertEqual(first['readback']['worldGeneration'], 2)
        self.assertEqual(second['readback']['worldGeneration'], 3)
        first_read = first['readback']
        self.assertEqual(len(first_read['attempts']), 2)
        self.assertEqual(set(first_read['admission']['modules']), {'devbench.dll', 'fixturereader.dll'})
        journal = self.journal.read_text(encoding='utf-8').splitlines()
        registry = json.loads(journal[first_read['admission']['registryLine'] - 1])
        self.assertEqual((registry['scenarioStep']['index'], registry['scenarioStep']['requestAttempt']), (3, 0))
        probe = json.loads(journal[first_read['admission']['probeLines'][PROVIDER] - 1])
        read = json.loads(journal[first_read['attempts'][-1]['responseLine'] - 1])
        self.assertEqual(probe['args'], read['args'])
        self.assertEqual((read['scenarioStep']['index'], read['scenarioStep']['requestAttempt']), (4, 2))

    def test_prior_world_admission_cannot_replace_post_load_admission(self):
        def replace(rows):
            summaries = [row for row in rows if row['kind'] == 'inspect-dependencies-admitted']
            summaries[1]['context'] = summaries[0]['context']
        self.mutate_journal(replace)
        proof = save_archive.verify(self.directory, 'steps', 2, 4)
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('loaded world', proof['reason'])

    def test_pinned_summary_without_original_wire_registry_is_insufficient(self):
        def remove(rows):
            for index, row in enumerate(rows):
                if row.get('args') == {'kind': 'extensions'} and row.get('scenarioStep', {}).get('index') == 3:
                    del rows[index]
                    return
            self.fail('post-load registry missing from fixture')
        self.mutate_journal(remove)
        proof = save_archive.verify(self.directory, 'steps', 2, 4)
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('original ordered registry', proof['reason'])

    def test_readback_from_next_load_is_refused_for_earlier_pair(self):
        proof = save_archive.verify(self.directory, 'steps', 2, 6)
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('one original post-load inspect dependency', proof['reason'])

    def test_wire_reply_cannot_be_reused_from_probe(self):
        def replace(rows):
            probe = next(row for row in rows if row.get('args') == READ_ARGS
                         and row.get('scenarioStep', {}).get('index') == 3)
            read = next(row for row in rows if row.get('args') == READ_ARGS
                        and row.get('scenarioStep', {}).get('index') == 4)
            read['clientRequestId'] = probe['clientRequestId']
        self.mutate_journal(replace)
        proof = save_archive.verify(self.directory, 'steps', 2, 4)
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('repeated native request', proof['reason'])


class RestartArchiveTests(ArchiveTestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory()
        cls.addClassCleanup(fixture.cleanup)
        cls.archive = create_restart_archive(Path(fixture.name), 'se')

    def verify_restart(self):
        return save_archive.verify(self.directory, 'steps', 5, 6)

    def add_original_vfs_check(self):
        path = self.directory / 'state.json'
        state = json.loads(path.read_bytes())
        dispatch = state['gameRestartHistory'][0]['skseDispatch']
        proof = staged_vfs_proof(state, dispatch['prelaunchTarget'])
        dispatch.update(prelaunchVfsRequired=True, prelaunchVfs=proof)
        runner.atomic_json(path, state)

        def inject(rows):
            reservation = next(row for row in rows if row['kind'] == 'owned-game-restart-dispatch-reserved')
            reservation['dispatch']['prelaunchVfsRequired'] = True
            position = next(i for i, row in enumerate(rows) if row['kind'] == 'skse-predispatch-bridge-verified')
            target = rows[position]
            rows.insert(position + 1, {'kind': 'skse-predispatch-vfs-verified', 'at': target['at'],
                                       'scenarioStep': target['scenarioStep'], **proof})
        self.mutate_journal(inject)
        return proof

    def test_se_restart_retains_old_exit_new_menu_and_readback(self):
        proof = self.verify_restart()
        self.assertEqual(proof.get('status'), 'verified', proof)
        previous = save_archive.verify(self.directory, 'steps', 2, 4)
        self.assertEqual(previous.get('status'), 'verified', previous)
        self.assertNotEqual(proof['game'], previous['game'])
        load = proof['load']
        self.assertLess(load['restart']['replacementCursor'], load['beforeWorld']['cursor'])
        self.assertEqual(proof['readback']['worldGeneration'], 3)
        self.assertEqual(load['restart']['game'], load['afterWorld']['game'])

    def test_missing_selected_restart_receipt_identifies_the_restart_step(self):
        self.receipt_path(5).unlink()
        proof = self.verify_restart()
        self.assert_receipt_issue(proof, 'missing', 'restart', 5, 'restart_game-fixture-b', 'platform',
                                  action='restart_game', count=0)

    def test_vr_restart_binds_replacement_task_endpoint(self):
        directory = self.directory / 'vr'
        directory.mkdir()
        create_restart_archive(directory, 'vr')
        proof = save_archive.verify(directory, 'steps', 5, 6)
        self.assertEqual(proof.get('status'), 'verified', proof)
        self.assertEqual(proof['edition'], 'vr')
        self.assertNotEqual(proof['load']['beforeWorld']['port'], proof['load']['afterWorld']['port'])

    def test_version_receipt_after_reservation_must_match_the_archived_launch_and_new_process(self):
        from skyrim_autotest import restart_archive

        game = dict(pid=124, birth=123400, path='D:/Games/SkyrimVR.exe')
        image = dict(sha256='1' * 64, size=12345)
        state = dict(configuration=dict(game_edition='vr', game='D:/Games', bridge_environment='mo2-environment/1'),
                     launchNotice=dict(target=dict(edition='vr', game=game['path'], gameVersion='1.4.15.0')),
                     environmentLease=dict(game=image, gameVersion='1.4.15'))
        planned = dict(preparedGameVersion='1.4.15', queuedGameVersion='1.4.15.0', image=image)
        observed = dict(planned, pid=game['pid'], birth=game['birth'], fileVersion='1.4.15.0')
        dispatch = dict(prelaunchGameVersion=planned)
        startup = dict(gameVersionProof=observed)
        verify = restart_archive._game_version
        with patch('skyrim_autotest.launch_target.game_version', side_effect=AssertionError('read live files')):
            verify(state, dispatch, startup, game)
            verify({}, {}, {}, game)  # Older archives lack all three parts of this proof.
            for field, value in [('pid', 123), ('birth', 123401), ('fileVersion', '1.4.14.0'),
                                 ('image', dict(image, size=1)), ('queuedGameVersion', '1.4.14')]:
                with self.subTest(field=field), self.assertRaises(ValueError):
                    verify(state, dispatch, dict(gameVersionProof={**observed, field:value}), game)
            for before, after in [({}, startup), (dispatch, {}), ({}, {}),
                                  (dict(prelaunchGameVersion=dict(planned, image=dict(image, sha256='2' * 64))), startup)]:
                with self.assertRaises(ValueError):
                    verify(state, before, after, game)

    def test_lost_restart_reservation_cannot_be_reconstructed_from_later_state(self):
        self.mutate_journal(lambda rows: rows.__setitem__(
            slice(None), [row for row in rows if row['kind'] != 'owned-game-restart-dispatch-reserved']))
        proof = self.verify_restart()
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('restart reservation', proof['reason'])

    def test_restart_requires_original_predispatch_target_check(self):
        self.mutate_journal(lambda rows: rows.__setitem__(
            slice(None), [row for row in rows if row['kind'] != 'skse-predispatch-bridge-verified']))
        proof = self.verify_restart()
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('predispatch Bridge target check', proof['reason'])

    def test_restart_recovers_original_vfs_check_without_exposing_paths(self):
        vfs = self.add_original_vfs_check()
        proof = self.verify_restart()
        self.assertEqual(proof['status'], 'verified', proof)
        restart = proof['load']['restart']
        vfs_line = next(line for line, row in enumerate(self.journal.read_text(encoding='utf-8').splitlines(), 1)
                        if json.loads(row)['kind'] == 'skse-predispatch-vfs-verified')
        self.assertEqual(restart['prelaunchVfs'], {'line': vfs_line, 'planSha256': vfs['planSha256'], 'fileCount': 1})
        self.assertNotIn('privatevfsbacking', json.dumps(restart).lower())

    def test_restart_rejects_missing_duplicate_or_late_vfs_journal_check(self):
        self.add_original_vfs_check()
        original = self.journal.read_bytes()

        def relocate(rows, mode):
            position = next(i for i, row in enumerate(rows) if row['kind'] == 'skse-predispatch-vfs-verified')
            event = rows.pop(position)
            if mode == 'duplicate':
                rows[position:position] = [event, event]
            elif mode == 'late':
                position = next(i for i, row in enumerate(rows) if row['kind'] == 'owned-game-restart-launch')
                rows.insert(position + 1, event)

        for mode in ('missing', 'duplicate', 'late'):
            with self.subTest(mode=mode):
                self.journal.write_bytes(original)
                self.mutate_journal(lambda rows: relocate(rows, mode))
                proof = self.verify_restart()
                self.assertEqual(proof['status'], 'unverified', proof)
                self.assertIn('predispatch Bridge VFS winner check', proof['reason'])

    def test_restart_revalidates_matching_state_and_journal_against_the_vfs_contract(self):
        vfs = self.add_original_vfs_check()
        path = self.directory / 'state.json'
        state = json.loads(path.read_bytes())
        vfs['observation']['files'][0]['real'] = r'D:\PrivateVfsCompetingWinner\ReplayOnly.dll'
        state['gameRestartHistory'][0]['skseDispatch']['prelaunchVfs'] = vfs
        runner.atomic_json(path, state)
        self.mutate_journal(lambda rows: next(row for row in rows
                            if row['kind'] == 'skse-predispatch-vfs-verified').update(vfs))

        proof = self.verify_restart()
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('differs from its frozen launch plan', proof['reason'])
        self.assertNotIn('PrivateVfsCompetingWinner', proof['reason'])

    def test_replacement_stream_cannot_skip_earlier_world_events(self):
        def replace(rows):
            original = next(row for row in rows
                            if row.get('saveAction', {}).get('operation') == 'restart-baseline')
            original['envelope']['events'][0]['data']['event'] = 'preLoadGame'
        self.mutate_journal(replace)
        proof = self.verify_restart()
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('changed worlds', proof['reason'])

    def test_se_default_mapping_requires_original_probe_bytes(self):
        path, = (self.directory / 'test-profile' / 'saves').glob('Autotest_Map_*.ess')
        path.write_bytes(b'B' * path.stat().st_size)
        proof = self.verify_restart()
        self.assertEqual(proof['status'], 'unverified', proof)
        self.assertIn('mapping fixture does not match', proof['reason'])
