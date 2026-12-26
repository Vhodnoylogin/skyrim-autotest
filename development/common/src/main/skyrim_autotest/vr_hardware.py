"""Read-only SteamVR driver admission for an opt-in owned Skyrim VR start."""
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import time

from .storage import sha as _digest
from . import mapped_images, vr_startup

MODE = 'installed-steamvr-driver-v1'
NULL = 'driver_null.dll'


def policy(value):
    if (type(value) is not dict or value.keys() != {'driver', 'driverSha256', 'openvrApiSha256', 'runtimeApiSha256'}
            or not isinstance(value['driver'], str)
            or not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', value['driver'])
            or value['driver'] == 'null'
            or any(not isinstance(value[key], str) or not re.fullmatch(r'[0-9a-f]{64}', value[key])
                   for key in ('driverSha256', 'openvrApiSha256', 'runtimeApiSha256'))):
        raise ValueError('vr_hardware requires an installed non-null driver name and exact driver/OpenVR API SHA-256')
    return dict(value)


def _checked_file(path, expected):
    if path.resolve() != path or not path.is_file() or _digest(path) != expected:
        raise ValueError('Hardware SteamVR file differs from its exact installed pin: ' + str(path))
    return {'path': str(path), 'sha256': expected}


def _routing(path, driver):
    if path.resolve() != path:
        raise ValueError('SteamVR routing settings must be at the registered configuration path')
    with path.open('rb') as stream:
        raw = stream.read(1024 * 1024 + 1)
        stream.seek(0)
        if len(raw) > 1024 * 1024 or stream.read(len(raw) + 1) != raw:
            raise ValueError('SteamVR routing settings changed or exceeded the read bound')
    value = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(value, dict):
        raise ValueError('SteamVR routing settings must be an object')
    steam, null = value.get('steamvr', {}), value.get('driver_null', {})
    if not isinstance(steam, dict) or not isinstance(null, dict):
        raise ValueError('SteamVR routing setting groups must be objects')
    forced = steam.get('forcedDriver', '')
    null_enabled = null.get('enable', False)
    if forced not in ('', driver) or null_enabled is not False:
        raise ValueError('SteamVR settings enable null or force a different driver')
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'forcedDriver': forced, 'nullEnabled': False}


def _installation(configuration, openvr_paths, provider):
    if not isinstance(provider, str) or not re.fullmatch(r'[a-z][a-z0-9_]{0,31}', provider) or provider == 'null':
        raise ValueError('Select a non-null installed SteamVR driver name')
    registration = Path(openvr_paths).resolve()
    paths, runtime = vr_startup.registered_runtime(registration)
    runtime = runtime.resolve()
    settings = Path(paths['config'][0]).resolve() / 'steamvr.vrsettings'
    files = {'driver': runtime / 'drivers' / provider / 'bin/win64' / f'driver_{provider}.dll',
             'openvrApi': Path(configuration['game']).resolve() / 'openvr_api.dll',
             'runtimeApi': runtime / 'bin/win64/openvr_api.dll'}
    route = {'mode': MODE, 'registration': str(registration), 'runtime': str(runtime),
             'settings': str(settings), 'routing': _routing(settings, provider)}
    return route, files


def installed_policy(configuration, provider):
    """Snapshot the user-selected installed driver without changing SteamVR settings."""
    _, files = _installation(configuration, configuration['openvr_paths'], provider)
    if any(path.resolve() != path or not path.is_file() for path in files.values()):
        raise ValueError('The selected SteamVR driver and both OpenVR APIs must be installed locally')
    return policy({'driver': provider, **{key + 'Sha256': _digest(path) for key, path in files.items()}})


def configured_route(configuration, openvr_paths):
    """Verify absolute installed bytes and use the existing runtime registration."""
    pins = policy(configuration['vr_hardware'])
    route, files = _installation(configuration, openvr_paths, pins['driver'])
    return {**route, **{key: _checked_file(path, pins[key + 'Sha256']) for key, path in files.items()}}


def recheck_route(state, *, before_setup=False):
    before = state['preflight']['vrHardware']
    fresh = configured_route(state['configuration'], before['registration'])
    # SteamVR can write unrelated settings while starting. Recheck routing and
    # record actual bytes without requiring equality for unrelated settings.
    if before_setup:
        expected = before
    else:
        expected = {**before, 'routing': {**before['routing'], 'sha256': fresh['routing']['sha256']}}
    if fresh != expected:
        raise vr_startup.Refused('Installed hardware SteamVR route changed after preflight')
    return fresh


def _image(identity, dll, deadline, *, absent=()):
    name = PureWindowsPath(dll['path']).name.casefold()
    return mapped_images.observe(identity, {name: dll['sha256']}, deadline,
                                 loader_paths={name: dll['path']}, absent_modules=absent)['images'][name]


