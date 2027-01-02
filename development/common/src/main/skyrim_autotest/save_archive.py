"""Verify an archived owned save/load checkpoint and optional process restart."""

import argparse
import hashlib
import json
import ntpath
from pathlib import Path
import re

from . import inventory_events, owned_saves, qualification_modules
from .qualification_run import _archived_source_proof, _entries, _PROOF_ERRORS, _require, _RUN_ID
from .qualification_steps import (
    IncompleteStepReceipt, journal_rows, _read_json, read_step_receipt,
)
from .readiness_state import OFFICIAL_MENU_CONTRACT
from .semantic_companion import json_equal
from .scenarios import validate
from .save_mapping import BRIDGE_NONCE_MODE, VR_NONCE_MODE
from .world_events import WORLD_CHANGES, lifecycle, load_complete, world_changes


_WORLDS = {
    'initial-world-completed': 'initialWorldTransition',
    'probe-fixture-world-completed': 'probeFixtureTransition',
    'owned-load-completed': 'ownedLoadTransition',
}
_MARKERS = {*_WORLDS, 'owned-save-intent', 'owned-save-completed', 'owned-load-intent',
            'readiness-api-contract', inventory_events.ENVELOPE, inventory_events.VALIDATED}
_RESTART_MARKERS = {'owned-game-restart-stop', 'owned-game-restart-dispatch-reserved',
                    'skse-predispatch-bridge-verified', 'skse-predispatch-vfs-verified',
                    'owned-game-restart-launch', 'launch-lineage-recorded', 'launch-lineage-admitted',
                    'devbench-startup-admitted', 'owned-game-restart-task-ready', 'se-native-startup-admitted',
                    'startup-ui-listener-baseline', 'owned-se-restart-save-mapping-verified',
                    'owned-restart-load-baseline'}
_MAX_RETAINED = 64 * 1024**2


def _one(rows, predicate, description):
    matches = [entry for entry in rows if predicate(entry[1])]
    _require(len(matches) == 1, 'Expected one original ' + description)
    return matches[0]


def _tool(row, name, **args):
    return row['kind'] in ('tool', 'tool-error') and row.get('tool') == name and all(
        json_equal(row['args'].get(key), value) for key, value in args.items())


def _kind(kind):
    return lambda row: row['kind'] == kind


def _bridge_mapping(state, scoped, source, start, end):
    """Bind the physical alias check and the game's actual read to the same launch."""
    from . import bridge_environment, mapped_images, save_mapping
    lease = state['environmentLease']
    mapping = lease['mapping']
    marker = 'Autotest_Map_' + mapping['marker']
    window = [(line,row) for line,row in scoped if start < line < end]
    completed, row = _one(window, _kind('owned-save-virtual-mapping-verified'), 'Bridge mapping confirmation')
    listed, listing = _one(window, lambda r: _tool(r, 'game', action='list', filter=marker), 'Bridge alias listing')
    expected = save_mapping.probe_request(mapping['marker'])
    read, file = _one(window, lambda r: _tool(r, 'files', action='read', path=expected['path']), 'in-game probe read')
    proof = row['nativeReceipt']
    game = source['game']
    lineage = (_restart_for_game(state, game) or state)['launchLineage']
    owner = {k:lease[k] for k in ('instanceId','serverBootId','profile','leaseId')}
    check = dict(owner, schema=bridge_environment.SCHEMA, marker=mapping['marker'], physicalProbeAbsent=True)
    _require(listed < read < completed and listing['kind'] == file['kind'] == 'tool'
             and row.get('marker') == marker and json_equal(row.get('game'), game)
             and row.get('launchOperationId') == lineage['operation']['operationId']
             and json_equal(game, lineage['certificate']['finalNative']['game'])
             and json_equal(proof['game'], game) and proof['mode'] == save_mapping.FILES
             and json_equal(proof['port'], source['port']) and json_equal(proof['physicalCheck'], check)
             and json_equal(listing['args'], dict(action='list', filter=marker, limit=2))
             and json_equal(file['args'], dict(action='read', **expected))
             and json_equal(proof['read'], file['result']) and json_equal(proof['listing'], listing['result'])
             and json_equal(state['ownedSaveMappingProbe'], dict(mapping, kind=BRIDGE_NONCE_MODE))
             and mapping.get('preparedBeforeLaunch') is True
             and save_mapping.TOKEN.fullmatch(mapping['nonce']) and save_mapping.TOKEN.fullmatch(mapping['marker'])
             and hashlib.sha256(mapping['nonce'].encode('ascii')).hexdigest() == mapping['sha256'],
             'Game, Bridge and physical alias did not confirm the same local save mapping')
    owned_saves.save_listing(state, proof['listing'], None, alias_only=True)
    save_mapping.validate_read(proof['read'], mapping['marker'], mapping['nonce'])
    pin = lease['ownedSaves']['devbenchSha256']
    _require(state['preflight']['sourceDevBench']['sha256'] == pin, 'Wrong provider for owned save mapping')
    mapped_images.require_image('devbench.dll', pin, proof['modules']['devbench.dll'])
    return completed, row


