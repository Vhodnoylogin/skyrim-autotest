"""Synthetic archived Skyrim VR evidence in the executor's actual journal shapes."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from skyrim_autotest import hardware, mobility_probe, qualification_vr, vr_pickup


GAME = {'pid': 40, 'birth': 100, 'path': r'D:\Synthetic\SkyrimVR.exe'}
SERVER = {'pid': 41, 'birth': 101, 'path': r'D:\Synthetic\vrserver.exe'}
OWNER = 'a' * 32
RUN = 'offline-vr'
CELL, QASMO = '0x0601A2B3', '0x00032AE7'
PLAYER, ITEM, GRIP, BASE = '0x00000014', '0xFF000080', '0xFF000081', '0x0006F993'
WORLD = {'game': GAME, 'runId': RUN, 'port': 8921, 'worldGeneration': 1}
POSE = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0]
INPUT = {'device': 'vrTrackedSet', 'action': 'observe'}
COUNT = {'action': 'call', 'script': 'ObjectReference', 'function': 'GetItemCount', 'timeoutMs': 6000,
         'args': [{'form': BASE}], 'self': {'form': '0x14'}}
GRABBED = {'action': 'call', 'script': 'HiggsVR', 'function': 'GetGrabbedObject', 'args': [False]}
SCENARIO = {'kind': 'vr-mobility-probe', 'physicalGrab': True, 'recordPickupInput': True,
            'pickupBindingMode': 'direct-vive-primary'}


def publication(sequence, tick, neutral):
    token = f'{sequence:032x}'
    row = {'owner': OWNER, 'command': token, 'version': 2, 'sequence': sequence,
           'publishedTickMs': tick, 'expiresTickMs': tick + 4000}
    ack = {'publication': row, 'acknowledgedByDriver': True, 'gameConsumptionProven': False,
           'protocolVersion': 2, 'command': token, 'sequence': sequence, 'expired': False,
           'controlsNeutral': neutral, 'rolesUpdated': 7, 'errorRoles': 0, 'acknowledgedTickMs': tick + 1,
           'driverInstance': '41-101', 'published': True,
           'rawAcknowledgement': f'SKYRIM_AUTOTEST_ACK 2 41-101 {OWNER} {sequence} {token} {tick + 1} {tick + 4000} 7 0 0'}
    return {'initialPublication': row, 'acknowledgedPublication': row.copy(), 'driverReceipt': ack}


def actor(form_id, base, handle, pos):
    return {'identity': {'form': form_id, 'runtimeHandle': handle, 'loadGeneration': 3},
            'baseForm': base, 'cellForm': CELL, 'status': 'available', 'loaded3D': True,
            'disabled': False, 'deleted': False, 'position': pos}


def motion(sample, position):
    observed = {'observerVersion': '0.2.6', 'sessionId': '40-observer', 'loadGeneration': 3, 'sampleId': sample,
                'producerMonotonicNs': 100 + sample, 'reference': PLAYER, 'base': '0x00000007',
                'runtimeHandle': 19, 'cell': CELL, 'position': position, 'world': deepcopy(WORLD)}
    return observed, native_sample(sample, position)


def native_sample(sample, pos):
    return {'observerVersion': '0.2.6', 'sessionId': '40-observer', 'loadGeneration': 3, 'sampleId': sample,
            'producerMonotonicNs': 100 + sample, 'phase': 'skse_main_thread_task', 'space': 'world',
            'units': 'skyrim_engine_units', 'ok': True, 'refs': [actor(PLAYER, '0x00000007', 19, pos)]}


def pickup_sample(sample, present):
    raw = native_sample(sample, [15, 1, 4])
    item = actor(ITEM, BASE, 23, [13, 1, 3])
    raw['refs'].append(item if present else {'status': 'unavailable', 'form': ITEM, 'reason': 'Reference not resolved'})
    raw['vrPicking'] = {
        'phase': 'skse_main_thread_task', 'space': 'world', 'units': 'skyrim_engine_units', 'status': 'available',
        'devices': {'right': {'targetStatus': 'available' if present else 'none',
                              'target': item['identity'] if present else None}},
        'nodes': {role: {'status': 'available', 'world': {'translation': [offset, 0, 0]}}
                  for role, offset in (('primaryAim', 20), ('rightWand', 21), ('leftWand', -20))},
        'gameplayBindings': {'status': 'available', 'context': 'gameplay',
                             'devices': {'vivePrimary': {'Activate': [{'key': 32, 'modifier': 0, 'linked': False}]}}},
    }
    return {'raw': raw, 'world': deepcopy(WORLD), 'itemHandle': 23, 'playerHandle': 19, 'itemInWorld': present,
            'sessionId': '40-observer', 'loadGeneration': 3, 'sampleId': sample, 'cell': int(CELL, 16),
            'producerMonotonicNs': 100 + sample}


def frame(role=None, key=None, *, axis=None, move=False):
    result = hardware.neutral()
    for hand in ('left', 'right'):
        result[hand]['valid'] = True
        result[hand]['matrix'] = POSE.copy()
    if move:
        result['left']['matrix'][3] = -.2
        result['right']['matrix'][3] = .2
    if role:
        result[role]['controller'].update(pressed=1 << key, touched=(1 << 32) if key == 32 else 0)
        if axis:
            result[role]['controller']['axes'][0] = axis
    return result


class QualificationVRTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.rows = []
        self.state = {'checks': [], 'id': RUN, 'game': GAME, 'port': 8921,
                      'gameEdition': 'vr', 'driverBackend': 'file', 'inputBackend': 'driver',
                      'hardwareOwner': OWNER, 'owned': [{'role': 'vr', 'identity': SERVER}],
                      'initialWorldTransition': self.transition(1, CELL),
                      'probeFixtureTransition': self.transition(2, QASMO),
                      'probeObject': GRIP, 'probeObjectLive': False}
        self.scenario = deepcopy(SCENARIO)
        self.prepare()

    def transition(self, generation, cell):
        return {'completed': True, 'beforeGame': GAME, 'afterGame': GAME, 'worldGeneration': generation,
                'scene': {'cell': {'formId': cell}}}

    def check(self, name, observation):
        self.state['checks'].append({'name': name, 'result': 'passed', 'observation': observation})
        return observation

    def phase(self, name):
        self.rows.append({'kind': 'phase', 'name': name})

    def tool(self, name, args, result):
        self.rows.append({'kind': 'tool', 'tool': name, 'args': args, 'result': result})

    def driver(self, action, receipt, observed_frame):
        self.rows.append({'kind': 'driver', 'action': action, 'result': receipt['driverReceipt'],
                          'frame': observed_frame})

    def observe(self, native):
        self.tool('input', INPUT, {'source': 'physical_openvr', 'frame': native})

    def prepare(self):
        plain, moved = frame(), frame(move=True)
        self.observe(plain)
        self.observe(moved)
        for role in ('left', 'right'):
            self.check('tracked ' + role + ' hand moves',
                       {'before': plain[role], 'after': moved[role], 'distanceMetres': .2})
        self.check('mobility observer player available', motion(1, [0, 0, 4])[0])
        self.phase('mobility-controller-forward')
        first, first_raw = motion(2, [0, 1, 4])
        last, last_raw = motion(3, [15, 1, 4])
        drive, neutral = publication(2, 20_000, False), publication(4, 21_000, True)
        native_motion = {'kind': 'world_observer', 'refs': [PLAYER]}
        self.tool('inspect', native_motion, first_raw)
        self.driver('publish', drive, frame('left', 32, axis=[0, 1]))
        self.tool('inspect', native_motion, last_raw)
        self.rows.append({'kind': 'vr-controller-command-current', **drive})
        self.driver('release', neutral, plain)
        self.movement = self.check('controller forward movement', {
            'start': first['position'], 'end': last['position'], 'horizontalDistanceEngineUnits': 15,
            'worldSamples': [first, last], 'driverInput': drive, 'driverDuring': deepcopy(drive), 'driverNeutral': neutral,
        })
        self.phase('mobility-vanilla-pickup')
        selected, after = pickup_sample(4, True), pickup_sample(5, False)
        self.native_pick = {'kind': 'world_observer', 'refs': [PLAYER, ITEM]}
        binding = mobility_probe.vive_activation(selected['raw'])
        self.state['vrPickupIntent'] = {'reference': ITEM, 'runtimeHandle': 23, 'sampleId': 4,
                                        'selectionRole': 'right', 'binding': binding,
                                        'beforeItems': 0, 'dispatchAttempted': True}
        activate, release = publication(6, 22_000, False), publication(7, 22_300, True)
        right = frame('right', 32)
        self.tool('papyrus', COUNT, {'returned': 0})
        self.tool('inspect', self.native_pick, selected['raw'])
        self.driver('publish', activate, right)
        self.observe(right)
        self.driver('release', release, plain)
        self.observe(plain)
        self.tool('papyrus', COUNT, {'returned': 1})
        self.tool('inspect', self.native_pick, after['raw'])
        events = [{'kind': 'input', 'eventType': 'button', 'userEvent': 'Activate',
                   'device': 'vivePrimary', 'idCode': 32, 'state': name, 'seq': seq, 'tMs': seq * 30}
                  for seq, name in enumerate(('down', 'held', 'up'), 1)]
        value = {'meta': {'correlationId': RUN, 'format': 'devbench-recording-3', 'vr': True},
                 'activityEvents': events}
        path = self.directory / 'evidence' / 'pickup-input-recording.json'
        path.parent.mkdir()
        data = json.dumps(value).encode()
        path.write_bytes(data)
        self.rows.append({'kind': 'pickup-input-activity-collected', 'path': str(path),
                          'sha256': hashlib.sha256(data).hexdigest(), 'sourceRemoved': True,
                          'meta': value['meta'], 'inputEvents': events})
        self.pickup = self.check('vanilla physical inventory pickup', {
            'reference': ITEM, 'beforeCount': 0, 'afterCount': 1, 'effectObserved': True, 'binding': binding,
            'settings': {'bActivateWithBothWands:VRInput': False}, 'requestedTrackpad': [0, 0],
            'physicalPressObserved': True, 'physicalReleaseObserved': True, 'observedPress': right,
            'observedRelease': plain, 'selectionBeforePress': selected, 'observationAfterPress': after,
            'driverInput': activate, 'driverNeutral': release, 'engineInputBus': vr_pickup.input_edges(value, binding),
        })
        self.prepare_grip(plain)

    def prepare_grip(self, plain):
        self.check('test cell loaded', self.state['probeFixtureTransition']['scene'])
        self.check('test object has physics mass', 1.0)
        self.check('dynamic test object settled', {'form': GRIP, 'position': [10, 0, 2]})
        held = {'formId': GRIP}
        self.check('controller grip causes HIGGS grab', held)
        self.check('owned reference remains held with button down', held)
        self.check('controller release causes HIGGS drop', None)
        self.check('released reference remains in the loaded world', {'form': GRIP, 'loaded3D': True})
        self.phase('prove-controller-grab')
        neutral, grip, finish = (publication(10, 28_000, True), publication(11, 29_000, False),
                                  publication(13, 31_000, True))
        self.driver('publish', neutral, plain)
        self.rows.append({'kind': 'vr-controller-transition', 'action': 'publish', **neutral})
        self.driver('publish', grip, frame('right', 2))
        self.rows.append({'kind': 'vr-controller-transition', 'action': 'publish', **grip})
        self.tool('papyrus', GRABBED, {'returned': held})
        self.tool('papyrus', GRABBED, {'returned': held})
        self.rows.append({'kind': 'vr-controller-command-current', **grip})
        self.driver('release', finish, plain)
        self.rows.append({'kind': 'vr-controller-transition', 'action': 'release', **finish})
        self.phase('prove-controller-release')
        self.tool('papyrus', GRABBED, {'returned': None})
        self.tool('papyrus', {'action': 'call', 'script': 'ObjectReference', 'function': 'Is3DLoaded',
                              'args': [], 'self': {'form': GRIP}}, {'returned': True})

    def verify(self):
        (self.directory / 'steps.jsonl').write_text(
            ''.join(json.dumps(row) + '\n' for row in self.rows), encoding='utf-8')
        return qualification_vr.verify(self.directory, self.state, self.scenario)

    def test_current_full_records_prove_both_native_paths_and_ignore_optional_jump(self):
        self.state['checks'].append({'name': 'controller jump changes height', 'result': 'unavailable'})
        proof = self.verify()
        self.assertEqual(proof['tracking'], {'left': .2, 'right': .2})
        self.assertEqual(proof['movement']['distanceGameUnits'], 15)
        self.assertEqual(proof['pickup']['inventory'], [0, 1])
        self.assertEqual(proof['pickup']['recording']['events'], 3)
        self.assertEqual(proof['higgs']['reference'], GRIP)
        self.assertEqual(proof['higgs']['heldSamples'], 2)

    def test_same_game_but_wrong_world_identity_or_stale_sample_is_rejected(self):
        sample = self.movement['worldSamples'][1]
        sample['world']['worldGeneration'] = 4
        with self.assertRaisesRegex(ValueError, 'exact owned player and world'):
            self.verify()

    def test_raw_ack_disagrees_with_normalized_fields(self):
        self.movement['driverDuring']['driverReceipt']['rawAcknowledgement'] = 'not the original ACK'
        with self.assertRaisesRegex(ValueError, 'acknowledgement'):
            self.verify()

    def test_ordinary_pickup_cannot_claim_consume_without_live_reference_absence(self):
        self.pickup['observationAfterPress']['raw']['refs'][1] = {
            **self.pickup['selectionBeforePress']['raw']['refs'][1]}
        with self.assertRaisesRegex(ValueError, 'native reference presence disagree'):
            self.verify()

    def test_recording_is_rehashed_against_the_original_transfer(self):
        with (self.directory / 'evidence' / 'pickup-input-recording.json').open('ab') as stream:
            stream.write(b' ')
        with self.assertRaisesRegex(ValueError, 'recorder transfer'):
            self.verify()

    def test_physical_higgs_claim_without_engine_hold_and_drop_is_rejected(self):
        index = next(i for i, row in enumerate(self.rows) if row.get('args') == GRABBED)
        self.rows.pop(index)
        with self.assertRaisesRegex(ValueError, 'no physical hold'):
            self.verify()

    def test_required_passing_check_cannot_be_duplicated(self):
        self.state['checks'].append(deepcopy(self.state['checks'][0]))
        with self.assertRaisesRegex(ValueError, 'no unique passing observation'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
