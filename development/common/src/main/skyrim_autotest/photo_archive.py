"""Verify original strict SE photo evidence from a retained run, without a game."""

import argparse
import hashlib
import json
import ntpath
from pathlib import Path
import zlib

from . import capture_artifact, capture_events, inspect_extension, inventory_events, owned_saves, save_archive
from . import photography, photography_pose, photography_region, se_photography
from .world_events import WORLD_CHANGES
from .actor_domain import form
from .capture_artifact import image_info
from .qualification_modules import _valid_game, require_image
from .qualification_run import _archived_source_proof, _entries, _PROOF_ERRORS, _require, _RUN_ID
from .qualification_steps import _read_json, read_step_receipt
from .semantic_companion import canonical_hash as digest
from .save_archive import _WORLDS, _checkpoint, _journal, _kind, _one, _tool
from .semantic_companion import json_equal
from .scenarios import validate


_FRAME = 'photography-frame-ready'
_INTENT = 'photography-capture-intent'
_EVENTS = 'photography-capture-events'
_VERIFIED = 'photography-capture-verified'
_ADMISSION_STARTED = 'se-photography-admission-started'
_ADMITTED = 'se-photography-admitted'
_DESCRIPTOR = 'photography-capture-descriptor'
_SE_OBSERVER = 'autotest_se_photography'


def _planned(directory, scenario, section, group, run_id):
    shot_steps = []
    frame = baseline = None
    for index, step in enumerate(scenario[section]):
        args = step.get('args', {})
        if step['tool'] != 'platform':
            continue
        request = args.get('request', {})
        action = request.get('action')
        if ((args.get('operation') == 'input.perform' and action in ('load_game', 'restart_game',
                                                                    'restart_with_fixture_subject_settings'))
                or action == 'restore_fixture_photography_state'):
            frame = None
            continue
        if args.get('operation') != 'object.perform':
            continue
        if request.get('action') == 'frame_fixture_actor':
            frame = index if request['framing']['comparisonGroup'] == group else None
            if baseline is None:
                baseline = frame
        elif request.get('action') == 'capture_fixture_photo' and frame is not None:
            shot_steps.append((index, frame, photography.name(request['photoId'])))
    ids = {photo_id for _, _, photo_id in shot_steps}
    _require(baseline is not None and 1 <= len(shot_steps) <= 32 and len(ids) == len(shot_steps),
             'No bounded group of unique declared photo steps for this comparison')
    selected = {baseline, *(index for index, _, _ in shot_steps), *(frame for _, frame, _ in shot_steps)}
    slots = {}
    for index in sorted(selected):
        paths = list(directory.glob(f'scenario-step-{section}-{index:03d}-*.receipt.json'))
        _require(len(paths) == 1, f'Expected one original photo or frame receipt for {section}:{index}')
        slot = read_step_receipt(directory, paths[0], section, index, scenario[section][index], run_id)
        _require(slot['proof']['requestAttempts'] == 1, 'A photography action requires one original attempt')
        slots[index] = slot
    _require(all(left['finished'] <= right['started'] for left, right in zip(slots.values(), list(slots.values())[1:])),
             'Photo and frame receipts overlap or are out of order')
    return baseline, shot_steps, slots


def _retain(row, selected):
    return (row['kind'] in (_ADMISSION_STARTED, _ADMITTED, _DESCRIPTOR, _FRAME, _INTENT, _EVENTS, _VERIFIED)
            or _tool(row, 'inspect', kind='extensions') or _tool(row, 'capture', kind='extensions')
            or _tool(row, 'inspect', kind=_SE_OBSERVER, action='capabilities')
            or _tool(row, 'inspect', kind='world_observer', action='capabilities')
            or _tool(row, 'camera', action='get')
            or (_tool(row, 'inspect', action='snapshot') and row['args'].get('kind') in (_SE_OBSERVER, 'world_observer')
                and set(row['args']) <= {'kind', 'action', 'timeoutMs', 'requestNonce'})
            or selected and any(_tool(row, name) for name in ('inspect', 'camera', 'capture')))


def _reply(scoped, slot, marker_line):
    line, row = _one(scoped, lambda row: _tool(row, 'platform'), 'photography platform result')
    _require(marker_line < line and row['kind'] == 'tool'
             and json_equal(row['args'], slot['declared']['args']) and json_equal(row['result'], slot['raw']),
             'Photo or frame step does not match its original platform result')
    return line


def _admission_reply(rows, tool, **args):
    line, row = _one(rows, lambda row: _tool(row, tool, **args), tool + ' ' + str(args))
    _require(row['kind'] == 'tool' and json_equal(row['args'], args), 'Provider admission request differs')
    return line, row['result']


def _admission_interval(rows, line, admission):
    start_line, marker = next((entry for entry in reversed(rows) if entry[0] < line
                              and entry[1]['kind'] in (_ADMISSION_STARTED, _ADMITTED)), (0, {}))
    scope = admission.get('scenarioStep')
    _require(marker.get('kind') == _ADMISSION_STARTED and json_equal(marker.get('context'), admission['context'])
             and json_equal(marker.get('scenarioStep'), scope),
             'SE photography provider admission lacks an original same-world start')
    return start_line, [(n, row) for n, row in rows
                        if start_line < n < line and json_equal(row.get('scenarioStep'), scope)]