def _declared(step, action):
    args = step.get('args', {})
    operations = ('input.perform', 'object.perform') if action == 'save_game' else ('input.perform',)
    request = args.get('request', {})
    if (step.get('tool') == 'platform' and args.get('operation') in operations
            and request.get('scope') == 'owned-disposable-profile' and request.get('action') == action):
        return request.get('saveTag')
    return None


class _ReceiptIssue(ValueError):
    def __init__(self, issue, reason):
        super().__init__(reason)
        self.issue = issue


def _original_receipt(directory, run_id, kind, section, index, step):
    pattern = f'scenario-step-{section}-{index:03d}-*.receipt.json'
    paths = list(directory.glob(pattern))
    declaration = {'section': section, 'index': index, 'name': step['name'], 'tool': step['tool']}
    args = step.get('args', {})
    action = (args if kind == 'readback' else args['request']).get('action')
    if type(action) is str:
        declaration['action'] = action
    issue = {'kind': kind, 'step': declaration, 'expectedPattern': pattern, 'count': len(paths)}
    operation = declaration.get('action', kind)
    label = f'original scenario-step-receipt/1 for {operation} {step["name"]!r} ({section}:{index})'
    if not paths:
        raise _ReceiptIssue({**issue, 'code': 'missing'}, 'Missing ' + label)
    if len(paths) > 1:
        raise _ReceiptIssue({**issue, 'code': 'multiple'}, f'Found {len(paths)} candidates for ' + label)
    path, = paths
    try:
        return read_step_receipt(directory, path, section, index, step, run_id)
    except _PROOF_ERRORS as error:
        if isinstance(error, IncompleteStepReceipt):
            code, prefix = 'incomplete', 'Incomplete '
        elif isinstance(error, OSError):
            code, prefix = 'unreadable', 'Could not read '
        else:
            code, prefix = 'invalid', 'Invalid '
        raise _ReceiptIssue({**issue, 'code': code, 'receiptFile': path.name},
                            prefix + label + '. ' + str(error)) from error


def _slots(directory, scenario, section, index, run_id, readback_index):
    _require(index < len(scenario.get(section, ())), f'No declared load step at {section}:{index}')
    load_step = scenario[section][index]
    load_tag = _declared(load_step, 'load_game')
    kind = 'load' if load_tag is not None else 'restart'
    tag = load_tag if kind == 'load' else _declared(load_step, 'restart_game')
    _require(type(tag) is str and re.fullmatch(r'[a-z][a-z0-9-]{0,31}', tag),
             'Selected step is not a declared load_game or restart_game with a safe save tag')
    order = [(part, i, step) for part in ('steps', 'postSteps')
             for i, step in enumerate(scenario.get(part, ()))]
    previous = order[:next(i for i, (part, j, _) in enumerate(order) if (part, j) == (section, index))]
    saves = [item for item in previous if _declared(item[2], 'save_game') == tag]
    _require(len(saves) == 1, f'Step {section}:{index} requires one earlier declared save_game for {tag!r}. Found {len(saves)}')
    selected = [('save', *saves[0]), (kind, section, index, load_step)]
    if readback_index is not None:
        _require(type(readback_index) is int and index < readback_index < len(scenario[section]),
                 'Readback must be a later declared step in the load section')
        readback = scenario[section][readback_index]
        _require(readback.get('tool') == 'inspect', 'Selected readback step is not an inspect request')
        selected.append(('readback', section, readback_index, readback))
    slots = [_original_receipt(directory, run_id, *entry) for entry in selected]
    _require(all(slot['proof']['requestAttempts'] == 1 for slot in slots[:2]),
             'Save and load require one original attempt each')
    _require(all(left['finished'] <= right['started'] for left, right in zip(slots, slots[1:])),
             'Selected archive receipts overlap or are out of order')
    return tag, slots


