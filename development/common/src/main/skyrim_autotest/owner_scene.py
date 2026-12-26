"""Owned player handoff and original capture of the current framed view."""
import hashlib
from pathlib import Path
import re

from .session_guard import devbench_endpoint
from .storage import atomic_json
from .actor_domain import form


HANDOFF_ARGS = {'operation': 'control.handoff'}
CAPTURE_ARGS = {'kind': 'original-png'}
HARDWARE_SCOPE = 'vr-installed-hardware-ready'
TIMEOUT = 30
_SHA = re.compile(r'[0-9a-f]{64}\Z')
_COMMAND = re.compile(r'[0-9a-f]{32}\Z')
_ROOT = 'interactive-captures'


def policy(value):
    if type(value) is not dict or set(value) - {'capture', 'returnHotkey'}:
        raise ValueError('Unknown ownerScene setting')
    if 'returnHotkey' in value and value['returnHotkey'] != 'ctrl-shift-f10':
        raise ValueError('Only ctrl-shift-f10 is supported for owner return')
    if 'capture' not in value:
        return value
    capture = value['capture']
    if type(capture) is not dict or set(capture) != {'provider', 'devbenchSha256', 'module'}:
        raise ValueError('ownerScene capture requires a registered provider and exact DevBench and renderer pins')
    provider, module = capture['provider'], capture['module']
    if (type(provider) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', provider)
            or provider.casefold() in ('auto', 'native', 'providers', 'extensions')
            or type(module) is not dict or set(module) != {'basename', 'sha256', 'descriptorSha256'}
            or type(module['basename']) is not str or not re.fullmatch(r'[A-Za-z0-9_.-]{1,124}\.dll', module['basename'], re.I)
            or module['basename'].casefold() == 'devbench.dll'
            or any(type(pin) is not str or not _SHA.fullmatch(pin)
                   for pin in (capture['devbenchSha256'], module['sha256'], module['descriptorSha256']))):
        raise ValueError('ownerScene capture requires a registered provider and exact DevBench and renderer pins')
    return value


def module_pins(value):
    capture = policy(value).get('capture')
    if capture is None:
        return {}
    module = capture['module']
    return {'devbench.dll': capture['devbenchSha256'], module['basename'].casefold(): module['sha256']}


def _scene(backend):
    from .readiness_state import gameplay_ready

    scene = backend.call('inspect', {'kind': 'scene'})
    if not gameplay_ready(scene, backend.call('menu', {'action': 'list', 'includeFlags': True})):
        raise ValueError('Owner scene requires a loaded player and unblocked gameplay')
    return scene, form(scene['cell'].get('formId'))


def require_route(state):
    if state.get('configuration', {}).get('game_edition', 'vr') == 'vr':
        if state.get('driverBackend') == 'hardware':
            from .vr_hardware import require_owner_scene

            require_owner_scene(state)
        else:
            from .vr_motion import require_file_backend

            require_file_backend(state)


def _neutral_input(backend, edition):
    if edition == 'se':
        from .se_gameplay import INPUT_CONTRACT

        status = backend.call('input', {'device': 'keyboard', 'action': 'status'})
        if (status.get('contract') != INPUT_CONTRACT or status.get('device') != 'keyboard'
                or status.get('ready') is not True or status.get('held') != []):
            raise ValueError('SE takeover requires verified neutral synthetic keyboard input')
        return 'se-player', {'keyboard': status}

    from . import hardware, vr_control
    from .vr_motion import require_file_backend
    from .vr_pickup import input_matches

    session = backend.s
    require_file_backend(session.state)
    frame = session.state.get('hardwareFrame')
    owner = session.state.get('hardwareOwner')
    if (type(frame) is not dict or not owner or frame.get('_owner') != owner
            or not frame.get('_command') or hardware.active(frame)):
        raise ValueError('VR takeover requires the current owned neutral virtual frame')
    receipt = vr_control.Control(session, deadline=backend.end).observe_neutral(owner, frame['_command'])
    game_input = backend.call('input', {'device': 'vrTrackedSet', 'action': 'observe'})
    if game_input.get('source') != 'physical_openvr' or not input_matches(game_input.get('frame'), frame, 'left'):
        raise ValueError('Current virtual OpenVR neutral controls were not observed in Skyrim')
    return 'vr-virtual-input-neutral', {'driver': receipt, 'gameInput': game_input}


def _same_hardware_scene(backend, world, handoff_record):
    from .vr_hardware import observe_owner_scene

    observed = observe_owner_scene(backend, world)
    if observed != handoff_record.get('hardwareScene'):
        raise ValueError('Original owner capture lost the hardware scene admitted at takeover')
    return observed


