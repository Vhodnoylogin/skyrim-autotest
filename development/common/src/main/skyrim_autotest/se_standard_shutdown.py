"""Prepare and prove the post-load anchor of the reviewed standard SE exit."""

import copy
import hashlib
import json
import math
import time

from . import actor_domain, fixture_anchor as arena, se_camera, se_look
from .fixture_actors import PLAYER
from .platform_client import owned_world
from .interactive_bindings import BindingError, _native_call
from .menu_crosshair import _engine_camera
from .readiness_state import gameplay_ready
from .se_gameplay import _require_neutral_keyboard


KEY = 'seStandardShutdownAnchor'
POLICY = 'main-menu-v1'
MARKER_BASE = '0x0000003B'
ANCHOR_RADIUS = 4
ORIENTATION_TOLERANCE = math.radians(1)
MOVE_ENTRY = {'script': 'ObjectReference', 'function': 'MoveTo', 'returnType': 'none'}
MOVE_TARGET = PLAYER['reference']


def selected(state):
    from .qualification_run import standard_se_scenario

    config = state.get('configuration', {})
    return (config.get('game_edition') == 'se' and config.get('se_shutdown') == POLICY
            and standard_se_scenario(state.get('scenario')))


def _within(value, expected, tolerance):
    return (isinstance(value, list) and len(value) == 3
            and all(type(axis) in (int, float) and math.isfinite(axis) for axis in value)
            and math.dist(value, expected) <= tolerance)


def _level(view):
    return (view['pov'] == 'first' and view['stateId'] == 0
            and abs(view['pitch']) <= ORIENTATION_TOLERANCE
            and abs(math.remainder(view['yaw'] - math.pi / 2, math.tau)) <= ORIENTATION_TOLERANCE)


def _pose(view, handle):
    return (_level(view) and view['playerHandle'] == handle
            and _within(view['playerPosition'], arena.POSITION, ANCHOR_RADIUS))


def _world(state):
    return {'game': state['game'], 'worldGeneration': state['ownedWorldGeneration'],
            'runId': state['id'], 'port': state['port']}


def _matches_load(state, world):
    load = state.get('ownedLoadTransition', {})
    before = load.get('beforeWorld', {})
    return (load.get('completed') is True and load.get('worldInvalidated') is not True
            and load.get('beforeGame') == load.get('afterGame') == world['game']
            and load.get('worldGeneration') == world['worldGeneration']
            and type(before.get('worldGeneration')) is int
            and before['worldGeneration'] + 1 == world['worldGeneration']
            and before.get('game') == world['game'] and before.get('port') == world['port']
            and load.get('destinationCell') == {'formId': arena.CELL, 'editorId': 'QASmoke'}
            and load.get('loadIntent', {}).get('acknowledged') is True
            and load.get('probeInvalidatedAtLoad') is True
            and load.get('saveTag') == 'cycle-checkpoint'
            and type(load.get('ordinal')) is int and load['ordinal'] == 1)


def _matches_anchor(anchor, generation, world):
    marker = anchor.get('target', {})
    return (anchor.get('recipe') == arena.RECIPE and anchor.get('status') == 'prepared'
            and anchor.get('runId') == world['runId'] and anchor.get('game') == world['game']
            and anchor.get('worldGeneration') == generation
            and anchor.get('headingDegrees') == arena.HEADING and anchor.get('offsetGameUnits') == arena.OFFSET
            and anchor.get('steps') == {'MoveTo': 'returned', 'SetAngle': 'returned'}
            and _within(anchor.get('position'), arena.POSITION, ANCHOR_RADIUS)
            and all(marker.get(key) == value for key, value in arena.TARGET.items())
            and _within(marker.get('position'), arena.TARGET_POSITION, .01))


