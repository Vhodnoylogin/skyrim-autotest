"""Observe one owner-operated activation in the admitted installed SteamVR route."""

import re
import time
import uuid

from .session_guard import fence_devbench
from . import input_activity, mapped_images, native, vr_hardware, vr_pickup
from .platform_client import owned_world
from .reference_state import form

ACTION = 'observe_vr_hardware_pickup'
CONTRACT = 'devbench.input.vrDriverProvenance/1'
INPUT_ACTION = 'observeDriverProvenance'
BASE = '0x0006F993'
ROLES = ('hmd', 'left', 'right')
MODULES = {'devbenchSha256': 'devbench.dll', 'observerSha256': 'skyrimworldobserver.dll'}
HEX = re.compile(r'[0-9a-f]{64}')


def policy(value):
    if (type(value) is not dict or value.keys() != MODULES.keys()
            or any(type(item) is not str or not HEX.fullmatch(item) for item in value.values())):
        raise ValueError('Physical VR pickup requires exact DevBench and World Observer SHA-256 pins')
    return dict(value)


def module_pins(value):
    return {MODULES[key]: pin for key, pin in policy(value).items()}


def validate(operation, request):
    if request.get('action') != ACTION:
        return False
    if (operation != 'object.perform' or request.keys() != {'action', 'referenceTag', 'operatorSeconds'}
            or type(request['referenceTag']) is not str
            or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', request['referenceTag'])
            or type(request['operatorSeconds']) is not int or not 12 <= request['operatorSeconds'] <= 60):
        raise ValueError('Physical VR pickup requires one tagged firewood fixture and 12..60 operator seconds')
    return True


def planned(configuration, scenario):
    steps = [*scenario.get('steps', ()), *scenario.get('postSteps', ())]
    matches = [step for step in steps if step.get('tool') == 'platform'
               and validate(step['args']['operation'], step['args'].get('request', {}))]
    if matches:
        if (len(matches) != 1 or configuration.get('game_edition', 'vr') != 'vr'
                or 'vr_hardware' not in configuration or 'vr_hardware_pickup' not in configuration):
            raise ValueError('Physical VR pickup needs one declared observation in an installed hardware VR profile')
        return module_pins(configuration['vr_hardware_pickup'])
    return {}


def _scope(backend, pins):
    state = backend.s.state
    if state.get('driverBackend') != 'hardware' or not vr_hardware.review(state)['gameOpenVRProofRecorded']:
        raise ValueError('Owner pickup needs the admitted installed SteamVR scene')
    world = owned_world(backend)
    admission = state['vrHardwareGameOpenVR']
    server = admission['vrserver']
    route = vr_hardware.recheck_route(state)
    driver = vr_hardware._image(server, route['driver'], backend.end, absent=(vr_hardware.NULL,))
    if driver != state['vrSkseDispatch']['dispatchHardwareProof']['driver']:
        raise ValueError('SteamVR driver mapping changed after hardware admission')
    scene = vr_hardware.read_scene(native, server, route['runtimeApi'], min(5, backend.remaining()))
    if scene['scenePid'] != world['game']['pid'] or scene['headsetConnected'] is not True:
        raise ValueError('Physical pickup lost the owned SteamVR scene or tracked headset')
    images = mapped_images.collect(world['game'], pins, backend.end)
    if (vr_hardware._image(world['game'], route['openvrApi'], backend.end) != admission['gameOpenVR']
            or owned_world(backend) != world or native.identity(server['pid']) != server):
        raise ValueError('Owned game, SteamVR process or OpenVR mapping changed during pickup evidence')
    return {'world': world, 'server': server, 'driver': driver, 'gameOpenVR': admission['gameOpenVR'],
            'scene': scene, 'providers': images, 'driverName': state['configuration']['vr_hardware']['driver']}