def _journal(path, slots, dependencies=(), *, restarting=False, retain=None):
    scopes = {}
    for rank, slot in enumerate(slots):
        proof = slot['proof']
        identity = proof['step']
        scopes[(identity['section'], identity['index'])] = rank, proof['receiptId']
    groups = [[] for _ in slots]
    rows = []
    dependency_kinds = {*dependencies, 'extensions'} if dependencies else set()
    hasher = hashlib.sha256()
    retained = 0
    last_scope = (-1, 0)
    for line, row_bytes, row in journal_rows(path, hasher, require_kind=True):
        scope = row.get('scenarioStep', {})
        selected = scopes.get((scope.get('section'), scope.get('index')))
        known_id = any(scope.get('receiptId') == identifier for _, identifier in scopes.values())
        if selected is not None or known_id:
            _require(selected is not None, 'Save/load receipt was assigned to a different declared step')
            rank, identifier = selected
            attempt = scope.get('requestAttempt')
            _require(type(attempt) is int and 0 <= attempt <= slots[rank]['proof']['requestAttempts']
                     and (rank, attempt) >= last_scope
                     and set(scope) == {'receiptId', 'section', 'index', 'requestAttempt'}
                     and scope.get('receiptId') == identifier and type(scope['index']) is int,
                     'Save/load receipt has a conflicting journal scope')
            last_scope = rank, attempt
        keep = row['kind'] in _MARKERS or _tool(row, 'game') and row['args'].get('action') in ('save', 'load')
        if restarting:
            keep = keep or row['kind'] in _RESTART_MARKERS or _tool(row, 'console', action='exec')
        if selected is not None and _tool(row, 'game', action='list'):
            keep = keep or restarting or 'checkPlugins' in row['args'] or str(row['args'].get('filter')).startswith('Autotest_Map_')
        if selected is not None:
            keep = keep or row['kind'] == 'owned-save-virtual-mapping-verified' or (
                _tool(row, 'files', action='read') and str(row['args'].get('path')).startswith('__MO_Saves/Autotest_Map_'))
        if dependency_kinds:
            keep = keep or row['kind'] in ('inspect-dependency-admission-started', 'inspect-dependencies-admitted',
                                          'inspect-dependency-observed') or (
                _tool(row, 'inspect') and row['args'].get('kind') in dependency_kinds)
        if selected is not None:
            keep = keep or _tool(row, 'platform') or _tool(row, 'inspect', kind='scene') or _tool(row, 'menu', action='list')
        if retain is not None:
            keep = keep or retain(row, selected is not None)
        if keep:
            retained += row_bytes
            _require(retained <= _MAX_RETAINED, 'Save archive evidence exceeds its retention bound')
            rows.append((line, row))
            if selected is not None and attempt >= 1:
                groups[rank].append((line, row))
    return hasher.hexdigest(), rows, groups


def _restart_for_game(state, game):
    matches = [item for item in state.get('gameRestartHistory', ()) if json_equal(item.get('afterGame'), game)]
    _require(len(matches) <= 1, 'Game identity was reused across restart records')
    return matches[0] if matches else None


