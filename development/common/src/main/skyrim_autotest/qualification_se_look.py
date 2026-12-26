"""Corroborate the canonical SE aim, pickup and attack from raw native replies."""

import math
import re

from . import engine_hit_witness as hits, inspect_extension, se_gameplay, se_look
from . import se_combat_lane
from .semantic_companion import canonical_hash as digest
from .semantic_companion import json_equal


_NONCE = re.compile(r'[0-9a-f]{32}')
_REGISTRY = {'kind': 'extensions'}
_LOOK_CAPS = {'kind': se_look.PROVIDER, 'action': 'capabilities'}
_CAPS = {'action': 'capabilities'}
_CELL = '0x00032AE7'
_DAGGER = '0x0001397E'
_NPC = '0x00013475'
_ACTIONS = {'look-at-fixture', 'pickup', 'attack', se_combat_lane.ACTION} | se_gameplay.FIXTURES
# Exact producer from the original SE aim qualification at b75234d through ee3e73d.
_LEGACY_COMBAT_AIM_SOURCES = {
    'cc9881642a112daa21577f302e9151fbac5cbf704572061889f60b7a7fa94c33',
    '7f84b91648c5fbda0126df8ee3b8baa0ae34c079a7dd066dd5846828c7dfb575',  # CRLF checkout
}


def _require(answer, reason):
    if not answer:
        raise ValueError(reason)


def _combat_aim_evidence_version(state):
    sources = state.get('executorHashes')
    source = sources.get('se_look.py') if isinstance(sources, dict) else None
    _require(type(source) is str and se_look._SHA256.fullmatch(source),
             'SE combat aim version requires its pinned archived producer')
    return 1 if source in _LEGACY_COMBAT_AIM_SOURCES else se_look.COMBAT_AIM_EVIDENCE_VERSION


def request(slot):
    return slot['declared'].get('args', {}).get('request', {})


def tracks_step(slot):
    args = request(slot)
    return args.get('domain') == se_look.DOMAIN and args.get('action') in _ACTIONS


def admission_row(row):
    return (row.get('kind') in ('se-look-input-registry', 'se-look-capability', 'engine-hit-capability')
            or row.get('kind') == 'tool' and (
                row.get('tool') == 'inspect' and row.get('args') in (_REGISTRY, _LOOK_CAPS)
                or row.get('tool') in (se_look.TOOL, hits.TOOL) and row.get('args') == _CAPS))


def native_row(row, *, slot=None):
    tools = ('inspect', 'input', 'papyrus', se_look.TOOL, hits.TOOL)
    if slot is not None and request(slot).get('action') == se_combat_lane.ACTION:
        tools += ('menu', 'console')
    return (row.get('kind') in ('se-look-activation-target', 'se-gameplay-input', 'engine-hit-verified',
                                'se-combat-lane-intent')
            or row.get('kind') in ('tool', 'tool-error') and row.get('tool') in tools)


def _one(rows, predicate, description):
    matches = [(line, row) for line, row in rows if predicate(row)]
    _require(len(matches) == 1, 'SE qualification lacks one original ' + description)
    return matches[0]


def _call(row, tool, **args):
    observed = row.get('args', {})
    return (row.get('kind') == 'tool' and row.get('tool') == tool and type(observed) is dict
            and all(json_equal(observed.get(name), value) for name, value in args.items()))


def _body(row):
    return {key: value for key, value in row.items() if key not in ('at', 'kind', 'scenarioStep')}


def _numeric_tuple(observed, expected):
    return (type(observed) is list and len(observed) == len(expected)
            and all(type(value) in (int, float) and math.isclose(value, target, rel_tol=1e-12, abs_tol=1e-12)
                    for value, target in zip(observed, expected, strict=True)))


