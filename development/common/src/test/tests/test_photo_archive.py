"""Run real photography and scenario code against a fully synthetic SE engine."""
from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
from io import StringIO
from itertools import count
import json
from pathlib import Path
import shutil
import time
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

from skyrim_autotest import photography_region, qualification_modules, runner, scenarios, se_photography
from test_photography import PLAYER, Backend as PhotographyModel, png
from test_photography_pose import SESSION, fixture_response
from test_save_archive import CELL, RUN, SCENE
from test_se_photography import CAPTURE_DESCRIPTOR, policy_fixture


GAME = {'pid': 73, 'birth': 990000, 'path': 'C:/Synthetic/SkyrimSE.exe'}
GROUP = 'pair'
WIDTH, HEIGHT = 640, 480
PHOTO_IDS = ('baseline', 'variant')
BONES = {'Calf': (37, .3), 'Foot': (13, .7)}
STRICT_DESCRIPTOR = {'name': 'capture', 'inputSchema': {'type': 'object', 'properties': {
    'requireProviderEvent': {'type': 'boolean'}}}}


def _step(request, *, name, assertion):
    return {'name': name, 'tool': 'platform',
            'args': {'operation': 'object.perform', 'request': request},
            'assert': [{'path': assertion, 'equals': True}]}


def _scenario(regional):
    framing = {'targetRegion': 'full-body', 'azimuthDegrees': 0, 'azimuthBasis': 'actor-front-clockwise',
               'elevationDegrees': 0, 'rollDegrees': 0, 'comparisonGroup': GROUP,
               'framingPolicy': 'fixed-camera-per-comparison-group', 'includeWholeTarget': True,
               'marginFraction': .15, 'background': 'existing-cell', 'hud': 'hidden'}
    if regional:
        framing.update(targetRegion='bone-segment', region={
            'bones': list(BONES), 'paddingGameUnits': 3.5, 'distanceGameUnits': 60,
            'imageWidthPixels': WIDTH, 'imageHeightPixels': HEIGHT,
            'minimumAnchorSpanPixels': 160, 'maximumAnchorDriftPixels': .6})
    steps = []
    for photo_id in PHOTO_IDS:
        steps.append(_step({'action': 'frame_fixture_actor', 'actor': PLAYER, 'framing': framing},
                           name='frame-' + photo_id, assertion='camera.framing.completed'))
        steps.append(_step({'action': 'capture_fixture_photo', 'actor': PLAYER, 'photoId': photo_id,
                            'format': 'png', 'minimumWidthPixels': WIDTH, 'minimumHeightPixels': HEIGHT,
                            'configuration': {'morphKey': 'Synthetic.Morphs', 'morphs': ['Ear']},
                            'requireActualMetadata': True, 'settleSeconds': 0,
                            'qualityPolicy': 'original-render-no-upscale'},
                           name='capture-' + photo_id, assertion='photo.saved'))
    steps.append(_step({'action': 'restore_fixture_photography_state', 'scope': 'owned-disposable-profile',
                        'restore': ['camera', 'hud'], 'leavePhysicsEnabled': True},
                       name='restore-camera', assertion='camera.restored'))
    return {'schemaVersion': 1, 'cell': CELL['editorId'], 'steps': steps}