def _require_replacement_sessions(rows, state, replaced, world, definition, policy, current):
    prior_line, prior = next((entry for entry in reversed(rows) if entry[0] < replaced['stopLine']
                              and entry[1]['kind'] == _ADMITTED), (0, {}))
    context = prior.get('context', {})
    _require(prior_line and _valid_game(context.get('game')) and not json_equal(context['game'], world['game'])
             and context.get('policySha256') == world['policySha256']
             and type(context.get('worldGeneration')) is int
             and 1 <= context['worldGeneration'] <= replaced['beforeWorldGeneration'],
             'Replacement photography lacks a prior provider admission in a different owned process')
    start, original = _admission_interval(rows, prior_line, prior)
    world_line, marker = next((entry for entry in reversed(rows) if entry[0] < start
                               and entry[1]['kind'] in _WORLDS), (0, {}))
    transition = marker.get('transition', {})
    _, guard = next((entry for entry in reversed(rows) if world_line < entry[0] < prior_line
                     and entry[1]['kind'] == inventory_events.VALIDATED), (0, {}))
    _require(world_line and transition.get('completed') is True
             and json_equal(transition.get('afterGame'), context['game'])
             and json_equal(transition.get('worldGeneration'), context['worldGeneration'])
             and json_equal(guard.get('game'), context['game'])
             and json_equal(guard.get('port'), context['port'])
             and json_equal(guard.get('generation'), context['worldGeneration'])
             and any(item.get('role') == 'game' and json_equal(item.get('identity'), context['game'])
                     for item in state.get('owned', ())),
             'Prior photography provider admission has no exact owned process and listener guard')
    for key, exported, requests in (('camera', definition, [{}]),
                                    ('observer', policy['observer'], [se_photography.pose_query(policy)])):
        _, capabilities = _admission_reply(original, 'inspect', kind=exported['provider'], action='capabilities')
        token, epoch = inspect_extension.require_capabilities(exported, capabilities, context['game'], requests)
        _require(token == prior[key]['session'] and json_equal(epoch, prior[key]['epoch'])
                 and token != current[key]['session'],
                 'Replacement photography reused a provider session or lacks its original prior capabilities')