def _checkpoint(rows, scoped, end, source, state):
    line, guard = next((entry for entry in reversed(scoped)
                       if entry[0] < end and entry[1]['kind'] == inventory_events.VALIDATED), (0, {}))
    boundary, row = next((entry for entry in reversed(rows)
                          if entry[0] < line and entry[1]['kind'] in _WORLDS), (0, {}))
    transition = row.get('transition', {})
    key = source['transitionKey']
    game, port = source['game'], source['port']
    restart = _restart_for_game(state, game)
    prior_process = not json_equal(state['game'], game)
    if prior_process or restart:
        _require(qualification_modules._valid_game(game) and any(
            item.get('role') == 'game' and json_equal(item.get('identity'), game) for item in state.get('owned', ()))
            and json_equal(guard.get('port'), port), 'Historic or restarted world lacks its owned process and endpoint')
    if restart:
        _require(json_equal(restart['devbenchStartup']['runtimeFile']['port'], port),
                 'World guard differs from the replacement listener endpoint')
    _require(_WORLDS.get(row.get('kind')) == key and transition.get('completed') is True
             and json_equal(source, {'transitionKey': key, 'game': game,
                                    'worldGeneration': transition['worldGeneration'], 'cursor': guard['cursor'],
                                    'port': port if prior_process else state['port']})
             and type(port) is int and 0 < port <= 65535
             and json_equal(guard.get('port', port), port) and json_equal(guard.get('game'), game)
             and json_equal(guard.get('generation'), source['worldGeneration'])
             and json_equal(transition['afterGame'], source['game'])
             and guard.get('basis') == key + ' and contiguous native lifecycle; ' +
             ('probe reference bound' if 'probeBinding' in guard else 'old probe remains invalid'),
             'Save/load source lacks an original guard for the latest completed world')
    if key == 'ownedLoadTransition':
        _require(type(transition.get('ordinal')) is int and 1 <= transition['ordinal'] <= len(state['ownedLoadHistory'])
                 and json_equal(transition, state['ownedLoadHistory'][transition['ordinal'] - 1]),
                 'Source owned-load checkpoint differs from original history')
    authority = []
    for cursor, event in rows:
        if not boundary < cursor <= line:
            continue
        if event['kind'] == inventory_events.VALIDATED:
            authority.append((cursor, event))
        elif event['kind'] == inventory_events.ENVELOPE and 'transitionKey' in event:
            _require(event['transitionKey'] == key and event.get('runId') == state['id']
                     and event.get('loadOrdinal') == transition.get('ordinal')
                     and event.get('restartOrdinal') == (restart and restart['ordinal'])
                     and json_equal(event.get('port', None if prior_process or restart else port), port),
                     'Save/load source event stream changed its run or world')
            authority.append((cursor, event))
    anchor = boundary, {'cursor': transition['cursor'], 'game': source['game'],
                        'generation': source['worldGeneration']}
    _, _, events = inventory_events._window(authority, anchor, (line, guard))
    _require(not any(lifecycle(event) in WORLD_CHANGES for event in events),
             'Save/load source crossed an unowned world transition')
    return line, transition.get('ordinal')


def _dispatch(rows, scoped, slot, intent, completed, action, request, ack):
    line, call = _one([(i, row) for i, row in rows if intent < i < completed],
                      lambda row: _tool(row, 'game', action=action), f'native {action} call in its intent window')
    returned, result = _one(scoped, lambda row: _tool(row, 'platform'), f'{action} platform reply')
    _require(call['kind'] == result['kind'] == 'tool' and (line, call) in scoped and completed < returned
             and json_equal(call['args'], request) and json_equal(call['result'], ack)
             and ack.get('queued') is True and ack.get('name', request['name']) == request['name']
             and ack.get('action', action) == action and json_equal(result['args'], slot['declared']['args'])
             and json_equal(result['result'], slot['raw']),
             f'Original {action} dispatch, acknowledgement or step reply differs from its receipt')
    return line


