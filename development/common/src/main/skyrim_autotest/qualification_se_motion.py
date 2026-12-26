"""Validate the original SE movement hold, release and position receipts."""

import math
import re

from . import inspect_extension, se_motion as motion
from .qualification_se_look import _body, _call, _one, _require, request
from .readiness_state import OFFICIAL_MENU_CONTRACT, gameplay_ready
from .semantic_companion import canonical_hash as digest
from .semantic_companion import json_equal


_REGISTRY = {'kind': 'extensions'}
_OBSERVER_CAPS = {'kind': motion.PROVIDER, 'action': 'capabilities'}
_OWNER = re.compile(r'autotest-motion-[0-9a-f]{32}')
_NONCE = re.compile(r'[0-9a-f]{32}')
_CELL = '0x00032AE7'


def tracks_step(slot):
    args = request(slot)
    return args.get('domain') == motion.DOMAIN and args.get('action') == motion.ACTION


def admission_row(row):
    return (row.get('kind') in ('se-motion-input-registry', 'se-motion-capability', 'readiness-api-contract')
            or _call(row, 'inspect', **_REGISTRY) or _call(row, 'inspect', **_OBSERVER_CAPS)
            or _call(row, 'input', action='capabilities'))


def native_row(slot, row):
    kind = row.get('kind')
    outer_result = _call(row, 'platform') and json_equal(row.get('args'), slot['declared'].get('args'))
    return (kind in ('se-motion-held-sample', 'se-motion-sampled-coverage', 'se-motion-completed')
            or kind in ('tool', 'tool-error') and not outer_result)


def _admission(state, modules, rows, cell):
    world = {'game': modules['game'], 'worldGeneration': modules['worldGeneration'],
             'runId': state['id'], 'port': state['port']}
    initial = state['initialWorldTransition']
    _require(json_equal(initial['afterGame'], world['game']) and initial['worldGeneration'] == world['worldGeneration']
             and initial['scene']['cell']['formId'] == cell, 'SE motion requires the original owned world and cell')
    host = modules['images']['devbench.dll']
    image = modules['images'][motion.DLL.casefold()]
    export = motion._export(image['sha256'])
    registry_line, registry = _one(rows, lambda row: row.get('kind') == 'se-motion-input-registry',
                                   'fenced keyboard input registry')
    caps_line, caps = _one(rows, lambda row: _call(row, 'inspect', **_OBSERVER_CAPS), 'SE locomotion capability')
    admitted_line, record = _one(rows, lambda row: row.get('kind') == 'se-motion-capability',
                                  'SE movement admission')
    keyboard = next((row for line, row in reversed(rows)
                     if line < registry_line and _call(row, 'input', action='capabilities')), None)
    registered = next((row for line, row in reversed(rows)
                       if registry_line < line < caps_line and _call(row, 'inspect', **_REGISTRY)), None)
    _require(keyboard is not None and registered is not None and registry_line < caps_line < admitted_line,
             'SE motion lacks ordered native keyboard and observer registration evidence')
    motion.require_input_registry(registry['registry'])
    contract = motion.require_hold_capability(keyboard['result'])
    inspect_extension.require_registration(registered['result'], motion.PROVIDER, export['inputSchema'])
    session, epoch = inspect_extension.require_capabilities(export, caps['result'], world['game'], [{}])
    observer = {'module': image, 'session': session, 'epoch': epoch, 'inputSchemaSha256': digest(export['inputSchema'])}
    expected = {'world': world, 'devbenchModule': host, 'observer': observer,
                'maximumMaxHoldMs': contract['maximumMaxHoldMs'], 'fencedHold': motion.FENCE}
    _require(json_equal(_body(record), expected) and json_equal(state.get('seMotionCapability'), expected),
             'SE motion admission differs from the original registry, capabilities or loaded DLLs')
    return world, export, observer, admitted_line


def _native_samples(rows, context, mode, cell, nonces, previous):
    world, export, admitted, _ = context
    samples = {}
    for line, row in rows:
        if not _call(row, 'inspect', kind=motion.PROVIDER, action='snapshot'):
            continue
        wire = row['args']
        nonce = wire.get('requestNonce')
        _require(type(nonce) is str and _NONCE.fullmatch(nonce) and nonce not in nonces
                 and set(wire) == {'kind', 'action', 'timeoutMs', 'requestNonce'}
                 and inspect_extension._matches(export['inputSchema'], wire),
                 'SE motion snapshot has a replayed nonce or invalid wire request')
        raw = row['result']
        cursor = inspect_extension.snapshot_cursor(export, {}, raw, world['game'], world['worldGeneration'], admitted, nonce)
        inspect_extension.require_fresh_snapshot(previous, cursor)
        sample = motion.observed_sample(raw, cursor, mode)
        _require(sample['cell'] == cell, 'SE motion sample left the original declared cell')
        if previous:
            _require(cursor['clock'] > previous['clock'], 'SE motion producer clock did not advance')
        if samples:
            motion._same_player(sample, next(iter(samples.values())))
        samples[line], previous = sample, cursor
        nonces.add(nonce)
    return samples, previous