class Admission(vr_startup.Admission):
    scope = 'Hardware'
    pending_context = 'Installed SteamVR driver'

    def _arm(self, info):
        self.driver_image = None

    def sample(self):
        self.remaining()
        live, pending = self._inventory()
        self.pending_observation = None
        if pending or any(name not in live for name in vr_startup.PRODUCERS) or vr_startup.ROOM in live:
            if self.identities is not None:
                raise vr_startup.Refused('Owned hardware SteamVR startup conditions changed before dispatch')
            self.pending_observation = {'state': 'room-setup-active' if vr_startup.ROOM in live else
                                        'owned-producers-pending'}
            return None
        identities = {name: live[name] for name in vr_startup.PRODUCERS}
        if self.identities is not None and identities != self.identities:
            raise vr_startup.Refused('Owned hardware SteamVR producers changed before dispatch')
        route = recheck_route(self.session.state)
        server = identities['vrserver.exe']
        # A first missing DLL is a normal startup transition. Unknown module
        # inventory is never equivalent to a pending or absent null module.
        name = PureWindowsPath(route['driver']['path']).name.casefold()
        listed = {PureWindowsPath(path).name.casefold() for path in self.native.modules(server)}
        if NULL in listed:
            raise vr_startup.Refused('A null driver is loaded in the owned SteamVR process')
        if name not in listed:
            if self.identities is not None:
                raise vr_startup.Refused('Pinned installed SteamVR driver unloaded before dispatch')
            self.pending_observation = {'state': 'pinned-driver-pending'}
            return None
        image = _image(server, route['driver'], time.monotonic() + min(5, self.remaining()), absent=(NULL,))
        if (self.driver_image is not None and image != self.driver_image
                or any(self.native.identity(item['pid']) != item for item in identities.values())):
            raise vr_startup.Refused('Owned SteamVR identity or driver mapping changed during admission')
        scene = idle_scene(self.session, self.native, server, route['runtimeApi'], min(5, self.remaining()))
        if not scene['headsetConnected'] or scene['calibrationState'] != 1:
            if self.identities is not None:
                raise vr_startup.Refused('SteamVR headset or its calibration became unavailable before dispatch')
            self.pending_observation = {'state': 'headset-or-calibration-pending'}
            return None
        self.remaining()
        from .semantic_companion import canonical_hash as digest
        proof = {'mode': MODE, 'identities': identities, 'routing': route['routing'],
                 'driver': image, 'scene': scene, 'nullAbsent': True, 'roomSetupObserved': False}
        self.driver_image = image
        self.identities = identities
        return {**proof, 'recordSha256': digest(proof)}

    def confirm_game(self, game, deadline):
        """Bind the retained hardware driver route to this game's actual OpenVR API."""
        route = recheck_route(self.session.state)
        server = self.identities['vrserver.exe']
        if (any(self.native.identity(item['pid']) != item for item in self.identities.values())
                or _image(server, route['driver'], deadline, absent=(NULL,)) != self.driver_image):
            raise vr_startup.Refused('Installed SteamVR driver or owned producer changed after launch')
        game_image = _image(game, route['openvrApi'], deadline)
        found = None
        while time.monotonic() < deadline:
            found = read_scene(self.native, server, route['runtimeApi'], min(5, deadline - time.monotonic()))
            if found['scenePid'] == game['pid']:
                break
            if found['scenePid'] != 0:
                raise vr_startup.Refused('A foreign application took the SteamVR scene during game startup')
            time.sleep(min(.1, max(0, deadline - time.monotonic())))
        else:
            raise vr_startup.Refused('The owned Skyrim VR process did not become the observed OpenVR scene')
        if (self.native.identity(game['pid']) != game
                or any(self.native.identity(item['pid']) != item for item in self.identities.values())):
            raise vr_startup.Refused('Owned game or SteamVR producer changed during the OpenVR observation')
        if time.monotonic() >= deadline:
            raise vr_startup.Refused('Owned game OpenVR observation ended after its deadline')
        evidence = {'mode': MODE, 'game': game, 'vrserver': server, 'gameOpenVR': game_image, 'scene': found,
                    'dispatchProofSha256': self.session.state['vrSkseDispatch']['dispatchHardwareProofSha256'],
                    'deviceInput': 'not-observed'}
        self.session.state['vrHardwareGameOpenVR'] = evidence
        self.session.save()
        self.session.log('vr-hardware-game-openvr-admitted', evidence=evidence)