def _lifecycle(rows, scoped, source, tag, operation, begin, end, cursor, run_id, ordinal, restart_ordinal=None):
    envelopes = [(line, row) for line, row in rows if begin < line < end
                 and row['kind'] == inventory_events.ENVELOPE
                 and ('saveAction' in row or 'transitionKey' not in row)]
    _require(envelopes and all(entry in scoped and entry[1].get('runId') == run_id
                               and entry[1].get('loadOrdinal') == ordinal
                               and entry[1].get('restartOrdinal') == restart_ordinal
                               and json_equal(entry[1].get('port', source['port'] if restart_ordinal is None else None),
                                              source['port'])
                               and 'transitionKey' not in entry[1]
                               and json_equal(entry[1].get('saveAction'), {'operation': operation, 'tag': tag})
                               for entry in envelopes),
             f'{operation} lacks its original scoped lifecycle envelopes')
    anchor = {'cursor': source['cursor'], 'game': source['game'], 'generation': source['worldGeneration']}
    _require(envelopes[-1][1]['envelope'].get('headSeq') == cursor, f'{operation} did not reconcile the native head')
    _, _, events = inventory_events._window(envelopes, (begin, anchor), (end, {**anchor, 'cursor': cursor}))
    _require(all(lifecycle(event) for event in events if event['topic'] == 'lifecycle'),
             f'{operation} contains a malformed native lifecycle event')
    return envelopes, events


def _ready(rows, scoped, state, start, end, destination, expected=None):
    scene_line, scene = next((entry for entry in reversed(scoped) if start < entry[0] < end
                              and _tool(entry[1], 'inspect', kind='scene')), (0, {}))
    menu_line, menu = next((entry for entry in reversed(scoped) if start < entry[0] < end
                            and _tool(entry[1], 'menu', action='list')), (0, {}))
    _require(start < scene_line < menu_line < end and scene['kind'] == menu['kind'] == 'tool'
             and json_equal(scene['args'], {'kind': 'scene'}), 'Missing original ordered scene and menu readiness reads')
    menu_result = menu['result']
    if json_equal(menu['args'], {'action': 'list'}):
        marker_line, marker = _one(rows, _kind('readiness-api-contract'), 'official readiness admission')
        admission = state.get('readinessApi', {})
        _require(marker_line < scene_line and 'scenarioStep' not in marker and marker.get('gameplayReady') is False
                 and all(entry.get('contract') == OFFICIAL_MENU_CONTRACT and entry.get('nativeMenuFlags') is False
                         for entry in (marker, admission))
                 and menu_result.get('menuObservationContract') == OFFICIAL_MENU_CONTRACT
                 and menu_result.get('adapterWarnings') == [
                     'includeFlags unavailable in official DevBench; conservative menu names and blockedBy are used'],
                 'Plain menu list has no matching original official readiness admission')
    else:
        _require(json_equal(menu['args'], {'action': 'list', 'includeFlags': True})
                 and menu_result.get('menuObservationContract') != OFFICIAL_MENU_CONTRACT,
                 'Missing original native menu flags')
    _require(json_equal(owned_saves._ready_cell(scene['result'], menu_result), destination)
             and (expected is None or (json_equal(scene['result'], expected['scene'])
                                       and json_equal(menu_result, expected['menus']))),
             'Original scene and menu reads do not confirm the saved gameplay cell')
    return {'sceneLine': scene_line, 'menuLine': menu_line}


