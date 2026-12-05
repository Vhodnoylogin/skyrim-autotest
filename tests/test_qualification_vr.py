"""Synthetic archived Skyrim VR evidence in the executor's actual journal shapes."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from skyrim_autotest import hardware, mobility_probe, qualification_vr, vr_grip_observation, vr_pickup
from skyrim_autotest.qualification_run import packaged_scenario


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
IMAGE = {'path': r'D:\Synthetic\SkyrimWorldObserver.dll', 'sha256': 'b' * 64,
         'basis': 'unique loaded module path and stable disk image',
         'fileIdentity': {'device': '1', 'inode': '2', 'size': '1234', 'mtimeNs': '1000'}}
FORM_SCHEMA = {'oneOf': [{'type': 'integer', 'minimum': 1, 'maximum': 0xffffffff},
                         {'type': 'string', 'pattern': '^0x[0-9a-fA-F]{1,8}$'}]}
OBSERVER_SCHEMA = {'type': 'object', 'additionalProperties': False, 'properties': {
    'kind': {'const': 'world_observer'}, 'action': {'enum': ['snapshot', 'capabilities']},
    'timeoutMs': {'type': 'integer', 'minimum': 100, 'maximum': 3000},
    'refs': {'type': 'array', 'maxItems': 16, 'items': FORM_SCHEMA},
    'nodes': {'type': 'array', 'maxItems': 64, 'items': {
        'type': 'object', 'additionalProperties': False, 'required': ['ref', 'name'],
        'properties': {'ref': FORM_SCHEMA, 'name': {'type': 'string', 'minLength': 1, 'maxLength': 128},
                       'firstPerson': {'type': 'boolean'}}}}}}
REGISTRY = {'extensions': [{'kind': 'world_observer',
                            'descriptor': {'readOnly': True, 'inputSchema': OBSERVER_SCHEMA}}]}
CAPABILITIES = {'schemaVersion': 1, 'ok': True, 'readOnly': True, 'phase': 'skse_main_thread_task',
                'sessionId': '40-observer', 'observerVersion': '0.2.6',
                'domains': {'references': True, 'nodes': True, 'physics': False, 'render': False}}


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


def pickup_sample(sample, present, *, stock=False):
    raw = native_sample(sample, [15, 1, 4])
    item = actor(ITEM, BASE, 23, [13, 1, 3])
    raw['refs'].append(item if present else {'status': 'unavailable', 'form': ITEM, 'reason': 'Reference not resolved'})
    device, event = ('viveSecondary', 'Teleport Or Activate') if stock else ('vivePrimary', 'Activate')
    raw['vrPicking'] = {
        'phase': 'skse_main_thread_task', 'space': 'world', 'units': 'skyrim_engine_units', 'status': 'available',
        'devices': {'right': {'targetStatus': 'available' if present else 'none',
                              'target': item['identity'] if present else None}},
        'nodes': {role: {'status': 'available', 'world': {'translation': [offset, 0, 0]}}
                  for role, offset in (('primaryAim', 20), ('rightWand', 21), ('leftWand', -20))},
        'gameplayBindings': {'status': 'available', 'context': 'gameplay',
                             'devices': {device: {event: [{'key': 32, 'modifier': 0, 'linked': False}]}}},
    }
    return {'raw': raw, 'world': deepcopy(WORLD), 'itemHandle': 23, 'playerHandle': 19, 'itemInWorld': present,
            'sessionId': '40-observer', 'loadGeneration': 3, 'sampleId': sample, 'cell': int(CELL, 16),
            'producerMonotonicNs': 100 + sample}


def grip_sample(sample, hand, position):
    """Synthetic geometry copied in one producer task; never a contact witness."""
    raw = native_sample(sample, [15, 1, 4])
    raw['schemaVersion'] = 1
    raw['refs'][0]['cellForm'] = QASMO
    raw['refs'][0].update(anglesRadians=[0, 0, 0], scale=1,
                          sceneTransform={'translation': [15, 1, 4],
                                          'rotationRowMajor': [1, 0, 0, 0, 1, 0, 0, 0, 1], 'scale': 1})
    item = actor(GRIP, BASE, 24, position)
    item['cellForm'] = QASMO
    item.update(anglesRadians=[0, 0, 0], scale=1)
    item['sceneTransform'] = {'translation': position.copy(), 'rotationRowMajor': [1, 0, 0, 0, 1, 0, 0, 0, 1],
                              'scale': 1}
    raw['refs'].append(item)
    raw['nodes'] = [{**vr_grip_observation.HAND, 'form': PLAYER, 'status': 'available',
                     'identity': deepcopy(raw['refs'][0]['identity']),
                     'world': {'translation': hand, 'rotationRowMajor': [1, 0, 0, 0, 1, 0, 0, 0, 1], 'scale': 1},
                     'local': {'translation': [0, 0, 0], 'rotationRowMajor': [1, 0, 0, 0, 1, 0, 0, 0, 1], 'scale': 1},
                     'worldBound': {'center': hand.copy(), 'radius': 0}, 'sceneCollisionObjectPresent': False}]
    raw['coherence'] = {'mode': 'single_main_thread_task', 'physics': 'not_sampled',
                        'render': 'not_synchronized'}
    raw['physics'] = {'status': 'unavailable', 'reason': 'Synthetic geometry only'}
    raw['render'] = {'status': 'unavailable', 'reason': 'Synthetic geometry only'}
    return raw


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
        self.modules = {'images': {'skyrimworldobserver.dll': deepcopy(IMAGE)}}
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

    def prepare(self, *, stock=False):
        plain, moved = frame(), frame(move=True)
        self.phase('qualify-vr-grip-observer')
        self.tool('inspect', vr_grip_observation.REGISTRY, deepcopy(REGISTRY))
        self.tool('inspect', vr_grip_observation.CAPABILITIES, deepcopy(CAPABILITIES))
        self.state['vrGripCapability'] = {'world': deepcopy(WORLD),
                                         **vr_grip_observation.capability(REGISTRY, CAPABILITIES, IMAGE)}
        self.rows.append({'kind': 'vr-grip-observer-admitted', **deepcopy(self.state['vrGripCapability'])})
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
        selected, after = pickup_sample(4, True, stock=stock), pickup_sample(5, False, stock=stock)
        self.native_pick = {'kind': 'world_observer', 'refs': [PLAYER, ITEM]}
        binding = mobility_probe.vive_activation(selected['raw'])
        self.state['vrPickupIntent'] = {'reference': ITEM, 'runtimeHandle': 23, 'sampleId': 4,
                                        'selectionRole': 'right', 'binding': binding,
                                        'beforeItems': 0, 'dispatchAttempted': True}
        activate, release = publication(6, 22_000, False), publication(7, 22_300, True)
        settings = {'bActivateWithBothWands:VRInput': False,
                    'fDeadzonePercent:VRInput': .1, 'fThumbstickTeleportActivateZone:VRInput': .5}
        trackpad = mobility_probe.activation_trackpad(binding, settings)
        pressed = frame(binding['role'], 32, axis=trackpad)
        self.tool('papyrus', COUNT, {'returned': 0})
        self.tool('inspect', self.native_pick, selected['raw'])
        self.driver('publish', activate, pressed)
        self.observe(pressed)
        self.driver('release', release, plain)
        self.observe(plain)
        self.tool('papyrus', COUNT, {'returned': 1})
        self.tool('inspect', self.native_pick, after['raw'])
        events = [{'kind': 'input', 'eventType': 'button', 'userEvent': binding['event'],
                   'device': binding['device'], 'idCode': 32, 'state': name, 'seq': seq, 'tMs': seq * 30}
                  for seq, name in enumerate(('down', 'held', 'up'), 1)]
        value = {'meta': {'correlationId': RUN, 'format': 'devbench-recording-3', 'vr': True},
                 'activityEvents': events}
        path = self.directory / 'evidence' / 'pickup-input-recording.json'
        path.parent.mkdir(exist_ok=True)
        data = json.dumps(value).encode()
        path.write_bytes(data)
        self.rows.append({'kind': 'pickup-input-activity-collected', 'path': str(path),
                          'sha256': hashlib.sha256(data).hexdigest(), 'sourceRemoved': True,
                          'meta': value['meta'], 'inputEvents': events})
        self.pickup = self.check('vanilla physical inventory pickup', {
            'reference': ITEM, 'beforeCount': 0, 'afterCount': 1, 'effectObserved': True, 'binding': binding,
            'settings': settings, 'requestedTrackpad': trackpad,
            'physicalPressObserved': True, 'physicalReleaseObserved': True, 'observedPress': pressed,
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
        self.grip_geometry('before-grip', 6, [10, 0, 5], [10, 0, 2])
        self.driver('publish', grip, frame('right', 2))
        self.rows.append({'kind': 'vr-controller-transition', 'action': 'publish', **grip})
        self.tool('papyrus', GRABBED, {'returned': held})
        self.grip_geometry('grip-held', 7, [12, 1, 5], [12, 1, 2])
        self.tool('papyrus', GRABBED, {'returned': held})
        self.rows.append({'kind': 'vr-controller-command-current', **grip})
        self.driver('release', finish, plain)
        self.rows.append({'kind': 'vr-controller-transition', 'action': 'release', **finish})
        self.phase('prove-controller-release')
        self.tool('papyrus', GRABBED, {'returned': None})
        self.tool('papyrus', {'action': 'call', 'script': 'ObjectReference', 'function': 'Is3DLoaded',
                              'args': [], 'self': {'form': GRIP}}, {'returned': True})
        self.grip_geometry('after-release', 8, [14, 1, 5], [12, 1, 2])

    def grip_geometry(self, stage, sequence, hand, position):
        world = {**deepcopy(WORLD), 'worldGeneration': 2}
        raw = grip_sample(sequence, hand, position)
        previous = next(reversed(self.state.get('vrGripGeometry', {}).values()), None)
        measured = vr_grip_observation.measure(raw, world, GRIP, self.state['vrGripCapability'], previous)
        self.state.setdefault('vrGripGeometry', {})[stage] = measured
        self.tool('inspect', vr_grip_observation.request(GRIP), deepcopy(raw))
        self.rows.append({'kind': 'vr-grip-geometry', 'stage': stage, 'sampleId': measured['sampleId'],
                          'producerMonotonicNs': measured['producerMonotonicNs'],
                          'runtimeHandle': measured['itemHandle'], 'worldGeneration': 2})

    def verify(self):
        (self.directory / 'steps.jsonl').write_text(
            ''.join(json.dumps(row) + '\n' for row in self.rows), encoding='utf-8')
        return qualification_vr.verify(self.directory, self.state, self.scenario, modules=self.modules)

    def test_current_full_records_prove_both_native_paths_and_ignore_optional_jump(self):
        self.state['checks'].append({'name': 'controller jump changes height', 'result': 'unavailable'})
        proof = self.verify()
        self.assertEqual(proof['tracking'], {'left': .2, 'right': .2})
        self.assertEqual(proof['movement']['distanceGameUnits'], 15)
        self.assertEqual(proof['pickup']['inventory'], [0, 1])
        self.assertEqual(proof['pickup']['recording']['events'], 3)
        self.assertEqual(proof['higgs']['reference'], GRIP)
        self.assertEqual(proof['higgs']['heldSamples'], 2)
        self.assertEqual([row['stage'] for row in proof['higgs']['geometry']], list(vr_grip_observation.PHASES))
        for row in proof['higgs']['geometry']:
            sample = self.state['vrGripGeometry'][row['stage']]
            self.assertEqual(row['world'], sample['world'])
            self.assertEqual(row['itemHandle'], 24)
            self.assertEqual(row['handWorldPosition'], sample['raw']['nodes'][0]['world']['translation'])
            self.assertEqual(row['referenceSceneOrigin'], sample['raw']['refs'][1]['sceneTransform']['translation'])
            self.assertEqual(row['handToSceneOriginGameUnits'], sample['handToSceneOriginGameUnits'])

    def test_unattended_archive_rechecks_original_focus_and_physical_outcomes(self):
        self.scenario = packaged_scenario('vr', direct_vive=True, timed=True)
        self.state['configuration'] = {'allow_background_physical_vr': True}
        checkpoints = ('mobility-owned-focus', 'owned-game-focus', 'owned-game-focus-before-grab')
        focus = [{'kind': checkpoint, 'focusPolicy': 'background-file-driver', 'runId': RUN, 'game': GAME,
                  'result': {'requested': False, 'attempts': 0, 'focused': False, 'reason': 'observe-only'}}
                 for checkpoint in checkpoints]
        recorded = self.rows
        forward = next(i for i, row in enumerate(recorded) if row.get('name') == 'mobility-controller-forward')
        grab = next(i for i, row in enumerate(recorded) if row.get('name') == 'prove-controller-grab')
        def place(receipts):
            return [*recorded[:forward], receipts[0], *recorded[forward:grab],
                    {'kind': 'phase', 'name': 'mobility-physical-grab-fixture'}, receipts[1],
                    recorded[grab], receipts[2], *recorded[grab + 1:]]

        self.rows = place(focus)
        proof = self.verify()
        self.assertEqual(proof['focus']['policy'], 'background-file-driver')
        self.assertEqual(proof['focus']['observations'],
                         {name: {'line': self.rows.index(row) + 1, 'focused': False}
                          for name, row in zip(checkpoints, focus)})
        self.assertEqual(proof['movement']['distanceGameUnits'], 15)
        mutations = {
            'missing': place([{}, *focus[1:]]),
            'repeated': place(focus) + [focus[2]],
            'out of order': place([focus[1], focus[0], focus[2]]),
            'before all actions': focus + recorded,
            'after all actions': recorded + focus,
            'recovery': place(focus) + [{'kind': 'focus-waiting', 'checkpoint': checkpoints[0]}],
            'foreign run': place([{**focus[0], 'runId': 'foreign'}, *focus[1:]]),
            'foreign process': place([{**focus[0], 'game': {**GAME, 'birth': 101}}, *focus[1:]]),
            'activation': place([{**focus[0], 'result': {**focus[0]['result'], 'requested': True}}, *focus[1:]]),
        }
        for case, self.rows in mutations.items():
            with self.subTest(case=case):
                with self.assertRaisesRegex(ValueError, 'Unattended VR'):
                    self.verify()
        self.rows = place(focus)
        self.state['checks'] = [row for row in self.state['checks'] if row['name'] != 'controller forward movement']
        with self.assertRaisesRegex(ValueError, 'Required VR physical checks are missing'):
            self.verify()

    def test_stock_and_direct_archives_cannot_be_qualified_under_the_other_mode(self):
        self.scenario.pop('pickupBindingMode')
        with self.assertRaisesRegex(ValueError, 'stock Vive-secondary'):
            self.verify()

        self.rows.clear()
        self.state['checks'].clear()
        self.state.pop('vrGripGeometry')
        self.prepare(stock=True)
        proof = self.verify()
        self.assertEqual(proof['pickup']['event'], 'Teleport Or Activate')
        self.assertEqual(proof['pickup']['role'], 'left')
        self.assertEqual(proof['pickup']['inventory'], [0, 1])
        self.scenario['pickupBindingMode'] = 'direct-vive-primary'
        with self.assertRaisesRegex(ValueError, 'direct Vive-primary'):
            self.verify()

    def geometry_row(self, stage):
        sample = self.state['vrGripGeometry'][stage]
        return next(row for row in self.rows if row.get('tool') == 'inspect'
                    and row.get('args') == vr_grip_observation.request(GRIP)
                    and row['result']['sampleId'] == sample['sampleId'])

    def test_grip_geometry_cannot_be_claimed_without_the_original_native_row(self):
        self.rows.remove(self.geometry_row('grip-held'))
        with self.assertRaises(ValueError):
            self.verify()

    def test_grip_geometry_rejects_ambiguous_duplicate_original_rows(self):
        row = self.geometry_row('grip-held')
        self.rows.insert(self.rows.index(row), deepcopy(row))
        with self.assertRaises(ValueError):
            self.verify()

    def test_grip_geometry_rejects_a_hand_from_another_incarnation_or_tree(self):
        original_rows, original_state = deepcopy(self.rows), deepcopy(self.state)
        for field, value in (('runtimeHandle', 500), ('loadGeneration', 2), ('form', ITEM),
                             ('firstPerson', False), ('name', 'NPC L Hand [LHnd]')):
            with self.subTest(field=field):
                self.rows, self.state = deepcopy(original_rows), deepcopy(original_state)
                raw = self.geometry_row('grip-held')['result']
                node = raw['nodes'][0]
                if field in ('runtimeHandle', 'loadGeneration', 'form'):
                    node['identity'][field] = value
                else:
                    node[field] = value
                self.state['vrGripGeometry']['grip-held']['raw'] = deepcopy(raw)
                with self.assertRaises(ValueError):
                    self.verify()

    def test_grip_geometry_stale_sample_is_rejected_even_with_matching_retained_raw(self):
        sample = self.state['vrGripGeometry']['grip-held']
        raw = self.geometry_row('grip-held')['result']
        raw['sampleId'] = self.state['vrGripGeometry']['before-grip']['sampleId']
        sample['sampleId'] = raw['sampleId']
        sample['raw'] = deepcopy(raw)
        with self.assertRaises(ValueError):
            self.verify()

    def test_grip_geometry_requires_the_same_loaded_module_as_admission(self):
        self.modules['images']['skyrimworldobserver.dll']['sha256'] = 'c' * 64
        with self.assertRaises(ValueError):
            self.verify()

    def test_grip_geometry_admission_cannot_omit_original_capabilities(self):
        self.rows = [row for row in self.rows
                     if not (row.get('tool') == 'inspect'
                             and row.get('args') == vr_grip_observation.CAPABILITIES)]
        with self.assertRaises(ValueError):
            self.verify()

    def test_grip_geometry_cannot_move_held_sample_outside_the_live_hold(self):
        row = self.geometry_row('grip-held')
        self.rows.remove(row)
        self.rows.append(row)
        with self.assertRaises(ValueError):
            self.verify()

    def test_grip_geometry_keeps_physics_and_render_unavailable(self):
        self.verify()
        for sample in self.state['vrGripGeometry'].values():
            self.assertEqual(sample['raw']['physics']['status'], 'unavailable')
            self.assertEqual(sample['raw']['render']['status'], 'unavailable')
            self.assertEqual(sample['raw']['coherence']['physics'], 'not_sampled')
            self.assertNotIn('engineReach', sample)
            self.assertNotIn('noContacts', sample)
            self.assertNotIn('solverAccepted', sample)

    def test_grip_collector_persists_progress_and_rejects_replaying_a_phase(self):
        expected = self.state.pop('vrGripGeometry')
        world = {**WORLD, 'worldGeneration': 2}
        session = SimpleNamespace(state=self.state, save=Mock(), log=Mock())
        backend = SimpleNamespace(s=session, call=Mock(side_effect=[sample['raw'] for sample in expected.values()]))
        image = self.modules['images']['skyrimworldobserver.dll']
        with (patch.object(vr_grip_observation, 'owned_world', return_value=world),
              patch.object(vr_grip_observation.inspect_extension, '_module', return_value=image)):
            for stage in vr_grip_observation.PHASES:
                self.assertEqual(vr_grip_observation.collect(backend, GRIP, stage), expected[stage])
            with self.assertRaisesRegex(ValueError, 'one ordered sample'):
                vr_grip_observation.collect(backend, GRIP, 'grip-held')
        self.assertEqual(backend.call.call_count, 3)
        self.assertEqual(session.save.call_count, 3)
        self.assertEqual(session.state['vrGripGeometry'], expected)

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

    def test_pickup_window_rejects_a_scripted_effect_or_an_extra_pulse(self):
        after_release = self.rows.index({'kind': 'tool', 'tool': 'papyrus',
                                         'args': COUNT, 'result': {'returned': 1}})
        scripted = [{'kind': 'tool', 'tool': 'papyrus',
                     'args': {**COUNT, 'function': 'AddItem', 'args': [{'form': '0x0006F993'}, 1, True]},
                     'result': {'returned': None}},
                    {'kind': 'tool', 'tool': 'papyrus',
                     'args': {**COUNT, 'function': 'Disable', 'self': {'form': ITEM}, 'args': [False]},
                     'result': {'returned': None}}]
        driver = {'kind': 'driver', 'action': 'publish', 'result': publication(8, 22_600, False)['driverReceipt'],
                  'frame': self.pickup['observedPress']}
        for name, unexpected in (('scripted inventory and disable', scripted), ('second physical pulse', [driver])):
            with self.subTest(name=name):
                self.rows[after_release:after_release] = unexpected
                try:
                    with self.assertRaisesRegex(ValueError, 'unrelated command or interrupted input'):
                        self.verify()
                finally:
                    del self.rows[after_release:after_release + len(unexpected)]

    def test_pickup_window_uses_the_count_paired_with_the_final_world_observation(self):
        effect = self.rows.index({'kind': 'tool', 'tool': 'papyrus', 'args': COUNT, 'result': {'returned': 1}})
        self.rows.insert(effect + 1, {'kind': 'tool', 'tool': 'papyrus',
                                     'args': COUNT, 'result': {'returned': 0}})
        with self.assertRaisesRegex(ValueError, 'current inventory evidence'):
            self.verify()

    def test_pickup_window_cannot_resume_after_a_foreign_phase(self):
        effect = self.rows.index({'kind': 'tool', 'tool': 'papyrus', 'args': COUNT, 'result': {'returned': 1}})
        self.rows[effect:effect] = [{'kind': 'phase', 'name': 'different-phase'},
                                   {'kind': 'phase', 'name': 'mobility-vanilla-pickup'}]
        with self.assertRaisesRegex(ValueError, 'repeats the physical pickup phase'):
            self.verify()

    def test_pickup_window_accepts_driver_status_and_neutral_readback_polling(self):
        press = {'kind': 'tool', 'tool': 'input', 'args': INPUT,
                 'result': {'source': 'physical_openvr', 'frame': self.pickup['observedPress']}}
        neutral = {'kind': 'tool', 'tool': 'input', 'args': INPUT,
                   'result': {'source': 'physical_openvr', 'frame': self.pickup['observedRelease']}}
        self.rows.insert(self.rows.index(press), {'kind': 'driver', 'action': 'status',
                         'result': self.pickup['driverInput']['driverReceipt'], 'frame': None})
        self.rows.insert(self.rows.index(neutral, self.rows.index(press) + 1), press)
        self.assertEqual(self.verify()['pickup']['inventory'], [0, 1])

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

    def test_dynamic_pickup_form_can_be_reused_in_a_new_owned_world_for_higgs(self):
        with patch(__name__ + '.GRIP', ITEM):
            self.setUp()
            report = self.verify()
        self.assertEqual(report['pickup']['reference'], report['higgs']['reference'])
        self.assertEqual(report['higgs']['worldGeneration'], 2)

    def test_distinct_form_does_not_allow_the_grip_in_the_pickup_world(self):
        self.state['probeFixtureTransition']['worldGeneration'] = self.state['initialWorldTransition']['worldGeneration']
        with self.assertRaisesRegex(ValueError, 'one distinct fixture'):
            self.verify()

    def test_required_passing_check_cannot_be_duplicated(self):
        self.state['checks'].append(deepcopy(self.state['checks'][0]))
        with self.assertRaisesRegex(ValueError, 'no unique passing observation'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
