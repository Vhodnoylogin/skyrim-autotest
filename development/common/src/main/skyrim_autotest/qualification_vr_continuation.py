"""Verify the original evidence for one owned VR return from the grip fixture."""

import json
from . import hardware, inventory_events, vr_pickup
from .fixture_anchor import CELL, TRANSITION_RECIPE
from .owned_saves import lifecycle
from .readiness_state import gameplay_ready
from .scenarios import json_equal
from .vr_grip_continuation import PARK_RECIPE, is_park_frame, observed_frame, pick_status, readiness, reference_stage


PREFIX = 'vr-grip-continuation-'
CALIBRATED = PREFIX + 'calibrated'
START = PREFIX + 'start'
OBSERVED = PREFIX + 'observed'
INTENT = PREFIX + 'intent'
COMPLETED = PREFIX + 'completed'
PLAYER = '0x00000014'
INPUT = {'device': 'vrTrackedSet', 'action': 'observe'}
STAGES = ['before-disable', 'before-disable', 'before-delete', 'after-release', 'after-release']
MUTATIONS = {'Disable': [False], 'Delete': []}
MAX_ROW = 16 * 1024**2
MAX_WINDOW = 32 * 1024**2


def _need(condition, message):
    if not condition:
        raise ValueError('VR grip continuation: ' + message)


def selected(state, scenario):
    """Require the new receipt for qualified native marker mobility only."""
    from .qualification_run import canonical_scenario

    return (state.get('configuration', {}).get('vr_grip_fixture_transition') == TRANSITION_RECIPE
            and scenario.get('kind') == 'vr-mobility-probe' and scenario.get('physicalGrab') is True
            and bool(scenario.get('postSteps')) and canonical_scenario('vr', scenario))


def _journal(directory):
    from .qualification_vr import _regular

    path = directory / 'steps.jsonl'
    length = _regular(path, 512 * 1024**2)
    special = {CALIBRATED: [], START: [], OBSERVED: [], INTENT: [], COMPLETED: [], 'post': []}
    rows, collecting, used = [], False, 0
    with path.open('rb') as stream:
        line = 0
        while saved := stream.readline(MAX_ROW + 1):
            line += 1
            _need(len(saved) <= MAX_ROW and saved.endswith(b'\n'), 'partial or oversized original journal row')
            row = json.loads(saved)
            _need(type(row) is dict, 'invalid original journal row')
            kind, step = row.get('kind'), row.get('scenarioStep', {})
            if kind == 'phase' and row.get('name') == 'calibrate-neutral-pose':
                _need(not rows, 'repeated original calibration')
                collecting = True
            if (kind == 'phase' and step.get('section') == 'postSteps'
                    and type(step.get('index')) is int and step['index'] == 0):
                special['post'].append((line, row))
                collecting = False
            _need(not collecting or step.get('section') != 'postSteps',
                  'post-step work appeared before the first continuation phase')
            if kind in special and kind != 'post':
                special[kind].append((line, row))
            if collecting:
                used += len(saved)
                _need(used <= MAX_WINDOW, 'original continuity window exceeds archive budget')
                rows.append((line, row))
        _need(stream.tell() == length == path.stat().st_size, 'original journal changed during verification')
    _need(all(len(special[key]) == 1 for key in (CALIBRATED, START, COMPLETED, 'post'))
          and len(special[OBSERVED]) >= len(STAGES) and len(special[INTENT]) == len(MUTATIONS),
          'one original calibration, bounded observation sequence, retirement and first post-step required')
    return special, rows


def _tool(row, name, args):
    from .qualification_vr import _tool as original
    return original(row, name, args)


def _is_menu(row):
    return (row.get('tool') == 'menu' and row.get('kind') == 'tool'
            and row.get('args') in ({'action': 'list'}, {'action': 'list', 'includeFlags': True}))


def _is_world(row, reference):
    return _tool(row, 'inspect', {'kind': 'world_observer', 'refs': [PLAYER, reference]})


def _allowed(row, reference):
    if row.get('kind') == 'tool-error':
        return False
    if row.get('kind') != 'tool':
        return True
    return ((row.get('tool') == 'papyrus' and row.get('args', {}).get('action') == 'call')
            or _is_world(row, reference) or _is_menu(row)
            or _tool(row, 'input', INPUT) or _tool(row, 'inspect', {'kind': 'scene'}))


def _latest(rows, predicate, port):
    matches = [(line, row) for line, row in rows if predicate(row)]
    _need(matches and type(matches[-1][1].get('port')) is int and matches[-1][1]['port'] == port,
          'original native sample is missing or belongs to another endpoint')
    line, row = matches[-1]
    _need(type(row.get('result')) is dict, 'native sample reply is malformed')
    return line, row['result']