def _incarnations(backend, reference):
    player, player_row, _ = actor_domain.anchor(backend, MOVE_TARGET)
    marker, marker_row, _ = actor_domain.anchor(backend, reference)
    if (player_row.get('baseForm') != PLAYER['base'] or player_row.get('cellForm') != arena.CELL
            or player_row.get('loaded3D') is not True or marker_row.get('baseForm') != MARKER_BASE
            or marker_row.get('cellForm') != arena.CELL
            or not _within(marker_row.get('position'), arena.TARGET_POSITION, .01)
            or any(marker[key] != player[key] for key in ('sessionId', 'loadGeneration'))):
        raise BindingError('Post-load Player or stock anchor does not match the exact loaded QASmoke world')
    return player, marker


def _stock_marker(backend, anchor):
    reference = actor_domain.form(backend.resolve(arena.TARGET))
    if (reference != anchor['target']['reference'] or int(reference, 16) >> 24 >= 0xFE
            or int(reference, 16) & 0xFFFFFF != int(arena.TARGET['localId'], 16)):
        raise BindingError('Expected the original full-plugin Dragonborn reference')
    return reference


def interactive_marker(backend, world, handle):
    """Allow cleanup only in the same disposable initial world after an observed player move."""
    state = backend.s.state
    config = state.get('configuration', {})
    hold = state.get('interactiveSession', {})
    initial = state.get('initialWorldTransition', {})
    anchor = state.get('fixtureAnchor', {})
    attempts = state.get('seMotionAttempts', {})
    if (config.get('se_fixture_anchor') != arena.RECIPE or not config.get('se_new_game_ui')
            or config.get('game_edition') != 'se' or config.get('se_shutdown') != POLICY
            or not config.get('interactive_session', {}).get('seMoveHold') or selected(state)
            or hold.get('ready') is not False or hold.get('reason') != 'owner-finished'
            or state.get('ownerSceneHandoff') or hold.get('uncertainCommandIds')
            or not attempts or any(row.get('status') != 'completed' for row in attempts.values())
            or state.get('ownedLoadTransition') or state.get('ownedGameRestartCount') or state.get('gameRestartHistory')
            or initial.get('completed') is not True or initial.get('worldInvalidated')
            or initial.get('afterGame') != world['game'] or initial.get('worldGeneration') != world['worldGeneration']
            or not _matches_anchor(anchor, world['worldGeneration'], world)):
        return None
    reference = _stock_marker(backend, anchor)
    if (handle != anchor['playerIncarnation']['runtimeHandle']
            or _incarnations(backend, reference) != (anchor['playerIncarnation'], anchor['target']['incarnation'])):
        raise BindingError('Interactive exit requires the original player and stock marker in the same world')
    return reference


def _guard(backend, world):
    if owned_world(backend) != world or not _matches_load(backend.s.state, world):
        raise BindingError('Post-load anchor requires the completed same-process owned save and world')
    scene = backend.call('inspect', {'kind': 'scene'})
    menus = backend.call('menu', {'action': 'list', 'includeFlags': True})
    if not gameplay_ready(scene, menus, 'QASmoke') or scene['cell'].get('formId') != arena.CELL:
        raise BindingError('Post-load anchor requires unobstructed loaded QASmoke')
    _require_neutral_keyboard(backend)


def _admit(backend, world):
    _guard(backend, world)
    state = backend.s.state
    anchor = state.get('fixtureAnchor', {})
    if not _matches_anchor(anchor, state['ownedLoadTransition']['beforeWorld']['worldGeneration'], world):
        raise BindingError('Post-load return requires the original verified stock anchor')
    arena._qualify(backend)
    marker_reference = _stock_marker(backend, anchor)
    player, marker = _incarnations(backend, marker_reference)
    for current, original in ((player, anchor['playerIncarnation']),
                              (marker, anchor['target']['incarnation'])):
        if (current['sessionId'] != original['sessionId']
                or current['loadGeneration'] <= original['loadGeneration']):
            raise BindingError('Post-load marker and Player need an advanced native world epoch')
    pins = se_look.policy(state['configuration']['se_look'])
    _engine_camera(backend.call('camera', {'action': 'get'}))
    camera = se_camera.Observer(backend, world, int(arena.CELL, 16), pins['cameraObserverSha256'])
    view = camera.read()
    if not _level(view) or view['playerHandle'] != player['runtimeHandle']:
        raise BindingError('Post-load return requires the same level first-person camera as its original control')
    return anchor, marker_reference, player, marker, camera, view


