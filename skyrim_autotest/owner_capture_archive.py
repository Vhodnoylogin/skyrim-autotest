"""Independently replay one routed owner PNG from terminal run evidence."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
import zlib

from . import capture_artifact, capture_events, inventory_events, mapped_images, owner_scene
from .actor_domain import form
from .assisted_capture import image_info
from .qualification_modules import _valid_game
from .qualification_steps import _JOURNAL_LIMIT, _artifact, _decode, _is_digest, _read_json
from .readiness_state import gameplay_ready
from .restart_budget import digest
from .scenarios import json_equal


_WORLD = ('runId', 'game', 'port', 'worldGeneration')
_GLOBAL = {'interactive-ready', 'interactive-route-closed', 'evidence-collected'}


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _matches(record, **fields):
    return type(record) is dict and all(key in record and json_equal(record[key], value)
                                        for key, value in fields.items())


def _one(rows, kind, **fields):
    selected = [(line, row) for line, row in rows if row['kind'] == kind and _matches(row, **fields)]
    _require(len(selected) == 1, 'Expected one original ' + kind)
    return selected[0]


def _journal(path, actions):
    hasher = hashlib.sha256()
    rows = []
    retained = 0
    with _artifact(path, _JOURNAL_LIMIT) as stream:
        for line, raw in enumerate(iter(lambda: stream.readline(16 * 1024**2 + 1), b''), 1):
            _require(len(raw) <= 16 * 1024**2 and raw.endswith(b'\n'), 'Incomplete or oversized owner capture journal row')
            hasher.update(raw)
            row = _decode(raw)
            _require(type(row) is dict and type(row.get('kind')) is str, 'Malformed original journal row')
            if row['kind'] in _GLOBAL or any(row.get(key) in actions for key in
                                            ('interactiveActionId', 'actionId', 'commandId')):
                retained += len(raw)
                _require(retained <= 32 * 1024**2, 'Owner capture journal retention bound exceeded')
                rows.append((line, row))
    return rows, hasher.hexdigest()


def _routed(rows, close, action_id, input_session, run_id, expected_tool, expected_args):
    dispatched_line, dispatched = _one(rows, 'interactive-action-delivered', commandId=action_id)
    source_line, bound = _one(rows, 'interactive-source-bound', actionId=action_id)
    result_line, raw = _one(rows, 'interactive-action-result', commandId=action_id)
    observed_line, observed = _one(rows, 'interactive-observation-completed', actionId=action_id)
    source, result = bound['source'], raw['result']
    command_id = source['commandId']
    linked = [item for item in close['actions'] if item['actionId'] == action_id or item['commandId'] == command_id]
    _require(dispatched_line < source_line < result_line < observed_line
             and _matches(dispatched['request'], operation='tool', tool=expected_tool, args=expected_args)
             and bound['runId'] == run_id and source['sessionId'] == input_session
             and owner_scene._COMMAND.fullmatch(command_id) and _is_digest(source['digest'])
             and source['kind'] in ('text', 'asr.final')
             and _matches(observed, runId=run_id, source=source, result=result)
             and len(linked) == 1
             and _matches(linked[0], commandId=command_id, actionId=action_id, state='completed', observed=True),
             'Original action was not observed as completed for its bound input')
    return dispatched_line, source_line, result_line, observed_line, command_id, result


def _native_bracket(rows, capture_line, marker_line, intent, window):
    guards = [(line, row) for line, row in rows if row['kind'] == inventory_events.VALIDATED]
    before = next(((line, row) for line, row in reversed(guards) if line < capture_line), (0, {}))
    after = next(((line, row) for line, row in guards if capture_line < line < marker_line), (0, {}))
    for (_, row), cursor in ((before, intent['cursor']), (after, window['cursorAfter'])):
        _require(_matches(row, cursor=cursor, game=intent['game'], generation=intent['worldGeneration'],
                          port=intent['port'])
                 and row.get('basis', '').startswith(intent['transitionKey'] + ' and contiguous native lifecycle; '),
                 'Capture lacks original same-world guards around the renderer request')
    envelopes = [(line, row) for line, row in rows if before[0] < line <= after[0]
                 and row['kind'] in (inventory_events.ENVELOPE, inventory_events.VALIDATED)]
    _require(all(row['kind'] != inventory_events.ENVELOPE or _matches(
        row, game=intent['game'], port=intent['port'], transitionKey=intent['transitionKey']) for _, row in envelopes),
        'Capture event envelope differs from the owned endpoint')
    _, end, batch = inventory_events._window(envelopes, before, after)
    rebuilt = capture_events.event_window(intent, end, batch)
    _require(json_equal(rebuilt, window), 'Capture event interval differs from the original native stream')
    return rebuilt


def _scene_read(rows, first, last, cell, port):
    interval = [(line, row) for line, row in rows if first < line < last]
    scene_line, scene = _one(interval, 'tool', tool='inspect', args={'kind': 'scene'}, port=port)
    menu_line, menu = _one(interval, 'tool', tool='menu', port=port)
    _require(scene_line < menu_line and menu['args'].get('action') == 'list'
             and gameplay_ready(scene['result'], menu['result'])
             and form(scene['result']['cell']['formId']) == cell,
             'Original scene or menu readback does not bind the capture cell')


def _provider_path_matches(reported, expected):
    # DevBench writes Windows paths in generic format. Only translate
    # separators; resolving against the replay machine could hide a substitution.
    if type(reported) is not str:
        return False
    if PureWindowsPath(expected).is_absolute():
        reported = reported.replace('/', '\\')
    return reported == expected


def _originals(directory, checkpoint, entry, receipt):
    collected = directory / 'evidence'
    capture_artifact._directory(collected)
    manifest, manifest_hash = _read_json(collected / 'manifest.json')
    source = entry['image']
    # Original absolute output paths remain provenance, even when the run is moved.
    folder = entry['request']['outDir']
    start = PureWindowsPath(folder)
    path = start if start.is_absolute() else Path(folder)
    expected_image = str(path / 'owner' / 'original' / (checkpoint + '.png'))
    expected_receipt = str(path / (checkpoint + '.receipt.json'))
    _require(path.is_absolute() and path.name == 'interactive-captures'
             and source == expected_image and _provider_path_matches(receipt['path'], expected_image)
             and receipt['file'] == checkpoint + '.png',
             'Provider output path differs from the admitted original PNG')
    all_data = {}
    for key, suffix, original in (('receipt', '.receipt.json', expected_receipt), ('original', '.png', expected_image)):
        name = checkpoint + suffix
        matches = [item for item in manifest if item['name'].casefold() == name.casefold()]
        data = capture_artifact.read(collected / name, collected)
        _require(len(matches) == 1 and _matches(matches[0], name=name, kind='owner-capture-' + key,
                 source=original, bytes=len(data), sha256=hashlib.sha256(data).hexdigest()),
                 'Collected owner capture differs from the evidence manifest: ' + name)
        all_data[key] = data
    _require(json_equal(_decode(all_data['receipt']), entry),
             'Collected owner receipt differs from the original run record')
    png = all_data['original']
    info = image_info(png)
    _require(info['format'] == 'png' and _matches(entry, sha256=hashlib.sha256(png).hexdigest(),
             bytes=len(png), imageInfo=info, visualContentVerified=False),
             'Original owner PNG bytes differ from the verified capture')
    return png, info, manifest, manifest_hash


def _verify(directory, action_id):
    _require(type(action_id) is str and owner_scene._COMMAND.fullmatch(action_id), 'Invalid owner capture action ID')
    _require(directory.resolve(strict=True) == directory, 'Owner capture archive traverses a directory link')
    state, state_hash = _read_json(directory / 'state.json')
    result, result_hash = _read_json(directory / 'result.json')
    entry = state['ownerSceneCaptures'][action_id]
    handoff = state['ownerSceneHandoff']
    session = state['interactiveSession']
    run_id, handoff_id = state['id'], entry['handoffActionId']
    world = {key: entry[key] for key in _WORLD}
    checkpoint = 'owner-' + action_id
    _require(owner_scene._COMMAND.fullmatch(handoff_id) and handoff_id != action_id
             and _matches(state, done=True, collectionComplete=True, game=world['game'], port=world['port'],
                          ownedWorldGeneration=world['worldGeneration'])
             and _matches(result, id=run_id, collectionComplete=True, interactiveSession=session,
                          ownerSceneHandoff=handoff)
             and json_equal(result['ownerSceneCaptures'][action_id], entry)
             and _matches(entry, actionId=action_id, runId=run_id, status='verified', checkpointId=checkpoint)
             and _matches(handoff, **world, actionId=handoff_id, outcome='owner-controls-ready',
                          automationInputPaused=True)
             and _valid_game(world['game']) and type(world['port']) is int and 0 < world['port'] <= 65535
             and type(world['worldGeneration']) is int and world['worldGeneration'] > 0
             and _matches(handoff['focus'], focused=True, requested=False, reason='observe-only')
             and _matches(handoff['focus']['foreground'], pid=world['game']['pid'])
             and all(type(handle) is int and handle > 0 for handle in
                     (handoff['focus']['targetWindow'], handoff['focus']['foreground']['hwnd'])),
             'The terminal record lacks a verified owner capture and same-world handoff')
    if state.get('driverBackend') == 'hardware' or handoff.get('controlScope') == owner_scene.HARDWARE_SCOPE:
        from . import vr_hardware

        admission = vr_hardware.require_owner_scene(state)
        scope = handoff.get('hardwareScene')
        _require(handoff.get('edition') == 'vr' and handoff.get('controlScope') == owner_scene.HARDWARE_SCOPE
                 and _matches(scope, mode=vr_hardware.MODE, vrserver=admission['vrserver'],
                              gameOpenVR=admission['gameOpenVR'], deviceInput='not-observed',
                              driver=state['vrSkseDispatch']['dispatchHardwareProof']['driver'],
                              dispatchProofSha256=admission['dispatchProofSha256'],
                              scene={'scenePid': world['game']['pid'], 'headsetConnected': True,
                                     'calibrationState': 1})
                 and json_equal(scope, entry.get('hardwareSceneBefore'))
                 and json_equal(scope, entry.get('hardwareSceneAfter')),
                 'Original owner capture lacks its installed SteamVR route around the renderer')
    rows, journal_hash = _journal(directory / 'steps.jsonl', (handoff_id, action_id))
    ready_line, ready = _one(rows, 'interactive-ready')
    closed_line, closed = _one(rows, 'interactive-route-closed', runId=run_id)
    _require(_matches(ready, sessionId=session['sessionId'], agentInput=session['agentInput'],
                      channelIdentity=session['channelIdentity'], ready=True)
             and {'owner-handoff', 'capture-original-png'} <= set(ready['agentInput']['actions'])
             and _matches(closed, inputSessionId=ready['agentInput']['sessionId'],
                          actionSessionId=ready['sessionId'], complete=True),
             'Original owner input route or terminal projection is incomplete')
    hand = _routed(rows, closed, handoff_id, closed['inputSessionId'], run_id, 'platform', owner_scene.HANDOFF_ARGS)
    shot = _routed(rows, closed, action_id, closed['inputSessionId'], run_id, 'capture', owner_scene.CAPTURE_ARGS)
    hline, original = _one(rows, 'interactive-owner-controls-ready', actionId=handoff_id)
    marker_line, _ = _one(rows, 'interactive-owner-capture-verified', actionId=action_id, handoffActionId=handoff_id,
                          world=world, image=entry['image'], sha256=entry['sha256'])
    _require(ready_line < hand[0] < hand[1] < hline < hand[2] < hand[3] < shot[0] < shot[1]
             < marker_line < shot[2] < shot[3] < closed_line and hand[4] != shot[4]
             and _matches(original, **handoff)
             and _matches(hand[5], **world, outcome='owner-controls-ready', actionId=handoff_id,
                          automationInputPaused=True, receiptSha256=digest(handoff))
             and _matches(shot[5], **world, outcome='original-png-verified', actionId=action_id,
                          handoffActionId=handoff_id, sha256=entry['sha256'], image=entry['image'],
                          bytes=entry['bytes'], imageInfo=entry['imageInfo'], visualContentVerified=False),
             'Owner capture and handoff results differ from their ordered original observations')
    handoff_scope = [(line, row) for line, row in rows if row.get('interactiveActionId') == handoff_id]
    _scene_read(handoff_scope, hand[1], hline, handoff['cell'], world['port'])

    scoped = [(line, row) for line, row in rows if row.get('interactiveActionId') == action_id]
    _require(all(shot[1] < line < shot[2] for line, _ in scoped), 'Native capture evidence left the original action')
    admitted_line, admitted = _one(scoped, 'interactive-owner-capture-admitted', actionId=action_id, world=world)
    capture_policy = admitted['capturePolicy']
    settings = state['configuration']['interactive_session']['ownerScene']
    pins = owner_scene.module_pins(settings)
    _require(json_equal(settings['capture'], capture_policy)
             and set(admitted['providerModules']) == set(pins)
             and _matches(entry, providerModules=admitted['providerModules'], provider=capture_policy['provider']),
             'Original mapped renderer admissions differ from the pinned settings')
    for name, pin in pins.items():
        mapped_images.require_image(name, pin, admitted['providerModules'][name])
    descriptor = capture_events.validate_descriptor({'tools': [admitted['descriptor']]})
    registry_line, registry = _one(scoped, 'tool', tool='capture', args={'kind': 'extensions'}, port=world['port'])
    capture_events.require_capture_registration(registry['result'], entry['provider'], capture_policy['module'])
    _require(_matches(entry, strictToolDescriptorSha256=digest(descriptor),
                      captureRegistrationSha256=digest(registry['result'])),
             'Original strict tool declaration or renderer registration differs from its pin')
    args, receipt, intent = entry['request'], entry['providerReceipt'], entry['intent']
    capture_rows = [(line, row) for line, row in scoped if row['kind'] in ('tool', 'tool-error')
                    and row.get('tool') == 'capture' and row.get('args') != {'kind': 'extensions'}]
    _require(len(capture_rows) == 1, 'Expected one native renderer request without retries')
    capture_line, capture = capture_rows[0]
    _require(registry_line < admitted_line < capture_line < marker_line
             and _matches(capture, kind='tool', args=args, result=receipt, port=world['port'])
             and owner_scene._COMMAND.fullmatch(capture['clientRequestId'])
             and _matches(args, kind=entry['provider'], allowNative=False, excludeUi=True, allowTimeScale=False,
                          requireProviderEvent=True, resolveRealPath=True, checkpointId=checkpoint,
                          runId=intent['runId'], recording='owner', variant='original')
             and type(args['timeoutMs']) is int and 1 <= args['timeoutMs'] <= 8000
             and _matches(intent, checkpointId=checkpoint, game=world['game'], port=world['port'],
                          worldGeneration=world['worldGeneration'], expectedCellFormID=int(form(entry['cell']), 16))
             and type(intent['runId']) is int and 0 < intent['runId'] < 2**31
             and _matches(receipt, ok=True, provider=entry['provider'], uiExcluded=True, inconclusive=False,
                          sceneMismatch=False) and not receipt.get('degraded'),
             'Native request or receipt does not establish one original strict capture')
    _scene_read(scoped, admitted_line, capture_line, entry['cell'], world['port'])
    _scene_read(scoped, capture_line, marker_line, entry['cell'], world['port'])
    window = _native_bracket(scoped, capture_line, marker_line, intent, entry['window'])
    png, info, manifest, manifest_hash = _originals(directory, checkpoint, entry, receipt)
    collected_line, _ = _one(rows, 'evidence-collected', artifacts=manifest, complete=True)
    _require(closed_line < collected_line, 'Collected capture evidence preceded the closed route')
    capture_events.validate_capture_receipt(receipt, checkpoint, len(png), info)
    renderer = capture_events.verify(intent, window, receipt, info)
    _require(json_equal(renderer, entry['rendererEvidence']), 'Renderer evidence differs from original events')
    return {'status': 'verified', 'runId': run_id, 'actionId': action_id, 'handoffActionId': handoff_id,
            'world': world, 'cell': entry['cell'], 'image': 'evidence/' + checkpoint + '.png',
            'imageSha256': entry['sha256'], 'imageInfo': info, 'provider': entry['provider'], 'renderer': renderer,
            'journalLines': {'handoff': hline, 'capture': capture_line, 'observed': shot[3], 'closed': closed_line},
            'archiveSha256': {'state': state_hash, 'result': result_hash, 'journal': journal_hash, 'manifest': manifest_hash},
            'visualContentVerified': False}


def verify(directory, action_id):
    """Review the retained archive. The verdict does not attest live device activity."""
    try:
        return _verify(Path(directory).absolute(), action_id)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError, zlib.error) as error:
        return {'status': 'unverified', 'actionId': action_id, 'reason': str(error)}


def main(argv=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest verify-owner-capture')
    parser.add_argument('--run-directory', type=Path, required=True)
    parser.add_argument('--action-id', required=True)
    options = parser.parse_args(argv)
    verdict = verify(options.run_directory, options.action_id)
    print(json.dumps(verdict, indent=2))
    return 0 if verdict['status'] == 'verified' else 2