def _parked(raw, target):
    return raw.get('source') == 'physical_openvr' and observed_frame(raw.get('frame'), target)


def _calibration(state, rows, receipt):
    from .qualification_vr import _ack, _driver_row

    frame = receipt.get('frame')
    _need(type(frame) is dict and not hardware.active(frame), 'calibrated command uses active controls')
    candidates = [(index, row) for index, (_, row) in enumerate(rows)
                  if row.get('kind') == 'vr-controller-transition' and row.get('action') == 'publish']
    _need(len(candidates) == 1, 'missing original neutral calibration publication')
    index, acknowledgement = candidates[0]
    publication, _, driver = _ack(state, acknowledgement, True)
    actual_index, actual = _driver_row([r for _, r in rows], publication, 'publish')
    _need(actual_index < index and _parked({'source': 'physical_openvr', 'frame': actual['frame']}, frame),
          'published calibration differs from the saved pose')
    after = rows[index+1:]
    frame_line, observed = _latest(after, lambda r: _tool(r, 'input', INPUT), state['port'])
    _, scene = _latest(after, lambda r: _tool(r, 'inspect', {'kind': 'scene'}), state['port'])
    _, menu = _latest(after, _is_menu, state['port'])
    _need(_parked(observed, frame) and _ready(scene, menu), 'calibrated pose lacks game readback and ordinary readiness')
    return frame, driver, frame_line


def _ready(scene, menus):
    return gameplay_ready(scene, menus, 'QASmoke') and scene.get('cell', {}).get('formId') == CELL


def _sample(rows, receipt, state, frame, prior, reference, base):
    frame_line, observed = _latest(rows, lambda r: _tool(r, 'input', INPUT), state['port'])
    scene_line, scene = _latest(rows, lambda r: _tool(r, 'inspect', {'kind': 'scene'}), state['port'])
    menu_line, menu = _latest(rows, _is_menu, state['port'])
    observer_line, raw = _latest(rows, lambda r: _is_world(r, reference), state['port'])
    _need(_parked(observed, frame), 'original observation lacks the in-game park pose')
    _need(all(type(receipt.get(key)) is int and receipt[key] == raw.get(key)
              for key in ('sampleId', 'producerMonotonicNs'))
          and raw.get('schemaVersion') == 1 and raw.get('observerVersion') == prior['raw'].get('observerVersion'),
          'observed continuation summary does not match the native sample')
    sample = vr_pickup.reference_sample(raw, prior['world'], reference, base, prior)
    _need(sample['cell'] == int(CELL, 16), 'Player or fixture cell changed')
    stage = receipt['stage']
    expected = {'before-disable': 'live', 'before-delete': 'disabled', 'after-release': 'retired'}[stage]
    reference_stage(sample, expected)
    actual_pick, actual_ready = pick_status(raw, sample, reference), readiness(scene, menu)
    _need(actual_pick == receipt.get('pick') and actual_ready == receipt.get('readiness'),
          'saved pick or readiness differs from original game observations')
    position = {'frame': frame_line, 'scene': scene_line, 'menu': menu_line, 'observer': observer_line}
    return sample, {**position, 'sampleId': sample['sampleId'], 'producerMonotonicNs': sample['producerMonotonicNs']}


def _pose_chain(state, rows, target, driver):
    from .qualification_vr import _ack, _driver_row

    receipts = [(line, row) for line, row in rows if row.get('kind') == 'vr-controller-transition']
    physical_writes = [(line, row) for line, row in rows if row.get('kind') == 'driver' and
                       row.get('action') in ('publish', 'release')]
    _need([row.get('action') for _, row in receipts] == ['publish', 'release']
          and [row.get('action') for _, row in physical_writes] == ['publish', 'release'],
          'expected exactly one original neutral publication and release')
    combined = [row for _, row in rows]
    start_line, start = receipts[0]
    stop_line, stop = receipts[1]
    first, latest, publisher = _ack(state, start, True)
    released, _, releaser = _ack(state, stop, True)
    _need(publisher == releaser == driver and first['owner'] == released['owner']
          and latest['sequence'] < released['sequence'] and first['command'] != released['command'],
          'driver instance, command or sequence changed during neutral return')
    for (_, row), action, publication, following in zip(physical_writes, ('publish', 'release'),
                                                          (first, released), (start_line, stop_line), strict=True):
        index, captured = _driver_row(combined, publication, action)
        _need(captured is row and rows[index][0] < following
              and _parked({'source': 'physical_openvr', 'frame': row['frame']}, target),
              'driver publication is missing or moves away from the original neutral pose')
    confirmations = [(line, row) for line, row in rows if row.get('kind') == 'vr-controller-command-current']
    _need(confirmations, 'no original current leased command after publishing the neutral pose')
    for line, row in confirmations:
        original, current, instance = _ack(state, row, True)
        _need(start_line < line < stop_line and original == first and instance == driver
              and latest['sequence'] <= current['sequence'] < released['sequence'],
              'foreign, stale or out-of-order neutral command confirmation')
        latest = current
    return start_line, stop_line