def _mapped_key(rows, before_line, control):
    history = [(line, row) for line, row in rows if line < before_line]
    enabled, flag = _one(history, lambda row: _call(row, 'papyrus', action='call', script='Game',
                                                   function='IsMovementControlsEnabled', args=[]),
                         'movement-enable state')
    mapped, key = _one(history, lambda row: _call(row, 'papyrus', action='call', script='Input',
                                                 function='GetMappedKey', args=[control, 0]), 'movement control mapping')
    admitted, caps = _one(history, lambda row: _call(row, 'input', action='capabilities'),
                          'keyboard capability at movement dispatch')
    binding = key['result'].get('returned')
    keyboard = motion.require_hold_capability(caps['result'])
    _require(enabled < mapped < admitted and flag['result'].get('called') is True
             and flag['result'].get('returned') is True and key['result'].get('called') is True
             and type(binding) is int and 1 <= binding <= 255 and any(
                 type(row) is dict and json_equal(row.get('scancode'), binding) and row.get('engineDevice') == 'keyboard'
                 for row in keyboard.get('keys', ())),
             'SE movement lacks the original enabled controls and actual keyboard mapping')
    return binding


def _edges(slot, rows, record, code, down):
    down_line, down_row = down
    request = down_row['args']
    owner = request.get('owner')
    duration = record['requestedDurationSeconds']
    _require(type(owner) is str and _OWNER.fullmatch(owner)
             and json_equal(request, {'action': 'down', 'key': code, 'owner': owner,
                                      'maxHoldMs': math.ceil((duration + motion.CLEANUP_RESERVE) * 1000)})
             and json_equal(request, record['downRequest']) and json_equal(down_row['result'], record['downReceipt']),
             'SE motion down request or original acknowledgement differs')
    generation = motion._edge(down_row['result'], 'down', owner, code)
    up_line, up_row = _one(rows, lambda row: _call(row, 'input', action='up'), 'movement release edge')
    _require(json_equal(up_row['args'], {'action': 'up', 'key': code, 'owner': owner, 'expectedGeneration': generation})
             and json_equal(up_row['args'], record['upRequest']) and json_equal(up_row['result'], record['upReceipt'])
             and down_line < up_line, 'SE motion release does not match the exact native generation')
    motion._edge(up_row['result'], 'up', owner, code, generation)
    _require(down_row['result']['frame'] <= up_row['result']['frame'],
             'SE motion native release frame precedes the press')
    intent, applied, releasing = (record[key] for key in ('downIntentHostNs', 'downAcknowledgedHostNs', 'upIntentHostNs'))
    _require(all(type(value) is int for value in (intent, applied, releasing))
             and slot['started'] <= intent <= applied < releasing <= slot['finished'],
             'SE motion host timestamps fall outside the declared step or are reversed')
    return up_line, owner, generation, applied, releasing


def _verify_brackets(rows, samples, record, down_line, up_line, owner, code, generation, applied, releasing):
    events = [(line, row) for line, row in rows if down_line < line < up_line
              and (line in samples or _call(row, 'input', action='status') or row.get('kind') == 'se-motion-held-sample')]
    held = record['heldSamples']
    _require(type(held) is list and len(events) == 4 * len(held),
             'SE motion lacks exactly one native lease bracket per held sample')
    ceiling, prior = record['downRequest']['maxHoldMs'], applied
    for index, proof in enumerate(held):
        (before_line, before), (sample_line, _), (after_line, after), (_, logged) = events[index * 4:index * 4 + 4]
        _require(_call(before, 'input', action='status') and sample_line in samples
                 and _call(after, 'input', action='status') and logged.get('kind') == 'se-motion-held-sample',
                 'SE motion original lease brackets are out of order')
        before_status = motion.require_status(before['result'])
        after_status = motion.require_status(after['result'])
        left = motion.lease_row(before_status, owner, code, generation)
        right = motion.lease_row(after_status, owner, code, generation)
        started, finished = proof['hostRequestedNs'], proof['hostReceivedNs']
        _require(type(started) is int and type(finished) is int and prior <= started <= finished <= releasing
                 and 0 < right['remainingMs'] <= left['remainingMs'] <= ceiling,
                 'SE motion native lease grew, expired or crossed its host observation window')
        expected = {**samples[sample_line], 'hostRequestedNs': started, 'hostReceivedNs': finished,
                    'leaseGeneration': generation, 'leaseBeforeStatus': before_status, 'leaseAfterStatus': after_status,
                    'leaseBeforeRemainingMs': left['remainingMs'], 'leaseAfterRemainingMs': right['remainingMs']}
        _require(before_line < sample_line < after_line and json_equal(proof, expected)
                 and json_equal(_body(logged), {'actionId': record['actionId'], 'sample': expected}),
                 'SE motion held-sample projection differs from its original native bracket')
        ceiling, prior = right['remainingMs'], finished