def read_scene(native, server, runtime_api, timeout):
    from .raw_openvr import scene_inventory

    if native.identity(server['pid']) != server:
        raise vr_startup.Refused('Owned SteamVR server unavailable at scene admission')
    _checked_file(Path(runtime_api['path']), runtime_api['sha256'])
    scene = scene_inventory(runtime_api['path'], timeout)
    if native.identity(server['pid']) != server:
        raise vr_startup.Refused('Owned SteamVR server changed during scene observation')
    _checked_file(Path(runtime_api['path']), runtime_api['sha256'])
    return scene


def require_owner_scene(state):
    """Admit a running hardware scene without a synthetic tracked-set lease."""
    if ((state.get('driverBackend'), state.get('inputBackend')) != ('hardware', 'devbench')
            or 'vr_hardware' not in state.get('configuration', {})
            or any(key in state for key in ('hardwareFrame', 'hardwareOwner', 'hardwareHoldUntil',
                                            'hardwareHoldUntilTickMs'))
            or not review(state)['gameOpenVRProofRecorded']):
        raise ValueError('Owner control requires the admitted installed SteamVR scene without virtual input')
    return state['vrHardwareGameOpenVR']


def observe_owner_scene(backend, world):
    """Read the current physical route for the original game without sending input."""
    from . import native
    from .platform_client import owned_world

    state = backend.s.state
    admitted = require_owner_scene(state)
    proof = state['vrSkseDispatch']['dispatchHardwareProof']
    server = admitted['vrserver']
    route = recheck_route(state)
    driver = _image(server, route['driver'], backend.end, absent=(NULL,))
    if driver != proof['driver']:
        raise ValueError('SteamVR driver mapping changed after hardware admission')
    scene = read_scene(native, server, route['runtimeApi'], min(5, backend.remaining()))
    if (scene['scenePid'] != world['game']['pid'] or scene['headsetConnected'] is not True
            or scene['calibrationState'] != 1):
        raise ValueError('Owner control lost the active Skyrim SteamVR scene or calibrated headset')
    game_api = _image(world['game'], route['openvrApi'], backend.end)
    if (game_api != admitted['gameOpenVR'] or owned_world(backend) != world
            or native.identity(server['pid']) != server
            or require_owner_scene(state) != admitted):
        raise ValueError('Owner control lost the exact game, SteamVR process or OpenVR mapping')
    backend.remaining()
    return {'mode': MODE, 'scene': scene, 'vrserver': server, 'driver': driver, 'gameOpenVR': game_api,
            'dispatchProofSha256': admitted['dispatchProofSha256'], 'deviceInput': 'not-observed'}


def idle_scene(session, native, server, runtime_api, timeout):
    scene = read_scene(native, server, runtime_api, timeout)
    if scene['scenePid'] != 0:
        session.log('vr-hardware-foreign-scene-observed', scenePid=scene['scenePid'], server=server)
        raise vr_startup.Refused('SteamVR has an active scene; preserving the runtime')
    return scene


def guard_close(session, native, target=None, *, timeout=5):
    """A currently running server may have acquired a scene after our game quit."""
    from . import vr_process_custody

    rows = vr_process_custody.inventory(native.processes())
    if not rows:
        raise vr_startup.Refused('SteamVR close requires a complete process inventory')
    server_rows = [row for row in rows.values() if row['name'].casefold() == 'vrserver.exe']
    owned = [row['identity'] for row in vr_process_custody.active_owned(session) if row['role'] == 'vr']
    servers = [item for item in owned if Path(item['path']).name.casefold() == 'vrserver.exe']
    if not server_rows:
        if any(native.identity(item['pid']) == item for item in servers):
            raise vr_startup.Refused('Owned SteamVR scene server is missing from the process inventory')
        return
    if len(servers) != 1 or len(server_rows) != 1 or servers[0]['pid'] != server_rows[0]['pid']:
        raise vr_startup.Refused('SteamVR close requires one exact owned scene server')
    runtime_api = session.state['preflight']['vrHardware']['runtimeApi']
    scene = read_scene(native, servers[0], runtime_api, timeout)
    room_close = (target is not None and target in owned and scene['scenePid'] == target['pid']
                  and Path(target['path']).name.casefold() == vr_startup.ROOM
                  and native.identity(target['pid']) == target)
    if scene['scenePid'] != 0 and not room_close:
        session.log('vr-hardware-foreign-scene-observed', scenePid=scene['scenePid'], server=servers[0])
        raise vr_startup.Refused('SteamVR has an active scene; preserving the runtime')