def _admission(rows, state, cutoff, policy, intent, load_proof):
    expected = {key: intent[key] for key in ('game', 'port', 'worldGeneration')}
    expected['policySha256'] = digest(policy)
    line, marker = _one([(n, row) for n, row in rows if n < cutoff],
                        lambda row: row['kind'] == _ADMITTED and json_equal(row.get('context'), expected),
                        'SE photography provider admission in the exact world')
    prior, admitted_rows = _admission_interval(rows, line, marker)
    descriptor_line, descriptor = _one(admitted_rows, _kind(_DESCRIPTOR), 'strict capture tool descriptor')
    capture_events.validate_descriptor({'tools': [descriptor['descriptor']]})
    provider = state['configuration']['photography']['captureProvider']
    _require(marker.get('captureProvider') == provider, 'Admitted capture provider differs from the configured one')
    for name, configured, image in (
        ('devbench.dll', policy['devbenchSha256'], marker['devbench']),
        ('autotestsephotographyobserver.dll', policy['readbackSha256'], marker['camera']['module']),
        (policy['observer']['providerModule']['basename'].casefold(), policy['observer']['providerModule']['sha256'],
         marker['observer']['module']),
        (policy['capture']['basename'].casefold(), policy['capture']['sha256'], marker['capture']),
    ):
        require_image(name, configured, image)
    definition = se_photography.export(policy['readbackSha256'], regional='regionProjection' in policy)
    registry_line, registry = _admission_reply(admitted_rows, 'inspect', kind='extensions')
    for key, exported, requests in (('camera', definition, [{}]),
                                    ('observer', policy['observer'], [se_photography.pose_query(policy)])):
        inspect_extension.require_registration(registry, exported['provider'], exported['inputSchema'])
        capabilities_line, capabilities = _admission_reply(admitted_rows, 'inspect', kind=exported['provider'],
                                                            action='capabilities')
        binding = marker[key]
        session, epoch = inspect_extension.require_capabilities(exported, capabilities, expected['game'], requests)
        _require(registry_line < capabilities_line < descriptor_line and session == binding['session']
                 and json_equal(epoch, binding['epoch']) and binding['inputSchemaSha256'] == digest(exported['inputSchema']),
                 'Provider admission does not match its original capabilities, session or schema')
        if key == 'camera' and 'regionProjection' in policy:
            _require(capabilities.get('regionProjection') == photography_region.CAPABILITY
                     and binding.get('capabilities') == {'regionProjection': photography_region.CAPABILITY},
                     'Original camera registration did not admit regional projection')
    capture_line, capture_registry = _admission_reply(admitted_rows, 'capture', kind='extensions')
    _require(descriptor_line < capture_line, 'Capture registration was read before the strict descriptor')
    se_photography.require_capture_registration(capture_registry, provider, policy['capture'])
    admission = {'line': line, 'descriptorLine': descriptor_line, 'definition': definition, 'provider': provider,
                 'camera': marker['camera'], 'observer': marker['observer'], 'context': expected, 'runId': state['id']}
    if load_proof:
        original_load = load_proof['load']
        bound = {'ordinal': original_load['ordinal'], 'saveTag': load_proof['saveTag'],
                 'beforeWorldGeneration': original_load['beforeWorld']['worldGeneration'],
                 'worldGeneration': original_load['worldGeneration'],
                 'completionCursor': original_load['afterWorld']['cursor']}
        replacement = load_proof.get('processReplacement')
        if replacement:
            bound['restartOrdinal'] = replacement['ordinal']
        _require(original_load['completedLine'] < prior and json_equal(marker.get('ownedLoad'), bound),
                 'SE photography admission is not bound to the preceding verified owned load')
        if replacement:
            _require_replacement_sessions(rows, state, replacement, expected, definition, policy, marker)
        projected_line, projected = _one(
            admitted_rows, lambda row: _tool(row, 'inspect', kind=_SE_OBSERVER, action='snapshot'),
            'native camera re-admission snapshot')
        camera_wire, camera_raw = projected['args'], projected['result']
        _require(projected['kind'] == 'tool' and set(camera_wire) == {'kind', 'action', 'requestNonce', 'timeoutMs'}
                 and inspect_extension._matches(definition['inputSchema'], camera_wire)
                 and json_equal(marker['initialSample'], camera_raw['sample']),
                 'Camera re-admission seed differs from its original snapshot')
        se_photography.validate_snapshot(camera_raw, '0x00000014')
        admission['cameraSeed'] = inspect_extension.snapshot_cursor(
            definition, {}, camera_raw, expected['game'], expected['worldGeneration'],
            marker['camera'], camera_wire['requestNonce'])
        observer_line, row = _one(
            admitted_rows, lambda row: _tool(row, 'inspect', kind='world_observer', action='snapshot'),
            'native World Observer re-admission snapshot')
        wire = row['args']
        _require(capture_line < projected_line < observer_line and row['kind'] == 'tool'
                 and set(wire) == {'kind', 'action', 'timeoutMs'}
                 and inspect_extension._matches(policy['observer']['inputSchema'], wire),
                 'World Observer re-admission did not take the original read-only snapshot')
        camera_line, reply = _admission_reply(admitted_rows, 'camera', action='get')
        _require(observer_line < camera_line, 'Expected normal camera after the new World Observer sample')
        se_photography.validate_camera(reply, False)
        cursor = inspect_extension.snapshot_cursor(policy['observer'], {}, row['result'], expected['game'],
                                                   expected['worldGeneration'], marker['observer'], None)
        admission['ownedLoad'] = bound
        _observer_epoch(rows, admitted_rows, observer_line, cursor, admission)
        _require(json_equal(marker.get('observerSeed'), cursor), 'Owned load observer seed differs from the native snapshot')
        admission['observerSeed'] = cursor
    else:
        _require('ownedLoad' not in marker, 'Initial-world photo admission claims owned-load evidence')
    return admission


def _native(scoped, readback, reference, region, admission, *, before=None, after=0):
    line, row = _one([(n, row) for n, row in scoped if after < n and (before is None or n < before)],
                     lambda row: _tool(row, 'inspect', kind=_SE_OBSERVER, action='snapshot')
                     and json_equal(row.get('result'), readback), 'flat-camera native sample')
    wire = row['args']
    requested = {'actor': reference}
    if region:
        requested['region'] = photography_region.wire(region)
    _require(row['kind'] == 'tool'
             and all(json_equal(wire.get(key), value) for key, value in requested.items())
             and set(wire) == {*requested, 'kind', 'action', 'requestNonce', 'timeoutMs'}
             and inspect_extension._matches(admission['definition']['inputSchema'], wire),
             'Native camera request does not match the exact actor and projection region')
    world = admission['context']
    cursor = inspect_extension.snapshot_cursor(admission['definition'], requested, readback, world['game'],
                                               world['worldGeneration'], admission['camera'], wire['requestNonce'])
    se_photography.validate_snapshot(readback, reference)
    return line, cursor