def _lifecycle(state, rows, start, complete):
    guarded = [(line, row) for line, row in rows
               if row.get('kind') in (inventory_events.ENVELOPE, inventory_events.VALIDATED)]
    _need(guarded and guarded[0][1]['kind'] == inventory_events.ENVELOPE
          and guarded[-1][1]['kind'] == inventory_events.VALIDATED,
          'missing original scoped lifecycle bracket')
    for _, row in guarded:
        _need(type(row.get('port')) is int and row['port'] == state['port'], 'lifecycle endpoint changed')
        if row['kind'] == inventory_events.ENVELOPE:
            _need(row.get('runId') == state['id'] and row.get('transitionKey') == 'probeFixtureTransition'
                  and row.get('loadOrdinal') is None and row.get('restartOrdinal') is None,
                  'lifecycle stream belongs to a different scenario generation')
    start_line, baseline = start
    end_line, finish = complete
    generation = baseline['worldGeneration']
    init = {'cursor': baseline['cursor'], 'game': state['game'], 'generation': generation}
    _, _, events = inventory_events._window(guarded, (start_line, init), (end_line, finish))
    _need(not any(row['topic'] == 'scene.cellLoaded' or lifecycle(row) in ('newGame', 'preLoadGame', 'postLoadGame')
                  or (row['topic'] == 'lifecycle' and not isinstance(lifecycle(row), str)) for row in events),
          'cell or lifecycle changed inside the original continuation bracket')
    return guarded[-1][0]


def _retirement(rows, intents, reference, port):
    calls = [(line, row) for line, row in rows if row.get('tool') == 'papyrus'
             and row.get('args', {}).get('action') == 'call']
    _need(len(calls) == len(MUTATIONS), 'incomplete or repeated retirement backend calls')
    for (line, row), (intent_line, intent), (name, values) in zip(calls, intents, MUTATIONS.items(), strict=True):
        args = {'action': 'call', 'script': 'ObjectReference', 'function': name, 'args': values, 'self': {'form': reference}}
        reply = row.get('result', {})
        _need(intent_line < line and intent.get('function') == name and intent.get('reference') == reference
              and _tool(row, 'papyrus', args) and type(row.get('port')) is int and row['port'] == port
              and reply.get('called') is True and 'returned' in reply and reply['returned'] is None
              and isinstance(reply.get('returnedType'), str) and reply['returnedType'].casefold() == 'none'
              and not reply.get('blockedBy'),
              'retirement needs one exact intent and acknowledged original ' + name)
    return [line for line, _ in calls]