class Model:
    def __init__(self, root, policy, regional):
        self.policy = policy
        self.regional = regional
        self.camera_export = se_photography.export(policy['readbackSha256'], regional=regional)
        model = PhotographyModel(root)
        self.projection = model.n
        self.projection['actor']['reference'] = PLAYER['reference']
        self.projection['camera']['eyeFrustums'] = []
        self.camera = dict(model.camera, freeCamBackend='engine', freeCam=False, freeCamOwned=False,
                           orbit={'on': False}, pov='third', stateId=13)
        self.pose_sample = count(1)
        self.camera_sample = count(1)
        self.render_frame = count(402)
        self.events = [
            {'seq': 1, 'topic': 'scene.cellLoaded', 'data': {'cell': CELL['editorId']}},
            {'seq': 2, 'topic': 'world_observer.lifecycle',
             'data': {'schemaVersion': 1, 'sessionId': SESSION, 'loading': False,
                      'loadGeneration': 6, 'producerMonotonicNs': 1000}},
        ]

    def call(self, port, route, args=None, **_):
        if route == 'api/health':
            return {'pid': GAME['pid']}
        if route.startswith('api/events?since='):
            return {'events': self.events[int(route.rsplit('=', 1)[1]):], 'headSeq': len(self.events)}
        if route == 'api/tools':
            return {'tools': [STRICT_DESCRIPTOR]}
        if route == 'api/tool/inspect':
            return self.inspect(args)
        if route == 'api/tool/camera':
            if args['action'] == 'get':
                return deepcopy(self.camera)
            if args['action'] == 'freecam':
                self.camera.update(freeCam=args['on'], freeCamOwned=args['on'], stateId=3 if args['on'] else 13)
            elif args['action'] == 'drive':
                for key in ('x', 'y', 'z', 'pitch', 'yaw'):
                    self.camera['cam' + key.title()] = args[key]
                self.projection['camera']['world']['translation'] = [args[key] for key in ('x', 'y', 'z')]
            else:
                raise AssertionError(args)
            return {'queued': False}
        if route == 'api/tool/papyrus':
            return {'returned': {'GetSex': 0, 'GetRace': {'formId': '0x000CDD84'}, 'GetWeight': 50.,
                                 'GetActorValue': 0., 'IsInCombat': False, 'GetBodyMorph': .25}[args['function']]}
        if route == 'api/tool/capture':
            if args == {'kind': 'extensions'}:
                return {'extensions': [{'kind': 'synthetic', 'descriptor': CAPTURE_DESCRIPTOR}]}
            return self.capture(args)
        raise AssertionError((port, route, args))

    def inspect(self, args):
        kind = args['kind']
        if kind == 'extensions':
            return {'extensions': [{'kind': export['provider'], 'descriptor': {
                'readOnly': True, 'inputSchema': export['inputSchema']}}
                for export in (self.camera_export, self.policy['observer'])]}
        if kind == 'scene':
            return deepcopy(SCENE)
        if kind == 'lights':
            return {'scope': 'scene', 'truncated': False, 'coverage': {'truncated': False},
                    'count': 1, 'lights': [{'name': 'Fixture lamp', 'path': 'Root/Lamp',
                    'type': 'point', 'position': [12., 24., 36.], 'diffuse': [1., .5, .25],
                    'radius': 90., 'fade': 1., 'fadeAmount': .75}]}
        if kind == 'world_observer':
            return self.observer(args)
        if kind == self.camera_export['provider']:
            return self.camera_snapshot(args)
        raise AssertionError(args)

    def observer(self, args):
        if args.get('action') == 'capabilities':
            return {'schemaVersion': 1, 'observerVersion': 'fixture', 'ok': True, 'readOnly': True,
                    'sessionId': SESSION, 'phase': 'skse_main_thread_task',
                    'domains': {'references': True, 'nodes': True}}
        sample = next(self.pose_sample)
        raw = fixture_response(sample, 1100 + sample)
        raw['observerVersion'] = 'fixture'
        row, = raw['refs']
        identity = dict(row['identity'], form=PLAYER['reference'], runtimeHandle=42)
        row.update(identity=identity, baseForm=PLAYER['base'], cellForm=CELL['formId'])
        node = raw['nodes'][0]
        raw['nodes'] = []
        for query in args.get('nodes', []):
            name = query['name']
            row = deepcopy(node)
            row.update(name=name, form=PLAYER['reference'], identity=identity)
            if name in BONES:
                row['world']['translation'] = [0., 0., float(BONES[name][0])]
            raw['nodes'].append(row)
        return raw

    def camera_snapshot(self, args):
        sample = {'schemaVersion': 2, 'contract': 'owned-snapshot-v2',
                  'provider': self.camera_export['provider'], 'providerVersion': self.camera_export['providerVersion'],
                  'lifecycleEpoch': 1, 'readOnly': True, 'ok': True,
                  'process': {'pid': GAME['pid'], 'createdFileTime100ns': GAME['birth'], 'identityAvailable': True}}
        if args['action'] == 'capabilities':
            if self.regional:
                sample['regionProjection'] = photography_region.CAPABILITY
            return dict(sample, actions=['snapshot'])
        sequence = next(self.camera_sample)
        sample.update(deepcopy(self.projection), available=True, protocol='photography-readback/2', edition='se',
                      runtimeVersion='1.7.104.0', projectionSource='primary-flat-ni-camera-world-to-cam',
                      atomicRenderSnapshot=False, sample={'lifecycleEpoch': 1, 'sequence': sequence,
                      'producerMonotonicNs': sequence, 'clock': 'steady', 'phase': 'skse_main_thread_task',
                      'requestNonce': args['requestNonce']})
        if 'region' in args:
            points = [{'name': name, 'position': [0., 0., float(height)],
                       'projected': {'projected': True, 'uvDepth': [.5, uv, 1.]}}
                      for name, (height, uv) in BONES.items()]
            sample['regionProjection'] = {'bones': points, 'paddingGameUnits': args['region']['paddingGameUnits'],
                'corners': [{'projected': True, 'uvDepth': [.4, .25, 1.]} for _ in range(8)]}
            sample['camera']['projectedBoundCorners'][0]['projected'] = False
        return sample

    def capture(self, args):
        photo_id, frame = args['checkpointId'], next(self.render_frame)
        path = Path(args['outDir']) / 'photography' / 'original' / (photo_id + '.png')
        path.parent.mkdir(parents=True, exist_ok=True)
        data = png(WIDTH, HEIGHT)
        path.write_bytes(data)
        receipt = {'ok': True, 'provider': 'synthetic', 'uiExcluded': True, 'inconclusive': False,
                   'degraded': [], 'sceneMismatch': False, 'path': str(path), 'kind': 'screenshot',
                   'checkpointId': photo_id, 'requestId': f"{photo_id}#{args['runId']}#0", 'bytes': len(data),
                   'runId': args['runId'], 'readyBy': 'event', 'cellFormID': int(CELL['formId'], 16),
                   'width': WIDTH, 'height': HEIGHT}
        ready = {'ok': True, 'requestId': receipt['requestId'], 'uiExcluded': True,
                 'width': WIDTH, 'height': HEIGHT, 'renderFrame': frame}
        for topic, payload in (('capture.ready', ready), ('capture.saved', receipt)):
            self.events.append({'seq': len(self.events) + 1, 'topic': topic, 'data': deepcopy(payload)})
        return receipt