def _pose(rows, scoped, stored, incarnation, reference, admission, policy, *, after, before):
    relevant = [(n, row) for n, row in scoped if after < n < before]
    exported = policy['observer']
    request = photography_pose._request(reference, policy['pose']['bones'])
    sequence = stored['sample']['sequence']
    line, source = _one(relevant, lambda row: _tool(row, 'inspect', kind='world_observer', action='snapshot')
                        and json_equal(row.get('result', {}).get('sampleId'), sequence), 'native World Observer pose')
    wire, raw = source['args'], source['result']
    _require(source['kind'] == 'tool'
             and json_equal(wire, {'kind': exported['provider'], 'action': 'snapshot', 'timeoutMs': wire['timeoutMs'],
                                   **request})
             and inspect_extension._matches(exported['inputSchema'], wire),
             'Original World Observer query differs from the configured pose')
    world = admission['context']
    cursor = inspect_extension.snapshot_cursor(exported, request, raw, world['game'], world['worldGeneration'],
                                               admission['observer'], None, {int(reference, 16): incarnation})
    _observer_epoch(rows, relevant, line, cursor, admission)
    original = photography_pose.measurement(raw, cursor, reference, incarnation, admission['observer'])
    _require(json_equal(original, stored), 'Archived pose differs from the original World Observer snapshot')
    return line, cursor


def _observer_epoch(rows, scoped, line, cursor, admission):
    world = admission['context']
    guard_line, guard = next((entry for entry in scoped if entry[0] > line
                              and entry[1]['kind'] == inventory_events.VALIDATED), (0, {}))
    boundary, marker = next((entry for entry in reversed(rows) if entry[0] < line
                             and entry[1]['kind'] in _WORLDS), (0, {}))
    transition = marker.get('transition', {})
    _require(boundary and guard_line and json_equal(guard.get('game'), world['game'])
             and json_equal(guard.get('generation'), world['worldGeneration'])
             and json_equal(transition.get('afterGame'), world['game'])
             and json_equal(transition.get('worldGeneration'), world['worldGeneration']),
             'Original pose has no guard in its completed world')
    load = admission.get('ownedLoad')
    if load:
        _require(marker['kind'] == 'owned-load-completed' and json_equal(guard.get('port'), world['port'])
                 and transition['ordinal'] == load['ordinal']
                 and transition['saveTag'] == load['saveTag'] and transition['cursor'] == load['completionCursor'],
                 'World Observer sample does not follow the verified owned load')
    envelopes = [(n, row) for n, row in rows if boundary < n < guard_line
                 and row['kind'] == inventory_events.ENVELOPE and 'transitionKey' in row]
    if load:
        _require(all(row['transitionKey'] == 'ownedLoadTransition' and row.get('runId') == admission['runId']
                     and json_equal(row.get('port'), world['port']) and json_equal(row.get('loadOrdinal'), load['ordinal'])
                     and json_equal(row.get('restartOrdinal'), load.get('restartOrdinal')) for _, row in envelopes),
                 'World Observer lifecycle envelopes do not belong to the verified owned load')
        guards = [(n, row) for n, row in rows if boundary < n <= guard_line
                  and row['kind'] == inventory_events.VALIDATED]
        anchor = {'cursor': transition['cursor'], 'game': world['game'], 'generation': world['worldGeneration']}
        _, _, native_events = inventory_events._window(sorted(envelopes + guards),
                                                        (boundary, anchor), (guard_line, guard))
        _require(not any(owned_saves.lifecycle(event) in WORLD_CHANGES
                         for event in native_events), 'World Observer sample crossed a subsequent game load')
    else:
        native_events = [event for _, row in envelopes if row['transitionKey'] == _WORLDS[marker['kind']]
                         for event in row['envelope']['events']]
    finished_events = transition['observerLifecycleEvents'] if load else transition['events']
    lifecycle = max((event for event in [*finished_events, *native_events]
                     if event.get('topic') == 'world_observer.lifecycle' and type(event.get('seq')) is int
                     and 0 < event['seq'] <= guard['cursor']), key=lambda event: event['seq'], default={})
    cursor['observerLifecycleSequence'] = inspect_extension._require_observer_lifecycle(
        lifecycle, cursor, marker['kind'] == 'owned-load-completed' or transition.get('mode') == 'fixture')


def _verify_load_row(directory, line, row, journal):
    scope = row['scenarioStep']
    proof = save_archive.verify(directory, scope['section'], scope['index'])
    if proof['status'] != 'verified':
        raise ValueError('Photo owned-load proof rejected: ' + proof['reason'])
    _require(journal == proof['journalSha256'] and line == proof['load']['completedLine'],
             'Photo owned-load proof does not match the original journal and completion')
    return proof


