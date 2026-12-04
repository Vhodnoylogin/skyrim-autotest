"""Offline SE qualification using synthetic native replies in journal order."""

import copy
import json
import math
from pathlib import Path
import tempfile
import unittest

from skyrim_autotest import engine_hit_witness as hits, qualification_se_look as evidence, qualification_steps, se_gameplay, se_look
from skyrim_autotest.restart_budget import digest, step_identity


RUN = '20261123-000000-abcdef'
GAME = {'pid': 314, 'birth': 159265, 'path': r'C:\Synthetic\SkyrimSE.exe'}
WORLD = {'runId': RUN, 'game': GAME, 'port': 8080, 'worldGeneration': 1}
CELL = '0x00032AE7'
PLAYER = '0x00000014'
REFERENCE = '0xFF000876'
DAGGER = '0x0001397E'
IMAGE = {'path': r'C:\Synthetic\AutotestSELookObserver.dll', 'sha256': 'a' * 64}
FIXTURE = {'reference': REFERENCE, 'base': DAGGER,
           'incarnation': {'sessionId': 'synthetic-observer', 'loadGeneration': 1, 'runtimeHandle': 1112864}}


def tool(name, args, result):
    return {'kind': 'tool', 'tool': name, 'args': args, 'result': result}


def step(action, **details):
    return {'name': action, 'tool': 'platform', 'args': {'operation': 'input.perform',
            'request': {'domain': 'se-gameplay', 'action': action, 'referenceTag': 'cycle-dagger', **details}}}


def slot_for(declared, rows, result):
    return {'declared': declared, 'proof': {'step': step_identity('steps', 4, declared)},
            'lookRows': rows, 'raw': result}


def observer_context():
    export = se_look._export(IMAGE['sha256'])
    admitted = {'module': IMAGE, 'session': f"{GAME['pid']}:{GAME['birth']}", 'epoch': 3,
                'inputSchemaSha256': digest(export['inputSchema'])}
    properties = {'action': {'const': 'pulse'}, 'requestNonce': {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}}
    properties.update({name: {'type': 'integer', 'minimum': minimum, 'maximum': maximum}
                       for name, minimum, maximum in (('dx', -64, 64), ('dy', -64, 64),
                                                       ('expectedCellId', 1, 2**32 - 1), ('timeoutMs', 100, 1000))})
    schema = {'type': 'object', 'additionalProperties': False, 'properties': properties}
    return WORLD, export, admitted, schema


def observation(sequence, yaw, *, selected):
    nonce = f'{sequence:032x}'
    wire = {'kind': se_look.PROVIDER, 'action': 'snapshot', 'targetFormId': REFERENCE,
            'requestNonce': nonce, 'timeoutMs': 1900}
    camera = {'origin': [0., 0., 0.], 'right': [math.cos(yaw), -math.sin(yaw), 0.],
              'up': [0., 0., 1.], 'forward': [math.sin(yaw), math.cos(yaw), 0.]}
    player = {'formId': PLAYER, 'baseFormId': '0x00000007', 'runtimeHandle': 42, 'cellFormId': CELL}
    target = {'formId': REFERENCE, 'baseFormId': DAGGER, 'runtimeHandle': FIXTURE['incarnation']['runtimeHandle'],
              'cellFormId': CELL, 'center': [3.6, 89.9, 0.], 'radius': 0.1}
    hit = ({'status': 'available', 'formId': REFERENCE, 'runtimeHandle': target['runtimeHandle']} if selected
           else {'status': 'none', 'formId': '0x00000000', 'runtimeHandle': 0})
    components = {'player': player, 'camera': camera, 'target': target, 'crosshair': hit}
    raw = {'schemaVersion': 2, 'contract': 'owned-snapshot-v2', 'ok': True, 'available': True,
           'provider': se_look.PROVIDER, 'providerVersion': '1.0.0', 'readOnly': True, 'lifecycleEpoch': 3,
           'process': {'identityAvailable': True, 'pid': GAME['pid'], 'createdFileTime100ns': GAME['birth']},
           'sample': {'phase': 'skse_main_thread_task', 'requestNonce': nonce, 'lifecycleEpoch': 3,
                      'sequence': sequence, 'clock': 'steady_clock', 'producerMonotonicNs': sequence * 1000},
           'protocol': se_look.PROTOCOL, 'edition': 'se', 'runtimeVersion': '1.7.104.0',
           'units': 'skyrim_engine_units', **components}
    summary = {**copy.deepcopy(components), 'nonce': nonce, 'sequence': sequence,
               'epoch': 3, 'producerNs': sequence * 1000}
    return tool('inspect', wire, raw), summary