def handoff(backend, action_id, verify_source):
    """Commit one readback-backed transfer while keeping the owned session open."""
    from . import native
    from .platform_client import owned_world
    from .semantic_companion import canonical_hash as digest

    session = backend.s
    if session.state.get('ownerSceneHandoff'):
        raise ValueError('Owner control has already been made available in this session')
    world = owned_world(backend)
    scene, cell = _scene(backend)
    edition = session.state['configuration'].get('game_edition', 'vr')
    if edition == 'vr' and session.state.get('driverBackend') == 'hardware':
        from .vr_hardware import observe_owner_scene

        control = HARDWARE_SCOPE
        control_state = {'hardwareScene': observe_owner_scene(backend, world)}
    else:
        control, neutral = _neutral_input(backend, edition)
        control_state = {'neutralInput': neutral}
    focus = native.focus_owned(world['game'], activate=False)
    if owned_world(backend) != world:
        raise ValueError('The original owned world changed before player takeover')
    verify_source()
    backend.remaining()
    foreground = focus.get('foreground', {})
    foreground_pid = foreground.get('pid')
    if focus.get('focused') is not True or foreground_pid != world['game']['pid']:
        if (focus.get('focused') is False and focus.get('requested') is False
                and focus.get('reason') == 'observe-only'
                and type(focus.get('targetWindow')) is int and focus['targetWindow'] > 0
                and type(foreground.get('hwnd')) is int and foreground['hwnd'] > 0
                and type(foreground_pid) is int and 0 < foreground_pid != world['game']['pid']):
            return {'outcome': 'owner-focus-required', **world, 'actionId': action_id, 'edition': edition,
                    'cell': cell, 'executed': False, 'focus': focus}
        raise ValueError('The original owned game must have foreground for player takeover')
    record = {'outcome': 'owner-controls-ready', **world, 'actionId': action_id, 'edition': edition,
              'controlScope': control, 'automationInputPaused': True, 'scene': scene, 'cell': cell,
              'focus': focus, **control_state}
    session.state['ownerSceneHandoff'] = record
    session.save()
    session.log('interactive-owner-controls-ready', **record)
    return {'outcome': record['outcome'], **world, 'actionId': action_id, 'edition': edition, 'cell': cell,
            'controlScope': control, 'automationInputPaused': True, 'receiptSha256': digest(record)}


def _locations(session, action_id):
    if type(action_id) is not str or not _COMMAND.fullmatch(action_id):
        raise ValueError('Owner capture requires its original linked action ID')
    root = session.dir / _ROOT
    checkpoint = 'owner-' + action_id
    return checkpoint, root, root / 'owner' / 'original' / (checkpoint + '.png'), root / (checkpoint + '.receipt.json')