class CloseGuard:
    """Keep the pinned custody protocol; fence its exact close transport."""
    def __init__(self, session, native):
        self.session = session
        self.native = native

    def __getattr__(self, name):
        return getattr(self.native, name)

    def close(self, target):
        custody = self.session.state['vrProcessCustody']
        deadline = custody['shutdownDeadline']

        def remaining():
            left = min(deadline['monotonic'] - time.monotonic(), deadline['wall'] - time.time())
            if left <= 0:
                raise vr_startup.Refused('SteamVR close deadline expired before scene guard')
            return left

        try:
            guard_close(self.session, self.native, target, timeout=min(5, remaining()))
            remaining()
            if self.native.identity(target['pid']) != target:
                raise vr_startup.Refused('SteamVR close target changed during scene guard')
        except (OSError, ValueError, RuntimeError) as error:
            # This adapter has not invoked close. Retain the original intent and
            # the definite refusal separately so a later guarded recovery can try.
            intents = custody['shutdownIntents']
            if intents and intents[-1]['identity'] == target and intents[-1]['outcome'] == 'unknown':
                record = {**intents[-1], 'outcome': 'not-sent', 'reason': str(error)}
                custody.setdefault('hardwareCloseRefusals', []).append(record)
                intents.pop()
                self.session.save()
                self.session.log('vr-hardware-close-not-sent', **record)
            raise
        return self.native.close(target)


def require_proof(state, proof):
    from .semantic_companion import canonical_hash as digest
    from .vr_process_custody import IMAGES, identity, normalized
    from .semantic_companion import json_equal

    route = state.get('preflight', {}).get('vrHardware', {})
    if (type(proof) is not dict or proof.keys() != {'mode', 'identities', 'routing', 'driver', 'scene',
            'nullAbsent', 'roomSetupObserved', 'recordSha256'} or proof['mode'] != MODE
            or proof['nullAbsent'] is not True or proof['roomSetupObserved'] is not False
            or not json_equal(proof['scene'], {'scenePid': 0, 'headsetConnected': True, 'calibrationState': 1})
            or type(proof['identities']) is not dict or proof['identities'].keys() != set(vr_startup.PRODUCERS)
            or proof['recordSha256'] != digest({key: item for key, item in proof.items() if key != 'recordSha256'})):
        raise vr_startup.Refused('Installed hardware startup lacks the exact dispatch observation')
    if route.get('mode') != MODE or type(proof['routing']) is not dict:
        raise vr_startup.Refused('Installed hardware startup lost its preflight route')
    expected_routing = {**route['routing'], 'sha256': proof['routing'].get('sha256')}
    if (proof['routing'] != expected_routing or not isinstance(expected_routing['sha256'], str)
            or not re.fullmatch(r'[0-9a-f]{64}', expected_routing['sha256'])):
        raise vr_startup.Refused('Installed hardware startup routing does not match preflight')
    for name, row in proof['identities'].items():
        if normalized(identity(row)['path']) != normalized(Path(route['runtime']) / IMAGES[name][0]):
            raise vr_startup.Refused('Installed hardware startup producer differs from its pinned runtime')
    pin = route['driver']
    driver_name = PureWindowsPath(pin['path']).name.casefold()
    mapped_images.require_image(driver_name, pin['sha256'], proof['driver'])
    if normalized(proof['driver']['path']) != normalized(pin['path']):
        raise vr_startup.Refused('Installed hardware startup loaded the driver from another path')
    return proof


def review(state):
    dispatch = state.get('vrSkseDispatch') or {}
    proof = dispatch.get('dispatchHardwareProof')
    observed = state.get('vrHardwareGameOpenVR')
    driver_recorded = False
    game_recorded = False
    try:
        proof = require_proof(state, proof)
        driver_recorded = dispatch['dispatchHardwareProofSha256'] == proof['recordSha256']
        game = state['game']
        pin = state['preflight']['vrHardware']['openvrApi']
        if (driver_recorded and observed['mode'] == MODE and observed['game'] == game
                and observed['scene']['scenePid'] == game['pid']
                and observed['dispatchProofSha256'] == proof['recordSha256']
                and observed['vrserver'] == proof['identities']['vrserver.exe']):
            image = observed['gameOpenVR']
            mapped_images.require_image('openvr_api.dll', pin['sha256'], image)
            game_recorded = Path(image['path']).resolve() == Path(pin['path']).resolve()
    except (KeyError, OSError, TypeError, ValueError, RuntimeError):
        pass
    pickup = state.get('vrHardwarePickup') or {}
    interval = (pickup.get('scope') or {}).get('world') or {}
    pickup_recorded = (game_recorded and pickup.get('status') == 'observed'
                       and interval.get('runId') == state.get('id') and interval.get('game') == state.get('game'))
    return {'mode': MODE, 'driverProofRecorded': driver_recorded, 'gameOpenVRProofRecorded': game_recorded,
            'physicalControlEvidence': 'owner-pickup-recorded' if pickup_recorded else 'not-observed'}