def create_archive(root, *, regional=False):
    """Produce source, receipts, raw tool responses and PNGs with the modeled transport."""
    root.mkdir(parents=True, exist_ok=True)
    scenario = _scenario(regional)
    runner.atomic_json(root / 'scenario.json', scenario)
    policy = policy_fixture()
    if regional:
        policy['pose']['bones'] = list(BONES)
        policy['regionProjection'] = photography_region.CAPABILITY
    model = Model(root, policy, regional)
    configuration = {'game_edition': 'se', 'photography': {
        'captureProvider': 'synthetic', 'distanceGameUnits': 1000, 'maximumPhotos': 4, 'seReadback': policy}}
    state = {'id': RUN, 'game': GAME, 'port': 12222, 'gameEdition': 'se', 'configuration': configuration,
             'testProfile': str(root / ('Autotest-' + RUN)), 'testProfileName': 'Autotest-' + RUN,
             'preflight': {'profile': 'Original'}, 'gameplayBootstrap': {'completed': True},
             'ownedWorldGeneration': 1, 'scenario': scenario, 'scenarioHash': runner.sha(root / 'scenario.json'),
             'checks': [], 'syntheticFixture': True}
    state['initialWorldTransition'] = {'mode': 'cell', 'completed': True, 'beforeGame': GAME, 'afterGame': GAME,
        'worldGeneration': 1, 'cursorBefore': 0, 'cursor': len(model.events), 'events': list(model.events),
        'scene': SCENE, 'menus': {'messageBoxOpen': False, 'openMenus': [], 'menuStates': []}}

    def synthetic_module(backend, game, pin):
        return {'path': 'C:/Synthetic/Data/SKSE/Plugins/' + pin['basename'], 'sha256': pin['sha256'],
                'fileIdentity': {'device': '1', 'inode': '2', 'size': '3', 'mtimeNs': '4'},
                'basis': qualification_modules._LEGACY_BASIS}

    with patch.object(runner, 'configure'):
        session = runner.Session(root, state)
    session.log('initial-world-completed', transition=state['initialWorldTransition'])
    with (patch.object(runner.transport, 'request', side_effect=model.call),
          patch.object(runner.native, 'alive', return_value=True),
          patch('skyrim_autotest.inspect_extension._module', side_effect=synthetic_module),
          patch('skyrim_autotest.platform.Backend.pause')):
        se_photography.qualify(session, policy, 'synthetic', time.monotonic() + 20)
        scenarios.execute(session, scenario)

    directory = root / 'executor-source'
    directory.mkdir()
    catalogue = {}
    for name in ('runner.py', 'se_motion.py', 'scenario_evidence.py', 'photography.py',
                 'se_photography.py', 'capture_events.py', 'photography_pose.py'):
        source = Path(runner.__file__).with_name(name)
        shutil.copyfile(source, directory / name)
        catalogue[name] = runner.sha(source)
    state.update(done=True, executorHashes=catalogue)
    session.save()
    runner.atomic_json(root / 'result.json', {'id': RUN, 'result': 'failed', 'restored': True})
    return root