def prepare(backend):
    """Return the exact loaded Player to its verified stock anchor, once."""
    session = backend.s
    state = session.state
    if (KEY in state or not selected(state) or state.get('interactiveSession')
            or not state.get('qualificationProfileInputs') or not state.get('dispatchInputs')
            or state.get('ownedGameRestartCount', 0) or state.get('gameRestartHistory')):
        raise BindingError('Post-load return requires the exact admitted standard SE scenario, and never replays')
    world = _world(state)
    anchor, reference, player, marker, camera, before = _admit(backend, world)
    _guard(backend, world)
    if _incarnations(backend, reference) != (player, marker):
        raise BindingError('Post-load stock anchor or Player incarnation changed before dispatch')
    record = {'schemaVersion': 1, 'status': 'intent', 'world': world,
              'preparationId': anchor['preparationId'], 'loadOrdinal': state['ownedLoadTransition']['ordinal'],
              'scenarioStep': copy.deepcopy(state['activeScenarioStep']), 'reference': reference,
              'playerIncarnation': player, 'markerIncarnation': marker, 'before': before,
              'cameraAdmission': copy.deepcopy(camera.admission), 'cellId': arena.CELL,
              'expectedPosition': list(arena.POSITION), 'offsetGameUnits': list(arena.OFFSET),
              'startedMonotonic': time.monotonic(), 'deadlineMonotonic': backend.end, 'samples': [],
              'dispatchAttempted': False, 'dispatchReturned': False}
    state[KEY] = record
    session.save()
    session.log('se-standard-shutdown-anchor-intent', receipt=copy.deepcopy(record))
    record['dispatchAttempted'] = True
    session.save()
    try:
        _native_call(backend, MOVE_ENTRY, [{'form': reference}, *arena.OFFSET, False], MOVE_TARGET)
        record['dispatchReturned'] = True
        session.save()
        for index in range(2):
            if index:
                backend.pause(.21)
            _guard(backend, world)
            if _incarnations(backend, reference) != (player, marker):
                raise BindingError('Post-load marker or Player incarnation changed during anchor observation')
            _engine_camera(backend.call('camera', {'action': 'get'}))
            view = camera.read()
            if not _pose(view, player['runtimeHandle']):
                raise BindingError('Actual post-load Player did not reach the level first-person anchor')
            if record['samples']:
                first = record['samples'][0]
                if (math.dist(first['playerPosition'], view['playerPosition']) > 1
                        or view['projectionSample']['clock'] - first['projectionSample']['clock'] < 200_000_000):
                    raise BindingError('The two post-load anchor observations were not fresh and settled')
            record['samples'].append(view)
            session.save()
        _guard(backend, world)
        record.update(status='prepared', completedMonotonic=time.monotonic())
        session.save()
        session.log('se-standard-shutdown-anchor-prepared', receipt=copy.deepcopy(record))
        return {'anchor': {'prepared': True, 'position': record['samples'][-1]['playerPosition']}}
    except BaseException:
        record['status'] = 'uncertain'
        session.save()
        raise


def require_prepared(state):
    """Guard against beginning a selected stock menu exit after a failed return."""
    record = state.get(KEY, {})
    world = _world(state)
    if (not _matches_load(state, world) or not _matches_anchor(state.get('fixtureAnchor', {}), state['ownedLoadTransition']['beforeWorld']['worldGeneration'], world)
            or record.get('status') != 'prepared' or record.get('world') != world
            or record.get('dispatchReturned') is not True):
        raise BindingError('Standard SE menu exit requires the independently verified post-load Player anchor')
    return record