def capture(backend, action_id, settings, verify_source):
    """Capture the owner's existing camera via the registered provider."""
    from . import capture_artifact, capture_events, inspect_extension
    from .capture_artifact import image_info
    from .platform_client import owned_world
    from .semantic_companion import canonical_hash as digest
    from .transport import request

    session, config = backend.s, policy(settings)['capture']
    world = owned_world(backend)
    handoff_record = session.state.get('ownerSceneHandoff')
    if (not isinstance(handoff_record, dict) or handoff_record.get('automationInputPaused') is not True
            or any(handoff_record.get(key) != value for key, value in world.items())):
        raise ValueError('Original owner capture requires the same run and world as owner takeover')
    hardware = handoff_record.get('controlScope') == HARDWARE_SCOPE
    if hardware != (session.state.get('driverBackend') == 'hardware'):
        raise ValueError('Original owner capture requires the same input route as owner takeover')
    attempts = session.state.setdefault('ownerSceneCaptures', {})
    if action_id in attempts:
        raise ValueError('Original owner capture already attempted; no replay')
    checkpoint, root, image, report = _locations(session, action_id)
    root.mkdir(exist_ok=True)
    for path in (image, image.with_suffix('.json'), report):
        capture_artifact.prepare_output(path, root)
    entry = {**world, 'actionId': action_id, 'handoffActionId': handoff_record['actionId'],
             'checkpointId': checkpoint, 'provider': config['provider'], 'status': 'preparing'}
    attempts[action_id] = entry

    def save(status, **fields):
        entry.update(status=status, **fields)
        atomic_json(report, entry)
        session.save()

    intent = None
    try:
        save('preparing')
        port, _ = devbench_endpoint(session)
        registry = request(port, 'api/tools', timeout=min(3, backend.remaining()))
        devbench_endpoint(session)
        descriptor = capture_events.validate_descriptor(registry)
        providers = backend.call('capture', {'kind': 'extensions'})
        capture_events.require_capture_registration(providers, config['provider'], config['module'])
        if handoff_record['edition'] == 'se' and config['provider'] == 'openshaders':
            from .se_photography import _open_shaders_sdr

            save('preparing', rendererMode=_open_shaders_sdr(backend))
        modules = {name: inspect_extension._module(backend, world['game'], {'basename': name, 'sha256': sha})
                   for name, sha in module_pins(settings).items()}
        session.log('interactive-owner-capture-admitted', actionId=action_id, world=world, descriptor=descriptor,
                    providerModules=modules, capturePolicy=config)
        _, cell = _scene(backend)
        if hardware:
            save('preparing', hardwareSceneBefore=_same_hardware_scene(backend, world, handoff_record))
        intent = capture_events.begin(backend, checkpoint, cell)
        args = {'kind': config['provider'], 'allowNative': False, 'excludeUi': True, 'allowTimeScale': False,
                'checkpointId': checkpoint, 'recording': 'owner', 'variant': 'original', 'outDir': str(root),
                'resolveRealPath': True, 'runId': intent['runId'], 'requireProviderEvent': True,
                'timeoutMs': max(1, min(8000, int(backend.remaining() * 1000)))}
        save('capture-requested', cell=cell, request=args, intent=intent, providerModules=modules,
             strictToolDescriptorSha256=digest(descriptor), captureRegistrationSha256=digest(providers))
        verify_source()
        receipt = backend.call('capture', args)
        save('awaiting-verification', providerReceipt=receipt)
        window = capture_events.finish(backend, intent)
        save('awaiting-verification', window=window)
        if (receipt.get('ok') is not True or receipt.get('provider') != config['provider']
                or receipt.get('uiExcluded') is not True or receipt.get('inconclusive') is not False
                or receipt.get('sceneMismatch') is not False or receipt.get('degraded')):
            raise ValueError('Original clean PNG provider result is unavailable or degraded')
        path = receipt.get('path')
        if (receipt.get('file') != image.name or type(path) is not str or not Path(path).is_absolute()
                or Path(path).resolve() != image):
            raise ValueError('Provider reported a different original PNG path')
        data = capture_artifact.read(image, root)
        info = image_info(data)
        if info['format'] != 'png':
            raise ValueError('Original capture must contain actual PNG bytes')
        capture_events.validate_capture_receipt(receipt, checkpoint, len(data), info)
        renderer = capture_events.verify(intent, window, receipt, info)
        _, after = _scene(backend)
        if after != cell or owned_world(backend) != world:
            raise ValueError('Original capture crossed the owned scene')
        if hardware:
            entry['hardwareSceneAfter'] = _same_hardware_scene(backend, world, handoff_record)
        verify_source()
        backend.remaining()
        save('verified', image=str(image), sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), imageInfo=info,
             rendererEvidence=renderer, visualContentVerified=False)
    except Exception as error:
        if intent is not None and 'window' not in entry and 'providerReceipt' not in entry:
            try:
                entry['window'] = capture_events.finish(backend, intent)
            except (OSError, RuntimeError, ValueError) as observation_error:
                entry['captureObservationError'] = str(observation_error)
        save('unavailable-or-uncertain', reason=str(error))
        raise
    session.log('interactive-owner-capture-verified', actionId=action_id, handoffActionId=handoff_record['actionId'],
                world=world, image=entry['image'], sha256=entry['sha256'])
    return {'outcome': 'original-png-verified', **world, 'actionId': action_id,
            'handoffActionId': handoff_record['actionId'], 'image': str(image), 'imageInfo': info,
            'sha256': entry['sha256'], 'bytes': entry['bytes'], 'captureReceipt': str(report),
            'visualContentVerified': False}


def collect(session, copy_file):
    from . import capture_artifact
    from .qualification_steps import _decode
    from .semantic_companion import json_equal

    for action_id, entry in session.state.get('ownerSceneCaptures', {}).items():
        checkpoint, root, image, report = _locations(session, action_id)
        data = capture_artifact.read(report, root)
        if not json_equal(entry, _decode(data)):
            raise ValueError('Original owner capture receipt changed before collection')
        result = copy_file(report, checkpoint + '.receipt.json', 'owner-capture-receipt', required=True)
        if result is not None and result['sha256'] != hashlib.sha256(data).hexdigest():
            raise ValueError('Collected owner capture receipt differs from its original')
        if entry.get('status') != 'verified':
            continue
        data = capture_artifact.read(image, root)
        expected = entry['sha256']
        if entry.get('image') != str(image) or hashlib.sha256(data).hexdigest() != expected or len(data) != entry['bytes']:
            raise ValueError('Original owner PNG changed before collection')
        result = copy_file(image, checkpoint + '.png', 'owner-capture-original', required=True)
        if result is not None and (result['sha256'] != expected or result['bytes'] != entry['bytes']):
            raise ValueError('Collected owner PNG differs from its original')

