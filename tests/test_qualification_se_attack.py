"""Playback tests for the native evidence at an SE attack boundary."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from skyrim_autotest import engine_hit_witness as hits, qualification_se_look as verify, se_gameplay
from skyrim_autotest.restart_budget import digest


GAME = {'pid': 31, 'birth': 200000, 'path': r'D:\Synthetic\SkyrimSE.exe'}
WORLD = {'game': GAME, 'port': 19000, 'runId': 'offline-se-look', 'worldGeneration': 1}
TARGET, NPC, DAGGER = '0xFF000812', '0x00013475', '0x0001397E'
CAPTURE = 'a' * 32
MODULE = {'path': r'D:\Synthetic\DevBench.dll', 'sha256': 'b' * 64}
INPUT = {'device': 'keyboard', 'action': 'tap', 'key': 256, 'owner': 'autotest-offline-se-look', 'durationMs': 50}
ACTOR = {'sessionId': 'synthetic', 'loadGeneration': 1, 'runtimeHandle': 13}
PLAYER = {**ACTOR, 'runtimeHandle': 12}


def raw(tool, args, result):
    return {'kind': 'tool', 'tool': tool, 'args': args, 'result': result}


def selected(nonce):
    return {'player': {'formId': hits.PLAYER, 'runtimeHandle': PLAYER['runtimeHandle']},
            'target': {'formId': TARGET, 'runtimeHandle': ACTOR['runtimeHandle']},
            'crosshair': {'formId': TARGET, 'runtimeHandle': ACTOR['runtimeHandle'], 'status': 'available'},
            'nonce': nonce}


def selected_marker(sample):
    return {'kind': 'se-look-activation-target', **{key: sample[key] for key in ('target', 'crosshair', 'nonce')}}


class SEAttackArchiveTests(unittest.TestCase):
    def fixture(self):
        scope = {'section': 'steps', 'name': 'Attack', 'index': 15, 'argsSha256': 'a' * 64}
        command = 'scenario-' + digest(scope)
        first, final = selected('1' * 32), selected('2' * 32)
        binding = {'form': TARGET, 'handle': ACTOR['runtimeHandle']}
        envelope = {'contract': hits.CONTRACT, 'pid': GAME['pid'], 'processCreatedFileTime100ns': GAME['birth'],
                    'worldEpoch': 4, 'captureId': CAPTURE, 'player': {'form': hits.PLAYER, 'handle': PLAYER['runtimeHandle']},
                    'target': binding, 'armedQpc': 200, 'qpcFrequency': 1000, 'deadlineQpc': 5100}
        arm = {**envelope, 'action': 'arm'}
        event = {'causeForm': hits.PLAYER, 'targetForm': TARGET, 'sourceForm': DAGGER, 'projectileForm': '0x00000000',
                 'sequence': 1, 'qpcTicks': 350, 'flags': 0}
        finish = {**envelope, 'action': 'finish', 'closedQpc': 610, 'expired': False, 'lossCount': 0, 'records': [event]}
        matched = {**event, **dict.fromkeys(hits.FLAGS, False)}
        edge = {'accepted': True, 'owner': INPUT['owner'], 'generation': 2, 'pending': False, 'scancode': INPUT['key']}
        receipt = {'action': 'tap', 'contract': se_gameplay.INPUT_CONTRACT, 'scancode': INPUT['key'],
                   'down': edge, 'up': {**edge, 'released': True}}
        hit = {'captureId': CAPTURE, 'event': matched, 'pulseStartQpc': 310, 'closedQpc': 610, 'qpcFrequency': 1000,
               'worldEpoch': 4}
        record = {'captureId': CAPTURE, 'target': TARGET, 'expectedWeapon': DAGGER, 'world': WORLD, 'module': MODULE,
                  'status': 'verified', 'commandId': command, 'arm': arm, 'finish': finish, 'pulseStartQpc': 310,
                  'finishReturnedQpc': 620, 'event': matched, 'nativeTargetReadback': final, 'inputReceipt': receipt,
                  'targetIncarnation': ACTOR, 'playerIncarnation': PLAYER}

        def health(points):
            return raw('inspect', {'kind': 'refs', 'formId': TARGET}, {'refs': [{
                'formId': TARGET, 'base': {'formId': NPC}, 'actor': {'alive': True, 'loaded3D': True, 'health': points}
            }]})

        rows = [(1, health(1000)), (2, health(1000)), (4, selected_marker(first)),
                (5, raw('papyrus', {'action': 'call', 'script': 'Input', 'function': 'GetMappedKey',
                                    'args': ['Right Attack/Block', 0]}, {'called': True, 'returned': -1})),
                (6, raw('papyrus', {'action': 'call', 'script': 'Input', 'function': 'GetMappedKey',
                                    'args': ['Right Attack/Block', 1]}, {'called': True, 'returned': 256})),
                (7, raw('inspect', {'kind': 'player'}, {'playerLoaded': True, 'hands': {'weaponState': 'drawn'},
                                                     'equipped': {'right': {'formId': DAGGER, 'formType': 'WEAP'}}})),
                (8, raw('engine_hits', {'action': 'arm', 'captureId': CAPTURE, 'targetRef': TARGET, 'maximumMs': 5000}, arm)),
                (10, selected_marker(final)), (11, raw('input', INPUT, receipt)),
                (12, {'kind': 'se-gameplay-input', 'control': 'Right Attack/Block', 'request': INPUT,
                      'receipt': receipt, 'gameplayProven': False}),
                (13, raw('input', {'action': 'status'}, {'contract': se_gameplay.INPUT_CONTRACT, 'ready': True, 'held': []})),
                (14, health(1000)), (15, health(994)),
                (16, raw('engine_hits', {'action': 'finish', 'captureId': CAPTURE}, finish)),
                (17, {'kind': 'engine-hit-verified', **record})]
        result = {'inputReceipt': receipt, 'combat': {'reference': TARGET, 'healthBeforePoints': 1000,
                                                       'healthAfterPoints': 994, 'healthDeltaPoints': -6, 'engineHit': hit}}
        args = {'domain': 'se-gameplay', 'action': 'attack', 'actorTag': 'cycle-target', 'durationSeconds': .05,
                'nativeAim': True, 'requireEngineHit': True}
        slot = {'declared': {'args': {'request': args}}, 'proof': {'step': scope}, 'raw': result, 'lookRows': rows}
        context = WORLD, None, None, None, {'module': MODULE, 'worldEpoch': 4}, 0
        actor = {'reference': TARGET, 'incarnation': ACTOR, 'attackAttempted': True}
        return deepcopy((slot, [(3, first), (9, final)], actor, context, {'engineHitAttempts': {command: record}}))

    def test_original_input_and_hit_confirm_damage_without_local_qpc(self):
        with patch.object(hits.native, 'qpc_frequency', side_effect=AssertionError('must use archive')):
            proof = verify._attack(*self.fixture())
        self.assertEqual(proof['health'], [1000, 994])
        self.assertEqual(proof['captureId'], CAPTURE)
        self.assertLess(proof['targetLine'], proof['inputLine'])
        self.assertLess(proof['inputLine'], proof['nativeHitLine'])

    def test_no_health_change_or_only_an_unarmed_target_read_is_refused(self):
        for remove, message in ((15, 'health loss'), (8, 'engine hit arm')):
            with self.subTest(remove=remove):
                saved = self.fixture()
                saved[0]['lookRows'] = [(index, row) for index, row in saved[0]['lookRows'] if index != remove]
                with self.assertRaisesRegex(ValueError, message):
                    verify._attack(*saved)

    def test_even_matching_raw_rows_reject_an_event_before_input(self):
        saved = self.fixture()
        saved[-1]['engineHitAttempts'][next(iter(saved[-1]['engineHitAttempts']))]['finish']['records'][0]['qpcTicks'] = 300
        with self.assertRaisesRegex(ValueError, 'unique matching'):
            verify._attack(*saved)