_CROSSHAIR = {'action': 'call', 'script': 'Game', 'function': 'GetCurrentCrosshairRef', 'args': []}
_TO_MENU = {'action': 'call', 'script': 'Game', 'function': 'QuitToMainMenu', 'args': []}
_EMPTY = {'called': True, 'returned': None, 'returnedType': 'none'}


def _empty(value):
    return (isinstance(value, dict) and value.get('called') is True and 'returned' in value
            and value['returned'] is None and str(value.get('returnedType', '')).casefold() in ('none', 'objectreference'))


def _fresh_views(views, admission):
    from .inspect_extension import require_fresh_snapshot

    previous = None
    for view in views:
        cursor = view['projectionSample']
        if cursor['session'] != admission['session'] or cursor['epoch'] != admission['epoch']:
            raise ValueError('Standard SE exit camera session or epoch changed across samples')
        require_fresh_snapshot(previous, cursor)
        previous = cursor


def _cache_samples(record, anchor):
    receipt = record['crosshairRelease']
    last = receipt['samples'][-3:]
    if (receipt.get('released') is not True or receipt.get('route') != 'native-projected-camera-axis'
            or receipt['world'] != anchor['world'] or receipt['cellId'] != int(arena.CELL, 16)
            or len(last) != 3 or any(not _empty(sample['value']) for sample in last)
            or any(not all(_pose(sample[key], anchor['playerIncarnation']['runtimeHandle'])
                           for key in ('beforeCamera', 'afterCamera')) for sample in last)):
        raise ValueError('Standard SE menu exit has no three empty typed cache reads at the level owned anchor')
    a, b, final = [sample['observedMonotonic'] for sample in last]
    if not anchor['completedMonotonic'] < a < b < final <= record['deadlineMonotonic'] or b - a < .2:
        raise ValueError('Standard SE menu cache samples were not independently observed before the deadline')
    if receipt['cameraAdmission'] != anchor['cameraAdmission']:
        raise ValueError('Standard SE exit camera admission changed after the anchor return')
    _fresh_views([anchor['samples'][-1], *(sample[key] for sample in last
                  for key in ('beforeCamera', 'afterCamera'))], receipt['cameraAdmission'])
    return last


def guard_cache(session, record, anchor):
    """Final runtime guard after the two nulls and one fresh cache bracket."""
    if require_prepared(session.state) is not anchor:
        raise BindingError('Standard anchor changed before the main-menu return')
    _cache_samples(record, anchor)
    from .platform_client import PlatformClient

    _require_neutral_keyboard(PlatformClient(session, record['deadlineMonotonic']))


def _choose(rows, predicate, reason):
    matches = [(line, row) for line, row in rows if predicate(row)]
    if len(matches) != 1:
        raise ValueError('Standard SE exit requires one original ' + reason)
    return matches[0]


def _kind(rows, name):
    return _choose(rows, lambda row: row.get('kind') == name, name)


def _tool(rows, name, arguments):
    line, row = _choose(rows, lambda row: row.get('kind') in ('tool', 'tool-error')
                        and row.get('tool') == name and row.get('args') == arguments, name + ' tool request')
    if row['kind'] != 'tool':
        raise ValueError('Standard SE exit contains an unacknowledged ' + name + ' request')
    return line, row['result']


