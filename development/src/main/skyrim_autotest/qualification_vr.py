"""Corroborate the imperative VR probe using its retained native evidence."""

import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import stat

from . import hardware, mobility_probe, vr_control, vr_grip_observation as grip_observer, vr_pickup, vr_probe
from .reference_state import form
from .restart_budget import digest
from .runner import Blocked


_BASE = '0x0006F993'
_INPUT = {'device': 'vrTrackedSet', 'action': 'observe'}
_TRACKING = ('tracked left hand moves', 'tracked right hand moves')
_HIGGS = ('test cell loaded', 'test object has physics mass', 'dynamic test object settled',
          'controller grip causes HIGGS grab', 'owned reference remains held with button down',
          'controller release causes HIGGS drop', 'released reference remains in the loaded world')
_PHASES = {'mobility-controller-forward', 'mobility-vanilla-pickup',
           'qualify-vr-grip-observer', 'prove-controller-grab', 'prove-controller-release'}
_FOCUS_CHECKPOINTS = ('mobility-owned-focus', 'owned-game-focus', 'owned-game-focus-before-grab')
_FOCUS_PHASES = ('mobility-controller-forward', 'mobility-physical-grab-fixture', 'prove-controller-grab')


def _require(value, reason):
    if not value:
        raise ValueError(reason)


def _same(left, right):
    return digest(left) == digest(right)


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _positive(value):
    return type(value) is int and value > 0


def _position(value):
    return type(value) is list and len(value) == 3 and all(_number(axis) for axis in value)