def _save(directory, state, rows, scoped, slot, tag):
    begin, marker = _one(scoped, _kind('owned-save-intent'), 'owned save intent')
    end, completion = _one(scoped, _kind('owned-save-completed'), 'owned save completion')
    record = completion['record']
    source = record['sourceWorld']
    stem = record['stem']
    requested = 'Autotest_' + state['id'].replace('-', '_') + '_' + tag.replace('-', '_')
    request = {'action': 'save', 'name': requested}
    _require(marker.get('runId') == completion.get('runId') == state['id']
             and marker.get('saveTag') == completion.get('saveTag') == tag
             and json_equal(record, state['ownedSaves'][tag]) and json_equal(marker['source'], source)
             and json_equal(record['sourceGame'], source['game'])
             and json_equal(record['sourceWorldGeneration'], source['worldGeneration'])
             and record.get('completed') is True and record.get('ownedByAttempt') is True
             and json_equal(marker['cell'], record['cell'])
             and json_equal(marker['request'], request) and json_equal(record['saveRequest'], request)
             and record.get('requestedStem') == requested and type(stem) is str
             and re.fullmatch(r'[A-Za-z0-9_-]{1,160}', stem)
             and (stem == requested or stem.startswith(requested + '_')),
             'Owned save intent, original completion and final run state differ')
    from .bridge_save_receipts import archive_path
    saves = archive_path(directory, state)
    if state['configuration'].get('bridge_environment'):
        _bridge_mapping(state, scoped, source, 0, begin)
    for suffix in ('ess', 'skse'):
        _entries(saves / f'{stem}.{suffix}')
    files = owned_saves.archived_pair(saves, stem)
    _require(json_equal(files, record['files']), 'Archived ESS/SKSE bytes differ from the original pair')
    _require(json_equal(slot['raw'], {'save': {'completed': True, 'ownedByAttempt': True,
             'essSha256': files['ess']['sha256'], 'skseSha256': files['skse']['sha256'],
             'stem': stem, 'cell': record['cell'], 'basis': record['completionBasis']}}),
             'Original save step does not describe the archived pair')
    guard, ordinal = _checkpoint(rows, scoped, begin, source, state)
    line = _dispatch(rows, scoped, slot, begin, end, 'save', request, record['saveAcknowledgement'])
    prior_restart = _restart_for_game(state, source['game'])
    envelopes, events = _lifecycle(rows, scoped, source, tag, 'save', line, end, record['eventCursor'],
                                   state['id'], ordinal, prior_restart and prior_restart['ordinal'])
    saves_observed = [event for event in events if lifecycle(event) == 'saveGame']
    _require(len(saves_observed) == 1 and json_equal(saves_observed[0], record['saveEvent'])
             and not any(owned_saves._save_world_changed(event) for event in events),
             'Save did not observe one native save event in the same world')
    observed = next(i for i, row in envelopes if saves_observed[0] in row['envelope']['events'])
    readiness = _ready(rows, scoped, state, observed, end, record['cell'])
    _require(envelopes[-1][0] > readiness['menuLine'], 'Save lacks a final lifecycle check after readiness')
    return record, {'receipt': slot['proof'], 'intentLine': begin, 'completedLine': end, 'guardLine': guard,
                    'dispatchLine': line, 'eventLine': observed, 'event': record['saveEvent'],
                    'readiness': readiness, 'sourceWorld': source, 'files': files, 'stem': stem}