def _camera_line(rows, view, state, anchor, admission):
    from .inspect_extension import snapshot_cursor
    from .semantic_companion import json_equal

    projection = view['projectionSample']
    nonce = projection['requestNonce']
    line, row = _choose(rows, lambda row: row.get('kind') == 'tool' and row.get('tool') == 'inspect'
                        and row.get('args', {}).get('kind') == se_camera.PROVIDER
                        and row['args'].get('action') == 'snapshot' and row['args'].get('requestNonce') == nonce,
                        'native projected camera snapshot')
    raw = row['result']
    pins = se_look.policy(state['configuration']['se_look'])
    if admission['module']['sha256'] != pins['cameraObserverSha256']:
        raise ValueError('Standard SE exit camera provider differs from the exact admitted pin')
    cursor = snapshot_cursor(se_camera.export(pins['cameraObserverSha256']), row['args'], raw,
                             anchor['world']['game'], anchor['world']['worldGeneration'], admission, nonce)
    actual = {**se_camera.projected_view(raw, int(arena.CELL, 16)),
              'projectionSample': {'requestNonce': nonce, **cursor}}
    if not json_equal(actual, view):
        raise ValueError('Standard SE exit camera sample differs from its original native response')
    return line


def _anchor_lines(rows, state, anchor):
    from .semantic_companion import json_equal

    intent_line, intent = _kind(rows, 'se-standard-shutdown-anchor-intent')
    ready_line, ready = _kind(rows, 'se-standard-shutdown-anchor-prepared')
    pre = copy.deepcopy(anchor)
    pre.update(status='intent', samples=[], dispatchAttempted=False, dispatchReturned=False)
    pre.pop('completedMonotonic')
    if not json_equal(intent['receipt'], pre) or not json_equal(ready['receipt'], anchor):
        raise ValueError('Standard SE exit anchor intent or completion differs from the original archive')
    load_line, completion = _kind(rows, 'owned-load-completed')
    if not json_equal(completion['transition'], {**state['ownedLoadTransition'],
                                                'cursor': completion['transition']['cursor']}):
        raise ValueError('Standard SE exit load completion differs from the retained same-process transition')
    step = anchor['scenarioStep']
    declared = state['scenario']['steps'][step['index']]
    from .restart_budget import step_identity

    if (step != step_identity('steps', len(state['scenario']['steps']) - 1, declared)
            or declared['args'] != {'operation': 'object.perform',
                                    'request': {'domain': 'se-gameplay', 'action': 'prepare-shutdown-anchor'}}):
        raise ValueError('Anchor move is not the terminal declared standard SE step')
    def move(row):
        args = row.get('args', {})
        return (row.get('kind') in ('tool', 'tool-error') and row.get('tool') == 'papyrus'
                and args.get('function') == 'MoveTo' and args.get('self') == {'form': MOVE_TARGET}
                and row.get('scenarioStep', {}).get('section') == 'steps'
                and row['scenarioStep'].get('index') == step['index'])
    post_load_moves = [(i, row) for i, row in rows if i > load_line and row.get('kind') in ('tool', 'tool-error')
                       and row.get('tool') == 'papyrus' and row.get('args', {}).get('function') == 'MoveTo'
                       and row['args'].get('self') == {'form': MOVE_TARGET}]
    move_line, original = _choose(post_load_moves, move, 'post-load Player MoveTo')
    if len(post_load_moves) != 1:
        raise ValueError('Standard SE exit cannot accept a repeated or undeclared post-load Player relocation')
    args = original['args']
    compact = {key: value for key, value in args.items() if key != 'timeoutMs'}
    if (original['kind'] != 'tool' or not json_equal(original.get('result'), _EMPTY)
            or compact != {'action': 'call', 'script': 'ObjectReference', 'function': 'MoveTo',
                           'self': {'form': MOVE_TARGET}, 'args': [{'form': anchor['reference']}, *arena.OFFSET, False]}
            or not anchor['startedMonotonic'] < anchor['completedMonotonic'] < anchor['deadlineMonotonic']):
        raise ValueError('Standard SE exit lacks the exact returned and bounded stock marker MoveTo')
    samples = anchor['samples']
    if (len(samples) != 2 or any(not _pose(view, anchor['playerIncarnation']['runtimeHandle']) for view in samples)
            or math.dist(samples[0]['playerPosition'], samples[1]['playerPosition']) > 1
            or samples[1]['projectionSample']['clock'] - samples[0]['projectionSample']['clock'] < 200_000_000):
        raise ValueError('Standard SE exit lacks two independently measured settled anchor samples')
    _fresh_views([anchor['before'], *samples], anchor['cameraAdmission'])
    before = _camera_line(rows, anchor['before'], state, anchor, anchor['cameraAdmission'])
    first, second = [_camera_line(rows, view, state, anchor, anchor['cameraAdmission']) for view in samples]
    if not load_line < before < intent_line < move_line < first < second < ready_line:
        raise ValueError('Standard SE exit did not return once after owned load and confirm the anchor before cleanup')
    return ready_line, {'load': load_line, 'anchorIntent': intent_line, 'anchorMoveTo': move_line,
                        'anchorSamples': [first, second], 'anchorPrepared': ready_line}