def verify(slots, state, modules, admissions):
    matches = [slot for slot in slots if tracks_step(slot)]
    _require(len(matches) == 1, 'Full SE qualification requires exactly one witnessed movement hold')
    verify_series(matches, state, modules, admissions, _CELL)


def verify_series(slots, state, modules, admissions, cell):
    """Replay distinct holds in chronology against one admitted native player."""
    context = _admission(state, modules, admissions, cell)
    cursor, player, prior_generation = None, None, 0
    nonces, owners = set(), set()
    for slot in slots:
        cursor, baseline, owner, generation = _verify_hold(slot, state, context, cell, nonces, cursor, admissions)
        _require(owner not in owners and generation > prior_generation,
                 'SE movement reused an earlier keyboard owner or generation')
        if player is not None:
            motion._same_player(baseline, player)
        owners.add(owner)
        player, prior_generation = baseline, generation
    return context[-1]


def _dispatch_menus(rows, state, admissions):
    line, row = _one(rows, lambda row: _call(row, 'menu', action='list'), 'movement dispatch menus')
    args, result = row['args'], row['result']
    if json_equal(args, {'action': 'list', 'includeFlags': True}):
        _require(result.get('menuObservationContract') != OFFICIAL_MENU_CONTRACT,
                 'SE movement native menu flags were replaced by an official adapter projection')
        return line, row
    _require(json_equal(args, {'action': 'list'}) and result.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT
             and json_equal(result.get('adapterWarnings'), [
                 'includeFlags unavailable in official DevBench; conservative menu names and blockedBy are used']),
             'SE movement plain menu list lacks its original official adapter projection')
    selected = state.get('readinessApi', {})
    selected_line, selected_row = _one(admissions, lambda row: row.get('kind') == 'readiness-api-contract',
                                       'official movement readiness contract')
    _require(selected.get('nativeMenuFlags') is False and selected.get('contract') == OFFICIAL_MENU_CONTRACT
             and selected_line < line and 'scenarioStep' not in selected_row
             and selected_row.get('nativeMenuFlags') is False
             and selected_row.get('contract') == OFFICIAL_MENU_CONTRACT and selected_row.get('gameplayReady') is False,
             'SE movement plain menu list lacks an earlier matching official readiness admission')
    return line, row