def _admission(state, modules, rows):
    initial = state['initialWorldTransition']
    world = {'runId': state['id'], 'game': modules['game'], 'port': state['port'],
             'worldGeneration': modules['worldGeneration']}
    _require(initial['scene']['cell']['formId'] == _CELL and json_equal(initial['afterGame'], world['game'])
             and json_equal(initial['worldGeneration'], world['worldGeneration']),
             'SE aim requires the exact owned QASmoke world')
    image = modules['images'][se_look.MODULE.casefold()]
    host = modules['images']['devbench.dll']
    export = se_look._export(image['sha256'])
    reg_line, registry = _one(rows, lambda row: row.get('kind') == 'se-look-input-registry', 'SE look input registry')
    cap_line, native_caps = _one(rows, lambda row: _call(row, se_look.TOOL, **_CAPS), 'SE look input capability')
    observer_line, observer_caps = _one(rows, lambda row: _call(row, 'inspect', **_LOOK_CAPS), 'SE aim observer capability')
    look_line, admission = _one(rows, lambda row: row.get('kind') == 'se-look-capability', 'SE aim admission')
    inspect_line, inspect_registry = next(((line, row) for line, row in reversed(rows)
                                          if cap_line < line < observer_line and _call(row, 'inspect', **_REGISTRY)),
                                         (0, None))
    _require(reg_line < cap_line < inspect_line < observer_line < look_line,
             'SE aim capability and original registration are out of order')
    input_schema = se_look.require_input_schema(registry['registry'])
    se_look.require_input_capability(native_caps['result'])
    inspect_extension.require_registration(inspect_registry['result'], se_look.PROVIDER, export['inputSchema'])
    session, epoch = inspect_extension.require_capabilities(export, observer_caps['result'], world['game'], [])
    observer = {'module': image, 'session': session, 'epoch': epoch,
                'inputSchemaSha256': digest(export['inputSchema'])}
    expected = {'world': world, 'devbenchModule': host, 'inputSchemaSha256': digest(input_schema),
                'inputCapability': native_caps['result'], 'observer': observer}
    _require(json_equal(_body(admission), expected) and json_equal(state.get('seLookCapability'), expected),
             'SE aim admission differs from the pinned modules or native capabilities')
    hit_cap_line, hit_caps = _one(rows, lambda row: _call(row, hits.TOOL, **_CAPS), 'native engine hit capability')
    hit_line, hit_admission = _one(rows, lambda row: row.get('kind') == 'engine-hit-capability', 'engine hit admission')
    hit_epoch = hits._envelope(hit_caps['result'], world, 'capabilities')
    hit = {'world': world, 'worldEpoch': hit_epoch, 'module': host,
           'inputSchemaSha256': hits.registry_schema_digest(registry['registry'])}
    caps = hit_caps['result']
    _require(hit_cap_line < hit_line and caps.get('installed') is True and caps.get('loading') is False
             and json_equal(caps.get('maxWindowMs'), hits.MAX_WINDOW_MS) and json_equal(caps.get('capacity'), hits.CAPACITY)
             and json_equal(_body(hit_admission), hit) and json_equal(state.get('engineHitCapability'), hit),
             'SE engine hit admission differs from the exact provider and world')
    return world, export, observer, input_schema, hit, max(look_line, hit_line)


def _look_samples(rows, context, fixture, previous, used_nonces):
    world, export, admitted = context[:3]
    samples = []
    for line, row in rows:
        if not _call(row, 'inspect', **{'kind': se_look.PROVIDER, 'action': 'snapshot'}):
            continue
        wire = row['args']
        nonce = wire.get('requestNonce')
        _require(type(nonce) is str and _NONCE.fullmatch(nonce) and nonce not in used_nonces
                 and wire.get('targetFormId') == fixture['reference']
                 and set(wire) == {'kind', 'action', 'targetFormId', 'requestNonce', 'timeoutMs'}
                 and inspect_extension._matches(export['inputSchema'], wire),
                 'SE aim has a replayed nonce or a different native snapshot request')
        raw = row['result']
        cursor = inspect_extension.snapshot_cursor(export, {'targetFormId': fixture['reference']},
                                                    raw, world['game'], world['worldGeneration'], admitted, nonce)
        inspect_extension.require_fresh_snapshot(previous, cursor)
        if previous:
            _require(cursor['clock'] > previous['clock'], 'SE look producer clock did not advance')
        previous = cursor
        sample = se_look.observed_sample(raw, cursor, fixture, samples[0][1] if samples else None)
        _require(sample['target']['cellFormId'] == _CELL, 'SE aim sample left the owned QASmoke cell')
        used_nonces.add(nonce)
        samples.append((line, sample))
    _require(bool(samples), 'SE qualification lacks original look snapshots for the declared step')
    return samples, previous