def _cache_lines(rows, state, record, anchor, ready_line, menu_line):
    from .semantic_companion import json_equal

    samples = _cache_samples(record, anchor)
    release_line, logged = _kind(rows, 'menu-exit-crosshair-released')
    released = copy.deepcopy(record['crosshairRelease'])
    released['samples'].pop()
    if not json_equal(logged['receipt'], released):
        raise ValueError('Standard SE exit lost the original two-null release record')
    admission = released['cameraAdmission']
    result = []
    right_lines = []
    previous = ready_line
    for sample in samples:
        left = _camera_line(rows, sample['beforeCamera'], state, anchor, admission)
        right = _camera_line(rows, sample['afterCamera'], state, anchor, admission)
        if not previous < left < right < menu_line:
            raise ValueError('Standard SE exit cache camera brackets are out of order')
        called, original = _tool([(i, row) for i, row in rows if left < i < right], 'papyrus', _CROSSHAIR)
        if not json_equal(original, sample['value']) or not _empty(original):
            raise ValueError('Standard SE exit typed cache read differs from its original empty result')
        result.append(called)
        right_lines.append(right)
        previous = right
    if not right_lines[1] < release_line < result[2]:
        raise ValueError('Standard SE exit lacks a distinct freshly repeated cache check before return')
    neutral = [(i, row) for i, row in rows if previous < i < menu_line and row.get('kind') == 'tool'
               and row.get('tool') == 'input' and row.get('args') == {'action': 'status'}]
    from .se_gameplay import INPUT_CONTRACT

    if not any(row['result'].get('contract') == INPUT_CONTRACT and row['result'].get('ready') is True
               and row['result'].get('held') == [] for _, row in neutral):
        raise ValueError('Standard SE exit lacks the original neutral input read before teardown')
    return result


def _menu_lifecycle(rows, record, world, returned, selected_line):
    observations = [(i, row) for i, row in rows if row.get('kind') == 'se-standard-exit-lifecycle']
    cursor = record['cursorBeforeMainMenu']
    opened = False
    if type(cursor) is not int or cursor < 0:
        raise ValueError('Standard SE exit lacks an original before-menu lifecycle cursor')
    for i, row in observations:
        head = row['headSeq']
        if (not returned < i < selected_line or row['world'] != world or row['cursorBefore'] != cursor
                or type(head) is not int or head < cursor or not isinstance(row['events'], list)):
            raise ValueError('Standard SE menu lifecycle ownership or event window changed')
        for event in row['events']:
            data = event['data']
            if (type(event['seq']) is not int or event['seq'] != cursor + 1 or event['seq'] > head
                    or not isinstance(data, dict)
                    or event['topic'] == 'lifecycle' and data.get('event') in ('newGame', 'preLoadGame', 'postLoadGame')):
                raise ValueError('Standard SE menu lifecycle has a gap or crossed a new owned world')
            cursor = event['seq']
            if event['topic'] == 'menu' and data.get('name') == 'Main Menu':
                if type(data.get('opening')) is not bool:
                    raise ValueError('Standard SE menu event has no native opening state')
                opened = data['opening']
    if (not observations or not opened or cursor != observations[-1][1]['headSeq']
            or cursor != record['mainMenuCursor'] or record.get('mainMenuOpenedObserved') is not True):
        raise ValueError('Standard SE exit lacks the newly observed Main Menu event')
    return [i for i, _ in observations]