def verify(directory, state, reference):
    """Verify qualified continuation without issuing any game or profile operation."""
    special, rows = _journal(directory)
    (cal_line, cal), = special[CALIBRATED]
    (start_line, start), = special[START]
    (finish_line, finish), = special[COMPLETED]
    (post_line, _), = special['post']
    prior = state['vrGripGeometry']['after-release']
    base = prior['raw']['refs'][1]['baseForm']
    schema = start.get('schemaVersion')
    bound = {'schemaVersion': schema, 'game': state['game'], 'port': state['port'], 'runId': state['id'],
             'profile': state['testProfile'], 'reference': reference, 'worldGeneration': prior['world']['worldGeneration'],
             'base': base, 'cell': CELL}
    world = {key: bound[key] for key in ('game', 'runId', 'port', 'worldGeneration')}
    persisted = state.get('vrGripContinuation', {})
    _need(type(schema) is int and schema in (1, 2), 'unknown continuation receipt version')
    rows_with_pose = (cal, start, finish, persisted)
    if schema == 2:
        _need(all(row.get('poseRecipe') == PARK_RECIPE for row in rows_with_pose)
              and is_park_frame(cal.get('frame')), 'original right-controller away pose is missing')
    else:
        _need(all('poseRecipe' not in row for row in rows_with_pose), 'legacy continuation has an unknown pose recipe')
    _need(cal_line < start_line < finish_line < post_line and cal.get('port') == bound['port']
          and all(json_equal(start.get(key), value) for key, value in bound.items())
          and all(json_equal(s.get('world'), world) and s.get('profile') == bound['profile']
                  and s.get('reference') == reference for s in (start, finish, persisted))
          and persisted.get('status') == 'verified' and persisted.get('attempts') == list(MUTATIONS)
          and prior['itemInWorld'] is True and state.get('probeObjectLive') is False,
          'continuation receipt has lost the original game, fixture or first post-step scope')
    drops = [(line, row) for line, row in rows if row.get('kind') == 'vr-grip-geometry'
             and row.get('stage') == 'after-release']
    _need(len(drops) == 1 and cal_line < drops[0][0] < start_line
          and drops[0][1].get('sampleId') == prior['sampleId'], 'missing protected original drop witness')
    binds = [(line, row) for line, row in rows if row.get('kind') == 'probe-reference-bind-intent'
             and row.get('probeBinding', {}).get('reference') == reference]
    _need(len(binds) == 1 and cal_line < binds[0][0] < drops[0][0]
          and binds[0][1].get('runId') == state['id']
          and json_equal(binds[0][1].get('probeBinding'), state.get('probeReferenceBinding')),
          'the original calibration did not precede the exact fixture binding')
    neutral, driver, cal_frame_line = _calibration(state, [(line, r) for line, r in rows if line < cal_line], cal)
    window = [(line, row) for line, row in rows if start_line < line < finish_line]
    _need(all(_allowed(row, reference) for _, row in window),
          'unexpected command or failure was hidden inside successful continuation')
    publish_line, release_line = _pose_chain(state, window, neutral, driver)
    disable_line, delete_line = _retirement(window, special[INTENT], reference, state['port'])
    end_guard = _lifecycle(state, window, (start_line, start), (finish_line, finish))
    observations = special[OBSERVED]
    before_intent, after_intent = (line for line, _ in special[INTENT])
    _need(start_line < publish_line < before_intent < disable_line < after_intent
          < delete_line < release_line < end_guard < finish_line,
          'neutral, native retirement, and continued custody are out of order')
    native = []
    lower = publish_line
    periods = {
        'before-disable': (publish_line, before_intent),
        'before-delete': (disable_line, after_intent),
        'after-release': (release_line, finish_line),
    }
    observations_by_stage = {name: [] for name in periods}
    for line, summary in observations:
        stage = summary.get('stage')
        _need(stage in periods and periods[stage][0] < line < periods[stage][1],
              'observed stage does not match the corresponding original action bracket')
        lower = max(lower, periods[stage][0])
        prior, original = _sample([(i, row) for i, row in window if lower < i < line],
                                  summary, state, neutral, prior, reference, base)
        lower = line
        observations_by_stage[stage].append((summary, original))
    _need(len(observations_by_stage['before-delete']) == 1,
          'expected one guarded disabled observation immediately before Delete')
    middle, = observations_by_stage['before-delete']
    _need(_clear(middle[0]), 'the only disabled observation is not independently pick-free and ready')
    native.extend(_receipt_pair(observations_by_stage['before-disable'], finish, persisted, 'beforeDisable'))
    native.append(middle[1])
    native.extend(_receipt_pair(observations_by_stage['after-release'], finish, persisted, 'afterRelease'))
    _need(max(native[-1][key] for key in ('observer', 'scene', 'menu', 'frame')) < end_guard < finish_line,
          'final ready observation does not have a later original lifecycle guard')
    return {'reference': reference, 'sourceLines': {'calibration': cal_line, 'start': start_line,
            'calibrationFrame': cal_frame_line,
            'neutralPublish': publish_line, 'disable': disable_line, 'delete': delete_line,
            'neutralRelease': release_line, 'observations': native, 'completed': finish_line,
            'firstPostStep': post_line}}


def _clear(summary):
    return summary.get('pick') == 'clear' and summary.get('readiness') == 'ready'


def _receipt_pair(rows, finish, persisted, key):
    first, observed = None, []
    for summary, original in rows:
        _need(not observed, 'additional observations after the completed bracket')
        if not _clear(summary):
            first = None
        elif first is None:
            first = original
        elif original['producerMonotonicNs'] - first['producerMonotonicNs'] >= 200_000_000:
            observed = [first, original]
    record = [{name: row[name] for name in ('sampleId', 'producerMonotonicNs')} for row in observed]
    _need(observed and all(json_equal(item.get(key), record) for item in (finish, persisted)),
          'terminal receipt lacks both original same-world readiness samples: ' + key)
    return observed