def aim_archive():
    declared = step('look-at-fixture', actionId='cycle-aim-dagger', maxPulses=24)
    first, initial = observation(1, 0., selected=False)
    settling, _ = observation(2, .0395, selected=False)
    arrived, after = observation(3, .04, selected=True)
    final, selected = observation(4, .0401, selected=True)
    wire = {'action': 'pulse', 'dx': 12, 'dy': 0, 'timeoutMs': 950,
            'requestNonce': 'e' * 32, 'expectedCellId': int(CELL[2:], 16)}
    receipt = {'contract': se_look.DRIVER_CONTRACT, 'action': 'pulse', 'queued': True,
               'dx': wire['dx'], 'dy': wire['dy'], 'requestNonce': wire['requestNonce'],
               'frame': 606, 'cellId': wire['expectedCellId']}
    delta = math.atan2(math.sin(.04), math.cos(.04))
    result = {'evidenceVersion': 1, 'status': 'completed', 'actionId': 'cycle-aim-dagger',
              'commandId': 'scenario-' + digest(step_identity('steps', 4, declared)),
              'referenceTag': 'cycle-dagger', 'world': WORLD, 'initial': initial, 'selected': selected,
              'aim': {'selected': True, 'reference': REFERENCE}, 'gainRadiansPerCount': [delta / 12],
              'pulses': [{'request': copy.deepcopy(wire), 'receipt': copy.deepcopy(receipt),
                         'before': initial, 'after': after, 'status': 'observed', 'cameraDeltaRadians': [delta, 0.]}]}
    rows = [(10, first), (11, tool(se_look.TOOL, wire, receipt)), (12, settling), (13, arrived), (14, final)]
    return slot_for(declared, rows, result), {'seLookAttempts': {'cycle-aim-dagger': copy.deepcopy(result)}}


def inventory(count):
    rows = [{'formId': DAGGER, 'formType': 'WEAP', 'count': count}] if count else []
    return tool('inspect', {'kind': 'inventory', 'formId': PLAYER, 'limit': 256},
                {'owner': {'formId': PLAYER}, 'items': rows, 'count': len(rows),
                 'returned': len(rows), 'truncated': False})


def pickup_archive(*, absent=True):
    first, initial = observation(5, .0401, selected=True)
    current, boundary = observation(6, .0401, selected=True)
    request = {'device': 'keyboard', 'action': 'tap', 'key': 18, 'owner': 'autotest-' + RUN, 'durationMs': 50}
    common = {'contract': se_gameplay.INPUT_CONTRACT, 'device': 'keyboard', 'scancode': 18,
              'codeDomain': 'directInputScanCode', 'engineDevice': 'keyboard', 'engineId': 18, 'key': 'e'}
    edge = {**common, 'owner': request['owner'], 'generation': 9, 'accepted': True, 'pending': False}
    receipt = {**common, 'action': 'tap', 'durationMs': request['durationMs'],
               'down': {**edge, 'action': 'down', 'frame': 627, 'released': False},
               'up': {**edge, 'action': 'up', 'frame': 633, 'released': True}}

    def target(sample):
        return {'kind': 'se-look-activation-target', 'nonce': sample['nonce'], 'target': sample['target'],
                'crosshair': sample['crosshair']}

    neutral = tool('input', {'action': 'status'}, {'contract': se_gameplay.INPUT_CONTRACT, 'ready': True, 'held': []})
    native_lookup = ({'count': 0, 'refs': []} if absent else {'count': 1, 'refs': [
        {'formId': REFERENCE, 'base': {'formId': DAGGER}}]})
    consumed = {'consumed': True, 'state': 'absent' if absent else 'unloaded', 'requestedReference': REFERENCE,
                'nativeLookup': copy.deepcopy(native_lookup)}
    rows = [(20, inventory(0)), (21, first), (22, target(initial)),
            (23, tool('papyrus', {'action': 'call', 'script': 'Input', 'function': 'GetMappedKey',
                                  'args': ['Activate', 0], 'timeoutMs': 2500},
                      {'called': True, 'returned': 18, 'returnedType': 'int'})),
            (24, neutral), (25, current), (26, target(boundary)), (27, tool('input', request, receipt)),
            (28, {'kind': 'se-gameplay-input', 'control': 'Activate', 'request': copy.deepcopy(request),
                  'receipt': copy.deepcopy(receipt), 'gameplayProven': False}),
            (29, copy.deepcopy(neutral)), (30, inventory(1)),
            (31, tool('inspect', {'kind': 'refs', 'formId': REFERENCE}, native_lookup))]
    if not absent:
        consumed['loaded3D'] = False
        rows.append((32, tool('papyrus', {'action': 'call', 'script': 'ObjectReference', 'function': 'Is3DLoaded',
                                          'self': {'form': REFERENCE}, 'args': [], 'timeoutMs': 2500},
                              {'called': True, 'returnedType': 'bool', 'returned': False})))
    fixture = {**FIXTURE, 'pickupAttempted': True, 'quantityBeforePickup': 0, 'quantityAfterPickup': 1,
               'consumedReferenceObservation': copy.deepcopy(consumed), 'retiredWorldReference': absent}
    result = {'inputReceipt': copy.deepcopy(receipt), 'consumedReferenceObservation': consumed,
              'pickup': {'reference': REFERENCE, 'quantityDeltaItems': 1, 'worldReferenceState': consumed['state']}}
    return slot_for(step('pickup', nativeAim=True), rows, result), fixture