def _menu_snapshot(rows, first, last, remembered=None, *, menu_state, selected=False):
    from . import startup_ui
    from .menu_shutdown import selection
    from .semantic_companion import json_equal

    gets = [(i, row) for i, row in rows if first < i < last and row.get('kind') == 'tool'
            and row.get('tool') == 'gfx' and row.get('args', {}).get('op') in ('get', 'batch')]
    batch = bool(gets and gets[-1][1]['args']['op'] == 'batch')
    gets = gets[-2:] if batch else gets[-5:]
    original = iter(gets)
    def reply(name, args):
        _, row = next(original, (None, {}))
        if row.get('tool') != name or not json_equal(row.get('args'), args):
            raise ValueError('Standard SE exit native menu snapshot is incomplete or has unexpected fields')
        return row['result']
    snapshot = startup_ui.snapshot_call(reply, batch=batch)
    entry = selection(snapshot, menu_state, selected=selected)
    if remembered is not None and not json_equal(snapshot, remembered):
        raise ValueError('Standard SE exit native menu readback differs from the recorded exact QUIT selection')
    return entry, [i for i, _ in gets]


def verify(directory, state, result, terminal):
    """Join the exact standard archive to its conditional guarded stock menu route."""
    from . import startup_ui
    from .exit_projection import first_exit_observation
    from .qualification_run import _bytes
    from .semantic_companion import json_equal

    record = state['gracefulGameExit']
    anchor = require_prepared(state)
    game = state['game']
    if (not selected(state) or game != record['game'] or record['standardAnchor'] != anchor['preparationId']
            or not json_equal(record, result.get('gracefulGameExit')) or record['command'] != 'menu-main-quit'
            or record.get('requestAttempted') is not True or record.get('observedGone') is not True
            or record['status'] != 'observed-gone' or record.get('desktopRequestError')
            or record.get('mainMenuAlreadyOpen') or state.get('forcedGameStop') or result.get('forcedGameStop')
            or not json_equal(state['gameTermination'], result.get('gameTermination'))
            or not json_equal(state['gameProcessObservations'], result.get('gameProcessObservations'))):
        raise ValueError('Standard SE archive did not complete the exact owned stock native menu exit')
    start, deadline, finish = [record[key] for key in ('startedMonotonic', 'deadlineMonotonic', 'waitFinishedMonotonic')]
    if not all(type(n) in (int, float) and math.isfinite(n) for n in (start, deadline, finish)) \
            or not 0 <= start < finish < deadline <= start + 45:
        raise ValueError('Standard SE exit exceeded its retained native wait deadline')
    outcome = result['gameTermination']
    if (not terminal or terminal['exitCode'] != 0 or outcome['kind'] != 'normal_close'
            or outcome['game'] != game or outcome['ownQuitRequest'] is not True
            or outcome['forcedGameStop'] is not False or outcome['identityVerified'] is not True
            or outcome['exitCodeAvailable'] is not True or type(outcome['exitCode']) is not int or outcome['exitCode'] != 0
            or outcome['exitCodeHex'] != terminal['exitCodeHex']
            or outcome['observedAtUtc'] != terminal['observedAtUtc']
            or outcome['observationStage'] != terminal['stage']):
        raise ValueError('Standard SE archive lacks the exact retained normal game exit 0')
    journal = _bytes(directory / 'steps.jsonl')
    rows = list(enumerate((json.loads(line) for line in journal.splitlines()), 1))
    ready_line, sources = _anchor_lines(rows, state, anchor)
    cleanup = [(i, row) for i, row in rows if i > ready_line]
    fallback = [row for _, row in cleanup if row.get('kind') == 'owned-game-window-close'
                or row.get('kind') == 'forced-stop' and row.get('role') == 'game'
                or row.get('tool') == 'console' and row.get('args', {}).get('command') == 'qqq']
    if fallback:
        raise ValueError('Standard SE archive used a shutdown fallback')
    commands = [('mainMenuReturn', 'papyrus', _TO_MENU), ('quitSelectionSet', 'gfx', None),
                ('quitSelection', 'gfx', startup_ui.invocation_packet('select-quit')),
                ('desktopQuit', 'gfx', startup_ui.invocation_packet('confirm-quit'))]
    markers = [(i, row) for i, row in cleanup if row.get('kind') == 'menu-game-exit-intent']
    if [row.get('stage') for _, row in markers] != [name for name, _, _ in commands]:
        raise ValueError('Standard SE archive lacks one original intent for each stock menu mutation')
    menu_line, set_line, select_line, desktop_line = [i for i, _ in markers]
    entry, sources['mainMenuSnapshot'] = _menu_snapshot(cleanup, menu_line, set_line,
                                                        record['selectionBefore'], menu_state='Main')
    commands[1] = ('quitSelectionSet', 'gfx', {'op': 'set', 'menu': 'Main Menu',
        'path': startup_ui.MOVIE + '.MainList.selectedIndex', 'value': entry['position']})
    wait_line, wait = _kind(rows, 'menu-game-exit-wait-finished')
    if not json_equal(wait['record'], record):
        raise ValueError('Standard SE exit wait completion differs from the original receipt')
    original_calls = []
    for index, ((name, tool, args), (line, marker)) in enumerate(zip(commands, markers, strict=True)):
        end = markers[index + 1][0] if index + 1 < len(markers) else wait_line
        sent, ack = _tool(cleanup, tool, args)
        intent = {'game': game, 'requestAttempted': True, 'arguments': args}
        if (not line < sent < end or not json_equal(marker['intent'], intent)
                or not json_equal(record[name], {**intent, 'acknowledgement': ack})
                or not (json_equal(ack, _EMPTY) if tool == 'papyrus' else ack.get('ok') is True)):
            raise ValueError('Standard SE archive could not bind the original acknowledged ' + name)
        original_calls.append(sent)
    returned, set_call, select_call, desktop_call = original_calls
    sources['mainMenuEvents'] = _menu_lifecycle(cleanup, record, anchor['world'], returned, set_line)
    if not any(sources['mainMenuEvents'][-1] < i < sources['mainMenuSnapshot'][0] and row.get('kind') == 'tool'
               and row.get('tool') == 'menu' and row.get('args') == {'action': 'list'}
               and 'Main Menu' in row.get('result', {}).get('openMenus', ())
               and row['result'].get('messageBoxOpen') is False for i, row in cleanup):
        raise ValueError('Standard SE exit lacks the original unobstructed native Main Menu observation')
    _, sources['selectedQuitSnapshot'] = _menu_snapshot(cleanup, set_call, select_line, menu_state='Main', selected=True)
    _, sources['desktopConfirmation'] = _menu_snapshot(cleanup, select_call, desktop_line,
        record['desktopConfirmationBefore'], menu_state='MainConfirm', selected=True)
    sources['crosshairNulls'] = _cache_lines(cleanup, state, record, anchor, ready_line, menu_line)
    first = first_exit_observation(state['gameProcessObservations'], game)
    first_line, _ = _choose(rows, lambda row: json_equal(
        {key: value for key, value in row.items() if key not in ('at', 'kind')}, first),
        'retained zero native exit observation')
    if not desktop_call < first_line < wait_line:
        raise ValueError('Standard SE native exit did not follow the acknowledged exact stock QUIT')
    sources.update({'mainMenuReturn': returned, 'quitSelectionSet': set_call, 'quitSelection': select_call,
                    'desktopQuit': desktop_call, 'exit': first_line, 'waitFinished': wait_line})
    return {'route': 'menu-main-quit', 'journalSha256': hashlib.sha256(journal).hexdigest(),
            'sourceLines': sources}