def _loaded_world(directory, rows, state, before, intent, journal):
    if intent['transitionKey'] != 'ownedLoadTransition':
        return None
    line, row = _one([(line, row) for line, row in rows if line < before],
                     lambda row: row['kind'] == 'owned-load-completed'
                     and json_equal(row.get('transition', {}).get('worldGeneration'), intent['worldGeneration']),
                     'completed owned load for the photography world')
    proof = _verify_load_row(directory, line, row, journal)
    load = proof['load']
    after = load['afterWorld']
    _require(all(json_equal(after[key], intent[key]) for key in ('game', 'port', 'worldGeneration', 'transitionKey'))
             and after['cursor'] <= intent['cursor'],
             'Photo world does not match the original owned load')
    game = intent['game']
    replacement_history = save_archive._restart_for_game(state, game)
    if 'restart' in load or replacement_history:
        replacement_line, replacement_row = _one(
            [(n, row) for n, row in rows if n <= line],
            lambda row: row['kind'] == 'owned-load-completed'
            and row.get('transition', {}).get('restartRequested') is True
            and json_equal(row['transition'].get('afterGame'), game),
            'completed restart that certified the photography process')
        source = proof
        if replacement_line != line:
            source = _verify_load_row(directory, replacement_line, replacement_row, journal)
            _require('restart' not in load and replacement_line < load['intentLine']
                     and source['load']['worldGeneration'] <= load['beforeWorld']['worldGeneration']
                     and json_equal(load['beforeWorld']['game'], game)
                     and json_equal(load['beforeWorld']['port'], after['port']),
                     'Photo load does not follow the certified replacement on the same listener')
        replacement = source['load']
        certified = replacement.get('restart')
        _require(replacement_history is not None and certified is not None
                 and json_equal(certified['game'], game)
                 and json_equal(certified['ordinal'], replacement_history['ordinal'])
                 and json_equal(replacement['afterWorld']['port'], after['port']),
                 'Photo world lacks the original certificate for the replacement process and listener')
        proof['processReplacement'] = {**certified, 'completedLine': replacement_line,
                                       'beforeWorldGeneration': replacement['beforeWorld']['worldGeneration']}
    else:
        _require(json_equal(load['beforeWorld']['game'], game), 'Photo load lacks a verified process replacement')
    return proof


def _lighting(scoped, *, after, before):
    _, row = _one([(n, row) for n, row in scoped if after < n < before],
                  lambda row: _tool(row, 'inspect', kind='lights'), 'scene lighting measurement')
    _require(row['kind'] == 'tool' and json_equal(row['args'], {'kind': 'lights', 'scope': 'scene', 'limit': 128}),
             'Original lighting request differs')
    return photography.lighting_measurement(row['result'])


def _frame(rows, scoped, slot, baseline, admission, policy):
    ready_line, marker = _one(scoped, _kind(_FRAME), 'framed camera and pose evidence')
    returned_line = _reply(scoped, slot, ready_line)
    command_line, command = _one(scoped, lambda row: _tool(row, 'camera', action='drive'), 'fixed camera drive')
    request = slot['declared']['args']['request']
    framing, raw = request['framing'], slot['raw']['nativePhotography']
    reference = form(raw['actor']['reference'])
    region = framing.get('region')
    line, sample = _native(scoped, raw, reference, region, admission, before=ready_line, after=command_line)
    camera_line, camera = next((entry for entry in scoped if line < entry[0] < ready_line
                                and _tool(entry[1], 'camera', action='get')), (0, {}))
    _require(command_line < line < camera_line < ready_line < returned_line
             and command['kind'] == camera['kind'] == 'tool'
             and marker['group'] == framing['comparisonGroup'] and json_equal(marker['actor'], request['actor'])
             and json_equal(marker['command'], command['args']) and marker['readbackSha256'] == digest(raw)
             and json_equal(marker['incarnation']['runtimeHandle'], raw['actor']['runtimeHandle']),
             'Framed camera or actor differs from the original camera commands and snapshot')
    observed = camera['result']
    se_photography.validate_camera(observed, True)
    _require(observed.get('camAngles') == 'freeCameraState' and all(
        photography.close_numbers(command['args'][key], observed[field], 1e-3)
        for key, field in (('x', 'camX'), ('y', 'camY'), ('z', 'camZ'), ('pitch', 'camPitch'), ('yaw', 'camYaw'))),
        'Native camera coordinates differ from the fixed comparison command')
    pose_line, pose_sample = _pose(rows, scoped, marker['pose'], marker['incarnation'], reference, admission, policy,
                                  after=camera_line, before=ready_line)
    lights = _lighting(scoped, after=camera_line, before=pose_line)['sampledSceneLights']
    _require(digest(lights) == marker['lightsSha256'], 'Framed lights differ from their original observation')
    optical = photography.camera_signature(raw)
    evidence = None
    if region:
        photography_region.require_policy(region, policy)
        photography_region.require_pose(raw, region, marker['pose'], policy['pose']['translationTolerance'])
        evidence = photography_region.measure(raw, region, framing['marginFraction'],
                                              baseline['region'] if baseline else None)
        _require(json_equal(evidence, slot['raw'].get('regionEvidence')), 'Frame regional metrics differ from the native projection')
    else:
        _require(photography.in_frame(raw, framing['marginFraction']), 'Original whole-actor frame is outside its margin')
    if baseline:
        _require(json_equal(framing, baseline['framing']) and json_equal(marker['actor'], baseline['actor'])
                 and json_equal(marker['incarnation'], baseline['incarnation'])
                 and json_equal(command['args'], baseline['command'])
                 and photography.close_numbers(optical, baseline['projection'])
                 and photography.close_numbers(lights, baseline['lights'])
                 and photography_pose.matches(baseline['pose'], marker['pose'], policy['pose']),
                 'Comparison frame changed its actor, pose, command, camera or lighting')
    return {'line': ready_line, 'nativeLine': line, 'cameraLine': camera_line,
            'receipt': slot['proof'], 'sample': sample, 'framing': framing, 'projection': optical,
            'region': evidence, 'reference': reference, 'actor': marker['actor'], 'incarnation': marker['incarnation'],
            'command': command['args'], 'actorState': raw['actor'], 'pose': marker['pose'],
            'poseLine': pose_line, 'poseSample': pose_sample, 'lights': lights}


