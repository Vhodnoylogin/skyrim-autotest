"""Bounded machine-action loop inside an already initialized owned session.

The owner may request the ordinary executor shutdown through the command bus.
"""
import argparse
import math
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import sqlite3
import time
import uuid

from .session_guard import changes_reference_world, devbench_endpoint, fence_devbench
from . import native
from .restart_budget import digest
from .command_bus import BusError, CommandBus, _json, _validate_json, action_ingress, load_config, routed_action_kind, strict_json

TOOLS = {'inspect', 'menu', 'input', 'papyrus', 'platform', 'native14', 'driver', 'capture', 'test-extension'}
KEYS = {'W', 'A', 'S', 'D', 'SPACE'}
INPUT_CONTRACT = {'name': 'devbench.input', 'version': {'major': 2, 'minor': 0}}
INLINE_RESULT_BYTES = 16 * 1024
MAX_RESULT_BYTES = 16 * 1024 * 1024
PAPYRUS_READS = {'Game': {'GetPlayer'}, 'Actor': {'GetActorValue', 'GetRace', 'GetActorBase', 'IsDead'},
    'ActorBase': {'GetSex', 'GetRace', 'GetWeight'},
    'ObjectReference': {'GetPositionX', 'GetPositionY', 'GetPositionZ', 'GetAngleX', 'GetAngleY', 'GetAngleZ', 'GetScale', 'GetBaseObject', 'GetItemCount'}}


class InteractiveError(ValueError):
    pass


def validate(settings):
    required = {'channelConfig', 'maximumSeconds', 'allowedTools', 'sourceId'}
    if (type(settings) is not dict or not required <= set(settings) or set(settings) - required - {'nativeBindings','npcPersistence','morphSession','matrixLifecycle','npcPersistenceRoster','manageCommandEndpoint','timeoutPolicy','agentInput','seMoveHold','vrMoveHold','ownerScene'} or
            not isinstance(settings['channelConfig'], str) or not Path(settings['channelConfig']).is_absolute()):
        raise InteractiveError('interactive_session requires explicit channelConfig, maximumSeconds, allowedTools and sourceId')
    maximum, allowed = settings['maximumSeconds'], settings['allowedTools']
    if type(maximum) is not int or not 1 <= maximum <= 14400:
        raise InteractiveError('interactive_session maximumSeconds must be an integer in 1..14400')
    if (not isinstance(allowed, list) or not allowed or any(not isinstance(item, str) for item in allowed) or
            len(set(allowed)) != len(allowed) or not set(allowed) <= TOOLS):
        raise InteractiveError('interactive_session allowedTools must be a unique nonempty supported subset')
    if settings['sourceId'] != 'operator.actions':
        raise InteractiveError('interactive_session sourceId must be operator.actions')
    result = dict(settings, channelConfig=str(Path(settings['channelConfig']).resolve()), allowedTools=list(allowed))
    if 'agentInput' in settings:
        if 'test-extension' in allowed:
            raise InteractiveError('Plugin reads require an unpaired agent session')
        if 'inspect' not in allowed:
            raise InteractiveError('agentInput requires the explicit inspect allowlist')
        result['agentInput'] = action_ingress(settings['agentInput'])
    if 'seMoveHold' in settings:
        if type(settings['seMoveHold']) is not bool:
            raise InteractiveError('seMoveHold requires an explicit boolean')
        if settings['seMoveHold'] and ('agentInput' not in settings or 'platform' not in allowed):
            raise InteractiveError('seMoveHold requires agentInput and the explicit platform allowlist')
    if 'vrMoveHold' in settings:
        from .vr_motion import policy

        if 'agentInput' not in settings or 'platform' not in allowed or settings.get('seMoveHold'):
            raise InteractiveError('vrMoveHold requires agentInput and platform in a VR-only route')
        result['vrMoveHold'] = policy(settings['vrMoveHold'])
    if 'ownerScene' in settings:
        from .owner_scene import policy

        if 'agentInput' not in settings or 'platform' not in allowed:
            raise InteractiveError('ownerScene requires agentInput and the explicit platform allowlist')
        result['ownerScene'] = policy(settings['ownerScene'])
        if 'returnHotkey' in result['ownerScene'] and not (settings.get('seMoveHold') or 'vrMoveHold' in settings):
            raise InteractiveError('Owner return requires an admitted SE or virtual VR movement route')
    if ('capture' in allowed) != ('capture' in result.get('ownerScene', {})):
        raise InteractiveError('Original PNG requires both the capture allowlist and the pinned ownerScene capture policy')
    if settings.get('timeoutPolicy', 'stop') not in ('stop', 'preserve-manual'):
        raise InteractiveError('timeoutPolicy must be stop or preserve-manual')
    if 'manageCommandEndpoint' in settings and type(settings['manageCommandEndpoint']) is not bool:
        raise InteractiveError('manageCommandEndpoint requires an explicit boolean')
    if 'nativeBindings' in settings:
        from .interactive_bindings import validate as validate_bindings
        result['nativeBindings'] = validate_bindings(settings['nativeBindings'])
    if 'npcPersistence' in settings:
        if type(settings['npcPersistence']) is not bool: raise InteractiveError('npcPersistence requires an explicit boolean')
        if settings['npcPersistence'] and not result.get('nativeBindings'): raise InteractiveError('NPC persistence requires frozen native actor bindings')
    if 'morphSession' in settings:
        from .legacy_adapters import require
        validate_config = require("morph_session").validate_config
        result['morphSession'] = validate_config(settings['morphSession'],result.get('nativeBindings'))
    if 'matrixLifecycle' in settings:
        if 'morphSession' in settings or settings.get('npcPersistence') is not True:
            raise InteractiveError('matrixLifecycle requires NPC persistence and a separate policy from morphSession')
        from .legacy_adapters import require
        validate_config = require("matrix_lifecycle").validate_config
        result['matrixLifecycle'] = validate_config(settings['matrixLifecycle'], result.get('nativeBindings'))
    if 'npcPersistenceRoster' in settings:
        from .npc_persistence import validate_roster_config
        result['npcPersistenceRoster'] = validate_roster_config(settings, result.get('nativeBindings'))
    return result


