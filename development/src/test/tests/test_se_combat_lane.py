"""Owned SE lane preparation and its archived evidence under an offline transport."""

import copy
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import actor_domain, fixture_anchor, qualification_run, se_camera, se_combat_lane as lane, se_gameplay, se_look
from skyrim_autotest import inspect_extension, qualification_modules
from skyrim_autotest.restart_budget import digest, step_identity


GAME = {'pid': 314, 'birth': 159265, 'path': r'C:\Synthetic\SkyrimSE.exe'}
WORLD = {'runId': '20261204-000000-010203', 'game': GAME, 'port': 8920, 'worldGeneration': 1}
MARKER = '0x0402A1B9'
TARGET = '0xFF000900'
PIN = 'a' * 64
PLAYER = se_gameplay.PLAYER
ACTOR = {'sessionId': 'test', 'runtimeHandle': 1048576, 'loadGeneration': 1}
MARK = dict(ACTOR, runtimeHandle=1100941)
SCENE = {'cell': {'formId': fixture_anchor.CELL, 'editorId': 'QASmoke'}, 'playerLoaded': True}
MENU = {'menuObservationContract': 'official-menu-blockedBy', 'messageBoxOpen': False, 'openMenus': ['HUD Menu']}
NEUTRAL = {'contract': se_gameplay.INPUT_CONTRACT, 'ready': True, 'held': []}
DAGGER = {'formId': lane.DAGGER, 'formType': 'WEAP'}
EXPORTED = se_camera.export(PIN)
ADMISSION = {'module': {'sha256': PIN}, 'session': '314:159265', 'epoch': 1,
             'inputSchemaSha256': digest(EXPORTED['inputSchema']), 'capabilities': se_camera.CAPABILITIES}
DECLARE = {'name': lane.ACTION, 'tool': 'platform', 'args': {'operation': 'object.perform',
           'request': {'domain': 'se-gameplay', 'action': lane.ACTION}}}
MOVEMENT = {'world': WORLD, 'status': 'completed', 'control': 'Forward', 'keyboardNeutral': True,
            'movement': {'distanceGameUnits': 410.0},
            'settled': [{'cell': fixture_anchor.CELL, 'player': PLAYER, 'moving': False, 'handle': ACTOR['runtimeHandle']}] * 2}


def anchor_reply(ref):
    player = ref == PLAYER
    identity = ACTOR if player else MARK
    return {'ok': True, 'phase': 'skse_main_thread_task', 'space': 'world', 'units': 'skyrim_engine_units',
            'sessionId': identity['sessionId'], 'loadGeneration': 1,
            'refs': [{'status': 'available', 'baseForm': '0x00000007' if player else '0x0000003B',
                      'cellForm': fixture_anchor.CELL, 'loaded3D': player, 'deleted': False, 'disabled': False,
                      'position': lane.POSITION if player else fixture_anchor.TARGET_POSITION,
                      'identity': {'form': ref, 'runtimeHandle': identity['runtimeHandle'], 'loadGeneration': 1,
                                   **({} if player else {'sourcePlugin': 'Dragonborn.esm', 'localFormId': '0x0002A1B9'})}}]}


def raw_camera():
    return {'schemaVersion': 2, 'contract': 'owned-snapshot-v2', 'provider': se_camera.PROVIDER,
            'providerVersion': '1.0.0', 'readOnly': True, 'ok': True, 'available': True, 'lifecycleEpoch': 1,
            'actions': ['snapshot', 'capabilities'],
            'process': {'identityAvailable': True, 'pid': GAME['pid'], 'createdFileTime100ns': GAME['birth']},
            **se_camera.CAPABILITIES}