def _capture_window(rows, scoped, state, request_line, captured_line, intent, window):
    source = {key: intent[key] for key in ('transitionKey', 'game', 'worldGeneration', 'port', 'cursor')}
    start_line, _ = _checkpoint(rows, scoped, request_line, source, state)
    after_line, _ = _checkpoint(rows, scoped, captured_line, {**source, 'cursor': window['cursorAfter']}, state)
    _require(start_line < request_line < after_line < captured_line, 'Photo lacks both original world guards around capture')
    original = [(n, row) for n, row in rows if start_line < n <= after_line
                and row['kind'] in (inventory_events.ENVELOPE, inventory_events.VALIDATED)
                and (row['kind'] == inventory_events.VALIDATED or 'transitionKey' in row)]
    _require(original and all(item in scoped for item in original), 'Capture guard evidence left the original step attempt')
    anchor = {'cursor': intent['cursor'], 'game': intent['game'], 'generation': intent['worldGeneration']}
    _, end, batch = inventory_events._window(original, (start_line, anchor),
                                            (after_line, {**anchor, 'cursor': window['cursorAfter']}))
    recomputed = capture_events.event_window(intent, end, batch)
    _require(json_equal(recomputed, window), 'Capture event interval differs from the original native stream')
    return recomputed, [start_line, after_line]


def _original(directory, state, slot, metadata, req, provider):
    photo_id = req['photoId']
    filename = 'photo-' + photo_id + '.json'
    artifact = slot['raw']['artifact']
    entry, pin = _read_json(directory / filename)
    _require(artifact.get('status') == 'verified' and artifact.get('metadataName') == filename
             and state['photography']['photos'].get(photo_id) is not None
             and json_equal(state['photography']['photos'][photo_id], artifact)
             and json_equal(artifact, {**entry, 'metadataName': filename, 'metadataSha256': pin})
             and metadata.get('metadataSha256') == pin and artifact.get('sha256') == metadata.get('imageSha256'),
             'Photograph metadata is missing or differs from its original step and run record')
    root = directory / 'photography-artifacts'
    path = root / 'photography' / 'original' / (photo_id + '.png')
    data = capture_artifact.read(path, root)
    receipt = entry['receipt']
    info = image_info(data)
    actual = hashlib.sha256(data).hexdigest()
    _require(actual == entry['sha256'] and json_equal(len(data), entry['bytes'])
             and info['format'] == 'png' and info['width'] >= req['minimumWidthPixels']
             and info['height'] >= req['minimumHeightPixels'] and json_equal(info, entry['imageInfo'])
             and receipt.get('provider') == provider and receipt.get('ok') is True
             and receipt.get('uiExcluded') is True and receipt.get('inconclusive') is False
             and not receipt.get('degraded') and receipt.get('sceneMismatch') is False,
             'Original PNG or strict HUD-free provider receipt differs from the accepted photo')
    se_photography.validate_capture_receipt(receipt, photo_id, len(data), info)
    return entry, info, {'file': path.relative_to(directory).as_posix(), 'sha256': actual,
                         'metadataFile': filename, 'metadataSha256': pin}


def _comparison(entry, frame, baseline, info, policy):
    start, end = entry['before'], entry['after']
    region, margin = frame['framing'].get('region'), frame['framing']['marginFraction']
    _require(json_equal(entry['actorSelector'], frame['actor'])
             and json_equal(start['incarnation'], frame['incarnation']) and json_equal(end['incarnation'], frame['incarnation'])
             and all(form(sample['actor']['reference']) == frame['reference'] for sample in (start, end))
             and form(start['cell']) == form(end['cell']),
             'Photo actor, incarnation or cell differs across the comparison bracket')
    regional = {}
    for label, record, pose in (('before', start, entry['poseBefore']), ('after', end, entry['poseAfter'])):
        raw = record['nativePhotography']
        _require(photography.same_pose(frame['actorState'], raw['actor'])
                 and json_equal(raw['actor']['runtimeHandle'], frame['incarnation']['runtimeHandle'])
                 and photography.close_numbers(photography.camera_signature(raw), baseline['projection'])
                 and photography_pose.matches(baseline['pose'], pose, policy['pose']),
                 'Photo camera, actor pose or sampled lighting differs from the comparison baseline')
        if region:
            photography_region.require_pose(raw, region, pose, policy['pose']['translationTolerance'])
            regional[label] = photography_region.measure(raw, region, margin, baseline['region'])
        else:
            _require(photography.in_frame(raw, margin), 'Original whole-actor projection violates its frame margin')
    _require(photography.close_numbers(start['lighting']['sampledSceneLights'], baseline['lights'])
             and photography_pose.matches(entry['poseBefore'], entry['poseAfter'], policy['pose'])
             and photography.close_numbers(start['lighting']['sampledSceneLights'], end['lighting']['sampledSceneLights']),
             'Sampled skeleton pose or lighting drift exceeds the capture interval tolerance')
    if region:
        photography_region.require_original(info, region)
        regional['acrossCaptureDriftPixels'] = photography_region.compare(regional['after'], regional['before'], region)
        _require(json_equal(regional, entry.get('regionEvidence')), 'Archived regional metrics differ from the original camera samples')
    return regional


