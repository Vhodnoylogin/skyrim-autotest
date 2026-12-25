"""Bound startup and one-shot dispatch for the owned SteamVR runtime."""
import copy
import json
import math
from pathlib import Path
import time

from .session_guard import Blocked
from . import vr_process_custody as custody
from .vr_startup_evidence import LogTail, Refused, room_proof


PRODUCERS = ('vrmonitor.exe', 'vrserver.exe', 'vrcompositor.exe')
ROOM = 'steamvr_room_setup.exe'
GAMES = {'skyrimvr.exe', 'sksevr_loader.exe', 'skyrimse.exe', 'skse64_loader.exe'}


def registered_runtime(path):
    """Read and validate the local OpenVR registration used by startup."""
    paths = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(paths, dict) or any(
            not isinstance(paths.get(key), list) or not paths[key]
            or not isinstance(paths[key][0], str) or not Path(paths[key][0]).is_absolute()
            for key in ('runtime', 'config')):
        raise Blocked('OpenVR registration requires absolute runtime and configuration directories',
                      admission_code='steamvr')
    if paths.get('external_drivers'):
        raise Blocked('External SteamVR drivers require an explicit isolated test configuration',
                      admission_code='steamvr')
    return paths, Path(paths['runtime'][0])


def _startup_logs(openvr_paths):
    candidates = openvr_paths.get('log')
    if (not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], str)
            or not Path(candidates[0]).is_absolute()):
        raise Refused('OpenVR log directory unavailable for SteamVR startup admission')
    directory = Path(candidates[0]).resolve()
    if not directory.is_dir():
        raise Refused('OpenVR log directory does not exist for SteamVR startup admission')
    return {'monitorLog': str(directory / 'vrmonitor.txt'), 'serverLog': str(directory / 'vrserver.txt')}


def prepare_process_custody(openvr_registration, *, exact=False):
    """Check the registered runtime and print the requested startup policy."""
    try:
        paths, runtime = registered_runtime(openvr_registration)
        _startup_logs(paths)
        policy = {'mode': custody.CURRENT_MODE}
        snapshot = custody.preflight(policy, runtime)
        if not exact:
            return policy
        return {
            'mode': custody.MODE,
            'moduleSha256': snapshot['moduleSha256'],
            'runtime': snapshot['runtime'],
            'images': snapshot['imageSha256'],
        }
    except (OSError, ValueError, Refused) as error:
        raise Blocked('SteamVR preparation: ' + str(error), admission_code='steamvr') from error


def preflight(policy, runtime, openvr_paths):
    return custody.preflight(policy, runtime), _startup_logs(openvr_paths)


def require_configuration(configuration, preflight_info=None):
    if not configuration.get('vr_process_custody'):
        raise Blocked('VR launch requires SteamVR process custody. Use prepare-vr to generate vr_process_custody.',
                      admission_code='missing_steamvr_custody')
    if preflight_info is not None and not preflight_info.get('vrStartup'):
        raise Blocked('VR launch requires Room Setup startup evidence from preflight', admission_code='steamvr')