def _request(text, settings, session):
    value = strict_json(text)
    if type(value) is not dict or type(value.get('schemaVersion')) is not int or value['schemaVersion'] != 1:
        raise InteractiveError('Action text must be a schemaVersion 1 machine JSON object')
    if value.get('operation') == 'finish' and set(value) == {'schemaVersion', 'operation'}:
        return value
    if settings.get('agentInput') is not None:
        kind = routed_action_kind(value)
        policy = {'se-move-hold': 'seMoveHold', 'vr-move-hold': 'vrMoveHold'}.get(kind)
        if policy is not None:
            if not settings.get(policy):
                raise InteractiveError('This edition-specific movement is not admitted for this interactive route')
            if session.state.get('ownerSceneHandoff') and not session.state.get('interactiveSession', {}).get('ownerReturn'):
                raise InteractiveError('Player has control in this hold; automated movement is paused')
        if kind == 'owner-handoff':
            if 'ownerScene' not in settings or session.state.get('ownerSceneHandoff'):
                raise InteractiveError('Owner handoff is unavailable or was already committed')
        if kind == 'capture-original-png':
            if (session.state.get('interactiveSession', {}).get('ownerReturn')
                    or 'capture' not in settings.get('ownerScene', {}) or not session.state.get('ownerSceneHandoff')):
                raise InteractiveError('Original PNG requires owner takeover and a pinned capture provider')
        return value
    if value.get('operation') == 'fixture-create':
        if set(value) != {'schemaVersion', 'operation', 'request', 'timeoutSeconds'} or type(value['request']) is not dict:
            raise InteractiveError('Fixture creation requires one explicit request and timeoutSeconds')
        timeout = value['timeoutSeconds']
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise InteractiveError('Fixture timeoutSeconds must be finite in (0,30]')
        if 'papyrus' not in settings['allowedTools'] or not settings.get('nativeBindings'):
            raise InteractiveError('Fixture creation requires the frozen nativeBindings policy and papyrus allowlist')
        from .fixture_actors import validate_request
        checked = validate_request(value['request'], settings['nativeBindings'])
        from .npc_persistence import validate_generic_creation
        validate_generic_creation(session.state.get('configuration', {}), checked)
        return value
    if value.get('operation') == 'binding':
        required = {'schemaVersion', 'operation', 'bindingId', 'args', 'timeoutSeconds'}
        if (not required <= set(value) or set(value) - required - {'self'} or
                not isinstance(value['bindingId'], str) or not isinstance(value['args'], list) or
                ('self' in value and (type(value['self']) is not dict or set(value['self']) != {'reference', 'base'}))):
            raise InteractiveError('Binding request requires bindingId, typed args array, timeoutSeconds and optional exact actor self')
        timeout = value['timeoutSeconds']
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise InteractiveError('Binding timeoutSeconds must be finite in (0,30]')
        if 'papyrus' not in settings['allowedTools'] or _binding(value, settings) is None:
            raise InteractiveError('Native binding is disabled, unlisted or outside the papyrus tool allowlist')
        return value
    if set(value) != {'schemaVersion', 'operation', 'tool', 'args', 'timeoutSeconds'} or value.get('operation') != 'tool':
        raise InteractiveError('Tool request requires operation, tool, args and timeoutSeconds')
    tool, args, timeout = value['tool'], value['args'], value['timeoutSeconds']
    if tool not in settings['allowedTools'] or type(args) is not dict:
        raise InteractiveError('Tool is outside the explicit interactive allowlist or args is not an object')
    domain_request = args.get('request') if isinstance(args.get('request'),dict) else {}
    load_request = (tool=='platform' and args.get('operation')=='object.perform' and
        domain_request.get('domain')=='save-state' and domain_request.get('action')=='load-owned-disposable-once')
    maximum_timeout = 90 if load_request else 30
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= maximum_timeout:
        raise InteractiveError('Action timeoutSeconds must be finite in (0,30]')
    if changes_reference_world(tool, args):
        raise InteractiveError('Interactive requests cannot load, replace or delete the reference world')
    edition = session.state.get('configuration', {}).get('game_edition', 'vr')
    if edition == 'se' and tool in ('driver', 'native14'):
        raise InteractiveError('VR-only tool is unavailable in this SE session')
    if tool == 'test-extension':
        from .test_extension import agent_template
        agent_template(session.state, args)
    elif tool == 'inspect':
        if args.get('kind') == 'world_observer':
            from .observer_query import validate as validate_observer_query
            try:
                validate_observer_query(args, timeout, edition)
            except ValueError as exc:
                raise InteractiveError(str(exc)) from exc
        elif set(args) != {'kind'} or args['kind'] not in ('state', 'scene', 'mods', 'player'):
            raise InteractiveError('Interactive inspect supports state, scene, mods or player reads only')
    elif tool == 'menu':
        if args.get('action') == 'list':
            if set(args) - {'action', 'includeFlags'} or ('includeFlags' in args and type(args['includeFlags']) is not bool):
                raise InteractiveError('Menu list accepts only optional boolean includeFlags')
        elif args.get('action') != 'describe' or set(args) != {'action', 'menu'} or not isinstance(args['menu'], str) or not 1 <= len(args['menu']) <= 96:
            raise InteractiveError('Interactive menu supports list and explicit describe only')
    elif tool == 'input':
        action = args.get('action')
        if action in ('status', 'capabilities') and set(args) == {'action'}:
            pass
        elif (args.get('device') != 'keyboard' or action not in ('down', 'up') or args.get('key') not in KEYS or
                set(args) != ({'device', 'action', 'key', 'owner', 'maxHoldMs'} if action == 'down' else {'device', 'action', 'key', 'owner'}) or
                args.get('owner') != 'autotest-' + session.state['id']):
            raise InteractiveError('Keyboard input requires a safe gameplay key and this run owner; no console, saves or quickloads')
        elif action == 'down' and (type(args['maxHoldMs']) is not int or not 100 <= args['maxHoldMs'] <= min(1000, timeout * 1000)):
            raise InteractiveError('Keyboard down requires a 100..1000ms server lease within request timeout')
    elif tool == 'papyrus':
        if (args.get('action') != 'call' or set(args) - {'action', 'script', 'function', 'args', 'self', 'timeoutMs'} or
                args.get('function') not in PAPYRUS_READS.get(args.get('script'), set()) or not isinstance(args.get('args', []), list) or
                len(args.get('args', [])) > 2):
            raise InteractiveError('Raw Papyrus is limited to explicit known native read functions; no arbitrary script/selector escape')
        if 'self' in args and (type(args['self']) is not dict or set(args['self']) != {'form'} or
                not isinstance(args['self']['form'], str) or not re.fullmatch(r'(?:0x)?[0-9a-fA-F]{1,8}', args['self']['form'])):
            raise InteractiveError('Papyrus self must be one explicit form identity')
        if 'timeoutMs' in args and (type(args['timeoutMs']) is not int or not 1 <= args['timeoutMs'] <= timeout * 1000):
            raise InteractiveError('Papyrus timeoutMs must fit the enclosing request deadline')
    elif tool == 'platform':
        from . import platform
        platform.validate(args)
        operation, request = args.get('operation'), args.get('request', {})
        if operation == 'controller.perform':
            from .inspect_dependencies import controller_dependencies
            from .vr_hand_motion import require_backend
            configuration = session.state.get('configuration', {})
            if edition == 'se' or 'vr_hardware' in configuration:
                raise InteractiveError('Controller automation requires the virtual VR input route')
            if 'driverBackend' in session.state:
                require_backend(edition, session.state['driverBackend'], session.state.get('inputBackend'))
            controller_dependencies([value], configuration)
            if _lease(value) > timeout:
                raise InteractiveError('Controller motion and cleanup must fit the request timeout')
        if platform.semantic_domain(operation, request):
            from .npc_persistence import generic_roster
            generic_domain = request.get('domain') in ('save-state', 'actor-visual-freeze') and generic_roster(session.state.get('configuration', {})) is not None
            if edition!='se' or not (settings.get('morphSession') or settings.get('matrixLifecycle') or generic_domain) or not settings.get('nativeBindings'):
                raise InteractiveError('Morph domains require the explicit frozen SE morph session and actor bindings')
            if request.get('domain')=='save-state' and not settings.get('npcPersistence'):
                raise InteractiveError('Owned save/load requires explicit NPC persistence opt-in')
            return value
        if not (operation in platform.READS or
                operation == 'controller.perform' and request.get('action') in platform.ACTIONS['controller.perform'] or
                operation == 'object.perform' and platform.preset_adapter(request) is not None):
            raise InteractiveError('Interactive semantic actions allow bounded controllers and guarded morph presets only; no world/fixture/save/race mutation')
        if operation == 'object.perform' and not settings.get('nativeBindings'):
            raise InteractiveError('Interactive preset mutations require a frozen nativeBindings fixture policy and a newly created actor witness')
    elif tool == 'driver':
        from .scenarios import validate_driver
        validate_driver(args)
        if args.get('holdSeconds', 0) > timeout:
            raise InteractiveError('Driver lease must fit the request deadline')
    elif tool == 'native14':
        from .native14_live import validate_request
        validate_request(args)
        if args.get('transition', 'same-context') != 'same-context':
            raise InteractiveError('Interactive native14 reads must retain the same reference world')
    return value