def _aim(slot, samples, state, context, used_nonces, *, evidence_version=1, lane=None):
    args, result = request(slot), slot['raw']
    action_id = args['actionId']
    command = 'scenario-' + digest(slot['proof']['step'])
    pulses = result['pulses']
    rows = [(line, row) for line, row in slot['lookRows'] if _call(row, se_look.TOOL, action='pulse')]
    _require(json_equal(result.get('evidenceVersion'), evidence_version),
             'SE aim evidence version differs from the pinned producer and fixture')
    _require(result.get('status') == 'completed'
             and result.get('actionId') == action_id and result.get('commandId') == command
             and result.get('referenceTag') == args['referenceTag'] and json_equal(result.get('world'), context[0])
             and json_equal(state['seLookAttempts'].get(action_id), result)
             and json_equal(result['initial'], samples[0][1]) and len(samples) >= 2
             and json_equal(result['selected'], samples[-1][1]) and all(se_look._selected(s) for _, s in samples[-2:])
             and json_equal(result['aim'], {'selected': True, 'reference': samples[-1][1]['target']['formId']})
             and type(pulses) is list and len(rows) == len(pulses) <= args['maxPulses'],
             'SE aim result does not match the original selected samples and pulse count')
    if lane is not None:
        _require(result.get('aimPolicy') == se_combat_lane.AIM_POLICY and not pulses and len(samples) == 2
                 and all(se_combat_lane.level_selection(sample, lane) for _, sample in samples),
                 'SE level east aim lacks two original level exact-target reads without camera input')
    elif evidence_version == se_look.COMBAT_AIM_EVIDENCE_VERSION:
        _require(all(se_look._combat_centered(sample) for _, sample in samples[-2:]),
                 'SE combat aim lacks two original centered target samples')
    gains, settled, previous = [], 0, 0
    for index, (pulse, (line, native)) in enumerate(zip(pulses, rows, strict=True)):
        wire = native['args']
        nonce = wire.get('requestNonce')
        preceding = [item for item in samples if previous < item[0] < line]
        future = [item for item in samples if item[0] > line and json_equal(item[1], pulse.get('after'))]
        _require(type(nonce) is str and _NONCE.fullmatch(nonce) and nonce not in used_nonces
                 and set(wire) == {'action', 'dx', 'dy', 'expectedCellId', 'requestNonce', 'timeoutMs'}
                 and inspect_extension._matches(context[3], wire)
                 and json_equal(wire['expectedCellId'], int(_CELL, 16))
                 and json_equal(pulse.get('request'), wire) and json_equal(pulse.get('receipt'), native['result'])
                 and pulse.get('status') == 'observed' and preceding and len(future) == 1
                 and future[0][0] <= (rows[index + 1][0] if index + 1 < len(rows) else samples[-2][0])
                 and settled < line,
                 'SE mouse pulse, settled sample or order differs from the original tool replies')
        prior = [item for item in samples if line < item[0] < future[0][0]]
        before, after = preceding[-1][1], future[0][1]
        _require(prior and json_equal(before, pulse['before']) and preceding[-1][0] >= settled,
                 'SE mouse pulse lacks the exact before-sample or two original settle reads')
        se_look.require_mouse_pulse(native['result'], wire)
        used_nonces.add(nonce)
        delta = se_look._angles(after['camera']['forward'], before['camera'])
        preceding_delta = se_look._angles(prior[-1][1]['camera']['forward'], before['camera'])
        expected = ([se_look._CALIBRATION_COUNTS if index == axis else 0 for axis in range(2)]
                    if index < 2 else se_look._counts(se_look._target_error(before), gains))
        _require([wire['dx'], wire['dy']] == expected and _numeric_tuple(pulse.get('cameraDeltaRadians'), delta)
                 and min(math.hypot(*delta), math.hypot(*preceding_delta)) > .0001
                 and math.dist(delta, preceding_delta) <= se_look._SETTLED_ANGLE,
                 'SE mouse pulse lacks the declared rotation and two stable native camera samples')
        if index < 2:
            gains.append(se_look._calibrate(delta, index))
        else:
            _require(se_look._dot(delta, [count * gain for count, gain in zip(expected, gains)]) > 0,
                     'SE native camera rotation did not advance in the calibrated direction')
        settled, previous = future[0][0], line
    _require(not gains or _numeric_tuple(result.get('gainRadiansPerCount'), gains), 'SE aim calibration differs')
    return {'selectedLine': samples[-1][0], 'mousePulses': len(pulses), 'runtimeHandle': samples[-1][1]['target']['runtimeHandle']}