def _load(directory, state, rows, scoped, slot, tag, record, save_proof):
    begin, marker = _one(scoped, _kind('owned-load-intent'), 'owned load intent')
    end, completion = _one(scoped, _kind('owned-load-completed'), 'owned load completion')
    transition = completion['transition']
    source, saved_world = transition['beforeWorld'], record['sourceWorld']
    restarting = _declared(slot['declared'], 'restart_game') == tag
    game = transition['afterGame']
    intent, ordinal, destination = transition['loadIntent'], transition['ordinal'], record['cell']
    save_directory = state['ownedSaveDirectory']
    kind = state.get('ownedSaveMappingProbe', {}).get('kind')
    _require(kind != VR_NONCE_MODE or state['gameEdition'] == 'vr',
             'Default native load mapping is specific to the guarded VR provider')
    _require((kind == BRIDGE_NONCE_MODE) == bool(state['configuration'].get('bridge_environment')),
             'Native environment and save mapping differ')
    request = owned_saves.load_request(state, record['stem'], se_restart=restarting and state['gameEdition'] == 'se')
    if request.get('requirePlugins'):
        listed, row = _one(scoped, lambda r: _tool(r, 'game', action='list') and 'checkPlugins' in r['args'],
                           'pre-load plugin check')
        _require(save_proof['completedLine'] < listed < begin and row['kind'] == 'tool'
                 and json_equal(row['args'], {'action': 'list', 'filter': record['stem'], 'limit': 2, 'checkPlugins': True}),
                 'Load plugin check is out of order or scoped to another save')
        owned_saves.require_clean_save(owned_saves.save_listing(state, row['result'], record['stem']))
        owned_saves.check_ack(request, intent['receipt'])
    expected = {'game': game, 'saveTag': tag, 'stem': record['stem'], 'files': record['files'],
                'request': request, 'destinationCell': destination, 'directory': save_directory,
                'requestAttempted': True, 'acknowledged': False}
    _require(save_proof['completedLine'] < begin and marker.get('runId') == completion.get('runId') == state['id']
             and ntpath.isabs(save_directory) and type(ordinal) is int and 1 <= ordinal <= len(state['ownedLoadHistory'])
             and json_equal(transition, state['ownedLoadHistory'][ordinal - 1])
             and transition.get('completed') is True and transition.get('saveTag') == tag
             and json_equal(marker.get('ordinal'), ordinal) and json_equal(marker['source'], source)
             and json_equal(marker['cursorBefore'], transition['cursorBefore'])
             and json_equal(marker['intent'], expected)
             and json_equal(intent, {**expected, 'acknowledged': True, 'receipt': intent['receipt']})
             and json_equal(transition['destinationCell'], destination)
             and transition.get('restartRequested', False) is restarting
             and json_equal(transition['beforeGame'], source['game'])
             and (not json_equal(game, source['game'])) is restarting
             and saved_world['worldGeneration'] <= source['worldGeneration']
             and (not json_equal(saved_world['game'], source['game']) or record['eventCursor'] <= source['cursor'])
             and json_equal(transition['worldGeneration'], source['worldGeneration'] + 1),
             'Load intent, exact saved pair, process or world progression differs from original history')
    lifecycle = slot['raw']['lifecycle']
    _require(lifecycle.get('worldReady') is True and lifecycle.get('pidChanged') is restarting
             and lifecycle.get('generationChanged') is True
             and json_equal(lifecycle['destinationCell'], destination)
             and json_equal(lifecycle['worldGeneration'], transition['worldGeneration']),
             'Original load step does not confirm the declared process and new ready world')
    guard, previous = _checkpoint(rows, scoped, begin, source, state)
    if state['configuration'].get('bridge_environment'):
        _bridge_mapping(state, scoped, source, 0, guard)
    _require(ordinal == (previous or 0) + 1, 'Load ordinal does not follow its source world')
    after = source
    restart_proof = {}
    restart = _restart_for_game(state, game)
    if restarting:
        from .restart_archive import verify_restart
        baseline, restart_proof = verify_restart(directory, state, rows, scoped, slot, guard, begin, transition, record)
        after = {**source, **{key: baseline[key] for key in ('game', 'port', 'cursor')}}
    else:
        _require(json_equal(transition['cursorBefore'], source['cursor']),
                 'Same-process load did not retain its source event cursor')
    line = _dispatch(rows, scoped, slot, begin, end, 'load', request, intent['receipt'])
    envelopes, events = _lifecycle(rows, scoped, after, tag, 'load', line, end, transition['cursor'],
                                   state['id'], ordinal, restart and restart['ordinal'])
    crossing = list(world_changes(events))
    _require(load_complete(crossing) and json_equal(crossing, transition['events'])
             and json_equal([event for event in events if event['topic'] == 'world_observer.lifecycle'],
                            transition['observerLifecycleEvents']),
             'Load lacks the original unique ordered native pre/post-load events')
    post = next(i for i, row in envelopes if crossing[-1] in row['envelope']['events'])
    readiness = _ready(rows, scoped, state, post, end, destination, transition)
    _require(envelopes[-1][0] > readiness['menuLine'] and all(
        event['topic'] != 'scene.cellLoaded' or event.get('data', {}).get('cell') == destination['editorId']
        for i, row in envelopes if i > readiness['menuLine'] for event in row['envelope']['events']),
        'Load did not retain the destination through its final lifecycle check')
    return {'receipt': slot['proof'], 'intentLine': begin, 'completedLine': end, 'guardLine': guard,
            'dispatchLine': line, 'postLoadLine': post, 'events': crossing, 'readiness': readiness,
            'ordinal': ordinal, 'beforeWorld': source, 'worldGeneration': transition['worldGeneration'],
            'afterWorld': {'transitionKey': 'ownedLoadTransition', 'game': after['game'], 'port': after['port'],
                           'cursor': transition['cursor'], 'worldGeneration': transition['worldGeneration']},
            'destinationCell': destination, **restart_proof}