def _binding(request, settings):
    policy = settings.get('nativeBindings')
    return next((row for row in policy['bindings'] if row['id'] == request['bindingId']), None) if policy else None


def _mutation(request, settings):
    if request['operation'] == 'fixture-create': return True
    if request['operation'] == 'binding':
        return _binding(request, settings)['effect'] == 'mutate'
    tool, args = request.get('tool'), request.get('args', {})
    return (tool == 'input' and args.get('action') in ('down', 'up') or
            tool == 'driver' and args.get('action') != 'status' or
            tool == 'platform' and args.get('operation') in ('object.perform', 'controller.perform'))


def _lease(request):
    tool, args = request.get('tool'), request.get('args', {})
    if tool == 'input' and args.get('action') == 'down': return args['maxHoldMs'] / 1000
    if tool == 'driver': return args.get('holdSeconds', 0)
    if tool == 'platform' and args.get('operation') == 'controller.perform':
        from . import vr_hand_motion, vr_melee
        controller = args.get('request', {})
        if controller.get('action') == vr_hand_motion.ACTION:
            return vr_hand_motion.minimum_seconds(controller)
        if controller.get('action') == vr_melee.ACTION:
            return vr_melee.minimum_seconds(controller)
        return sum(controller.get(key, 0) for key in ('durationSeconds', 'holdSeconds', 'settleSeconds', 'motionSeconds'))
    return 0