class Admission:
    scope = 'Room'
    pending_context = 'SteamVR Room Setup'

    def __init__(self, session, native, clock=time):
        info = session.state['preflight']
        self.session, self.native, self.clock = session, native, clock
        self.runtime = Path(info['runtime'])
        self.wall_deadline = session.state['deadline']
        self.armed = clock.time()
        self.deadline = clock.monotonic() + (self.wall_deadline - self.armed)
        self.remaining()
        self.identities = None
        self.pending_observation = None
        self._arm(info)

    def _arm(self, info):
        self.monitor = LogTail(info['vrStartup']['monitorLog'])
        self.server = LogTail(info['vrStartup']['serverLog'])

    def remaining(self):
        left = min(self.deadline - self.clock.monotonic(), self.wall_deadline - self.clock.time())
        if not math.isfinite(left) or left <= 0:
            raise Refused('SteamVR startup deadline expired before registered SKSE dispatch')
        return left

    def _inventory(self):
        try:
            rows = custody.discover(self.session, self.native, self.clock)
        except custody.Refused as error:
            raise Refused(str(error)) from error
        if not isinstance(rows, list) or not rows:
            raise Refused('Complete SteamVR process inventory unavailable')
        by_pid = {row['pid']: row for row in rows}
        if len(by_pid) != len(rows):
            raise Refused('Ambiguous SteamVR process inventory')
        owned = [row['identity'] for row in custody.active_owned(self.session) if row['role'] == 'vr']
        owned_by_pid = {item['pid']: item for item in owned}
        if len(owned_by_pid) != len(owned):
            raise Refused('Ambiguous owned SteamVR process identities')
        live, pending = {}, []
        for row in rows:
            name, pid = row['name'].casefold(), row['pid']
            if name in GAMES:
                raise Refused('A Skyrim process or SKSE loader already exists before dispatch')
            if name not in custody.IMAGES:
                continue
            known = owned_by_pid.get(pid)
            current = self.native.identity(pid)
            if current is None and known and Path(known['path']).name.casefold() == name:
                pending.append(pid)  # A certified PID is only grounds to reobserve; never to pass.
                continue
            if current is None or current != known:
                raise Refused('Foreign or unverified SteamVR process before dispatch: ' + name)
            if name in (*PRODUCERS, ROOM) and name in live:
                raise Refused('Multiple live exact SteamVR processes for ' + name)
            live[name] = current
        return live, pending

    def sample(self):
        self.remaining()
        live, pending = self._inventory()
        proof = room_proof(self.monitor.read(), self.server.read(), self.armed, self.clock.time())
        self.remaining()
        self.pending_observation = None
        if pending:
            self.pending_observation = {'state': 'owned-identity-pending', 'pids': pending}
            return None
        if proof is None:
            self.pending_observation = {'state': 'room-dispatch-not-observed'}
            return None
        if any(name not in live for name in (*PRODUCERS, ROOM)):
            self.pending_observation = {'state': 'owned-room-or-producer-pending'}
            return None
        expected = self.runtime / 'tools/steamvr_room_setup/win64' / ROOM
        room = live[ROOM]
        room_born = room['birth'] / 10_000_000 - 11_644_473_600
        if (room['pid'] != proof['roomPid'] or live['vrmonitor.exe']['pid'] != proof['vrmonitorPid']
                or custody.normalized(proof['roomPath']) != custody.normalized(expected)
                or custody.normalized(room['path']) != custody.normalized(expected)
                or not self.armed <= room_born <= proof['connectedAt'] + 1):
            raise Refused('Room Setup log proof differs from the current verified process')
        identities = {name: live[name] for name in (*PRODUCERS, ROOM)}
        if self.identities is not None and self.identities != identities:
            raise Refused('Owned Room Setup or producer changed identity before registered SKSE dispatch')
        self.identities = copy.deepcopy(identities)
        if any(self.native.identity(item['pid']) != item for item in identities.values()):
            raise Refused('SteamVR identity changed during final Room Setup observation')
        self.remaining()
        if proof.get('pendingDisconnect'):
            self.pending_observation = {'state': 'room-reconnect-pending', 'roomPid': room['pid']}
            return None
        # Room Setup may briefly drop its first connection while loading.
        # Settle before reserving the launch, never inside the final send fence.
        if 'vrStartupAdmission' not in self.session.state and self.clock.time() - proof['connectedAt'] < .5:
            self.pending_observation = {'state': 'room-settling', 'roomPid': room['pid']}
            return None
        return {**proof, 'identities': identities}

    def wait(self):
        last_state = None
        try:
            while True:
                proof = self.sample()
                if proof is not None:
                    return proof
                if self.pending_observation != last_state:
                    last_state = self.pending_observation
                    self.session.log('vr-' + self.scope.lower() + '-startup-pending', observation=last_state)
                self.clock.sleep(min(.1, self.remaining()))
        except Refused as error:
            # Process discovery can exhaust the same deadline before remaining().
            if (last_state and last_state.get('state') == 'room-reconnect-pending'
                    and (self.clock.monotonic() >= self.deadline or self.clock.time() >= self.wall_deadline)):
                raise Refused(f"Last SteamVR observation before deadline: Room Setup PID "
                              f"{last_state['roomPid']} disconnected, reconnect not observed. {error}") from error
            raise

    def ready(self):
        proof = self.wait()
        self.session.state['vrStartupAdmission'] = {'proof': proof, 'armedAt': self.armed,
                                                     'originalDeadline': self.wall_deadline}
        self.session.save()
        self.session.log('vr-' + self.scope.lower() + '-startup-admitted', proof=proof, gameplayReady=False)

    def confirm_dispatch_room(self):
        return self.confirm_dispatch()

    def confirm_dispatch(self):
        proof = self.sample()
        if proof is None:
            raise Refused(self.pending_context + ' became unavailable before registered SKSE dispatch')
        return proof

    def dispatch(self, send, game_directory, *, correlation=None, verify_payload=None):
        from . import launch_receipts, launch_vfs

        state = self.session.state
        if 'vrSkseDispatch' in state or 'game' in state['launchIntents']:
            raise Refused('Registered Skyrim VR SKSE launch previously reserved; never replay')
        proof = self.wait()
        if verify_payload is not None:
            verify_payload()
        at = self.clock.time()
        hardware = state.get('driverBackend') == 'hardware'
        scope = 'Hardware' if hardware else 'Room'
        intent = {'at': at, 'outcome': 'unknown', scope.lower() + 'ProofSha256': proof['recordSha256']}
        if correlation is not None:
            intent['correlation'] = correlation
            intent['prelaunchTargetRequired'] = True
            if launch_vfs.required(state.get('configuration', {})):
                intent['prelaunchVfsRequired'] = True
        state['vrSkseDispatch'] = intent
        state['launchIntents']['game'] = {'at': at, 'directory': str(game_directory)}
        self.session.save()
        try:
            proof = self.wait()
            launch_receipts.record_vr_proof(intent, scope, copy.deepcopy(proof), self.clock.time())
            self.session.save()
            timeout = min(30, self.remaining())
        except (OSError, RuntimeError, ValueError) as error:
            intent.update(outcome='not-sent', reason=str(error))
            self.session.save()
            raise
        try:
            response = send(timeout)
        except launch_receipts.DispatchNotSent as error:
            intent.update(outcome='not-sent', reason=str(error), predispatchRefusal='steamvr-hardware' if hardware else 'steamvr-room')
            self.session.save()
            raise Refused(str(error)) from error
        # Ambiguous transport errors leave the durable intent unknown.
        if correlation is not None:
            response, outcome = response
        else:
            outcome = 'response-observed'
        intent['outcome'] = outcome
        self.session.save()
        return response