def camera_sample(sequence, *, z=0.):
    nonce = f'{sequence:032x}'
    raw = {**raw_camera(), 'player': {'formId': PLAYER, 'baseFormId': '0x00000007',
           'cellFormId': fixture_anchor.CELL, 'runtimeHandle': ACTOR['runtimeHandle'], 'position': lane.POSITION},
           'camera': {'pov': 'first', 'stateId': 0, 'origin': [-2545.295, 1536.007, 7096.933],
                      'forward': [1., 0., z], 'up': [-z, 0., 1.], 'right': [0., -1., 0.]},
           'sample': {'phase': 'skse_main_thread_task', 'requestNonce': nonce, 'lifecycleEpoch': 1,
                      'sequence': sequence, 'clock': 'steady_clock', 'producerMonotonicNs': sequence * 250_000_000}}
    cursor = inspect_extension.snapshot_cursor(EXPORTED, {}, raw, GAME, 1, ADMISSION, nonce)
    sample = {**se_camera.projected_view(raw, int(fixture_anchor.CELL, 16)), 'projectionSample': {'requestNonce': nonce, **cursor}}
    return raw, sample


class LaneTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.standard = qualification_run.packaged_scenario('se', timed=True, standard_se=True)
        self.identity = step_identity('steps', 13, DECLARE)
        self.state = self.backend.s.state = {
            'id': WORLD['runId'], 'game': GAME, 'port': WORLD['port'], 'ownedWorldGeneration': 1,
            'scenario': self.standard, 'configuration': {'se_look': {'cameraObserverSha256': PIN}},
            'activeSemanticCommandId': 'scenario-' + digest(self.identity),
            'fixtureAnchor': {'recipe': fixture_anchor.RECIPE, 'status': 'prepared', **WORLD,
                              'playerIncarnation': ACTOR, 'target': {**fixture_anchor.TARGET, 'reference': MARKER,
                                                                   'incarnation': MARK}},
            'seMotionAttempts': {lane.MOVE_ACTION: copy.deepcopy(MOVEMENT)},
        }
        self.backend.resolve_full_plugin_form.return_value = {'runtimeId': MARKER}
        self.observer = Mock(admission=ADMISSION)
        self.observer.read.side_effect = [camera_sample(1)[1], camera_sample(2)[1]]
        self.native = self.enterContext(patch('skyrim_autotest.interactive_bindings._native_call'))
        self.enterContext(patch.object(lane, 'owned_world', return_value=WORLD))
        self.enterContext(patch.object(se_camera, 'Observer', return_value=self.observer))
        self.enterContext(patch.object(fixture_anchor, '_qualify'))
        self.enterContext(patch.object(se_gameplay, '_player', return_value={'equipped': {'right': DAGGER}}))
        self.enterContext(patch.object(se_gameplay, '_drawn', return_value=(True, None)))
        self.enterContext(patch.object(se_gameplay, '_ready', return_value=(SCENE, False)))
        self.enterContext(patch.object(se_gameplay, '_require_neutral_keyboard'))
        self.enterContext(patch.object(actor_domain, 'anchor',
                                     side_effect=lambda b, ref: actor_domain.anchor_result(anchor_reply(ref), ref)))

    def test_scope_and_single_durable_native_mutations_before_level_proof(self):
        steps_seen = []

        def dispatch(backend, method, args, target):
            steps_seen.append((method['function'], args, target,
                               copy.deepcopy(self.state['seCombatLane']['steps'])))

        self.native.side_effect = dispatch
        receipt = lane.prepare(self.backend)['lane']
        self.assertTrue(receipt['prepared'])
        self.assertEqual(steps_seen, [
            ('MoveTo', [{'form': MARKER}, *lane.OFFSET, False], PLAYER, {'MoveTo': 'intent'}),
            ('SetAngle', lane.ANGLE, PLAYER, {'MoveTo': 'returned', 'SetAngle': 'intent'}),
        ])
        with self.assertRaisesRegex(ValueError, 'no replay'):
            lane.prepare(self.backend)
        self.assertEqual(2, self.native.call_count)

    def test_lost_mutation_and_dirty_movement_cannot_authorize_the_lane(self):
        movement = self.state['seMotionAttempts'][lane.MOVE_ACTION]
        movement['keyboardNeutral'] = False
        with self.assertRaisesRegex(ValueError, 'neutral release'):
            lane.prepare(self.backend)
        self.native.assert_not_called()
        movement['keyboardNeutral'] = True
        self.native.side_effect = TimeoutError('lost acknowledgement')
        with self.assertRaisesRegex(TimeoutError, 'lost acknowledgement'):
            lane.prepare(self.backend)
        self.assertFalse(self.state['seCombatLane']['prepared'])
        self.assertEqual({'MoveTo': 'intent'}, self.state['seCombatLane']['steps'])
        with self.assertRaisesRegex(ValueError, 'no replay'):
            lane.prepare(self.backend)
        self.native.assert_called_once()

    def test_tilted_projection_never_becomes_prepared(self):
        self.observer.read.side_effect = [camera_sample(1)[1], camera_sample(2, z=.06)[1]]
        with self.assertRaisesRegex(ValueError, 'did not settle'):
            lane.prepare(self.backend)
        self.assertFalse(self.state['seCombatLane']['prepared'])

    def make_archive(self):
        result = lane.prepare(self.backend)
        rows = []

        def add(value):
            rows.append((len(rows) + 101, value))

        def tool(name, args, reply):
            add({'kind': 'tool', 'tool': name, 'args': args, 'result': reply, 'port': WORLD['port']})

        tool('inspect', {'kind': 'extensions'}, {'extensions': [{'kind': se_camera.PROVIDER,
                'descriptor': {'readOnly': True, 'inputSchema': EXPORTED['inputSchema']}}]})
        tool('inspect', {'kind': se_camera.PROVIDER, 'action': 'capabilities'}, raw_camera())
        for function, args, returned_type, value in (
                ('GetModByName', ['Dragonborn.esm'], 'int', 4),
                ('GetModName', [4], 'string', 'Dragonborn.esm'),
                ('GetFormFromFile', [int('02A1B9', 16), 'Dragonborn.esm'], 'form', {'formId': MARKER})):
            tool('papyrus', {'action': 'call', 'script': 'Game', 'function': function, 'args': args},
                 {'called': True, 'returnedType': returned_type, 'returned': value})
        tool('inspect', {'kind': 'player'}, {'playerLoaded': True, 'hands': {'weaponState': 'drawn'},
                                             'equipped': {'right': DAGGER}})
        for method, values in (('MoveTo', [{'form': MARKER}, *lane.OFFSET, False]), ('SetAngle', lane.ANGLE)):
            for ref in (PLAYER, MARKER):
                tool('inspect', {'kind': 'world_observer', 'refs': [ref]}, anchor_reply(ref))
            tool('inspect', {'kind': 'scene'}, SCENE)
            tool('menu', {'action': 'list'}, MENU)
            tool('input', {'action': 'status'}, NEUTRAL)
            add({'kind': 'se-combat-lane-intent', 'method': method, 'world': WORLD, 'selfForm': PLAYER, 'arguments': values})
            tool('papyrus', {'action': 'call', 'script': 'ObjectReference', 'function': method, 'args': values, 'self': {'form': PLAYER}},
                 {'called': True, 'returnedType': 'none', 'returned': None})
        for index in (1, 2):
            raw, _ = camera_sample(index)
            tool('inspect', {'kind': se_camera.PROVIDER, 'action': 'snapshot', 'timeoutMs': 500,
                             'requestNonce': raw['sample']['requestNonce']}, raw)
        return ({'proof': {'requestAttempts': 1, 'step': self.identity, 'journal': {'returnedLine': 999}},
                 'raw': result, 'lookRows': copy.deepcopy(rows)},
                {'raw': MOVEMENT, 'proof': {'journal': {'returnedLine': 100}}})

    def test_archive_requires_original_projection_and_scope(self):
        slot, movement = self.make_archive()
        with patch.object(qualification_modules, 'require_image') as admission:
            proof = lane.verify(slot, self.state, WORLD, movement)
            self.assertLess(proof['moveLine'], proof['angleLine'])
            self.assertLess(proof['angleLine'], proof['projectionLines'][0])
            admission.assert_called_once_with(se_camera.MODULE.casefold(), PIN, ADMISSION['module'], mapped_only=True)
            forged = copy.deepcopy(slot)
            forged['lookRows'][-1][1]['port'] += 1
            with self.assertRaisesRegex(ValueError, 'different listener'):
                lane.verify(forged, self.state, WORLD, movement)
            copied = copy.deepcopy(slot)
            copied['lookRows'][-1][1]['result'] = copy.deepcopy(copied['lookRows'][-2][1]['result'])
            with self.assertRaisesRegex(ValueError, 'requestNonce'):
                lane.verify(copied, self.state, WORLD, movement)

    def test_level_target_reads_do_not_steer_to_the_centroid(self):
        result = lane.prepare(self.backend)['lane']
        camera = camera_sample(2)[0]['camera']
        hit = {'camera': camera, 'nonce': 'first', 'player': {'runtimeHandle': ACTOR['runtimeHandle'],
               'cellFormId': fixture_anchor.CELL},
               'target': {'formId': TARGET, 'cellFormId': fixture_anchor.CELL, 'runtimeHandle': 95,
                          'center': [-2465.295, 1536.007, 7035.840]},
               'crosshair': {'status': 'available', 'formId': TARGET, 'runtimeHandle': 95}}
        self.assertFalse(se_look._combat_centered(hit))
        self.assertTrue(lane.level_selection(hit, result))
        self.state['seGameplayFixtures'] = {lane.TARGET_TAG: {'kind': 'combat'}}
        raw_aim = Mock(world=WORLD)
        look = {'action': 'look-at-fixture', 'domain': 'se-gameplay', 'referenceTag': lane.TARGET_TAG,
                'actionId': 'cycle-aim-actor', 'maxPulses': 24, 'aimPolicy': lane.AIM_POLICY}
        with patch.object(se_look, 'Aim', return_value=raw_aim), patch.object(se_gameplay, '_entry', return_value={'reference': TARGET}):
            raw_aim.read.side_effect = [hit, dict(hit, nonce='second')]
            recorded = se_look.perform(self.backend, look)
            self.assertEqual(recorded['evidenceVersion'], lane.AIM_EVIDENCE_VERSION)
            self.assertEqual(recorded['pulses'], [])
            raw_aim.pulse.assert_not_called()
            raw_aim.read.side_effect = [dict(hit, camera=camera_sample(2, z=.05)[0]['camera'])]
            with self.assertRaisesRegex(ValueError, 'left the verified level east'):
                se_look.require_selection(self.backend, {'kind': 'combat'}, aim_policy=lane.AIM_POLICY)

    def test_validation_preserves_default_and_refuses_level_50_ms_or_false_hit(self):
        attack = {'action': 'attack', 'domain': 'se-gameplay', 'actorTag': lane.TARGET_TAG,
                  'durationSeconds': .05, 'nativeAim': True, 'requireEngineHit': True}
        self.assertTrue(se_gameplay.validate('input.perform', attack))
        self.assertTrue(se_gameplay.validate('input.perform', dict(attack, durationSeconds=.1, aimPolicy=lane.AIM_POLICY)))
        for patch_fields in ({'durationSeconds': .05}, {'requireEngineHit': False}, {'actorTag': 'other'}):
            with self.subTest(patch_fields=patch_fields), self.assertRaises(ValueError):
                se_gameplay.validate('input.perform', {**attack, 'durationSeconds': .1, 'aimPolicy': lane.AIM_POLICY, **patch_fields})
        for action in (lane.ACTION, 'prepare-shutdown-anchor'):
            request = {'action': action, 'domain': 'se-gameplay'}
            self.assertTrue(se_gameplay.validate('object.perform', request))
            with self.assertRaises(ValueError):
                se_gameplay.validate('input.perform', request)


if __name__ == '__main__':
    unittest.main()