def _tap(slot, samples, world, control, *, evidence_version=1, lane=None):
    rows = slot['lookRows']
    line, original = _one(rows, lambda row: _call(row, 'input', device='keyboard', action='tap'), control + ' input pulse')
    marker, event = _one(rows, lambda row: row.get('kind') == 'se-gameplay-input', control + ' input checkpoint')
    wire, receipt = original['args'], original['result']
    owner, code = 'autotest-' + world['runId'], wire['key']
    _require(set(wire) == {'device', 'action', 'key', 'owner', 'durationMs'} and wire['owner'] == owner
             and type(code) is int and 1 <= code <= 258
             and json_equal(wire['durationMs'], max(10, round(request(slot).get('durationSeconds', .05) * 1000)))
             and event['control'] == control and json_equal(event['request'], wire) and json_equal(event['receipt'], receipt)
             and event.get('gameplayProven') is False and json_equal(receipt, slot['raw']['inputReceipt'])
             and marker > line and len(samples) == 2 and samples[-1][0] < line
             and all(se_look._selected(sample) for _, sample in samples),
             'SE action lacks one owned input pulse and two fresh exact target reads')
    if lane is not None:
        _require(wire['durationMs'] == 100 and all(se_combat_lane.level_selection(sample, lane) for _, sample in samples),
                 'SE attack lacks two original level east pre-input target samples and the single 100 ms pulse')
    elif evidence_version == se_look.COMBAT_AIM_EVIDENCE_VERSION:
        _require(all(se_look._combat_centered(sample) for _, sample in samples),
                 'SE attack lacks two original centered pre-input target samples')
    se_gameplay._verify_keyboard_tap(receipt, code, owner, 'tap')
    for index, sample in samples:
        markers = [(n, row) for n, row in rows if row.get('kind') == 'se-look-activation-target' and row.get('nonce') == sample['nonce']]
        _require(len(markers) == 1 and index < markers[0][0] < line
                 and json_equal(markers[0][1]['target'], sample['target'])
                 and json_equal(markers[0][1]['crosshair'], sample['crosshair'])
                 and json_equal(markers[0][1].get('evidenceVersion', 1), evidence_version)
                 and markers[0][1].get('aimPolicy') == (se_combat_lane.AIM_POLICY if lane is not None else None),
                 'SE dispatch does not retain its exact pre-input crosshair observation')
    mappings = [(n, row) for n, row in rows if n < line
                and _call(row, 'papyrus', action='call', script='Input', function='GetMappedKey')
                and row['args'].get('args') in ([control, 0], [control, 1])]
    _require(mappings and mappings[-1][1]['result'].get('called') is True
             and json_equal(mappings[-1][1]['result'].get('returned'), code)
             and mappings[-1][1]['args']['args'][1] == (0 if code <= 255 else 1),
             'SE activate/attack scan code lacks its observed game control mapping')
    if code > 255:
        _require(len(mappings) == 2 and mappings[0][1]['args']['args'] == [control, 0]
                 and mappings[0][1]['result'].get('called') is True
                 and not hits._integer(mappings[0][1]['result'].get('returned'), 1, 255),
                 'SE mouse fallback lacks the preceding unmapped keyboard response')
    neutral = [n for n, row in rows if n > line and _call(row, 'input', action='status')
               and json_equal(row['result'].get('contract'), se_gameplay.INPUT_CONTRACT)
               and row['result'].get('ready') is True and row['result'].get('held') == []]
    _require(bool(neutral), 'SE gameplay tap has no original neutral release readback')
    return line