def _capabilities(backend, reference):
    from . import inspect_extension
    from .api_contract import validate_observer_descriptor

    response = backend.call('input', {'action': 'capabilities'})
    capability = response.get('capabilities', {}).get('vrTrackedSet', {}).get('driverProvenance', {})
    if (capability.get('contract') != CONTRACT or capability.get('action') != INPUT_ACTION
            or any(capability.get(key) is not True for key in ('available', 'ready', 'readOnly'))):
        raise ValueError('Pinned DevBench driver-parent observation is not ready')
    registration = backend.call('inspect', {'kind': 'extensions'})
    schema = validate_observer_descriptor(registration)['inputSchema']
    inspect_extension.require_registration(registration, 'world_observer', schema)
    sample_request = {'kind': 'world_observer', 'refs': ['0x00000014', reference]}
    if not inspect_extension._matches(schema, sample_request):
        raise ValueError('Pinned World Observer cannot read exact pickup references')
    return {'input': capability, 'observerReferenceSchema': schema}


def _uint(value, high, *, minimum=0):
    return type(value) is int and minimum <= value < high


def _key(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def input_sample(raw, nonce, game, driver, previous=None):
    """Check a native sample without comparing the host and native clocks."""
    values = raw.get('readings', {})
    if (raw.get('contract') != CONTRACT or raw.get('action') != INPUT_ACTION or raw.get('device') != 'vrTrackedSet'
            or raw.get('source') != 'openvr_original_driver_reported' or raw.get('nonce') != nonce
            or not _uint(raw.get('producerPid'), 2**32, minimum=1) or raw['producerPid'] != game['pid']
            or raw.get('driver') != driver or not _uint(raw.get('idleOverrideGeneration'), 2**64)
            or type(values) is not dict or not _uint(values.get('seq'), 2**64, minimum=1)
            or not _uint(values.get('originCode'), 3)
            or any(not _uint(raw.get(key), 2**63, minimum=1) for key in ('producerBeginNs', 'producerEndNs'))
            or not 0 < raw['producerEndNs'] - raw['producerBeginNs'] <= 250_000_000):
        raise ValueError('Borrowed, malformed or stale DevBench VR driver sample')
    devices, hands = {}, {}
    for role in ROLES:
        sample = values.get(role, {})
        report = sample.get('driverReported', {})
        if (report.get('parentDriver') != driver or not _key(report.get('serialKey'))
                or not _key(report.get('trackingSystemKey')) or sample.get('connected') is not True
                or sample.get('valid') is not True or not _uint(sample.get('index'), 64)):
            raise ValueError('VR device cannot be bound to the admitted SteamVR driver')
        devices[role] = (sample['index'], report['serialKey'], report['trackingSystemKey'])
        if role != 'hmd':
            controller = sample.get('controller', {})
            if (sample.get('controllerReadSucceeded') is not True or not _uint(controller.get('pressed'), 2**64)
                    or not _uint(controller.get('packetNumber'), 2**32)):
                raise ValueError('VR pickup controller packet is unavailable')
            hands[role] = {'pressed': controller['pressed'], 'packet': controller['packetNumber']}
    if (devices['hmd'][0] != 0 or len({row[0] for row in devices.values()}) != 3
            or len({row[1] for row in devices.values()}) != 3):
        raise ValueError('VR pickup role identities are ambiguous')
    identity = (values['originCode'], raw['idleOverrideGeneration'], devices)
    if previous is not None and (previous['identity'] != identity or values['seq'] <= previous['sequence']
                                 or raw['producerBeginNs'] < previous['endNs'] or previous['nonce'] == nonce):
        raise ValueError('VR role, override generation, or sample order changed during owner pickup')
    return {'identity': identity, 'hands': hands, 'sequence': values['seq'], 'endNs': raw['producerEndNs'],
            'nonce': nonce, 'raw': raw}


def _read_input(backend, scope, previous=None):
    nonce = uuid.uuid4().hex
    driver = scope['driverName']
    raw = backend.call('input', {'action': INPUT_ACTION, 'device': 'vrTrackedSet', 'nonce': nonce, 'driver': driver})
    return input_sample(raw, nonce, scope['world']['game'], driver, previous)


def _buttons(sample):
    return {role: row['pressed'] for role, row in sample['hands'].items()}


def _edges(backend, scope, binding, baseline):
    neutral = {'left': 0, 'right': 0}
    if _buttons(baseline) != neutral:
        raise ValueError('Both controller buttons must be released before arming the pickup')
    role = binding['role']
    pressed = {**neutral, role: 1 << binding['key']}
    active = None
    previous = baseline
    while True:
        current = _read_input(backend, scope, previous)
        buttons = _buttons(current)
        if buttons not in (neutral, pressed):
            raise ValueError('Unexpected controller button during the armed pickup')
        if active is None and buttons == pressed:
            if current['hands'][role]['packet'] == previous['hands'][role]['packet']:
                raise ValueError('VR pickup press did not advance the selected controller packet')
            active = current
            _cue(backend.s, 'Отпустите кнопку подбора.', role=role)
        elif active is not None and buttons == neutral:
            if current['hands'][role]['packet'] == previous['hands'][role]['packet']:
                raise ValueError('VR pickup release did not advance the selected controller packet')
            return active, current
        previous = current
        time.sleep(min(.04, backend.remaining()))


def engine_edges(recording, binding, run_id):
    meta = recording.get('meta', {})
    if meta.get('correlationId') != run_id:
        raise ValueError('Engine input recording belongs to another run')
    all_rows = recording.get('activityEvents')
    total = meta.get('activityCounts', {}).get('total')
    if (type(all_rows) is not list or type(total) is not int or total != len(all_rows)
            or any(type(row) is not dict or type(row.get('seq')) is not int or row['seq'] != seq
                   or not _uint(row.get('tMs'), 2**63) for seq, row in enumerate(all_rows, 1))
            or any(a['tMs'] > b['tMs'] for a, b in zip(all_rows, all_rows[1:]))):
        raise ValueError('Engine input recording is incomplete or unordered')
    edges = vr_pickup.input_edges(recording, binding)
    activations = [row for row in all_rows if row.get('kind') == 'input' and row.get('eventType') == 'button'
                   and row.get('userEvent') in ('Activate', 'Teleport Or Activate')]
    if (not edges['complete'] or activations != edges['events']
            or any(row.get('kind') in ('menu', 'lifecycle', 'console', 'cell') for row in all_rows)):
        raise ValueError('Recording lacks one uncontested loaded Activate down/up in the owned world')
    return edges['events']


def reference_retired(sample):
    item = sample['raw']['refs'][1]
    return (item.get('status') == 'unavailable' and item.get('reason') == 'Reference not resolved'
            or item.get('status') == 'available' and (item['deleted'] is True or item['disabled'] is True))


def _count(backend):
    count = backend.pap('ObjectReference', 'GetItemCount', [{'form': BASE}], target='0x14')
    if type(count) is not int or count < 0:
        raise ValueError('Physical pickup inventory quantity unavailable')
    return count


def _picking_settings(backend):
    values = {name: backend.pap('Utility', 'GetINIBool', [setting]) for name, setting in (
        ('bothWands', 'bActivateWithBothWands:VRInput'),
        ('immediateGrab', 'bImmediatelyGrabObjectOnActivate:VR'))}
    if any(type(value) is not bool for value in values.values()) or values['immediateGrab']:
        raise ValueError('Ordinary inventory pickup needs known wand routing and immediate grab disabled')
    return values


def _selected(backend, reference, before_count):
    from .mobility_probe import vive_activation

    settings = _picking_settings(backend)
    sample = None
    while True:
        sample = vr_pickup.read_sample(backend, reference, BASE, sample)
        if not sample['itemInWorld']:
            raise ValueError('Exact firewood fixture disappeared before the owner input window')
        binding = vive_activation(sample['raw'])
        selection_role = binding['role'] if settings['bothWands'] else binding['primaryRole']
        if vr_pickup.exact_selection(sample, reference, selection_role):
            if _count(backend) != before_count or _picking_settings(backend) != settings:
                raise ValueError('Inventory or wand routing changed before pickup was armed')
            return sample, vr_pickup.binding_identity(binding), {**settings, 'selectionRole': selection_role}
        time.sleep(min(.1, backend.remaining()))


def _effect(backend, reference, selected, before_count):
    current = selected
    while True:
        count = _count(backend)
        current = vr_pickup.read_sample(backend, reference, BASE, current)
        if count == before_count + 1 and not current['itemInWorld'] and reference_retired(current):
            return count, current
        if count not in (before_count, before_count + 1):
            raise ValueError('Pickup inventory delta is inconsistent with one item')
        time.sleep(min(.1, backend.remaining()))


def _cue(session, message, **evidence):
    from .runner import print_progress

    session.log('vr-hardware-pickup-cue', message=message, **evidence)
    print_progress(message)


def observe(backend, request):
    """Run one bounded human input window, retaining source rows for the report."""
    from .platform import Backend

    session = backend.s
    state = session.state
    if 'vrHardwarePickup' in state:
        raise ValueError('Owner pickup was already attempted in this run')
    pins = module_pins(state['configuration']['vr_hardware_pickup'])
    with fence_devbench(session):
        before = _scope(backend, pins)
        reference = backend.tagged(request)
        if form(reference) >> 24 != 0xFF:
            raise ValueError('Owner pickup requires an owned disposable firewood reference')
        capabilities = _capabilities(backend, reference)
        entry = {'status': 'selecting', 'scope': before, 'protocol': capabilities,
                 'reference': reference, 'referenceTag': request['referenceTag'], 'baseForm': BASE}
        state['vrHardwarePickup'] = entry
        session.save()
        session.log('vr-hardware-pickup-start', reference=reference, scope=before)
        window = Backend(session, min(backend.end, time.monotonic() + request['operatorSeconds']))
        before_count = _count(window)
        _cue(session, 'Наведите контроллер на подготовленные дрова и дождитесь команды нажать.', reference=reference)
        selected, binding, settings = _selected(window, reference, before_count)
        started = False
        error = None
        try:
            input_activity.start(session)
            started = True
            baseline = _read_input(window, before)
            if _buttons(baseline) != {'left': 0, 'right': 0}:
                raise ValueError('Release both controller buttons before physical pickup')
            entry.update(status='armed', selection=selected, binding=binding, settings=settings,
                         beforeCount=before_count, neutral=baseline['raw'])
            session.save()
            _cue(session, 'Нажмите кнопку подбора один раз и удерживайте до сигнала отпустить.',
                 binding=binding, reference=reference)
            pressed, released = _edges(window, before, binding, baseline)
            entry.update(status='input-observed', press=pressed['raw'], release=released['raw'])
            session.save()
        except BaseException as failure:
            error = failure
            raise
        finally:
            if started:
                try:
                    recording = input_activity.finish(session, require_complete=True)
                except Exception as cleanup_failure:
                    if error is None:
                        raise
                    error.add_note('Input recording finish failed: ' + str(cleanup_failure))
        observed_edges = engine_edges(recording, binding, before['world']['runId'])
        after_count, final = _effect(backend, reference, selected, before_count)
        after = _scope(backend, pins)
        if any(after[key] != before[key] for key in ('world', 'server', 'driver', 'gameOpenVR', 'providers')):
            raise ValueError('Physical pickup scope changed between the armed input and observed effect')
        entry.update(status='observed', engineEdges=observed_edges, afterCount=after_count,
                     retiredReference=final, finalScope=after)
        session.save()
        session.log('vr-hardware-pickup-observed', reference=reference, beforeCount=before_count,
                    afterCount=after_count, world=after['world'], binding=binding)
        return {'status': entry['status'], 'reference': reference, 'beforeCount': before_count,
                'afterCount': after_count, 'role': binding['role'], 'driver': after['driverName']}