def _shot(directory, rows, scoped, state, slot, photo_id, frame, baseline, admission, policy):
    intent_line, dispatch = _one(scoped, _kind(_INTENT), 'strict photography capture intent')
    capture_line, capture = _one(scoped, lambda row: _tool(row, 'capture', checkpointId=photo_id), 'strict native capture request')
    events_line, events = _one(scoped, _kind(_EVENTS), 'capture lifecycle evidence')
    complete_line, complete = _one(scoped, _kind(_VERIFIED), 'verified photo hash receipt')
    _reply(scoped, slot, complete_line)
    req = slot['declared']['args']['request']
    entry, info, artifact = _original(directory, state, slot, complete, req, admission['provider'])
    intent, wire, receipt = entry['captureIntent'], capture['args'], entry['receipt']
    preserved = ntpath.join(wire['outDir'], 'photography', 'original', photo_id + '.png')
    _require(frame['line'] < intent_line < capture_line < events_line < complete_line and capture['kind'] == 'tool'
             and all(row['photoId'] == photo_id for row in (dispatch, events, complete))
             and dispatch['group'] == complete['group'] == entry['group'] == frame['framing']['comparisonGroup']
             and json_equal(entry['actorSelector'], req['actor'])
             and entry['runId'] == state['id'] and json_equal(entry['gameIdentity'], intent['game'])
             and all(json_equal(intent[key], admission['context'][key]) for key in ('game', 'port', 'worldGeneration'))
             and intent['checkpointId'] == photo_id and intent['expectedCellFormID'] == int(form(entry['before']['cell']), 16)
             and json_equal(dispatch['intent'], intent) and json_equal(dispatch['request'], wire)
             and json_equal(capture['result'], receipt) and json_equal(events['window'], entry['captureWindow'])
             and json_equal(wire, {'kind': admission['provider'], 'allowNative': False, 'excludeUi': True,
                                  'checkpointId': photo_id, 'recording': 'photography', 'variant': 'original',
                                  'outDir': wire['outDir'], 'resolveRealPath': True, 'runId': intent['runId'],
                                  'requireProviderEvent': True, 'timeoutMs': wire['timeoutMs']})
             and type(wire['timeoutMs']) is int and 1 <= wire['timeoutMs'] <= 8000
             and ntpath.isabs(wire['outDir']) and ntpath.basename(wire['outDir']) == 'photography-artifacts'
             and all(ntpath.normcase(ntpath.normpath(path)) == ntpath.normcase(ntpath.normpath(preserved))
                     for path in (entry['image'], receipt['path'])),
             'Original capture intent, tool arguments, event receipt or saved path does not agree')
    window, guard_lines = _capture_window(rows, scoped, state, intent_line, events_line, intent, events['window'])
    _require(guard_lines[1] > capture_line, 'Final capture guard precedes the native capture reply')
    renderer = capture_events.verify(intent, window, receipt, info)
    _require(json_equal(renderer, entry['rendererEvidence']), 'Original renderer event proof differs from saved metadata')
    region = frame['framing'].get('region')
    before_line, before_sample = _native(scoped, entry['before']['nativePhotography'], frame['reference'], region,
                                         admission, before=intent_line)
    after_line, after_sample = _native(scoped, entry['after']['nativePhotography'], frame['reference'], region,
                                       admission, before=complete_line, after=events_line)
    pose_samples = {}
    for label, snapshot, start, end in (('before', 'poseBefore', before_line, intent_line),
                                        ('after', 'poseAfter', after_line, complete_line)):
        pose_line, pose_sample = _pose(rows, scoped, entry[snapshot], frame['incarnation'], frame['reference'],
                                      admission, policy, after=start, before=end)
        lights = _lighting(scoped, after=start, before=pose_line)
        _require(json_equal(lights, entry[label]['lighting']), 'Saved scene lights differ from their original observation')
        pose_samples[pose_line] = pose_sample
    regional = _comparison(entry, frame, baseline, info, policy)
    return {'photoId': photo_id, 'artifact': artifact, 'original': info, 'renderer': renderer,
            'captureLine': capture_line, 'captureToken': intent['runId'], 'guardLines': guard_lines,
            'cameraLines': [before_line, after_line], 'samples': [before_sample, after_sample], 'poseSamples': pose_samples,
            'region': regional, 'receipt': slot['proof'], 'cellFormId': form(entry['before']['cell'])}