def _pickup(slot, samples, fixture, world):
    line = _tap(slot, samples, world, 'Activate')
    result = slot['raw']
    observed = result['consumedReferenceObservation']
    rows = slot['lookRows']
    inventory = [(n, row['result']) for n, row in rows
                 if _call(row, 'inspect', kind='inventory', formId=hits.PLAYER, limit=256)]
    before = [(n, inv) for n, inv in inventory if n < line]
    after = [(n, inv) for n, inv in inventory if n > line]
    _require(before and after, 'SE pickup needs original pre-input and post-input inventory')
    quantities = [se_gameplay._item_count(se_gameplay.require_inventory(raw), _DAGGER)
                  for raw in (before[-1][1], after[-1][1])]
    native_lookup = observed['nativeLookup']
    corroborated = [n for n, row in rows if n > after[-1][0]
                    and _call(row, 'inspect', kind='refs', formId=fixture['reference'])
                    and json_equal(row['result'], native_lookup)]
    _require(quantities == [0, 1] and result['pickup']['reference'] == observed['requestedReference'] == fixture['reference']
             and fixture.get('pickupAttempted') is True
             and [fixture.get('quantityBeforePickup'), fixture.get('quantityAfterPickup')] == quantities
             and json_equal(fixture.get('consumedReferenceObservation'), observed) and observed['consumed'] is True
             and observed['state'] == result['pickup']['worldReferenceState'] and corroborated,
             'SE pickup did not preserve the exact inventory change and consumed reference')
    _require(fixture.get('retiredWorldReference') is (observed['state'] == 'absent'),
             'SE reference retirement differs from its native absence witness')
    if observed['state'] == 'absent':
        _require(json_equal(native_lookup.get('count'), 0) and native_lookup.get('refs') == [],
                 'SE pickup absence was not returned by the native lookup')
    else:
        loaded = [n for n, row in rows if _call(row, 'papyrus', action='call', script='ObjectReference',
                                               function='Is3DLoaded', self={'form': fixture['reference']})
                  and row['result'].get('called') is True and row['result'].get('returned') is False]
        _require(observed['state'] == 'unloaded' and observed.get('loaded3D') is False
                 and json_equal(native_lookup.get('count'), 1) and len(native_lookup['refs']) == 1
                 and native_lookup['refs'][0]['formId'] == fixture['reference']
                 and native_lookup['refs'][0]['base']['formId'] == _DAGGER
                 and any(n > corroborated[-1] for n in loaded), 'SE pickup unload was not natively observed')
    return {'targetLine': samples[-1][0], 'inputLine': line, 'inventoryCounts': quantities}