class LookEvidenceTests(unittest.TestCase):
    def checked_aim(self, slot, state, *, evidence_version=1):
        context = observer_context()
        used = set()
        samples, _ = evidence._look_samples(slot['lookRows'], context, FIXTURE, None, used)
        return evidence._aim(slot, samples, state, context, used, evidence_version=evidence_version)

    def test_aim_uses_one_native_pulse_two_settle_reads_and_final_recheck(self):
        slot, state = aim_archive()
        self.assertEqual(self.checked_aim(slot, state), {'selectedLine': 14, 'mousePulses': 1, 'runtimeHandle': 1112864})
        for remove, reason in ((11, 'pulse count'), (12, 'two original settle reads'), (14, 'selected samples')):
            with self.subTest(line=remove):
                changed = {**slot, 'lookRows': [entry for entry in slot['lookRows'] if entry[0] != remove]}
                with self.assertRaisesRegex(ValueError, reason):
                    self.checked_aim(changed, state)

    def test_aim_refuses_wrong_runtime_handle_even_if_all_summary_copies_agree(self):
        slot, state = aim_archive()
        slot['lookRows'][-1][1]['result']['crosshair']['runtimeHandle'] += 1
        for result in (slot['raw'], state['seLookAttempts']['cycle-aim-dagger']):
            result['selected']['crosshair']['runtimeHandle'] += 1
        with self.assertRaisesRegex(ValueError, 'different runtime handle'):
            self.checked_aim(slot, state)

    def test_aim_refuses_replayed_nonce_stale_sequence_and_unmatched_echo(self):
        for case, message in (('repeat nonce', 'replayed nonce'), ('repeat sequence', 'replay'),
                              ('wrong echo', 'requestNonce')):
            with self.subTest(case=case):
                slot, state = aim_archive()
                target = slot['lookRows'][-1][1]
                sample = target['result']['sample']
                if case == 'repeat nonce':
                    sample['requestNonce'] = target['args']['requestNonce'] = f'{3:032x}'
                elif case == 'repeat sequence':
                    sample['sequence'] = 3
                else:
                    sample['requestNonce'] = 'f' * 32
                with self.assertRaisesRegex(ValueError, message):
                    self.checked_aim(slot, state)

    def test_pinned_source_controls_legacy_and_centered_combat_aim_versions(self):
        slot, state = aim_archive()
        state['executorHashes'] = {
            'se_look.py': 'cc9881642a112daa21577f302e9151fbac5cbf704572061889f60b7a7fa94c33',
        }
        old_version = evidence._combat_aim_evidence_version(state)
        self.assertEqual(old_version, 1)
        self.assertEqual(self.checked_aim(slot, state, evidence_version=old_version)['selectedLine'], 14)
        state['executorHashes']['se_look.py'] = 'b' * 64
        current_version = evidence._combat_aim_evidence_version(state)
        self.assertEqual(current_version, 2)
        with self.assertRaisesRegex(ValueError, 'differs from the pinned producer'):
            self.checked_aim(slot, state, evidence_version=current_version)
        with self.assertRaisesRegex(ValueError, 'pinned archived producer'):
            evidence._combat_aim_evidence_version({})

    def test_centered_archive_aim_is_recomputed_from_both_original_samples(self):
        slot, state = aim_archive()
        slot['raw']['evidenceVersion'] = state['seLookAttempts']['cycle-aim-dagger']['evidenceVersion'] = 2
        self.assertEqual(self.checked_aim(slot, state, evidence_version=2)['selectedLine'], 14)
        shifted, summary = observation(4, .5, selected=True)
        slot['lookRows'][-1] = (14, shifted)
        slot['raw']['selected'] = state['seLookAttempts']['cycle-aim-dagger']['selected'] = summary
        with self.assertRaisesRegex(ValueError, 'two original centered target samples'):
            self.checked_aim(slot, state, evidence_version=2)

    def test_combat_dispatch_replays_centering_and_versions_against_original_aim_reads(self):
        slot, fixture = pickup_archive()
        for _, row in slot['lookRows']:
            if row.get('kind') == 'se-look-activation-target':
                row['evidenceVersion'] = 2
            elif row.get('kind') == 'se-gameplay-input':
                row['control'] = 'Right Attack/Block'
            elif row.get('tool') == 'papyrus' and row['args'].get('function') == 'GetMappedKey':
                row['args']['args'][0] = 'Right Attack/Block'
        samples, _ = evidence._look_samples(slot['lookRows'], observer_context(), fixture, None, set())
        self.assertEqual(evidence._tap(slot, samples, WORLD, 'Right Attack/Block', evidence_version=2), 27)
        with self.assertRaisesRegex(ValueError, 'pre-input crosshair observation'):
            evidence._tap(slot, samples, WORLD, 'Right Attack/Block')
        shifted, _ = observation(6, .5, selected=True)
        slot['lookRows'] = [(line, shifted if line == 25 else row) for line, row in slot['lookRows']]
        samples, _ = evidence._look_samples(slot['lookRows'], observer_context(), fixture, None, set())
        with self.assertRaisesRegex(ValueError, 'two original centered pre-input target samples'):
            evidence._tap(slot, samples, WORLD, 'Right Attack/Block', evidence_version=2)

    def test_pickup_binds_actual_activation_to_both_original_effects(self):
        for absent in (True, False):
            with self.subTest(absent=absent):
                slot, fixture = pickup_archive(absent=absent)
                samples, _ = evidence._look_samples(slot['lookRows'], observer_context(), fixture, None, set())
                self.assertEqual(evidence._tap(slot, samples, WORLD, 'Activate'), 27)
                self.assertEqual(evidence._pickup(slot, samples, fixture, WORLD),
                                 {'targetLine': 25, 'inputLine': 27, 'inventoryCounts': [0, 1]})
                for remove, message in ((23, 'game control mapping'), (26, 'pre-input crosshair'),
                                        (29, 'neutral release'), (30, 'post-input inventory'),
                                        (31, 'consumed reference'), (32, 'unload was not natively observed')):
                    if remove == 32 and absent:
                        continue
                    with self.subTest(line=remove):
                        changed = {**slot, 'lookRows': [entry for entry in slot['lookRows'] if entry[0] != remove]}
                        with self.assertRaisesRegex(ValueError, message):
                            evidence._pickup(changed, samples, fixture, WORLD)

    def test_pickup_refuses_wrong_native_count_even_when_result_claims_success(self):
        slot, fixture = pickup_archive()
        slot['lookRows'] = [(line, inventory(2) if line == 30 else row) for line, row in slot['lookRows']]
        samples, _ = evidence._look_samples(slot['lookRows'], observer_context(), fixture, None, set())
        with self.assertRaisesRegex(ValueError, 'exact inventory change'):
            evidence._pickup(slot, samples, fixture, WORLD)

    def test_archived_admission_uses_native_registry_and_exact_loaded_dlls(self):
        _, export, observer, schema = observer_context()
        schema['properties']['action'] = {'type': 'string', 'enum': ['capabilities', 'pulse']}
        host = {'path': r'C:\Synthetic\DevBench.dll', 'sha256': 'b' * 64}
        hit_schema = {'type': 'object', 'properties': {
            'action': {'type': 'string', 'enum': ['capabilities', 'arm', 'finish']},
            'captureId': {'type': 'string'}, 'targetRef': {'type': 'string'},
            'maximumMs': {'type': 'integer', 'minimum': 100, 'maximum': hits.MAX_WINDOW_MS},
        }}
        tools = {'tools': [{'name': se_look.TOOL, 'inputSchema': schema}, {'name': hits.TOOL, 'inputSchema': hit_schema}]}
        registry = {'extensions': [{'kind': se_look.PROVIDER, 'descriptor': {
            'readOnly': True, 'inputSchema': export['inputSchema']
        }}]}
        raw_observer = observation(1, 0., selected=False)[0]['result']
        observer_caps = {**raw_observer, 'actions': ['snapshot']}
        input_caps = {'contract': se_look.DRIVER_CONTRACT, 'action': 'capabilities', 'available': True,
                      'maximumDeltaCounts': 64, 'maximumTimeoutMs': 1000,
                      'injection': 'Skyrim.BSInputEventQueue.MouseMoveEvent'}
        hit_caps = {'contract': hits.CONTRACT, 'action': 'capabilities', 'pid': GAME['pid'],
                    'processCreatedFileTime100ns': GAME['birth'], 'worldEpoch': 2,
                    'installed': True, 'loading': False, 'maxWindowMs': hits.MAX_WINDOW_MS, 'capacity': hits.CAPACITY}
        look = {'world': WORLD, 'devbenchModule': host, 'inputSchemaSha256': digest(schema),
                'inputCapability': input_caps, 'observer': observer}
        hit = {'world': WORLD, 'module': host, 'worldEpoch': 2, 'inputSchemaSha256': digest(hit_schema)}
        rows = list(enumerate([
            tool(hits.TOOL, {'action': 'capabilities'}, hit_caps),
            {'kind': 'engine-hit-capability', **hit},
            {'kind': 'se-look-input-registry', 'registry': tools},
            tool(se_look.TOOL, {'action': 'capabilities'}, input_caps),
            tool('inspect', {'kind': 'extensions'}, registry),
            tool('inspect', {'kind': se_look.PROVIDER, 'action': 'capabilities'}, observer_caps),
            {'kind': 'se-look-capability', **look},
        ], 1))
        state = {'id': RUN, 'port': WORLD['port'], 'initialWorldTransition': {
            'worldGeneration': 1, 'afterGame': GAME, 'scene': {'cell': {'formId': CELL}}},
            'seLookCapability': look, 'engineHitCapability': hit}
        modules = {'game': GAME, 'worldGeneration': 1, 'images': {'devbench.dll': host, se_look.MODULE.casefold(): IMAGE}}
        self.assertEqual(evidence._admission(state, modules, rows), (WORLD, export, observer, schema, hit, 7))
        wrong = copy.deepcopy(modules)
        wrong['images'][se_look.MODULE.casefold()]['sha256'] = '8' * 64
        with self.assertRaisesRegex(ValueError, 'pinned modules'):
            evidence._admission(state, wrong, rows)
        with self.assertRaisesRegex(ValueError, 'original registration'):
            evidence._admission(state, modules, [item for item in rows if item[0] != 5])

    def test_journal_retains_original_native_rows_under_the_exact_step_scope(self):
        slot, _ = aim_archive()
        receipt = '2' * 32
        slot['proof'].update(receiptId=receipt, tool='platform', requestAttempts=1)
        slot.update(lastAttempt=0, seenAttempts=set(), returned={}, native={}, lookRows=[])
        scope = {'receiptId': receipt, 'section': 'steps', 'index': 4, 'requestAttempt': 1}
        original, _ = observation(1, 0., selected=False)
        published = tool('platform', slot['declared']['args'], slot['raw'])
        recorded = [(1, {'kind': 'se-look-input-registry', 'registry': {}}), (2, original),
                    (3, {**original, 'scenarioStep': scope}), (4, {**published, 'scenarioStep': scope})]
        with tempfile.TemporaryDirectory() as temporary:
            journal = Path(temporary) / 'steps.jsonl'
            journal.write_text(''.join(json.dumps(row) + '\n' for _, row in recorded), encoding='utf-8')
            admitted = []
            qualification_steps._read_journal(journal, [slot], se_admissions=admitted)
        self.assertEqual(admitted, recorded[:1])
        self.assertEqual(slot['lookRows'], recorded[2:3])
        self.assertEqual(slot['returned'][1], recorded[-1])