def verify(directory, group, section='steps'):
    output = {'schemaVersion': 1, 'scope': 'native-se-strict-photography', 'status': 'unverified'}
    try:
        directory = Path(directory).absolute()
        _entries(directory, directory=True)
        state, _ = _read_json(directory / 'state.json')
        _require(state.get('gameEdition') == 'se', 'Strict photo verification requires the SE capture evidence contract')
        result, _ = _read_json(directory / 'result.json')
        scenario, scenario_hash = _read_json(directory / 'scenario.json')
        run_id = state['id']
        _require(type(run_id) is str and _RUN_ID.fullmatch(run_id) and result.get('id') == run_id
                 and _valid_game(state.get('game')) and ntpath.basename(state['game']['path']).casefold() == 'skyrimse.exe'
                 and state.get('done') is True
                 and scenario_hash == state['scenarioHash'] and json_equal(scenario, state['scenario']),
                 'Archive lacks a final run state bound to this exact SE scenario and process')
        photography.name(group)
        _require(section in ('steps', 'postSteps'), 'Unsupported photo scenario section')
        validate(scenario, state.get('configuration'))
        configuration = state.get('configuration', {})
        settings = configuration.get('photography', {})
        policy = settings.get('seReadback')
        _require(type(policy) is dict and 'capture' in policy and type(settings.get('captureProvider')) is str,
                 'Archive does not declare a pinned strict SE capture provider')
        se_photography.configuration(policy)
        source = _archived_source_proof(directory, state['executorHashes'], state['gameEdition'])
        _require({'photography.py', 'se_photography.py', 'capture_events.py', 'photography_pose.py'} <=
                 state['executorHashes'].keys(), 'Archive has no source catalogue for the strict photography contract')
        baseline_index, shots, slots = _planned(directory, scenario, section, group, run_id)
        journal, rows, groups = _journal(directory / 'steps.jsonl', list(slots.values()), retain=_retain)
        scopes = dict(zip(slots, groups))
        first_scope = min(line for scoped in groups for line, _ in scoped)
        first_intent = slots[shots[0][0]]['raw']['artifact']['captureIntent']
        load = _loaded_world(directory, rows, state, first_scope, first_intent, journal)
        cutoff = first_scope
        if load:
            cutoff = min(n for n, row in scopes[baseline_index]
                         if _tool(row, 'camera') and row['args'].get('action') in ('freecam', 'drive'))
        admission = _admission(rows, state, cutoff, policy, first_intent, load)
        baseline = _frame(rows, scopes[baseline_index], slots[baseline_index], None, admission, policy)
        frames = {baseline_index: baseline}
        photographs = []
        for index, frame_index, photo_id in shots:
            if frame_index not in frames:
                frames[frame_index] = _frame(rows, scopes[frame_index], slots[frame_index], baseline, admission, policy)
            photographs.append(_shot(directory, rows, scopes[index], state, slots[index], photo_id,
                                     frames[frame_index], baseline, admission, policy))
        _require(all(shot['original'] == photographs[0]['original'] and shot['cellFormId'] == photographs[0]['cellFormId']
                     for shot in photographs) and len({shot['captureToken'] for shot in photographs}) == len(photographs),
                 'Comparison images differ in original raster, cell or request identity')
        samples = {frame['nativeLine']: frame['sample'] for frame in frames.values()}
        poses = {frame['poseLine']: frame['poseSample'] for frame in frames.values()}
        for shot in photographs:
            samples.update(zip(shot['cameraLines'], shot['samples']))
            poses.update(shot['poseSamples'])
        for observations, seed in ((samples, admission.get('cameraSeed')), (poses, admission.get('observerSeed'))):
            previous = seed
            for line in sorted(observations):
                inspect_extension.require_fresh_snapshot(previous, observations[line])
                previous = observations[line]
        output.update(status='verified', runId=run_id, section=section, group=group,
                      scenarioSha256=scenario_hash, journalSha256=journal, executorSource=source,
                      world=admission['context'], admissionLine=admission['line'], frames=list(frames.values()),
                      photographs=photographs, pairedComparison=len(photographs) > 1,
                      renderedContentVerified=False, terminalRunResult=result.get('result'))
        if load:
            output['ownedLoad'] = {**admission['ownedLoad'], 'completedLine': load['load']['completedLine']}
            if 'processReplacement' in load:
                output['processReplacement'] = load['processReplacement']
    except (*_PROOF_ERRORS, zlib.error) as error:
        output['reason'] = str(error)
    return output


def main(args):
    parser = argparse.ArgumentParser(prog='skyrim-autotest verify-photo')
    parser.add_argument('--run-directory', required=True, type=Path)
    parser.add_argument('--group', required=True)
    parser.add_argument('--section', default='steps', choices=('steps', 'postSteps'))
    options = parser.parse_args(args)
    proof = verify(options.run_directory, options.group, options.section)
    print(json.dumps(proof, indent=2))
    return 0 if proof['status'] == 'verified' else 2