def _attack(slot, samples, fixture, context, state, *, evidence_version=1, lane=None):
    world, _, _, _, admission, _ = context
    line = _tap(slot, samples, world, 'Right Attack/Block', evidence_version=evidence_version, lane=lane)
    rows, result = slot['lookRows'], slot['raw']
    marker, witnessed = _one(rows, lambda row: row.get('kind') == 'engine-hit-verified', 'verified engine hit')
    recorded = _body(witnessed)
    command = 'scenario-' + digest(slot['proof']['step'])
    hit = result['combat']['engineHit']
    capture = recorded['captureId']
    _require(type(capture) is str and _NONCE.fullmatch(capture) and recorded['commandId'] == command
             and recorded['status'] == 'verified' and recorded['target'] == fixture['reference']
             and recorded['expectedWeapon'] == _DAGGER and json_equal(recorded['world'], world)
             and json_equal(recorded['module'], admission['module'])
             and json_equal(state['engineHitAttempts'].get(command), recorded)
             and json_equal(recorded['nativeTargetReadback'], samples[-1][1])
             and json_equal(recorded['inputReceipt'], result['inputReceipt'])
             and json_equal(recorded['targetIncarnation'], fixture['incarnation'])
             and json_equal(recorded['playerIncarnation']['runtimeHandle'], samples[-1][1]['player']['runtimeHandle'])
             and recorded['playerIncarnation']['sessionId'] == fixture['incarnation']['sessionId']
             and recorded['playerIncarnation']['loadGeneration'] == fixture['incarnation']['loadGeneration'],
             'SE engine hit was not recorded for the exact owned actor, camera target and pulse')
    arm_line, arm = _one(rows, lambda row: _call(row, hits.TOOL, action='arm'), 'native engine hit arm')
    close_line, finish = _one(rows, lambda row: _call(row, hits.TOOL, action='finish'), 'native engine hit finish')
    _require(arm_line < samples[-1][0] < line < close_line < marker
             and set(arm['args']) == {'action', 'captureId', 'targetRef', 'maximumMs'}
             and arm['args']['captureId'] == capture and arm['args']['targetRef'] == fixture['reference']
             and hits._integer(arm['args']['maximumMs'], 100, hits.MAX_WINDOW_MS)
             and json_equal(finish['args'], {'action': 'finish', 'captureId': capture})
             and json_equal(arm['result'], recorded['arm']) and json_equal(finish['result'], recorded['finish']),
             'SE final target sample and one native input must fall inside the exact engine hit capture')
    hits._validate_arm(arm['result'], world, admission, capture, recorded['playerIncarnation']['runtimeHandle'],
                       fixture['reference'], fixture['incarnation']['runtimeHandle'], arm['args']['maximumMs'],
                       frequency=arm['result']['qpcFrequency'])
    event = hits._matched_event(finish['result'], arm['result'], world, recorded['pulseStartQpc'],
                                recorded['finishReturnedQpc'], _DAGGER)
    _require(json_equal(event, hit['event']) and json_equal(event, recorded['event'])
             and hit['captureId'] == capture and hit['worldEpoch'] == finish['result']['worldEpoch']
             and hit['pulseStartQpc'] == recorded['pulseStartQpc'] and hit['closedQpc'] == finish['result']['closedQpc']
             and hit['qpcFrequency'] == arm['result']['qpcFrequency'],
             'SE reported hit differs from the original loss-free native capture')
    health = []
    equipped = [row['result'] for n, row in rows if n < arm_line and _call(row, 'inspect', kind='player')]
    _require(equipped and equipped[-1].get('playerLoaded') is True and se_gameplay._drawn(equipped[-1])[0]
             and equipped[-1]['equipped']['right']['formId'] == _DAGGER
             and equipped[-1]['equipped']['right']['formType'] == 'WEAP',
             'SE engine hit input has no original drawn dagger observation')
    for n, row in rows:
        if not _call(row, 'inspect', kind='refs', formId=fixture['reference']):
            continue
        refs = row['result']['refs']
        _require(len(refs) == 1 and refs[0]['formId'] == fixture['reference'] and refs[0]['base']['formId'] == _NPC,
                 'SE combat health read returned another actor')
        actor = refs[0].get('actor', {})
        if actor.get('alive') is True and actor.get('loaded3D') is True:
            health.append((n, se_gameplay.bounded(actor['health'], 0, 1e7)))
    prior = [value for n, value in health if n < arm_line]
    later = [value for n, value in health if line < n < close_line]
    combat = result['combat']
    before, after = combat['healthBeforePoints'], combat['healthAfterPoints']
    _require(combat['reference'] == fixture['reference'] and len(prior) >= 2 and before >= 1
             and any(json_equal(value, before) for value in prior)
             and abs(prior[-1] - before) <= .01 and later and json_equal(later[-1], after)
             and json_equal(after - before, combat['healthDeltaPoints']) and after - before <= -.01
             and fixture.get('attackAttempted') is True,
             'SE hit lacks independent exact actor health loss after the confirmed input')
    return {'targetLine': samples[-1][0], 'inputLine': line, 'nativeHitLine': close_line,
            'captureId': capture, 'health': [before, after]}