def _reject(bus, session, session_id, binding, command, reason):
    result = {'outcome': 'rejected', 'executed': False, 'reason': str(reason)}
    bus.delivered(session_id, command['id'], command['claimId'], binding)
    session.log('interactive-action-rejected', commandId=command['id'], **result)
    bus.complete(session_id, command['id'], command['claimId'], binding, result)


def _completion_result(session, command_id, result):
    """Preserve results that cannot fit the bounded durable completion event."""
    # Do not let the artifact encoder normalize non-JSON tuples or object keys.
    # Validate past the inline depth cutoff before selecting either transport.
    _validate_json(result, depth_limit=None)
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(raw) <= INLINE_RESULT_BYTES:
        try:
            # The bus also nests the result in its completion event. A small
            # native response can exceed that depth bound without being large.
            # Keep the bus's ingress limits; use the existing evidence route.
            _json({'commandId': command_id, 'result': result}, 65536)
        except BusError:
            pass
        else:
            return result
    if len(raw) > MAX_RESULT_BYTES:
        raise InteractiveError('Interactive result exceeds the 16MiB evidence bound; no truncation or replay')
    if not re.fullmatch('[0-9a-f]{32}', command_id):
        raise InteractiveError('Evidence requires the exact command UUID')
    run_dir = Path(session.dir)
    if not run_dir.is_absolute() or not run_dir.is_dir():
        raise InteractiveError('Interactive evidence requires the existing absolute run directory')
    if (run_dir.resolve().is_relative_to(Path(__file__).resolve().parent.parent) or
            any((item / '.git').exists() for item in [run_dir, *run_dir.parents])):
        raise InteractiveError('Interactive evidence must remain outside Git and the distribution')
    folder = run_dir / 'interactive-results'
    path = folder / (command_id + '.json')
    for item in [path, *path.parents]:
        try: info = item.lstat()
        except FileNotFoundError: continue
        if item.is_symlink() or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise InteractiveError('Interactive evidence refuses symlink/reparse-point paths')
    evidence = {'path': str(path.resolve()), 'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw), 'format': 'json'}
    row = dict(evidence, commandId=command_id)
    registry = session.state.setdefault('interactiveArtifacts', [])
    if not isinstance(registry, list):
        raise InteractiveError('Interactive artifact registry is invalid')
    previous = [item for item in registry if item.get('commandId') == command_id]
    if previous and (previous != [row] or not path.is_file()):
        raise InteractiveError('Registered interactive evidence changed or disappeared; it was preserved')
    folder.mkdir(exist_ok=True)
    if not path.exists():
        temporary = folder / (command_id + '.' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('xb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            try: os.link(temporary, path)  # Atomic creation; never replace another result.
            except FileExistsError: pass
        finally:
            temporary.unlink(missing_ok=True)
    if not path.is_file() or path.read_bytes() != raw:
        raise InteractiveError('Interactive result path already contains different bytes; no overwrite/replay')
    if not previous:
        registry.append(row)
        session.save()
    return {'outcome': 'result-recorded', 'evidence': evidence}


def _manual_hold(session, bus, session_id, binding, metadata, command, request, error, end):
    # Delivery uncertainty survives even if a later native read shows the target
    # state. No automatic reconciliation, replay or new mutations in this run.
    bus.reconcile(session_id, command['id'], binding, 'uncertain',
                  'Manual action result requires review; game retained; no replay: ' + str(error)[:2000])
    ids = metadata.setdefault('uncertainCommandIds', [])
    if command['id'] not in ids:
        ids.append(command['id'])
    metadata.update(mutationsPaused=True, reason='manual-result-review', ready=True)
    session.save()
    session.log('interactive-manual-action-uncertain', commandId=command['id'], request=request,
                error=str(error), replayed=False, gameRetained=True)
    from .manual_timeout import observe
    observed = observe(session, request, min(end, time.monotonic() + 6))
    metadata['lastUncertainObservation'] = {'commandId': command['id'], **observed}
    session.save()


def _command_target(run_id):
    return 'game-' + run_id, {'provider': 'skyrim-autotest', 'conversationId': run_id,
                              'agentId': 'owned-game-executor'}


def _observe_scene(session, action_id, deadline):
    from .initial_world import guard_checkpoint
    from .platform import Backend
    from .readiness_state import world_loaded
    from .runner import trace_interactive_action

    run_id = session.state['id']
    game = session.state.get('game')
    if not game or not native.alive(game):
        raise InteractiveError('Routed observation requires a live owned game')
    backend = Backend(session, deadline)
    with fence_devbench(session) as port, trace_interactive_action(session, action_id):
        backend.remaining()
        before = guard_checkpoint(backend)
        scene = backend.call('inspect', {'kind': 'scene'})
        backend.remaining()
        after = guard_checkpoint(backend)
        devbench_endpoint(session)
        if (after != dict(before, cursor=after['cursor']) or after['cursor'] < before['cursor']
                or session.state['id'] != run_id or not native.alive(after['game'])):
            raise InteractiveError('Routed observation lost its original owned world or game')
        backend.remaining()
    if (not world_loaded(scene) or not isinstance(scene['cell'].get('formId'), str)
            or not re.fullmatch(r'0x[0-9a-fA-F]{8}', scene['cell']['formId'])):
        raise InteractiveError('Routed observation did not identify a loaded game scene')
    return {'outcome': 'scene-observed', 'runId': run_id, 'game': after['game'], 'port': port,
            'worldGeneration': after['worldGeneration'], 'sceneSha256': digest(scene), 'scene': scene,
            'worldEvidence': {'transitionKey': before['transitionKey'], 'cursorBefore': before['cursor'],
                              'cursorAfter': after['cursor']}}


def _perform_routed(session, action_id, request, deadline, settings, verify_source):
    if request['tool'] == 'inspect':
        return _observe_scene(session, action_id, deadline)
    from .runner import trace_interactive_action

    from . import owner_scene, vr_motion

    if request['tool'] == 'capture' or request['args'] == owner_scene.HANDOFF_ARGS:
        from .platform import Backend

        with fence_devbench(session), trace_interactive_action(session, action_id):
            backend = Backend(session, deadline)
            if request['tool'] == 'capture':
                result = owner_scene.capture(backend, action_id, settings['ownerScene'], verify_source)
            else:
                result = owner_scene.handoff(backend, action_id, verify_source)
            devbench_endpoint(session)
        return result

    movement_id = 'routed-' + action_id
    motion = request['args']['request']
    if motion['domain'] == vr_motion.DOMAIN:
        with fence_devbench(session), trace_interactive_action(session, action_id):
            receipt = vr_motion.perform(session, motion, action_id, deadline, settings['vrMoveHold'], verify_source)
            devbench_endpoint(session)
        retained = session.state.get('vrMotionAttempts', {}).get(movement_id)
        if (receipt != retained or receipt.get('status') != 'completed'
                or receipt.get('actionId') != movement_id or receipt.get('commandId') != action_id):
            raise InteractiveError('Routed VR movement lacks its exact completed original receipt')
        return {'outcome': 'movement-observed', **receipt['world'], 'actionId': action_id,
                'movementActionId': movement_id, 'inputBackend': vr_motion.DEVICE, 'role': receipt['role'],
                'horizontalDistanceGameUnits': receipt['horizontalDistanceGameUnits'], 'neutralObserved': True,
                'receiptSha256': digest(receipt)}
    motion = dict(motion, actionId=movement_id)
    before = {'runId': session.state['id'], 'game': dict(session.state['game']),
              'port': session.state['port'], 'worldGeneration': session.state['ownedWorldGeneration']}
    if 'activeSemanticCommandId' in session.state:
        raise InteractiveError('Another semantic action is active in this owned session')
    with fence_devbench(session), trace_interactive_action(session, action_id):
        session.state['activeSemanticCommandId'] = action_id
        try:
            receipt = session.tool('platform', {'operation': 'input.perform', 'request': motion},
                                   timeout=deadline - time.monotonic(), deadline=deadline)
            devbench_endpoint(session)
        finally:
            session.state.pop('activeSemanticCommandId')
    retained = session.state.get('seMotionAttempts', {}).get(movement_id)
    if (not isinstance(receipt, dict) or receipt != retained or receipt.get('status') != 'completed'
            or receipt.get('actionId') != movement_id or receipt.get('commandId') != action_id
            or receipt.get('world') != before or receipt.get('keyboardNeutral') is not True):
        raise InteractiveError('Routed movement lacks its original completed same-world motion and release receipt')
    return {'outcome': 'movement-observed', **before, 'actionId': action_id, 'movementActionId': movement_id,
            'control': receipt['control'], 'movement': receipt['movement'], 'sampledMovement': receipt['sampledMovement'],
            'keyboardNeutral': True, 'receiptSha256': digest(receipt)}


def _active_owner_hold(directory):
    """Read the original runtime's admitted interactive hold and live identities."""
    from .qualification_run import _bytes
    from .qualification_steps import _decode
    from .process_exit import _identity

    directory = Path(directory).absolute()
    state = _decode(_bytes(directory / 'state.json'))
    _validate_json(state, depth_limit=None)
    if not isinstance(state, dict) or not isinstance(state.get('configuration'), dict):
        raise InteractiveError('The selected run state is unavailable')
    run_id, configuration = state.get('id'), state['configuration']
    runtime = configuration.get('runtime')
    if (type(run_id) is not str or not re.fullmatch(r'[0-9]{8}-[0-9]{6}-[0-9a-f]{6}', run_id)
            or not isinstance(runtime, str) or not Path(runtime).is_absolute()
            or directory != Path(runtime).resolve() / 'runs' / run_id):
        raise InteractiveError('Select the exact interactive run directory')
    metadata, phase, deadline = state.get('interactiveSession'), state.get('phase'), state.get('deadline')
    bootstrap = state.get('gameplayBootstrap')
    if (not isinstance(metadata, dict) or metadata.get('ready') is not True or state.get('done') is True
            or not isinstance(phase, str) or not phase.startswith('interactive-')
            or not isinstance(bootstrap, dict) or bootstrap.get('completed') is not True
            or type(deadline) not in (int, float) or not math.isfinite(deadline) or deadline <= time.time()):
        raise InteractiveError('The owned interactive hold is unavailable or expired')
    session_id, binding = _command_target(run_id)
    settings = configuration.get('interactive_session')
    channel_path = metadata.get('channelConfig')
    channel_identity = metadata.get('channelIdentity')
    if (metadata.get('sessionId') != session_id or metadata.get('binding') != binding
            or metadata.get('sourceId') != 'operator.actions' or not isinstance(channel_path, str)
            or not isinstance(settings, dict) or channel_path != settings.get('channelConfig')
            or not isinstance(channel_identity, dict)):
        raise InteractiveError('The run does not identify its admitted operator command channel')
    owner, game = (_identity(state.get(key)) for key in ('runner', 'game'))
    edition = configuration.get('game_edition', 'vr')
    game_image = {'se': 'skyrimse.exe', 'vr': 'skyrimvr.exe'}.get(edition)
    owned = state.get('owned')
    if (PureWindowsPath(game['path']).name.casefold() != game_image or not isinstance(owned, list)
            or [row.get('identity') for row in owned if isinstance(row, dict) and row.get('role') == 'game'] != [game]
            or not native.alive(owner) or not native.alive(game)):
        raise InteractiveError('The original runner and exact owned game must still be running')
    channel = load_config(channel_path)
    if 'channelConfigurationSha256' in metadata and metadata['channelConfigurationSha256'] != digest(channel):
        raise InteractiveError('The command channel configuration changed since interactive readiness')
    if not Path(channel['database']).is_file():
        raise InteractiveError('The admitted operator command database is unavailable')
    return state, metadata, channel, owner, game


def request_owner_finish(directory):
    """Queue one structured finish for an exact, already-owned interactive hold."""
    state, metadata, channel, _, _ = _active_owner_hold(directory)
    run_id = state['id']
    session_id, binding = _command_target(run_id)
    try:
        bus = CommandBus(channel['database'], channel['claimTimeoutSeconds'])
        response = bus.submit(session_id, 'operator.actions', 'owner.finish.' + run_id, 'text',
                              _json({'schemaVersion': 1, 'operation': 'finish'}), expectedBinding=binding,
                              expectedChannel=metadata['channelIdentity'])
    except sqlite3.Error as error:
        raise InteractiveError('The admitted operator command database could not accept the request') from error
    command = response['command']
    status = 'queued'
    if command['state'] == 'completed':
        status = 'owner-acknowledged' if command['result'] == {'outcome': 'owner-finished'} else 'refused'
    elif command['state'] == 'uncertain':
        status = 'uncertain'
    return {'runId': run_id, 'sessionId': session_id, 'commandId': command['id'], 'status': status,
            'duplicate': response['duplicate']}


def finish_main(args):
    parser = argparse.ArgumentParser(prog='skyrim-autotest finish-interactive')
    parser.add_argument('--run-directory', type=Path, required=True)
    options = parser.parse_args(args)
    if os.name != 'nt':
        raise InteractiveError('Interactive owner commands require Windows')
    result = request_owner_finish(options.run_directory)
    print(json.dumps(result, indent=2))
    return 0 if result['status'] in ('queued', 'owner-acknowledged') else 2


def run(session, settings):
    """Use the caller's mutex/guardian/session; every request is single-attempt."""
    settings = validate(settings)
    if not session.state.get('gameplayBootstrap', {}).get('completed') or session.state.get('interactiveSession'):
        raise InteractiveError('Interactive hold requires completed common bootstrap and a fresh owned run')
    channel = load_config(settings['channelConfig'])
    bus = CommandBus(channel['database'], channel['claimTimeoutSeconds'])
    endpoint_metadata = None
    if settings.get('manageCommandEndpoint'):
        endpoint = getattr(session, 'command_endpoint', None)
        if endpoint is None or endpoint.config_path != settings['channelConfig']:
            raise InteractiveError('Managed command endpoint must be acquired by the native runner before launch')
        endpoint_metadata = endpoint.check()
        session.state['commandEndpoint'] = endpoint_metadata
        session.log('command-endpoint-ready', phase='interactive-ready', **endpoint_metadata)
    run_id = session.state['id']
    session_id, binding = _command_target(run_id)
    agent = settings.get('agentInput')
    if agent is not None:
        input_session = 'player-' + run_id
        allow_move = settings.get('seMoveHold', False)
        if allow_move:
            from .se_motion import policy

            configuration = session.state.get('configuration', {})
            if configuration.get('game_edition') != 'se':
                raise InteractiveError('seMoveHold requires an owned SE session')
            policy(configuration.get('se_motion'))
        allow_vr_move = 'vrMoveHold' in settings
        if allow_vr_move:
            from .vr_motion import require_file_backend

            require_file_backend(session.state)
        owner_actions = ()
        if 'ownerScene' in settings:
            from .owner_scene import require_route

            require_route(session.state)
            owner_actions = ('owner-handoff',)
            if 'capture' in settings['ownerScene']:
                owner_actions += ('capture-original-png',)
        bus.open_interactive_route(input_session, session_id, binding, agent, settings['maximumSeconds'],
                                   allow_se_move_hold=allow_move, allow_vr_move_hold=allow_vr_move,
                                   owner_actions=owner_actions)
    else:
        if any(item['sessionId'] == session_id for item in bus.status()['sessions']):
            raise InteractiveError('This machine-action session already exists; no reconnect or old-command replay is allowed')
        bus.create_session(session_id)
        bus.bind(session_id, binding)
    end = time.monotonic() + settings['maximumSeconds']
    metadata = {'sessionId': session_id, 'binding': binding, 'sourceId': settings['sourceId'],
        'channelConfig': settings['channelConfig'], 'channelIdentity': bus.identity(), 'maximumSeconds': settings['maximumSeconds'],
        'ready': True, 'liveQualified': False, 'timeoutPolicy': settings.get('timeoutPolicy', 'stop')}
    if agent is not None:
        actions = ['inspect-scene']
        if allow_move:
            actions.append('se-move-hold')
        if allow_vr_move:
            actions.append('vr-move-hold')
        metadata['agentInput'] = {**agent, 'sessionId': input_session, 'actions': actions + list(owner_actions)}
    metadata['channelConfigurationSha256'] = digest(channel)
    if endpoint_metadata is not None:
        metadata['commandEndpoint'] = endpoint_metadata
    session.state['interactiveSession'] = metadata
    session.phase('interactive-session', settings['maximumSeconds'] + 5)
    session.observe_game_exit('interactive-ready')
    session.log('interactive-ready', **metadata)
    from .owner_return import ReturnGesture
    gesture = ReturnGesture() if settings.get('ownerScene', {}).get('returnHotkey') else None
    command, keyboard_owned, completed_normally = None, False, False
    try:
        while True:
            if session.heartbeat_failed.is_set():
                raise InteractiveError('Executor heartbeat failed during interactive hold')
            if not native.alive(session.state.get('game')):
                session.observe_game_exit('interactive-game-unavailable')
                raise InteractiveError('Owned game exited or changed identity during interactive hold')
            if time.monotonic() >= end:
                raise InteractiveError('Interactive maximumSeconds expired; no automatic extension or relaunch')
            review_ids = metadata.get('uncertainCommandIds')
            delivery = bus.next(session_id, binding, **({'reviewOf': review_ids} if review_ids else {}))
            if delivery['blocked']:
                if settings.get('timeoutPolicy') == 'preserve-manual':
                    time.sleep(min(.1, max(0, end - time.monotonic())))
                    continue
                raise InteractiveError('Interactive delivery is active or uncertain; explicit review is required')
            command = delivery['command']
            if command is None:
                if gesture is not None:
                    gesture.poll(session, bus, metadata, end)
                time.sleep(min(.1, max(0, end - time.monotonic())))
                continue
            if gesture is not None:
                gesture.reset()
            provenance = None
            try:
                if command['sourceId'] != settings['sourceId'] or command['kind'] != 'text':
                    raise InteractiveError('Only explicit operator.actions machine text is accepted; raw ASR is never interpreted')
                request = _request(command['text'], settings, session)
                if agent is not None and request['operation'] != 'finish':
                    provenance, source_until = bus.routed_source(session_id, command['id'], command['claimId'], binding,
                                                                metadata['channelIdentity'])
                if (provenance and metadata.get('ownerReturn')
                        and request.get('args', {}).get('operation') == 'input.perform'):
                    from .owner_return import require_new_input
                    require_new_input(bus, metadata, provenance)
                if metadata.get('mutationsPaused'):
                    from .manual_timeout import read_only
                    if not read_only(request):
                        raise InteractiveError('Manual action outcome is uncertain: mutations paused; use native reads or explicit finish; no replay')
            except (ValueError, TypeError, KeyError) as rejected:
                _reject(bus, session, session_id, binding, command, rejected)
                command = None
                continue
            try:
                now = time.monotonic()
                deadline = min(end, now + request.get('timeoutSeconds', 1), now + command['claimUntil'] - time.time() - .25)
                if provenance is not None:
                    deadline = min(deadline, now + source_until - time.time() - .25)
                if deadline <= now:
                    raise InteractiveError('Action deadline/claim expired before delivery')
                motion = (request['args']['request']
                          if provenance is not None and request['tool'] == 'platform'
                          and request['args'].get('operation') == 'input.perform' else None)
                if motion is not None:
                    from . import se_motion, vr_motion

                    from .vr_control import input_window
                    if motion['domain'] == vr_motion.DOMAIN and not input_window(session, session.state['game']):
                        _reject(bus, session, session_id, binding, command, 'Enable background input for the virtual VR driver or focus the owned Skyrim VR window')
                        command = None
                        continue
                    reserve = vr_motion.STEP_OVERHEAD if motion['domain'] == vr_motion.DOMAIN else se_motion.STEP_OVERHEAD
                    if deadline < now + (motion['durationSeconds'] + reserve):
                        label = 'VR' if motion['domain'] == vr_motion.DOMAIN else 'SE'
                        _reject(bus, session, session_id, binding, command,
                                f'Active claim and session cannot contain the {label} movement hold and its reserve')
                        command = None
                        continue
                if _mutation(request, settings):
                    from .readiness_state import gameplay_ready
                    scene = session.tool('inspect', {'kind': 'scene'}, timeout=min(3, deadline - time.monotonic()), deadline=deadline)
                    menus = session.tool('menu', {'action': 'list', 'includeFlags': True}, timeout=min(3, deadline - time.monotonic()), deadline=deadline)
                    ready = gameplay_ready(scene, menus)
                    if request.get('tool') == 'input':
                        caps = session.tool('input', {'action': 'capabilities'}, timeout=min(3, deadline - time.monotonic()), deadline=deadline)
                        keyboard = caps.get('capabilities', {}).get('keyboard', {})
                        ready = ready and (caps.get('contract') == INPUT_CONTRACT and
                            keyboard.get('version') == 1 and keyboard.get('available') is True and keyboard.get('ready') is True and
                            keyboard.get('injection') == 'Skyrim.BSInputEventQueue' and keyboard.get('encoding') == 'DirectInputScanCode' and
                            {'down', 'up', 'status', 'releaseAll'} <= set(keyboard.get('actions', [])) and
                            request['args']['key'].lower() in {row.get('key') for row in keyboard.get('keys', []) if isinstance(row, dict)})
                    if not ready or _lease(request) > deadline - time.monotonic():
                        _reject(bus, session, session_id, binding, command, 'Fresh native gameplay/input readiness or remaining lease budget is unavailable')
                        command = None
                        continue
                bus.delivered(session_id, command['id'], command['claimId'], binding)
                session.log('interactive-action-delivered', commandId=command['id'], request=request)
                if request['operation'] == 'finish':
                    result = {'outcome': 'owner-finished'}
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or _lease(request) > remaining:
                        _reject(bus, session, session_id, binding, command, 'Remaining deadline cannot contain this action/lease; nothing executed')
                        command = None
                        continue
                    if not native.alive(session.state.get('game')):
                        raise InteractiveError('Owned game identity changed before action invocation')
                    if provenance is not None:
                        def verify_source():
                            current, expires = bus.routed_source(
                                session_id, command['id'], command['claimId'], binding, metadata['channelIdentity'])
                            if current != provenance:
                                raise InteractiveError('Action lost its frozen input source before dispatch')
                            return expires

                        if motion is not None:
                            deadline = min(deadline, time.monotonic() + verify_source() - time.time() - .25)
                        session.log('interactive-source-bound', actionId=command['id'], runId=run_id, source=provenance)
                        result = _perform_routed(session, command['id'], request, deadline, settings, verify_source)
                    elif request['operation'] == 'binding':
                        from .interactive_bindings import guarded_call
                        arguments = {key: request[key] for key in ('bindingId', 'args', 'self') if key in request}
                        result = guarded_call(session, arguments, deadline, settings['nativeBindings'])
                    elif request['operation'] == 'fixture-create':
                        from .fixture_actors import create
                        result = create(session, request['request'], deadline, settings['nativeBindings'])
                    elif request['tool'] == 'test-extension':
                        from .test_extension import agent_read
                        result = agent_read(session, request['args'], command['id'], deadline)
                    else:
                        keyboard_owned |= request['tool'] == 'input' and request['args'].get('action') == 'down'
                        if (request['tool'] == 'platform' and request['args'].get('operation') == 'object.perform' and
                                not request['args'].get('request',{}).get('domain')):
                            from .fixture_actors import guard
                            guard(session, request['args']['request']['actor'], deadline, settings['nativeBindings'])
                        if request['tool']=='platform': session.state['activeSemanticCommandId']=command['id']
                        try:
                            result = session.tool(request['tool'], request['args'], timeout=remaining, deadline=deadline)
                        finally:
                            session.state.pop('activeSemanticCommandId',None)
                    result = _completion_result(session, command['id'], result)
                    session.log('interactive-action-result', commandId=command['id'], result=result)
                    if time.monotonic() > deadline:
                        raise InteractiveError('Action returned after its deadline; outcome requires review and is never replayed')
                if provenance is None:
                    bus.complete(session_id, command['id'], command['claimId'], binding, result)
                else:
                    bus.complete(session_id, command['id'], command['claimId'], binding, result,
                                 observed_channel=metadata['channelIdentity'])
                    session.log('interactive-observation-completed', actionId=command['id'], runId=run_id,
                                source=provenance, result=result)
            except Exception as action_error:
                if settings.get('timeoutPolicy') != 'preserve-manual' and not session.state.get('ownerSceneHandoff'):
                    raise
                _manual_hold(session, bus, session_id, binding, metadata, command, request, action_error, end)
                command = None
                continue
            if request['operation'] == 'finish':
                finish = {'commandId': command['id'], 'sourceEventId': command['sourceEventId'], 'status': 'acknowledged'}
                command = None
                metadata.update(ready=False, reason='owner-finished', ownerFinish=finish)
                session.save()
                session.log('interactive-owner-finish-acknowledged', **finish)
                completed_normally = True
                return metadata
            command = None
    except Exception as error:
        if command is not None:
            try:
                bus.reconcile(session_id, command['id'], binding, 'uncertain', 'Interactive executor stopped; inspect run evidence before any reconciliation. No automatic replay.')
            except Exception:
                pass  # Never replace the original failure or retry an uncertain outcome.
        metadata.update(ready=False, reason=str(error))
        session.save()
        session.log('interactive-stopped', reason=str(error), commandId=command['id'] if command else None, replayed=False)
        raise InteractiveError('Interactive session ended: ' + str(error)) from error
    finally:
        if agent is not None:
            try:
                closed = bus.close_interactive_route(session_id, binding, metadata['channelIdentity'])
                session.log('interactive-route-closed', runId=run_id, **closed)
            except (OSError, sqlite3.Error, BusError) as error:
                session.log('interactive-route-close-unavailable', runId=run_id, error=str(error))
        if keyboard_owned:
            owner, cleanup_end = 'autotest-' + run_id, time.monotonic() + 3
            try:
                if not native.alive(session.state.get('game')):
                    raise InteractiveError('Owned identity unavailable for keyboard release; no foreign input touched')
                released = session.tool('input', {'device': 'keyboard', 'action': 'releaseAll', 'owner': owner}, timeout=2, deadline=cleanup_end)
                status = session.tool('input', {'device': 'keyboard', 'action': 'status'}, timeout=max(.01, cleanup_end - time.monotonic()), deadline=cleanup_end)
                if (released.get('contract') != INPUT_CONTRACT or released.get('device') != 'keyboard' or released.get('action') != 'releaseAll' or
                        released.get('owner') != owner or released.get('failed') != [] or released.get('pending') != [] or
                        status.get('contract') != INPUT_CONTRACT or status.get('device') != 'keyboard' or status.get('ready') is not True or not isinstance(status.get('held'), list) or
                        any(not isinstance(row, dict) or not isinstance(row.get('owner'), str) or row['owner'] == owner for row in status['held']) or time.monotonic() > cleanup_end):
                    raise InteractiveError('Owner keyboard release/readback remains unverified')
                metadata['keyboardRelease'] = {'verified': True, 'owner': owner}
            except Exception as release_error:
                metadata['keyboardRelease'] = {'verified': False, 'owner': owner, 'reason': str(release_error)}
                if completed_normally:
                    raise InteractiveError('Interactive owner keyboard cleanup failed: ' + str(release_error)) from release_error
            finally:
                session.save()
                session.log('interactive-keyboard-release', **metadata['keyboardRelease'])