def _regular(path, limit):
    info = path.lstat()
    _require(stat.S_ISREG(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400
             and 0 < info.st_size <= limit, 'VR evidence is not a bounded regular file: ' + path.name)
    return info.st_size


def _tool(row, tool, args):
    observed = row.get('args')
    if tool == 'papyrus' and type(observed) is dict and 'timeoutMs' in observed:
        if not _positive(observed['timeoutMs']) or observed['timeoutMs'] > 6000:
            return False
        observed = {key: value for key, value in observed.items() if key != 'timeoutMs'}
    return row.get('kind') == 'tool' and row.get('tool') == tool and _same(observed, args)


def _journal(directory):
    path = directory / 'steps.jsonl'
    size = _regular(path, 512 * 1024**2)
    result, tracker, focus, phase = {name: [] for name in _PHASES}, [], [], None
    first_grab_publish = False
    with path.open('rb') as stream:
        number = 0
        while line := stream.readline(16 * 1024**2 + 1):
            number += 1
            _require(len(line) <= 16 * 1024**2 and line.endswith(b'\n'),
                     'VR journal contains a partial or oversized row')
            row = json.loads(line)
            if row.get('kind') == 'phase':
                phase = row.get('name')
                if phase == 'mobility-vanilla-pickup':
                    _require(not result[phase], 'VR journal repeats the physical pickup phase')
                if phase in _FOCUS_PHASES:
                    focus.append((number, phase, row))
            if phase in result:
                result[phase].append(row)
            if not result['mobility-controller-forward'] and _tool(row, 'input', _INPUT):
                tracker.append(row)
            kind = row.get('kind')
            if kind in _FOCUS_CHECKPOINTS or (kind in ('focus-waiting', 'focus-recovered') and
                                             row.get('checkpoint') in _FOCUS_CHECKPOINTS):
                focus.append((number, kind, row))
            if (not first_grab_publish and phase == 'prove-controller-grab'
                    and kind == 'driver' and row.get('action') == 'publish'):
                focus.append((number, 'grab-driver-publish', row))
                first_grab_publish = True
        _require(stream.tell() == size == path.stat().st_size, 'VR journal changed while reading')
    return result, tracker, focus


def _unattended_focus(state, focus):
    expected = ('mobility-owned-focus', 'mobility-controller-forward', 'mobility-physical-grab-fixture',
                'owned-game-focus', 'prove-controller-grab', 'owned-game-focus-before-grab', 'grab-driver-publish')
    _require(tuple(label for _, label, _ in focus) == expected,
             'Unattended VR requires one read-only focus observation at each original input phase without activation')
    observations = {}
    for number, label, row in focus:
        if label not in _FOCUS_CHECKPOINTS:
            continue
        result = row.get('result', {})
        _require(row.get('focusPolicy') == 'background-file-driver' and row.get('runId') == state['id']
                 and _same(row.get('game'), state['game']) and result.get('requested') is False
                 and type(result.get('attempts')) is int and result['attempts'] == 0
                 and type(result.get('focused')) is bool
                 and result.get('reason') in ('observe-only', 'no-owned-visible-window'),
                 'Unattended VR focus observation lacks read-only evidence for the exact owned game')
        observations[label] = {'line': number, 'focused': result['focused']}
    return {'policy': 'background-file-driver', 'observations': observations}


def _checks(state, physical_grab):
    names = {*_TRACKING, 'controller forward movement', 'mobility observer player available',
             'vanilla physical inventory pickup'}
    if physical_grab:
        names.update(_HIGGS)
    result = {}
    for check in state['checks']:
        name = check.get('name')
        if name in names:
            _require(name not in result and check.get('result') == 'passed' and 'observation' in check,
                     'VR check has no unique passing observation: ' + name)
            result[name] = check['observation']
    _require(result.keys() == names, 'Required VR physical checks are missing')
    return result


def _world(state, grip=False):
    transition = state['probeFixtureTransition' if grip else 'initialWorldTransition']
    generation = transition['worldGeneration']
    _require(transition['completed'] is True and transition['afterGame'] == transition['beforeGame'] == state['game']
             and _positive(generation), 'VR probe world is not bound to the owned game')
    return ({'game': state['game'], 'runId': state['id'], 'port': state['port'], 'worldGeneration': generation},
            transition['scene']['cell']['formId'])


def _tracking(checks, rows):
    observed = [row['result']['frame'] for row in rows if row['result'].get('source') == 'physical_openvr']
    distances = {}
    views = {role: checks['tracked ' + role + ' hand moves'] for role in ('left', 'right')}
    for role, view in views.items():
        distance = math.dist(mobility_probe.tracked_xyz(view['before']), mobility_probe.tracked_xyz(view['after']))
        _require(.15 <= distance <= .3 and _number(view.get('distanceMetres'))
                 and math.isclose(distance, view['distanceMetres'], abs_tol=1e-6),
                 'Exact observed VR controller travel is unavailable: ' + role)
        distances[role] = distance
    indices = []
    for edge in ('before', 'after'):
        indices.append(next((index for index, frame in enumerate(observed)
                             if all(_same(frame[role], view[edge]) for role, view in views.items())), -1))
    _require(0 <= indices[0] < indices[1], 'Tracked hands do not share ordered native physical frames')
    return distances


def _ack(state, receipt, neutral):
    first = vr_control._publication({'publication': receipt['initialPublication']})
    latest = vr_control._publication({'publication': receipt['acknowledgedPublication']})
    raw = receipt['driverReceipt']
    instance = raw.get('driverInstance')
    expected = ['SKYRIM_AUTOTEST_ACK', '2', instance, latest['owner'], str(latest['sequence']),
                latest['command'], str(raw.get('acknowledgedTickMs')), str(latest['expiresTickMs']), '7', '0', '0']
    known = {f'{row["identity"]["pid"]}-{row["identity"]["birth"]}' for row in state['owned']
             if row['role'] == 'vr' and PureWindowsPath(row['identity']['path']).name.casefold() == 'vrserver.exe'}
    _require(first['owner'] == latest['owner'] == state['hardwareOwner']
             and first['command'] == latest['command'] and first['sequence'] <= latest['sequence']
             and first['publishedTickMs'] <= latest['publishedTickMs'] and raw.get('publication') == latest
             and raw.get('controlsNeutral') is neutral and instance in known and vr_control._accepted(raw, latest)
             and type(raw.get('rawAcknowledgement')) is str and raw['rawAcknowledgement'].split() == expected,
             'VR driver acknowledgement is not the exact owned publication')
    return first, latest, instance


def _driver_chain(state, active, neutral, during=None):
    start, latest, instance = _ack(state, active, False)
    if during is not None:
        observed_start, observed_latest, observed_instance = _ack(state, during, False)
        _require(start == observed_start and latest['sequence'] <= observed_latest['sequence']
                 and instance == observed_instance, 'VR held command differs from its initial publication')
        latest = observed_latest
    release, _, release_instance = _ack(state, neutral, True)
    _require(instance == release_instance and latest['command'] != release['command']
             and latest['sequence'] < release['sequence'] and latest['publishedTickMs'] <= release['publishedTickMs'],
             'VR neutral release does not follow the active owned command')
    return start, release


def _driver_row(rows, publication, action):
    matches = [(index, row) for index, row in enumerate(rows)
               if row.get('kind') == 'driver' and row.get('action') == action
               and _same(row.get('result', {}).get('publication'), publication)]
    _require(len(matches) == 1 and matches[0][1]['result'].get('published') is True,
             'Original driver publication is missing or ambiguous: ' + action)
    return matches[0]


def _motion_sample_rows(rows, sample):
    candidates = []
    for index, row in enumerate(rows):
        if not _tool(row, 'inspect', {'kind': 'world_observer', 'refs': ['0x00000014']}):
            continue
        raw = row['result']
        refs = raw.get('refs')
        if type(refs) is not list or len(refs) != 1:
            continue
        player = refs[0]
        identity = player.get('identity', {})
        if (raw.get('ok') is True and raw.get('phase') == 'skse_main_thread_task'
                and raw.get('space') == 'world' and raw.get('units') == 'skyrim_engine_units'
                and all(_same(raw.get(key), sample[key])
                        for key in ('observerVersion', 'sessionId', 'loadGeneration', 'sampleId', 'producerMonotonicNs'))
                and player.get('status') == 'available' and player.get('loaded3D') is True
                and player.get('deleted') is False and player.get('disabled') is False
                and player.get('baseForm') == sample['base'] and player.get('cellForm') == sample['cell']
                and _same(player.get('position'), sample['position']) and identity.get('form') == sample['reference']
                and _same(identity.get('runtimeHandle'), sample['runtimeHandle'])
                and _same(identity.get('loadGeneration'), sample['loadGeneration'])):
            candidates.append(index)
    return candidates


def _motion_checks(state, checks, rows, role, world, cell):
    record = checks['controller forward movement']
    first, last = record['worldSamples']
    samples = [checks['mobility observer player available'], first, last]
    stable = ('observerVersion', 'sessionId', 'loadGeneration', 'reference', 'base', 'runtimeHandle', 'cell')
    _require(all(_same(sample['world'], world) and sample['reference'] == '0x00000014'
                 and sample['base'] == '0x00000007' and sample['cell'] == cell
                 and _positive(sample['runtimeHandle']) and _positive(sample['loadGeneration'])
                 and type(sample['sessionId']) is str and sample['sessionId'] and _position(sample['position'])
                 and _positive(sample['sampleId']) and _positive(sample['producerMonotonicNs'])
                 and all(_same(sample[key], first[key]) for key in stable) for sample in samples)
             and all(a['sampleId'] < b['sampleId'] and a['producerMonotonicNs'] < b['producerMonotonicNs']
                     for a, b in zip(samples, samples[1:]))
             and _same(record['start'], first['position']) and _same(record['end'], last['position']),
             'VR locomotion samples do not share the exact owned player and world')
    distance = math.dist(first['position'][:2], last['position'][:2])
    _require(distance >= 10 and _number(record['horizontalDistanceEngineUnits'])
             and math.isclose(record['horizontalDistanceEngineUnits'], distance, abs_tol=1e-6),
             'VR forward movement lacks the observed displacement')
    active, release = _driver_chain(state, record['driverInput'], record['driverNeutral'], record['driverDuring'])
    start, command = _driver_row(rows, active, 'publish')
    stop, stopped = _driver_row(rows, release, 'release')
    frame = command['frame']
    expected = {'pressed': 1 << 32, 'touched': 1 << 32, 'axes': [[0, 1], [0, 0], [0, 0], [0, 0], [0, 0]]}
    other = 'right' if role == 'left' else 'left'
    _require(start < stop and all(_same(frame[role]['controller'].get(key), value) for key, value in expected.items())
             and not hardware.active({role: hardware.neutral()[role], other: frame[other]})
             and not hardware.active(stopped['frame'])
             and any(start < index < stop and row.get('kind') == 'vr-controller-command-current'
                     and all(_same(row.get(key), value) for key, value in record['driverDuring'].items())
                     for index, row in enumerate(rows))
             and any(index < start for index in _motion_sample_rows(rows, first))
             and any(start < index < stop for index in _motion_sample_rows(rows, last)),
             'VR movement publication is not the declared forward controller pulse')
    return {'role': role, 'distanceGameUnits': distance, 'cell': cell, 'worldGeneration': world['worldGeneration']}, last


def _sample(observed, reference, world, motion, previous=None):
    raw = observed['raw']
    player, item = raw['refs']
    generation = raw['loadGeneration']
    _require(raw.get('ok') is True and raw.get('phase') == 'skse_main_thread_task'
             and raw.get('space') == 'world' and raw.get('units') == 'skyrim_engine_units'
             and _same(observed.get('world'), world) and observed['playerHandle'] == motion['runtimeHandle']
             and raw['observerVersion'] == motion['observerVersion']
             and raw['sessionId'] == observed['sessionId'] == motion['sessionId']
             and type(generation) is int and generation == observed['loadGeneration'] == motion['loadGeneration']
             and type(observed['cell']) is int and observed['cell'] == form(motion['cell']) == form(player['cellForm'])
             and _positive(raw['sampleId']) and raw['sampleId'] == observed['sampleId'] > motion['sampleId']
             and _positive(raw['producerMonotonicNs'])
             and raw['producerMonotonicNs'] == observed['producerMonotonicNs'] > motion['producerMonotonicNs']
             and vr_pickup._reference(player, '0x00000014', generation) == motion['runtimeHandle']
             and player['baseForm'] == '0x00000007' and player['loaded3D'] is True
             and player['deleted'] is False and player['disabled'] is False,
             'VR pickup sample does not identify the exact owned world and player')
    if previous is not None:
        _require(observed['itemHandle'] == previous['itemHandle'] and observed['sampleId'] > previous['sampleId']
                 and observed['producerMonotonicNs'] > previous['producerMonotonicNs'],
                 'VR pickup response is stale or changes the fixture handle')
    if item.get('status') == 'available':
        handle = vr_pickup._reference(item, reference, generation)
        _require(handle == observed['itemHandle'] and form(item['baseForm']) == form(_BASE)
                 and all(type(item[key]) is bool for key in ('loaded3D', 'deleted', 'disabled')),
                 'VR pickup sample changes the owned reference or base')
        present = item['loaded3D'] and not item['deleted'] and not item['disabled']
        _require(not present or form(item['cellForm']) == observed['cell'], 'VR pickup target crossed the player cell')
    else:
        _require(previous is not None and item.get('status') == 'unavailable' and 'identity' not in item
                 and form(item.get('form')) == form(reference) and item.get('reason') == 'Reference not resolved',
                 'VR pickup reference absence was not observed')
        present = False
    _require(present is observed['itemInWorld'], 'VR pickup receipt and native reference presence disagree')
    return present


def _outputs(rows, tool, args, value, result_key=None):
    return [index for index, row in enumerate(rows) if _tool(row, tool, args)
            and (result_key is None or result_key in row['result'])
            and _same(row['result'] if result_key is None else row['result'][result_key], value)
            and (tool != 'input' or row['result'].get('source') == 'physical_openvr')]


def _recording(directory, state, rows, binding, expected):
    evidence = directory / 'evidence'
    info = evidence.lstat()
    _require(stat.S_ISDIR(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
             'VR input recording evidence is not a regular directory')
    path = evidence / 'pickup-input-recording.json'
    size = _regular(path, 8 * 1024**2)
    with path.open('rb') as stream:
        blob = stream.read(8 * 1024**2 + 1)
    digest_bytes = hashlib.sha256(blob).hexdigest()
    value = json.loads(blob)
    meta = value['meta']
    events = [event for event in value['activityEvents'] if event.get('kind') == 'input']
    transfers = [row for row in rows if row.get('kind') == 'pickup-input-activity-collected']
    _require(len(blob) == size and meta.get('correlationId') == state['id']
             and meta.get('format') == 'devbench-recording-3' and meta.get('vr') is True
             and len(transfers) == 1 and transfers[0].get('sha256') == digest_bytes
             and transfers[0].get('sourceRemoved') is True
             and PureWindowsPath(transfers[0]['path']).name == path.name
             and _same(transfers[0]['meta'], meta) and _same(transfers[0]['inputEvents'], events),
             'Original VR input recorder transfer is not tied to the owned run')
    edges = vr_pickup.input_edges(value, binding)
    _require(edges['complete'] and _same(edges, expected), 'VR recorder lacks the exact engine activation edges')
    return {'sha256': digest_bytes, 'events': len(edges['events'])}


def _pickup_window(rows, check, start, stop):
    native_pick = {'kind': 'world_observer', 'refs': ['0x00000014', check['reference']]}
    native_count = {'action': 'call', 'script': 'ObjectReference', 'function': 'GetItemCount',
                    'self': {'form': '0x14'}, 'args': [{'form': _BASE}]}
    selected = _outputs(rows, 'inspect', native_pick, check['selectionBeforePress']['raw'])
    after = _outputs(rows, 'inspect', native_pick, check['observationAfterPress']['raw'])
    _require(len(selected) == len(after) == 1 and selected[0] < start < stop < after[0],
             'VR pickup needs unique original reference observations bracketing the controller pulse')

    counts = [index for index, row in enumerate(rows) if _tool(row, 'papyrus', native_count)]
    baseline = max((index for index in counts if index < start), default=-1)
    effect = max((index for index in counts if stop < index < after[0]), default=-1)
    inputs = [index for index, row in enumerate(rows) if _tool(row, 'input', _INPUT)]
    press = [index for index in inputs if start < index < stop]
    release = max((index for index in inputs if stop < index < effect), default=-1)
    _require(0 <= baseline < selected[0] and effect >= 0
             and _same(rows[baseline]['result'].get('returned'), check['beforeCount'])
             and _same(rows[effect]['result'].get('returned'), check['afterCount'])
             and len(press) == 1 and press[0] in _outputs(rows, 'input', _INPUT, check['observedPress'], 'frame')
             and release in _outputs(rows, 'input', _INPUT, check['observedRelease'], 'frame'),
             'VR pickup lacks the ordered native press, release and current inventory evidence')

    native_reads = (('input', _INPUT), ('inspect', native_pick), ('papyrus', native_count))
    for index in range(baseline + 1, after[0]):
        row = rows[index]
        kind = row['kind']
        if (kind == 'tool' and any(_tool(row, tool, args) for tool, args in native_reads)
                or kind == 'driver' and (index in (start, stop) or row.get('action') == 'status')):
            continue
        _require(kind not in ('driver', 'tool', 'tool-error')
                 and not (kind == 'focus-input-paused' and row.get('activeInputReleased') is True),
                 'VR pickup contains an unrelated command or interrupted input before its observed effect')


def _pickup(directory, state, scenario, rows, check, world, motion):
    reference, binding, settings = check['reference'], check['binding'], check['settings']
    direct = scenario.get('pickupBindingMode') == 'direct-vive-primary'
    _require(form(reference) >> 24 == 0xFF, 'VR pickup fixture is unverified')
    selection_role = binding['role'] if settings['bActivateWithBothWands:VRInput'] is True else binding['primaryRole']
    selected, after = check['selectionBeforePress'], check['observationAfterPress']
    before_count, after_count = check['beforeCount'], check['afterCount']
    intent = state['vrPickupIntent']
    _require(type(before_count) is int and before_count >= 0 and type(after_count) is int
             and after_count == before_count + 1 and check.get('effectObserved') is True
             and _same(intent, {'reference': reference, 'runtimeHandle': selected['itemHandle'],
                                'sampleId': selected['sampleId'], 'binding': binding, 'selectionRole': selection_role,
                                'beforeItems': before_count, 'dispatchAttempted': True})
             and _sample(selected, reference, world, motion)
             and vr_pickup.exact_selection(selected, reference, selection_role)
             and _same(vr_pickup.binding_identity(mobility_probe.vive_activation(selected['raw'])),
                       vr_pickup.binding_identity(binding))
             and not _sample(after, reference, world, motion, selected),
             'VR pickup lacks exact selection, a one-item increase or disappearance of the owned reference')
    pad = mobility_probe.activation_trackpad(binding, settings)
    frame = hardware.neutral()
    role, key = binding['role'], binding['key']
    frame[role]['controller'].update(pressed=1 << key, touched=(1 << 32) if key == 32 else 0,
                                      axes=[pad, [1 if key == 33 else 0, 0], [0, 0], [0, 0], [0, 0]])
    active, neutral = _driver_chain(state, check['driverInput'], check['driverNeutral'])
    start, issued = _driver_row(rows, active, 'publish')
    stop, stopped = _driver_row(rows, neutral, 'release')
    press, release = check['observedPress'], check['observedRelease']
    _require(_same(check['requestedTrackpad'], pad)
             and not hardware.active(stopped['frame'])
             and _same({hand: issued['frame'][hand]['controller'] for hand in ('left', 'right')},
                       {hand: frame[hand]['controller'] for hand in ('left', 'right')})
             and check.get('physicalPressObserved') is True and check.get('physicalReleaseObserved') is True
             and vr_pickup.input_matches(press, frame, role)
             and vr_pickup.input_matches(release, hardware.neutral(), role),
             'VR pickup native press or release does not match the declared controller pulse')
    _pickup_window(rows, check, start, stop)
    recording = None
    if direct or scenario.get('recordPickupInput') is True:
        recording = _recording(directory, state, rows, binding, check['engineInputBus'])
    return {'reference': reference, 'runtimeHandle': selected['itemHandle'], 'inventory': [before_count, after_count],
            'role': role, 'event': binding['event'], 'recording': recording}


def _grip_admission(state, modules, rows):
    rows = [row for row in rows if row.get('kind') == 'vr-grip-observer-admitted'
            or _tool(row, 'inspect', grip_observer.REGISTRY) or _tool(row, 'inspect', grip_observer.CAPABILITIES)]
    _require(modules is not None and len(rows) == 3 and _tool(rows[0], 'inspect', grip_observer.REGISTRY)
             and _tool(rows[1], 'inspect', grip_observer.CAPABILITIES)
             and rows[2]['kind'] == 'vr-grip-observer-admitted',
             'Original VR grip Observer registration and loaded module evidence are missing')
    world, _ = _world(state)
    image = modules['images']['skyrimworldobserver.dll']
    proof = {'world': world, **grip_observer.capability(rows[0]['result'], rows[1]['result'], image)}
    _require(_same(state.get('vrGripCapability'), proof)
             and _same({key: value for key, value in rows[2].items() if key not in ('kind', 'at')}, proof),
             'VR grip Observer admission differs from the verified world and loaded module')
    return proof


def _grip_geometry(state, modules, journal, world, reference, previous_pickup):
    admitted = _grip_admission(state, modules, journal['qualify-vr-grip-observer'])
    samples = state.get('vrGripGeometry')
    _require(type(samples) is dict and set(samples) == set(grip_observer.PHASES),
             'VR grip needs original geometry for each controller phase')
    previous, proof, indexes = None, [], {}
    for stage in grip_observer.PHASES:
        saved = samples[stage]
        rows = journal['prove-controller-release' if stage == 'after-release' else 'prove-controller-grab']
        matches = _outputs(rows, 'inspect', grip_observer.request(reference), saved['raw'])
        _require(len(matches) == 1, 'VR grip geometry has no unique original native reply: ' + stage)
        index = matches[0]
        sample = grip_observer.measure(rows[index]['result'], world, reference, admitted, previous)
        _require(_same(sample, saved) and form(state['probeFixtureTransition']['scene']['cell']['formId']) == sample['cell']
                 and all(sample[key] == previous_pickup[key] for key in ('playerHandle', 'sessionId', 'loadGeneration'))
                 and all(sample[key] > previous_pickup[key] for key in ('sampleId', 'producerMonotonicNs')),
                 'VR grip geometry does not belong to the observed player and current QASmoke fixture')
        indexes[stage] = index
        proof.append({'stage': stage, **{key: sample[key] for key in (
            'world', 'itemHandle', 'sessionId', 'loadGeneration', 'producerMonotonicNs', 'sampleId',
            'handWorldPosition', 'referenceWorldPosition', 'referenceSceneOrigin', 'handToSceneOriginGameUnits')}})
        previous = sample
    return proof, indexes


def _higgs(state, checks, journal, pickup_world, modules):
    world, cell = _world(state, grip=True)
    scene = checks['test cell loaded']
    ref = checks['dynamic test object settled']['form']
    dropped = checks['released reference remains in the loaded world']
    mass = checks['test object has physics mass']
    attached = checks['controller grip causes HIGGS grab']
    held = checks['owned reference remains held with button down']
    # Dynamic FormIDs can be reused after the original pickup world has ended.
    _require(cell == '0x00032AE7' and _same(scene, state['probeFixtureTransition']['scene'])
             and world['worldGeneration'] > pickup_world['worldGeneration']
             and form(ref) >> 24 == 0xFF and state['probeObject'] == ref
             and state['probeObjectLive'] is False and _position(checks['dynamic test object settled']['position'])
             and _number(mass) and mass > 0 and attached['formId'] == held['formId'] == dropped['form'] == ref
             and checks['controller release causes HIGGS drop'] is None and dropped['loaded3D'] is True,
             'VR HIGGS grip, stable hold and world release do not identify one distinct fixture')
    grabbing, dropping = journal['prove-controller-grab'], journal['prove-controller-release']
    transitions = [row for row in grabbing if row.get('kind') == 'vr-controller-transition']
    during = [row for row in grabbing if row.get('kind') == 'vr-controller-command-current']
    _require([row['action'] for row in transitions] == ['publish', 'publish', 'release'] and len(during) == 1,
             'VR HIGGS lacks the ordered neutral, grip and release transitions')
    initial, initial_ack, instance = _ack(state, transitions[0], True)
    active, release = _driver_chain(state, transitions[1], transitions[2], during[0])
    prior, neutral = _driver_row(grabbing, initial, 'publish')
    start, command = _driver_row(grabbing, active, 'publish')
    stop, stopped = _driver_row(grabbing, release, 'release')
    frame = command['frame']
    held_query = {'action': 'call', 'script': 'HiggsVR', 'function': 'GetGrabbedObject', 'args': [False]}
    loaded_query = {'action': 'call', 'script': 'ObjectReference', 'function': 'Is3DLoaded', 'args': [],
                    'self': {'form': ref}}
    hold_rows = [index for index, row in enumerate(grabbing) if _tool(row, 'papyrus', held_query)
                 and type(row['result'].get('returned')) is dict and row['result']['returned'].get('formId') == ref]
    geometry, observations = _grip_geometry(state, modules, journal, world, ref,
                                            checks['vanilla physical inventory pickup']['observationAfterPress'])
    _require(prior < start < stop and initial_ack['sequence'] < active['sequence']
             and initial['command'] != active['command'] and instance == during[0]['driverReceipt']['driverInstance']
             and not hardware.active(neutral['frame']) and not hardware.active(stopped['frame'])
             and frame['right']['controller']['pressed'] == 4 and frame['right']['controller']['touched'] == 0
             and frame['left']['controller']['pressed'] == 0 and len(hold_rows) >= 2
             and all(start < index < stop for index in hold_rows)
             and not any(row.get('tool') == 'papyrus' and row.get('args', {}).get('script') == 'HiggsVR'
                         and row['args'].get('function') == 'GrabObject' for row in (*grabbing, *dropping))
             and prior < observations['before-grip'] < start
             and hold_rows[0] < observations['grip-held'] < hold_rows[-1]
             and any(empty < loaded < observations['after-release']
                     for empty in _outputs(dropping, 'papyrus', held_query, None, 'returned')
                     for loaded in _outputs(dropping, 'papyrus', loaded_query, True, 'returned')),
             'HIGGS journal has no physical hold followed by an empty hand and the same loaded object')
    return {'reference': ref, 'cell': cell, 'heldSamples': len(hold_rows),
            'worldGeneration': world['worldGeneration'], 'geometry': geometry}


def verify(directory, state, scenario, *, modules=None):
    """Return corroborated VR observations without repeating a controller action."""
    try:
        _require(scenario.get('kind') == 'vr-mobility-probe' and state.get('gameEdition') == 'vr'
                 and state.get('inputBackend') == 'driver' and state.get('driverBackend') == 'file',
                 'VR physical qualification requires the owned file-adapter mobility probe')
        directory = Path(directory)
        physical_grab = scenario.get('physicalGrab') is True
        world, cell = _world(state)
        checks = _checks(state, physical_grab)
        journal, tracker, focus = _journal(directory)
        tracking = _tracking(checks, tracker)
        pickup_check = checks['vanilla physical inventory pickup']
        direct = scenario.get('pickupBindingMode') == 'direct-vive-primary'
        mobility_probe.require_pickup_binding(pickup_check['binding'], direct=direct)
        movement_role = 'right' if direct and pickup_check['binding']['role'] == 'left' else 'left'
        movement, motion = _motion_checks(state, checks, journal['mobility-controller-forward'],
                                          movement_role, world, cell)
        pickup = _pickup(directory, state, scenario, journal['mobility-vanilla-pickup'], pickup_check, world, motion)
        result = {'tracking': tracking, 'movement': movement, 'pickup': pickup,
                  'higgs': _higgs(state, checks, journal, world, modules) if physical_grab else None}
        from . import qualification_vr_continuation
        if qualification_vr_continuation.selected(state, scenario):
            result['gripContinuation'] = qualification_vr_continuation.verify(
                directory, state, result['higgs']['reference'])
        if vr_probe.unattended_full_cycle(state.get('configuration', {}), scenario):
            result['focus'] = _unattended_focus(state, focus)
        return result
    except (AssertionError, Blocked, KeyError, TypeError, IndexError, OverflowError) as error:
        raise ValueError('Invalid VR physical qualification evidence: ' + str(error)) from error