def verify(slots, state, modules, admissions):
    context = _admission(state, modules, admissions)
    combat_aim_version = _combat_aim_evidence_version(state)
    selected = {('create-pickup-fixture', 'cycle-dagger'), ('look-at-fixture', 'cycle-dagger'), ('pickup', 'cycle-dagger'),
                ('create-combat-fixture', 'cycle-target'), ('look-at-fixture', 'cycle-target'), ('attack', 'cycle-target')}
    from .qualification_run import standard_se_scenario

    standard = standard_se_scenario(state.get('scenario'))
    previous, player, used_nonces, fixtures, aimed = None, None, set(), {}, set()
    lane = None
    for slot in (item for item in slots if tracks_step(item)):
        args = request(slot)
        action = args['action']
        if action == se_combat_lane.ACTION:
            _require(standard and lane is None and se_combat_lane.TARGET_TAG not in fixtures
                     and 'cycle-dagger' in aimed, 'SE lane preparation is outside the declared precombat position')
            moves = [item for item in slots if request(item).get('action') == 'move-hold'
                     and request(item).get('actionId') == se_combat_lane.MOVE_ACTION
                     and 'nativeMovement' in item['proof']]
            _require(len(moves) == 1, 'SE lane preparation lacks its one qualified forward movement')
            slot['proof']['nativeLook'] = se_combat_lane.verify(slot, state, context[0], moves[0])
            lane = slot['raw']['lane']
            continue
        tag = args.get('referenceTag') or args['actorTag']
        level = standard and tag == se_combat_lane.TARGET_TAG
        _require((not level or lane is not None) and
                 args.get('aimPolicy') == (se_combat_lane.AIM_POLICY if level and action in ('look-at-fixture', 'attack') else None),
                 'SE fixture aim policy or preceding lane preparation differs from the reviewed scenario')
        _require((action, tag) in selected and slot['proof']['requestAttempts'] == 1,
                 'SE look qualification has an unexpected or repeated action')
        selected.remove((action, tag))
        fixture = state['seGameplayFixtures'][tag]
        _require(type(fixture) is dict and fixture['base'] == (_DAGGER if tag == 'cycle-dagger' else _NPC)
                 and fixture['kind'] == ('pickup' if tag == 'cycle-dagger' else 'combat')
                 and se_look._id(fixture['reference']) and int(fixture['reference'], 16) >> 24 == 0xFF
                 and fixture.get('status') == 'invalidated-by-load' and fixture.get('invalidatedBySaveTag') == 'cycle-checkpoint'
                 and all(json_equal(fixture[key], context[0][key]) for key in ('game', 'runId', 'worldGeneration')),
                 'SE target fixture is outside the exact owned process/world')
        key = (fixture['reference'], fixture['incarnation']['runtimeHandle'])
        rows = slot['lookRows']
        _require(rows and context[-1] < rows[0][0] and rows[-1][0] < slot['proof']['journal']['returnedLine']
                 and all(row.get('kind') != 'tool-error' for _, row in rows),
                 'SE native evidence is outside its qualified declared step')
        if action in se_gameplay.FIXTURES:
            spawn_line, spawned = _one(rows, lambda row: _call(row, 'papyrus', action='call',
                                                              script='ObjectReference', function='PlaceAtMe'),
                                        'SE disposable fixture creation')
            _require(key not in fixtures.values() and spawned['result'].get('called') is True
                     and json_equal(spawned['args'].get('self'), {'form': hits.PLAYER})
                     and json_equal(spawned['args'].get('args'), [{'form': fixture['base']}, 1, False, False])
                     and spawned['result']['returned']['formId'] == fixture['reference']
                     and json_equal(slot['raw']['fixture'], {'created': True, 'reference': fixture['reference'],
                                                             'base': fixture['base'], 'kind': fixture['kind']}),
                     'SE fixture creation does not identify the original native reference and base')
            if any(previous_ref == key[0] for previous_ref, _ in fixtures.values()):
                _require(state['seGameplayFixtures']['cycle-dagger'].get('retiredWorldReference') is True,
                         'SE reused a numeric FormID without a witnessed absence')
            fixtures[tag] = key
            slot['proof']['nativeLook'] = {'creationLine': spawn_line, 'runtimeHandle': key[1]}
            continue
        _require(fixtures.get(tag) == key and (action == 'look-at-fixture' or tag in aimed),
                 'SE input has no preceding exact fixture creation and aim')
        samples, previous = _look_samples(rows, context, fixture, previous, used_nonces)
        current_player = se_look._ref_identity(samples[0][1]['player'])
        _require(player is None or player == current_player, 'SE camera evidence changes player incarnation')
        player = current_player
        aim_version = se_combat_lane.AIM_EVIDENCE_VERSION if level else combat_aim_version
        if action == 'look-at-fixture':
            evidence_version = aim_version if fixture['kind'] == 'combat' else 1
            proof = _aim(slot, samples, state, context, used_nonces, evidence_version=evidence_version,
                         lane=lane if level else None)
            aimed.add(tag)
        elif action == 'pickup':
            proof = _pickup(slot, samples, fixture, context[0])
        else:
            proof = _attack(slot, samples, fixture, context, state, evidence_version=aim_version,
                            lane=lane if level else None)
        slot['proof']['nativeLook'] = proof
    _require(not selected and (not standard or lane is not None),
             'SE qualification is missing declared native lane, aim, pickup or attack evidence')