@contextmanager
def _replace_bytes(path, data):
    before = path.read_bytes()
    try:
        path.write_bytes(data)
        yield
    finally:
        path.write_bytes(before)


class PhotoArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workspace = TemporaryDirectory()
        cls.addClassCleanup(workspace.cleanup)
        cls.archive = create_archive(Path(workspace.name), regional=True)

    def verify_group(self, group=GROUP):
        from skyrim_autotest import photo_archive
        return photo_archive.verify(self.archive, group=group, section='steps')

    def verify_with_journal(self, transform):
        journal = self.archive / 'steps.jsonl'
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        original = deepcopy(rows)
        changed = ''.join(json.dumps(row, ensure_ascii=True) + '\n' for row in transform(rows))
        self.assertNotEqual(original, [json.loads(line) for line in changed.splitlines()])
        with _replace_bytes(journal, changed.encode('utf-8')):
            return self.verify_group()

    def test_actual_scenario_retains_two_qualified_originals_despite_later_failure(self):
        from skyrim_autotest.cli import main

        output = StringIO()
        with redirect_stdout(output):
            status = main(['verify-photo', '--run-directory', str(self.archive), '--group', GROUP])
        result = json.loads(output.getvalue())
        self.assertEqual(status, 0, result)
        self.assertEqual(result['status'], 'verified', result)
        self.assertTrue(result['pairedComparison'])
        self.assertFalse(result['renderedContentVerified'])
        self.assertEqual(result['terminalRunResult'], 'failed')
        self.assertEqual([proof['photoId'] for proof in result['photographs']], list(PHOTO_IDS))
        self.assertEqual([proof['renderer']['renderFrame'] for proof in result['photographs']], [402, 403])

    def test_moved_archive_uses_its_own_originals(self):
        from skyrim_autotest import photo_archive

        with TemporaryDirectory() as temp:
            moved = Path(temp) / 'archive'
            shutil.copytree(self.archive, moved)
            old_raster = self.archive / 'photography-artifacts' / 'photography' / 'original' / 'baseline.png'
            with _replace_bytes(old_raster, b'old path has changed'):
                result = photo_archive.verify(moved, group=GROUP)
        self.assertEqual(result['status'], 'verified', result)

    def test_missing_comparison_group_is_not_verified(self):
        result = self.verify_group('other-group')
        self.assertEqual(result['status'], 'unverified', result)

    def test_modified_original_raster_is_not_verified(self):
        path = self.archive / 'photography-artifacts' / 'photography' / 'original' / 'baseline.png'
        with _replace_bytes(path, png(WIDTH, HEIGHT + 1)):
            result = self.verify_group()
        self.assertEqual(result['status'], 'unverified', result)

    def test_system_summary_cannot_replace_source_capture_window(self):
        def transform(rows):
            for row in rows:
                if row.get('kind') == 'owned-save-lifecycle-envelope':
                    for event in row['envelope']['events']:
                        if event.get('topic') == 'capture.ready' and event['data']['requestId'].startswith('baseline#'):
                            event['topic'] = 'capture.unrelated'
            return rows

        result = self.verify_with_journal(transform)
        self.assertEqual(result['status'], 'unverified', result)

    def test_extra_native_capture_dispatch_fails_uniqueness(self):
        def transform(rows):
            index, = [index for index, row in enumerate(rows) if row.get('kind') == 'tool'
                      and row.get('tool') == 'capture' and row.get('args', {}).get('checkpointId') == 'baseline']
            return rows[:index] + [rows[index]] + rows[index:]

        result = self.verify_with_journal(transform)
        self.assertEqual(result['status'], 'unverified', result)

    def test_camera_ack_cannot_replace_matching_raw_coordinates(self):
        def transform(rows):
            gets = [row for row in rows if row.get('kind') == 'tool' and row.get('tool') == 'camera'
                    and row.get('args', {}).get('action') == 'get'
                    and row.get('scenarioStep', {}).get('index') == 0]
            gets[-1]['result']['camX'] += 2
            return rows

        result = self.verify_with_journal(transform)
        self.assertEqual(result['status'], 'unverified', result)

    def test_pose_summary_cannot_replace_original_skeleton_row(self):
        def transform(rows):
            sampled = [row for row in rows if row.get('kind') == 'tool' and row.get('tool') == 'inspect'
                       and row.get('args', {}).get('kind') == 'world_observer' and row['args'].get('nodes')
                       and row.get('scenarioStep', {}).get('index') == 1]
            sampled[0]['result']['nodes'][0]['world']['translation'][2] += 20
            return rows

        result = self.verify_with_journal(transform)
        self.assertEqual(result['status'], 'unverified', result.get('reason'))
        self.assertIn('original World Observer snapshot', result['reason'])

    def test_lighting_summary_cannot_override_original_light_sample(self):
        def transform(rows, change):
            sampled = [row for row in rows if row.get('kind') == 'tool' and row.get('tool') == 'inspect'
                       and row.get('args', {}).get('kind') == 'lights'
                       and row.get('scenarioStep', {}).get('index') == 1]
            raw = sampled[0]['result']
            if change == 'truncated':
                raw['truncated'] = True
            else:
                raw['lights'][0]['position'][2] += 20
            return rows

        for change, reason in (('truncated', 'Complete sampled scene light configuration unavailable'),
                               ('different position', 'Saved scene lights differ from their original observation')):
            with self.subTest(change=change):
                result = self.verify_with_journal(lambda rows: transform(rows, change))
                self.assertEqual(result['status'], 'unverified', result.get('reason'))
                self.assertIn(reason, result['reason'])

    def test_admission_summary_cannot_override_original_extension_registry(self):
        def transform(rows):
            registry, = [row for row in rows if row.get('kind') == 'tool' and row.get('tool') == 'inspect'
                         and row.get('args') == {'kind': 'extensions'} and 'scenarioStep' not in row]
            observer, = [row for row in registry['result']['extensions'] if row['kind'] == 'world_observer']
            observer['descriptor']['readOnly'] = False
            return rows

        result = self.verify_with_journal(transform)
        self.assertEqual(result['status'], 'unverified', result.get('reason'))
        self.assertIn('Inspect provider registration is missing, ambiguous or has a different schema', result['reason'])

    def test_modified_original_metadata_is_not_verified(self):
        path = self.archive / 'photo-baseline.json'
        altered = json.loads(path.read_bytes())
        altered['rendererEvidence']['renderFrame'] += 1
        with _replace_bytes(path, json.dumps(altered).encode('utf-8')):
            result = self.verify_group()
        self.assertEqual(result['status'], 'unverified', result)


if __name__ == '__main__':
    unittest.main()