def _verify_hold(slot, state, context, cell, nonces, previous, admissions):
    world, _, _, admitted_line = context
    args, record = request(slot), slot['raw']
    rows = slot['motionRows']
    action_id = args['actionId']
    control = motion.CONTROLS[args['direction']]
    _require(slot['proof']['requestAttempts'] == 1 and json_equal(record.get('world'), world)
             and record.get('status') == 'completed' and json_equal(record.get('evidenceVersion'), 1)
             and record.get('commandId') == 'scenario-' + digest(slot['proof']['step'])
             and record.get('actionId') == action_id and record.get('control') == control
             and record.get('locomotion') == args['locomotion']
             and json_equal(record.get('requestedDurationSeconds'), args['durationSeconds'])
             and json_equal(state['seMotionAttempts'].get(action_id), record)
             and not any(key in record for key in ('holdError', 'releaseError', 'recoveryLeaseStatus', 'incompleteSample'))
             and rows and admitted_line < rows[0][0] and rows[-1][0] < slot['proof']['journal']['returnedLine']
             and all(row.get('kind') != 'tool-error' for _, row in rows),
             'SE movement result is not an exact completed scoped native action')
    samples, cursor = _native_samples(rows, context, args['locomotion'], cell, nonces, previous)
    _require(all(row.get('kind') != 'tool' or row.get('tool') in ('menu', 'inspect', 'input', 'papyrus')
                 for _, row in rows), 'SE movement journal includes an unrelated tool call')
    _require(all(row.get('tool') != 'input' or row.get('args', {}).get('action') in
                 ('capabilities', 'status', 'down', 'up') for _, row in rows),
             'SE movement journal includes an unrelated input mutation')
    down = _one(rows, lambda row: _call(row, 'input', action='down'), 'movement press edge')
    down_line, _ = down
    scene_line, scene = _one(rows, lambda row: _call(row, 'inspect', kind='scene'), 'movement dispatch scene')
    menu_line, menu = _dispatch_menus(rows, state, admissions)
    _require(all(row.get('tool') != 'inspect' or line == scene_line or line in samples for line, row in rows)
             and all(row.get('tool') != 'menu' or line == menu_line for line, row in rows)
             and scene_line < menu_line < down_line and gameplay_ready(scene['result'], menu['result'])
             and scene['result']['cell']['formId'] == cell, 'SE movement lacks its original gameplay readiness reads')
    initial_line, initial = _one([(line, row) for line, row in rows if line < down_line],
                                  lambda row: _call(row, 'input', action='status'), 'neutral baseline')
    code = _mapped_key(rows, initial_line, control)
    lookups = [(line, row['args']) for line, row in rows if row.get('tool') == 'papyrus']
    _require(len(lookups) == 4 and all(line < initial_line for line, _ in lookups)
             and [(args.get('script'), args.get('action'), args.get('function')) for _, args in lookups] == [
                 ('Game', 'describe', None), ('Game', 'call', 'IsMovementControlsEnabled'),
                 ('Input', 'describe', None), ('Input', 'call', 'GetMappedKey')],
             'SE movement step contains Papyrus outside its two native control reads')
    up_line, owner, generation, applied, releasing = _edges(slot, rows, record, code, down)
    neutral_line, neutral = _one([(line, row) for line, row in rows if line > up_line],
                                  lambda row: _call(row, 'input', action='status'), 'neutral release')
    initial, neutral = motion.require_status(initial['result']), motion.require_status(neutral['result'])
    baseline = [line for line in samples if line < down_line]
    post = [line for line in samples if line > up_line]
    _require(len(baseline) == 1 and len(post) >= 2 and initial_line < baseline[0] < down_line
             and up_line < neutral_line < post[0] and not initial['held'] and not neutral['held']
             and json_equal(initial, record['baselineKeyboardStatus'])
             and json_equal(neutral, record['releaseKeyboardStatus']) and record.get('keyboardNeutral') is True
             and json_equal(samples[baseline[0]], record['baseline']) and samples[baseline[0]]['moving'] is False,
             'SE motion baseline or release does not match the original neutral keyboard and stationary start')
    settled = [samples[line] for line in post[-2:]]
    _require(json_equal(settled, record['settled']) and motion.settled_pair(*settled),
             'SE motion lacks two original consecutive stable samples after release')
    _verify_brackets(rows, samples, record, down_line, up_line, owner, code, generation, applied, releasing)
    movement = motion._movement(record['heldSamples'], args['minimumTravelGameUnits'])
    sampled = motion.sampled_movement(record)
    completed_line, completed = _one(rows, lambda row: row.get('kind') == 'se-motion-completed',
                                      'SE movement completion')
    coverage_rows = [(line, row) for line, row in rows if row.get('kind') == 'se-motion-sampled-coverage']
    verified_timing = bool(coverage_rows or 'sampledMovement' in record or 'minimumSampledMovementSeconds' in args)
    if verified_timing:
        _require(sampled['acknowledgementToReleaseRequestNs'] >= motion.hold_duration_ns(args['durationSeconds']),
                 'SE movement hold ended before its requested acknowledgement-to-release span')
        _require(sampled['sampledMovementNs'] >= motion.hold_duration_ns(args.get('minimumSampledMovementSeconds', 0)),
                 'SE movement has insufficient original sampled coverage')
        _require(len(coverage_rows) == 1 and neutral_line < coverage_rows[0][0] < post[0]
                 and json_equal(record.get('sampledMovement'), sampled)
                 and json_equal(_body(coverage_rows[0][1]), {'actionId': action_id, 'sampledMovement': sampled}),
                 'SE movement sampled coverage differs from its original lease-bracketed observations')
    _require(post[-1] < completed_line and json_equal(movement, record['movement'])
             and json_equal(_body(completed), {'actionId': action_id, 'movement': movement}),
             'SE movement summary differs from the observed displacement, timing or completion')
    slot['proof']['nativeMovement'] = {
        **movement, 'actionId': action_id, 'control': control, 'locomotion': args['locomotion'],
        'baselineLine': baseline[0], 'downLine': down_line, 'upLine': up_line,
        'neutralLine': neutral_line, 'settledLines': post[-2:],
        'scancode': code, 'leaseGeneration': generation, 'playerHandle': settled[-1]['handle'], 'observerEpoch': settled[-1]['epoch'],
        'sampledMovement': sampled, 'requestedHoldTimingVerified': verified_timing,
    }
    return cursor, samples[baseline[0]], owner, generation