def verify(directory, section, index, readback_index=None):
    output = {'schemaVersion': 1, 'scope': 'declared-owned-save-load', 'status': 'unverified'}
    try:
        directory = Path(directory).absolute()
        _entries(directory, directory=True)
        state, _ = _read_json(directory / 'state.json')
        result, _ = _read_json(directory / 'result.json')
        scenario, scenario_hash = _read_json(directory / 'scenario.json')
        run_id, game, edition = state['id'], state['game'], state['gameEdition']
        _require(type(index) is int and index >= 0 and section in ('steps', 'postSteps'),
                 'Select one declared load step with a nonnegative index')
        _require(type(run_id) is str and _RUN_ID.fullmatch(run_id) and result.get('id') == run_id
                 and state.get('done') is True and state['configuration'].get('game_edition', 'vr') == edition
                 and edition in ('se', 'vr') and qualification_modules._valid_game(game)
                 and ntpath.basename(game['path']).casefold() == {'se': 'skyrimse.exe', 'vr': 'skyrimvr.exe'}[edition]
                 and json_equal(scenario, state['scenario']) and scenario_hash == state['scenarioHash'],
                 'Archive lacks a final run state bound to the exact original scenario and game process')
        output.update(runId=run_id, edition=edition, scenarioSha256=scenario_hash)
        if state['configuration'].get('bridge_environment'):
            from .bridge_save_receipts import verify_checkpoints
            verify_checkpoints(state, result)
        validate(scenario, state.get('configuration'))
        tag, slots = _slots(directory, scenario, section, index, run_id, readback_index)
        _require('owned_saves.py' in state['executorHashes'], 'Run has no owned-save executor source pin')
        restarting = _declared(slots[1]['declared'], 'restart_game') is not None
        if restarting:
            _require({'game_restart.py', 'launch_lineage.py', 'devbench_startup.py', 'restart_budget.py'} <=
                     state['executorHashes'].keys(), 'Archive has no source catalogue for the owned restart contract')
        source = _archived_source_proof(directory, state['executorHashes'], edition)
        dependencies = state['configuration'].get('inspect_dependencies', {}) if readback_index is not None else {}
        if readback_index is not None:
            _require(slots[2]['declared'].get('args', {}).get('kind') in dependencies,
                     'Selected inspect readback has no configured pinned dependency')
            _require({'initial_world.py', 'inspect_dependencies.py', 'scenarios.py'} <= state['executorHashes'].keys(),
                     'Archive has no source catalogue for the guarded inspect contract')
        journal_hash, rows, groups = _journal(directory / 'steps.jsonl', slots, dependencies, restarting=restarting)
        record, save = _save(directory, state, rows, groups[0], slots[0], tag)
        load = _load(directory, state, rows, groups[1], slots[1], tag, record, save)
        if readback_index is not None:
            from .readback_archive import verify_readback
            output['readback'] = verify_readback(directory, state, rows, groups[2], slots[2], load, dependencies)
        output.update(status='verified', game=load['afterWorld']['game'], saveTag=tag, save=save, load=load,
                      executorSource=source, journalSha256=journal_hash)
    except _ReceiptIssue as error:
        output.update(reason=str(error), receiptIssue=error.issue)
    except _PROOF_ERRORS as error:
        output['reason'] = str(error)
    return output


def main(args):
    parser = argparse.ArgumentParser(prog='skyrim-autotest verify-load')
    parser.add_argument('--run-directory', required=True, type=Path)
    parser.add_argument('--section', default='steps', choices=('steps', 'postSteps'))
    parser.add_argument('--index', required=True, type=int, help='Zero-based index of load_game or restart_game')
    parser.add_argument('--readback-index', type=int, help='Zero-based index of a later pinned inspect step')
    options = parser.parse_args(args)
    verdict = verify(options.run_directory, options.section, options.index, options.readback_index)
    print(json.dumps(verdict, indent=2))
    return 0 if verdict['status'] == 'verified' else 2
