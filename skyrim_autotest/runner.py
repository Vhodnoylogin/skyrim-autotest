"""Skyrim VR session runner: preflight, reversible setup, launch, proof and recovery.

Tags: РёРЅСЃС‚СЂСѓРјРµРЅС‚С‹, mo2, devbench

python runner.py preflight --profile SkyrimVR-Core
python runner.py run --profile SkyrimVR-Core --scenario scenarios/startup.json
python runner.py recover
python runner.py status

Dependencies, backups, tokens and evidence stay in the configured external runtime directory, outside Git.
The guardian is an independent process; recover handles abandoned sessions after reboot.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import copy
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import urllib.error
import uuid
import zipfile

from .config import P, configure as configure_paths
from . import native

DRIVER_URL = 'https://raw.githubusercontent.com/DubiousDuo/VR-Emulator-Driver---SkyrimVR-Devkit/dedb8ab33fc46b25ecee191f882951c064422505/null%20driver.zip'
DRIVER_ZIP_HASH = '4a4015b710e0b764f4d61ad642e3e3dbba59e5100749e43e7853e1f4e6fe41bd'
DRIVER_DLL_HASH = '798a148e3579bb790070d1800b0c753d814acdf46c010984f6c81969fd71b939'
DRIVER_ARCHIVE_LIMIT = 64 * 1024 * 1024
VR_NAMES = {'vrserver.exe', 'vrmonitor.exe', 'vrcompositor.exe', 'vrstartup.exe',
            'vrdashboard.exe', 'vrwebhelper.exe', 'vrprismhost.exe'}
VR_ACTIVE_NAMES = VR_NAMES | {'steamvr_room_setup.exe'}
GAME_NAMES = {'skyrimvr.exe', 'sksevr_loader.exe', 'skyrimse.exe', 'skse64_loader.exe'}
OCU = {'OpenComposite Unleashed for Skyrim VR', 'OpenComposite Unleashed for Skyrim VR - No Grip Ready Weapon'}
ROOT = P.runtime
RUNS = ROOT / 'runs'

def configure(value):
    global ROOT, RUNS
    configure_paths(value)
    ROOT = P.runtime
    RUNS = ROOT / 'runs'


class Blocked(RuntimeError):
    def __init__(self, message, *, admission_code=None):
        super().__init__(message)
        self.admission_code = admission_code


_devbench_fence = ContextVar('devbench_fence', default=None)
_interactive_action = ContextVar('interactive_action', default=None)
_progress_to_stderr = ContextVar('progress_to_stderr', default=False)


def print_progress(message):
    print(message, file=sys.stderr if _progress_to_stderr.get() else sys.stdout, flush=True)


@contextmanager
def trace_interactive_action(session, action_id):
    token = _interactive_action.set((session, action_id))
    try:
        yield
    finally:
        _interactive_action.reset(token)


def devbench_endpoint(session):
    """Return the request port and whether the current operation froze that endpoint."""
    state = session.state
    port = state.get('port')
    fence = _devbench_fence.get()
    scoped = fence is not None and fence[0] is session
    if scoped and (type(port) is not int or
                   (state.get('game'), state.get('ownedWorldGeneration'), port) != fence[1]):
        raise Blocked('DevBench endpoint or owned world changed during an extension operation')
    return port, scoped


@contextmanager
def fence_devbench(session):
    """Keep a compound operation on one owned game, world and listener port."""
    port, scoped = devbench_endpoint(session)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('Test extension requires a valid owned DevBench port')
    if scoped:
        yield port
        return
    state = session.state
    owner = copy.deepcopy(state.get('game')), state.get('ownedWorldGeneration'), port
    token = _devbench_fence.set((session, owner))
    try:
        yield port
    finally:
        _devbench_fence.reset(token)


class HTTPResponseError(RuntimeError):
    """Retain status/route/body without inferring the server's failure cause."""
    def __init__(self, status, route, body, diagnostics=None):
        self.status, self.route, self.body = status, route, body
        self.client_request_id = None
        self.diagnostics = diagnostics or {}
        detail = ' ' + json.dumps(self.diagnostics) if self.diagnostics else ''
        super().__init__(f'HTTP {status} {route}: {body}' + detail)


class ToolError(RuntimeError):
    """A structured error returned by an identity-checked owned tool endpoint."""
    def __init__(self, tool, args, result, *, client_request_id=None):
        self.tool = tool
        self.args_value = copy.deepcopy(args)
        self.result = copy.deepcopy(result)
        self.client_request_id = client_request_id
        super().__init__(f'{tool}: {result}')


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temp.open('w', encoding='utf-8') as f:
        json.dump(value, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(20):
        try:
            os.replace(temp, path)
            break
        except PermissionError:
            # Windows can briefly deny replacement while the guardian reads it.
            if attempt == 19:
                raise
            time.sleep(.05)


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def verified_driver_build(runtime=None):
    """Validate the external adapter before any setup mutation can occur."""
    build = (ROOT if runtime is None else Path(runtime)) / 'dependencies/driver-build'
    manifest = read_json(build / 'manifest.json')
    here = Path(__file__).resolve().parent
    if (not isinstance(manifest, dict) or
            sha(build / 'driver_null.dll') != manifest.get('dllSha256') or
            sha(here / 'autotest_protocol.h') != manifest.get('ownProtocolSha256') or
            sha(here / 'build_driver.py') != manifest.get('buildScriptSha256') or
            sha(here / 'driver_sources.json') != manifest.get('sourceCatalogueSha256')):
        raise Blocked('External driver adapter is stale; run build-driver')
    if manifest.get('protocolVersion') != 2 or sha(here / 'driver_protocol_v2.h') != manifest.get('protocolV2Sha256'):
        raise Blocked('External driver adapter protocol mismatch; run build-driver')
    return manifest


def stock_driver_archive(runtime=None, *, download=False):
    """Read the exact upstream VR driver resources, with optional cache fill."""
    path = (ROOT if runtime is None else Path(runtime)) / 'dependencies/driver-dedb8ab.zip'
    acquire = download and not path.exists()
    if acquire:
        with urllib.request.urlopen(DRIVER_URL, timeout=30) as stream:
            raw = stream.read(DRIVER_ARCHIVE_LIMIT + 1)
    else:
        try:
            with path.open('rb') as stream:
                raw = stream.read(DRIVER_ARCHIVE_LIMIT + 1)
        except FileNotFoundError as error:
            raise Blocked('Pinned stock VR driver archive is not prepared: ' + str(path)) from error
    if len(raw) > DRIVER_ARCHIVE_LIMIT or hashlib.sha256(raw).hexdigest() != DRIVER_ZIP_HASH:
        raise Blocked('Pinned driver archive hash mismatch or archive exceeds its size bound: ' + str(path))
    if acquire:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            temporary.write_bytes(raw)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return raw


def request(port, route, body=None, token=None, timeout=12):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['X-Token'] = token
    req = urllib.request.Request(f'http://127.0.0.1:{int(port)}/{route.lstrip("/")}',
        data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', errors='replace')
        diagnostics = {key: str(e.headers.get(key))[:2048]
                       for key in ('EXCEPTION_WHAT', 'Content-Type', 'X-Request-ID')
                       if e.headers and e.headers.get(key)}
        raise HTTPResponseError(e.code, route, detail, diagnostics) from None


def start_capture_interval():
    try:
        return native.qpc_frequency(), native.qpc_ticks()
    except OSError:
        return None


def finish_capture_interval(start):
    unavailable = {'schemaVersion': 1, 'status': 'unavailable'}
    if start is None:
        return unavailable
    frequency, request_qpc = start
    try:
        response_qpc = native.qpc_ticks()
    except OSError:
        return unavailable
    if not 0 <= request_qpc <= response_qpc:
        return unavailable
    return {'schemaVersion': 1, 'status': 'measured', 'clock': 'windows-qpc',
            'qpcFrequency': frequency, 'requestQpc': request_qpc, 'responseQpc': response_qpc}


def set_ini(text, section, key, value):
    pattern = re.compile(r'(?ms)^\[' + re.escape(section) + r'\]\r?\n(.*?)(?=^\[|\Z)')
    match = pattern.search(text)
    newline = '\r\n' if '\r\n' in text else '\n'
    if not match:
        return text.rstrip() + newline + f'[{section}]' + newline + f'{key}={value}' + newline
    contents = match[1]
    keypattern = re.compile(r'(?m)^([ \t]*' + re.escape(key) + r'[ \t]*=[ \t]*)[^\r\n]*')
    if keypattern.search(contents):
        contents = keypattern.sub(lambda match: match[1] + value, contents)
    else:
        if contents and not contents.endswith(('\n', '\r')):
            contents += newline
        contents += f'{key}={value}{newline}'
    return text[:match.start(1)] + contents + text[match.end(1):]


def prepare_activation_profile(test_profile, scenario, source_profile, run_id):
    """Explicit self-test fixture in the owned copied profile, before game startup."""
    if not scenario.get('activationHandStartupFixture', False):
        return []
    profile=Path(test_profile).resolve()
    if (profile.parent != P.profiles.resolve() or profile.name != 'Autotest-'+run_id
            or profile == Path(source_profile).resolve() or not profile.is_dir()):
        raise Blocked('Activation fixture may only alter this run\'s copied profile')
    entries=[]
    for name in ('Skyrim.ini', 'SkyrimPrefs.ini'):
        path=profile/name
        original=path.read_bytes() if path.exists() else b''
        text=set_ini(original.decode('utf-8-sig'), 'VRInput', 'bActivateWithBothWands', '1')
        path.write_text(text, encoding='utf-8')
        entries.append({'path':str(path),'originalSha256':hashlib.sha256(original).hexdigest(),
                        'sha256':sha(path),'setting':'bActivateWithBothWands:VRInput','value':True})
    return entries


def verify_staged_sources(entries):
    for plugin in entries:
        if not Path(plugin['source']).is_file() or sha(plugin['source']) != plugin['sha256']:
            raise Blocked('Missing or changed staged plugin: ' + plugin['source'], admission_code='staged_plugin_pin')
    return len(entries)


def staged_destination(overwrite, destination):
    target = (overwrite / destination).resolve()
    if not target.is_relative_to(overwrite.resolve()):
        raise Blocked('Staged plugin destination escapes overwrite')
    return target


def checked_payload(source, expected, reason):
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise Blocked(f'{reason}: {source}')
    return raw


def preflight(profile, restart_idle_mo2=False, *, qualification=False):
    from . import profile_inputs
    from .editions import target
    configuration = P.snapshot()
    selected = target(configuration)
    vr = selected['edition'] == 'vr'
    if vr:
        from . import vr_startup

        vr_startup.require_configuration(configuration)
    source, loader_contract = profile_inputs.launch_files(configuration, profile, selected)
    verify_staged_sources(P.staged_plugins)
    busy = [p for p in native.processes() if p['name'].lower() in VR_ACTIVE_NAMES | GAME_NAMES | {'modorganizer.exe'}]
    idle_mo2 = [p for p in busy if p['name'].lower() == 'modorganizer.exe']
    reuse = P.value.get('reuse_test_profile', False)
    if reuse and not idle_mo2:
        raise Blocked('Reusable profile mode requires the configured idle MO2 already open')
    if busy and not ((restart_idle_mo2 or reuse) and len(busy) == len(idle_mo2) == 1):
        raise Blocked('Existing MO2/game/VR session; refusing to take it over: ' + str(busy), admission_code='foreign_session')
    if idle_mo2:
        ident = native.identity(idle_mo2[0]['pid'])
        if not ident or Path(ident['path']).resolve() != P.mo2_exe.resolve():
            raise Blocked('Idle MO2 belongs to a different installation', admission_code='foreign_mo2')
        token = (P.bridge_token).read_text().strip()
        procs = request(P.bridge_port, 'procs', token=token)
        if procs.get('busy') or procs.get('running') or procs.get('launchedByMO2'):
            raise Blocked('MO2 is busy; an idle restart is not allowed', admission_code='mo2_busy')
    bridge_session = None
    bridge_profile = None
    if reuse:
        ping = request(P.bridge_port, 'ping', token=token)
        bridge_session = request(P.bridge_port, 'session', token=token)
        bridge_profile = ping.get('profile')
        if (ping.get('game') != selected['bridgeGame'] or Path(ping.get('modsPath', '')).resolve() != P.mods.resolve()
                or bridge_session.get('mo2Pid') != idle_mo2[0]['pid']
                or Path(bridge_session.get('profilesPath', '')).resolve() != P.profiles.resolve()
                or not bridge_session.get('serverBootId') or not bridge_session.get('instanceId')
                or not bridge_profile or not (P.profiles / bridge_profile).is_dir()):
            raise Blocked('Reusable profile Bridge instance identity mismatch')
        caps = request(P.bridge_port, 'profiles/capabilities', token=token)
        if caps.get('profileSelect') != 'nativeQt':
            raise Blocked('Reusable profiles require native Bridge profile selection')
    vrpaths = runtime = config = vive_profile = None
    vr_custody = vr_startup_info = hw_route = None
    root_contract, passive_contract, original, rbdata = profile_inputs.root_builder_files(configuration, source, selected['edition'])
    if vr:
        vrpaths = P.openvr_paths
        try:
            paths, runtime = vr_startup.registered_runtime(vrpaths)
            vr_custody, vr_startup_info = vr_startup.preflight(configuration['vr_process_custody'], runtime, paths)
        except (RuntimeError, OSError, ValueError) as error:
            raise Blocked('SteamVR preflight: ' + str(error), admission_code='steamvr') from error
        config = Path(paths['config'][0]) / 'steamvr.vrsettings'
        if 'vr_hardware' in configuration:
            from .vr_hardware import configured_route
            try:
                hw_route = configured_route(configuration, vrpaths)
            except (OSError, ValueError) as error:
                raise Blocked('Installed hardware SteamVR preflight: ' + str(error),
                              admission_code='steamvr') from error
        else:
            vive_profile = runtime / 'drivers/htc/resources/input/vive_controller_profile.json'
            if not vive_profile.is_file():
                raise Blocked('The adapter requires the installed SteamVR Vive input profile', admission_code='steamvr')
    composition = P.value.get('copied_profile_mods')
    documents = profile_inputs.order_documents(source, require_all=qualification or composition is not None)
    enabled, required, effective = profile_inputs.selected_mods(configuration, documents['modlist.txt'])
    original_profile = profile_inputs.qualification_locations(configuration, effective) if qualification else None
    if composition is not None:
        from .copied_profile import preview
        preview(documents, composition)
    # Fingerprint installed binaries, rather than the stale business index.
    dlls = profile_inputs.installed_dlls(P.mods, required, fingerprint=sha)
    configs = {}
    for mod in sorted(enabled):
        root = (P.mods / mod).resolve()
        if not root.is_relative_to(P.mods.resolve()):
            raise Blocked('Enabled mod path escapes the configured mods directory')
        for file in root.rglob('*'):
            if file.is_file() and file.suffix.lower() in ('.ini', '.toml', '.json') and file.name.lower() != 'meta.ini':
                if not file.resolve().is_relative_to(root):
                    raise Blocked('Configuration symlink escapes its mod directory')
                configs[str(file)] = sha(file)
    from . import steam_restore
    steam_client = steam_restore.preflight(P.snapshot())
    return {'profile': profile, 'gameEdition': selected['edition'], 'loaderContract': loader_contract, 'bridgeSession': bridge_session, 'originalBridgeProfile': bridge_profile,
            'originalSelectedProfile': original_profile,
            'rootBuilder': root_contract, 'rootBuilderPassive': passive_contract,
            'steamClientRestart': steam_client,
            'runtime': str(runtime) if runtime else None, 'settings': str(config) if config else None,
            'vrProcessCustody': vr_custody, 'vrStartup': vr_startup_info,
            **({'vrHardware': hw_route} if hw_route is not None else {}),
            'viveInputProfile': str(vive_profile) if vive_profile else None, 'viveInputProfileHash': sha(vive_profile) if vive_profile else None,
            'idleMO2': native.identity(idle_mo2[0]['pid']) if idle_mo2 else None,
            'vrpaths': str(vrpaths) if vrpaths else None, 'stockOpenVR': str(original) if original else None, 'stockOpenVRHash': sha(original) if original else None,
            'rootBuilderData': str(rbdata) if rbdata else None, 'dlls': dlls,
            'configHashes': configs,
            'profileHashes': {name: hashlib.sha256(raw).hexdigest() for name, raw in documents.items()}}


class Session:
    def __init__(self, directory, state=None):
        self.dir = Path(directory)
        self.state = state if state is not None else read_json(self.dir / 'state.json')
        if self.state.get('configuration'):
            configure(self.state['configuration'])
        self.lock = threading.RLock()
        self.finished = threading.Event()
        self.heartbeat_failed = threading.Event()
        self.heartbeat_error = None
        self.heartbeat_thread_id = None
        self._game_exit_tracker = None
        self._game_exit_identity = None
        if not native.alive(self.state.get('runner')):
            from . import runner_monitor
            runner_monitor.restore(self.dir, self.state)

    def save(self):
        with self.lock:
            if threading.get_ident() == self.heartbeat_thread_id:
                from . import runner_monitor
                atomic_json(self.dir/'heartbeat.json',runner_monitor.snapshot(self.state))
                return
            self.state['stateSavedAt'] = time.time()
            atomic_json(self.dir / 'state.json', self.state)

    def log(self, kind, **details):
        from .scenario_evidence import journal_context
        step = journal_context(self)
        if step is not None:
            details['scenarioStep'] = step
        interactive = _interactive_action.get()
        if interactive is not None and interactive[0] is self:
            details['interactiveActionId'] = interactive[1]
        with self.lock:
            with (self.dir / 'steps.jsonl').open('a', encoding='utf-8') as f:
                f.write(json.dumps({'at': time.time(), 'kind': kind, **details}, ensure_ascii=False) + '\n')
                f.flush()
                os.fsync(f.fileno())

    def phase(self, name, seconds=120):
        with self.lock:
            self.state.update(phase=name, deadline=time.time() + seconds)
            self.save()
        self.log('phase', name=name, deadline=self.state['deadline'])
        print_progress(name)

    def observe_game_exit(self, stage):
        """Diagnostic only: retain an exact owned handle, never alter recovery."""
        game = self.state.get('game')
        if not game:
            return
        try:
            tracker = getattr(self, '_game_exit_tracker', None)
            if tracker is not None and getattr(self, '_game_exit_identity', None) != game:
                previous = tracker.snapshot()
                previous.update(stage='before-game-rebind', phase=self.state.get('phase'))
                self.state.setdefault('gameProcessObservations', []).append(previous)
                self.log('game-process-observation', **previous)
                tracker.close()
                tracker = None
                self._game_exit_tracker = None
            if tracker is None:
                from .process_exit import capture
                tracker = capture(game)
                self._game_exit_tracker = tracker
                self._game_exit_identity = copy.deepcopy(game)
            value = tracker.snapshot()
            value.update(stage=stage, phase=self.state.get('phase'))
            self.state.setdefault('gameProcessObservations', []).append(value)
            self.log('game-process-observation', **value)
            self.save()
        except Exception as error:
            self.state['gameProcessObservationError'] = type(error).__name__
            try:
                self.log('game-process-observation-unavailable', stage=stage, errorType=type(error).__name__)
                self.save()
            except Exception:
                pass  # Diagnostics must never prevent ordinary cleanup/restoration.

    def close_game_exit_tracker(self):
        tracker = getattr(self, '_game_exit_tracker', None)
        self._game_exit_tracker = None
        self._game_exit_identity = None
        if tracker is not None:
            try:
                result = tracker.close()
                self.log('game-process-observer-closed', **result)
            except Exception:
                pass  # close() is diagnostic; never replace a restoration failure.
    def snapshot(self, path):
        passive = self.state.get('rootBuilderPassive', {}).get('contract') or self.state.get('preflight', {}).get('rootBuilderPassive')
        if passive:
            from . import root_builder_passive
            root_builder_passive.guard_snapshot_target(self.state['configuration'], path)
        path = Path(path).resolve()
        # An immutable shared game executable must never enter generic recovery,
        # even through another hardlink supplied as an extra/staged write target.
        current = path.stat() if path.is_file() else None
        for tree in self.state.get('rootBuilder', {}).get('contract', {}).get('trees', []):
            for relative, immutable in tree.get('immutableFiles', {}).items():
                if (path == (Path(tree['path']) / relative).resolve() or
                        current is not None and (current.st_dev, current.st_ino) ==
                        (immutable['device'], immutable['inode'])):
                    raise Blocked('Refusing any snapshot/write of the immutable hard-linked game executable')
        if any(s['path'].casefold() == str(path).casefold() for s in self.state['snapshots']):
            return
        entry = {'path': str(path), 'exists': path.is_file()}
        if path.exists() and not path.is_file():
            raise Blocked(f'Snapshot target is not a regular file: {path}')
        if path.is_file():
            backup = self.dir / 'backups' / str(len(self.state['snapshots']))
            backup.parent.mkdir(exist_ok=True)
            shutil.copy2(path, backup)
            entry.update(backup=str(backup), sha256=sha(backup))
        self.state['snapshots'].append(entry)
        self.save()  # Write-ahead: no mutation until the durable backup is registered.

    def write(self, path, contents):
        self.snapshot(path)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(contents, dict):
            atomic_json(path, contents)
        else:
            path.write_bytes(contents if isinstance(contents, bytes) else contents.encode('utf-8'))

    def own(self, pid, role):
        ident = native.identity(pid)
        if not ident:
            return
        with self.lock:
            if ident not in [p['identity'] for p in self.state['owned']]:
                self.state['owned'].append({'role': role, 'identity': ident})
                self.save()

    def discover(self):
        # Launch intents are durable before spawning. Discover children even if the
        # runner dies in the small interval before recording the returned PID.
        use_custody = self.state.get('configuration', {}).get('vr_process_custody')
        retained_game_launch = use_custody or 'seSkseDispatch' in self.state
        if use_custody:
            from . import vr_process_custody
            items = vr_process_custody.discover(self, native)
            # A SteamVR child cannot establish ownership of a later Skyrim launch.
            authority = [row for row in vr_process_custody.active_owned(self) if row['role'] != 'vr']
        else:
            items = native.processes()
            authority = self.state['owned']
        by_pid = {p['pid']: p for p in items}
        for item in items:
            name = item['name'].lower()
            if use_custody and name in vr_process_custody.IMAGES:
                continue  # SteamVR ownership comes only from its exact custody ledger.
            if retained_game_launch and name in GAME_NAMES:
                continue  # Game ownership comes only from the retained Bridge launch.
            intent = self.state.get('launchIntents', {}).get('game' if name in GAME_NAMES else 'vr' if name in VR_NAMES else 'mo2' if name == 'modorganizer.exe' else '')
            if not intent:
                continue
            ident = native.identity(item['pid'])
            if not ident:
                continue
            birth_unix = ident['birth'] / 10000000 - 11644473600
            if birth_unix < intent['at'] - 1:
                continue
            expected = Path(intent['directory']).resolve()
            if not Path(ident['path']).resolve().is_relative_to(expected):
                continue
            # Matching name/path/time is insufficient: a later manual launch is
            # foreign. Require ancestry through a recorded launch identity. A
            # dead launcher's PID is allowed only when no reused PID conflicts.
            ancestors = {p['identity']['pid']: p['identity'] for p in authority}
            if self.state.get('borrowedMO2'):
                borrowed = self.state['borrowedMO2']
                if native.alive(borrowed):
                    ancestors[borrowed['pid']] = borrowed
            if self.state.get('runner'):
                ancestors[self.state['runner']['pid']] = self.state['runner']
            parent = item['parent']
            seen = {item['pid']}
            related = False
            while parent and parent not in seen:
                seen.add(parent)
                ancestor = ancestors.get(parent)
                if ancestor:
                    current = native.identity(parent)
                    related = ancestor['birth'] <= ident['birth'] and (current is None or current == ancestor)
                    break
                entry = by_pid.get(parent)
                parent_ident = native.identity(parent) if entry else None
                if not parent_ident or parent_ident['birth'] > ident['birth']:
                    break
                parent = entry['parent']
            if not related:
                continue
            role = 'loader' if name in ('sksevr_loader.exe', 'skse64_loader.exe') else 'game' if name in GAME_NAMES else 'vr' if name in VR_NAMES else 'mo2'
            self.own(item['pid'], role)

    def spawn(self, command, role, cwd=None):
        use_vr_custody = role == 'vr' and self.state.get('configuration', {}).get('vr_process_custody')
        # Discovery shares this lock. The launch intent and its exact root
        # must become visible to it together.
        with self.lock if use_vr_custody else nullcontext():
            if use_vr_custody:
                from . import vr_process_custody
                vr_process_custody.verify_startup_image(self, command[0])
            self.state['launchIntents'][role] = {'at': time.time(), 'directory': str(Path(command[0]).parent)}
            self.save()
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            process = subprocess.Popen(command, cwd=cwd, creationflags=flags,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if use_vr_custody:
                vr_process_custody.seed(self, process.pid, native)
            else:
                self.own(process.pid, role)
        return process

    def heartbeat(self):
        self.heartbeat_thread_id = threading.get_ident()
        try:
            while not self.finished.wait(1):
                with self.lock:
                    self.state['heartbeat'] = time.time()
                    if self.state.get('hardwareFrame') and not self.state.get('restoringFiles') and not self.state.get('focusInputPaused'):
                        from . import hardware
                        frame = self.state['hardwareFrame']
                        until = self.state.get('hardwareHoldUntilTickMs', 0)
                        try:
                            self.publish_hardware(frame, hold_until_tick_ms=until if hardware.active(frame) else None)
                        except hardware.LeaseElapsed:
                            hardware.release(frame)
                            self.publish_hardware(frame)
                    self.discover()
                    self.save()
        except Exception as error:
            self.heartbeat_error = {'type':type(error).__name__,'message':str(error),'trace':traceback.format_exc()}
            self.heartbeat_failed.set()
            from . import runner_monitor
            try:
                with self.lock:
                    atomic_json(self.dir/'heartbeat.json',runner_monitor.snapshot(self.state,self.heartbeat_error))
                    atomic_json(self.dir/'heartbeat-error.json',self.heartbeat_error)
                    self.log('heartbeat-failed',**self.heartbeat_error)
            except Exception:
                # In-memory failure still reaches the main thread/final result;
                # the independent guardian also detects a missing/stale pulse.
                pass
        finally:
            self.heartbeat_thread_id = None

    def finish_heartbeat(self, thread):
        self.finished.set()
        thread.join(timeout=3)
        if thread.is_alive() and not self.heartbeat_error:
            self.heartbeat_error={'type':'HeartbeatStopTimeout','message':'Heartbeat did not stop within three seconds'}
            self.heartbeat_failed.set()
        with self.lock:
            pulse=self.dir/'heartbeat.json'
            health={'healthy':not self.heartbeat_failed.is_set(),'stopped':not thread.is_alive(),
                    'error':self.heartbeat_error,'pulse':{'path':str(pulse),'sha256':sha(pulse)} if pulse.is_file() else None}
            self.state['heartbeatHealth']=health
            if not health['healthy']:
                self.state['result']='failed'
                self.state['reason']=(self.state.get('reason','')+'; executor heartbeat failed').lstrip('; ')
            return health

    def pause_focus_input(self):
        from . import hardware
        with self.lock:
            frame = self.state.get('hardwareFrame')
            active = bool(frame and hardware.active(frame))
            self.state['focusInputPaused'] = True
            if frame:
                hardware.release(frame)
                self.publish_hardware(frame, new_command=True)
                self.state['hardwareHoldUntil'] = time.time()
                self.state['hardwareHoldUntilTickMs'] = hardware.tick_ms()
            self.save()
            self.log('focus-input-paused', activeInputReleased=active)
            return active

    def resume_focus_input(self):
        with self.lock:
            self.state['focusInputPaused'] = False
            self.save()
            self.log('focus-input-resumed', replayedInput=False)

    def driver_tool(self, args, *, deadline=None):
        if self.state.get('inputBackend') != 'driver' or self.state.get('driverBackend') != 'file':
            raise Blocked('Local driver tools require the qualified file-adapter backend')
        from . import hardware
        from .scenarios import validate_driver
        validate_driver(args)
        action = args.get('action')
        with self.lock:
            time_left = None if deadline is None else deadline - time.monotonic()
            if time_left is not None and time_left <= 0:
                raise TimeoutError('VR driver action deadline expired under the input lock')
            if action == 'status':
                result = {'backend': 'physical-driver', 'published': bool(self.state.get('hardwareFrame')), 'holdUntil': self.state.get('hardwareHoldUntil')}
            elif action == 'release':
                frame = copy.deepcopy(self.state['hardwareFrame'])
                hardware.release(frame)
                self.publish_hardware(frame, new_command=True)
                self.state['hardwareFrame'] = frame
                self.state['hardwareHoldUntil'] = time.time()
                self.state['hardwareHoldUntilTickMs'] = hardware.tick_ms()
                result = {'published': True, 'released': True}
            elif action == 'publish':
                if self.state.get('focusInputPaused'):
                    raise Blocked('Input publication paused while waiting for owned game focus')
                frame = copy.deepcopy(args['frame'])
                duration = args['holdSeconds']
                tick = hardware.tick_ms()
                lease = math.ceil(duration * 1000)
                if time_left is not None:
                    lease = min(lease, math.floor(time_left * 1000))
                    if lease <= 0:
                        raise TimeoutError('VR driver publication has no remaining boot-clock lease')
                until = tick + lease
                wall_until = time.time() + lease / 1000
                self.publish_hardware(frame, new_command=True,
                                      hold_until_tick_ms=until if hardware.active(frame) else None)
                self.state['hardwareFrame'] = frame
                self.state['hardwareHoldUntil'] = wall_until
                self.state['hardwareHoldUntilTickMs'] = until
                result = {'published': True, 'holdSeconds': duration}
            else:
                raise ValueError('Unknown driver action')
            if action != 'status':
                # Recovery needs the latest leased input, not another copy of
                # every accumulated subject check on each centimetre of motion.
                # Keep the independently monitored heartbeat separate: input
                # traffic must not hide a failed/stalled heartbeat.
                from . import runner_monitor
                atomic_json(self.dir / 'input-state.json',
                            runner_monitor.snapshot(self.state, self.heartbeat_error))
            result.update(self.driver_acknowledgement())
            current_frame = self.state.get('hardwareFrame')
            result['publication'] = copy.deepcopy((current_frame or {}).get('_publication'))
            result['controlsNeutral'] = not hardware.active(current_frame) if current_frame else None
            self.log('driver', action=action, result=result,
                     frame=self.state.get('hardwareFrame') if action != 'status' else None)
            return result

    def publish_hardware(self, frame, new_command=False, *, hold_until_tick_ms=None):
        from . import hardware
        frame['_owner']=self.state.setdefault('hardwareOwner',uuid.uuid4().hex)
        if new_command:frame['_command']=uuid.uuid4().hex
        if hold_until_tick_ms is not None:
            return hardware.publish(frame, hold_until_tick_ms=hold_until_tick_ms)
        return hardware.publish(frame)

    def driver_acknowledgement(self):
        from . import hardware
        result=hardware.acknowledgement(self.state.get('hardwareFrame') or {})
        if result.get('driverInstance'):
            pid,birth=map(int,result['driverInstance'].split('-'))
            actual=native.identity(pid)
            from .vr_process_custody import active_owned
            owned = [p['identity'] for p in active_owned(self) if p['role'] == 'vr']
            if (actual is None or actual not in owned or actual['birth'] != birth
                    or Path(actual['path']).name.casefold() != 'vrserver.exe'):
                result.update(acknowledgedByDriver=False,unavailableReason='Acknowledging driver is not the exact active owned VR server')
        return result

    def invalidate_probe_reference(self, reason):
        self.state['probeObjectLive'] = False
        self.save()
        self.log('probe-reference-invalidated', reason=reason, probeBinding=self.state.get('probeReferenceBinding'))

    def capture_probe_cursor(self):
        envelope = request(self.state['port'], 'api/events', timeout=3)
        events = envelope.get('events')
        if not isinstance(events, list) or any(not isinstance(event, dict) or type(event.get('seq')) is not int for event in events):
            raise Blocked('Cannot establish probe reference lifecycle cursor')
        return max((event['seq'] for event in events), default=0)

    def prepare_probe_reference(self, timeout=3):
        from .initial_world import completed_transition
        from .platform import Backend

        state = self.state
        if state.get('probeObjectLive') or state.get('probeReferencePreparation'):
            raise Blocked('A probe reference is already live or creation remains unresolved')
        key, world = completed_transition(state)
        game = dict(state['game'])
        if not native.alive(game):
            raise Blocked('Probe creation requires the exact live owned game')
        Backend(self, time.monotonic() + timeout).guard_world()
        if completed_transition(state) != (key, world) or state.get('game') != game or not native.alive(game):
            raise Blocked('Owned world changed before probe creation')
        cursor = world['cursor']
        preparation = {'bindingId': uuid.uuid4().hex, 'game': game, 'worldGeneration': world['worldGeneration'],
                       'transitionKey': key, 'creationCursor': cursor}
        state['probeReferencePreparation'] = preparation
        self.save()
        self.log('probe-reference-prepared', runId=state['id'], preparation=preparation)
        return cursor

    def bind_probe_reference(self, ref, cursor, timeout=3):
        from .initial_world import completed_transition

        state = self.state
        key, world = completed_transition(state)
        prepared = state.get('probeReferencePreparation', {})
        if (state.get('probeObjectLive') or type(ref) is not str or not re.fullmatch(r'0x[0-9a-fA-F]{1,8}', ref) or not int(ref, 16)
                or type(cursor) is not int or cursor != world['cursor'] or cursor != prepared.get('creationCursor')
                or prepared.get('game') != state['game'] or prepared.get('transitionKey') != key
                or prepared.get('worldGeneration') != world['worldGeneration']):
            raise Blocked('Probe reference cannot bind outside its original creation checkpoint')
        binding = {**prepared, 'reference': ref}
        state.pop('probeReferencePreparation')
        state.update(probeObject=ref, probeObjectLive=True, probeEventCursor=cursor, probeReferenceBinding=binding)
        self.save()
        self.log('probe-reference-bind-intent', runId=state['id'], probeBinding=binding)
        self.validate_probe_reference(timeout=timeout)

    def validate_probe_reference(self, timeout=3):
        from .initial_world import completed_transition
        from .owned_saves import Events, lifecycle
        from .platform import Backend

        state = self.state
        if state.get('probeObjectLive') is not True:
            raise Blocked('Probe reference is unavailable or invalidated')
        binding = state.get('probeReferenceBinding')
        if type(binding) is not dict:
            binding = {}
        try:
            key, world = completed_transition(state)
            game, generation, cursor = binding.get('game'), world['worldGeneration'], world['cursor']
            if (binding.get('reference') != state.get('probeObject') or key != binding.get('transitionKey')
                    or binding.get('worldGeneration') != generation or game != state['game'] or not native.alive(game)
                    or type(state.get('probeEventCursor')) is not int or cursor != state['probeEventCursor']):
                raise Blocked('Probe reference no longer follows its exact owned game or world cursor')
            backend = Backend(self, time.monotonic() + timeout)
            events = Events(backend, cursor, transition_key=key, probe_binding=binding)
            batch = events.read()
            for event in batch:
                if event['topic'] == 'scene.cellLoaded':
                    raise Blocked('Probe reference invalidated by a player cell transition')
                if event['topic'] == 'lifecycle':
                    name = lifecycle(event)
                    if type(name) is not str or not name:
                        raise Blocked('Probe reference invalidated by a malformed lifecycle event')
                    if name in ('preLoadGame', 'postLoadGame', 'newGame'):
                        raise Blocked('Probe reference invalidated by a world lifecycle transition')
            if (completed_transition(state) != (key, world) or state.get('game') != game or not native.alive(game)
                    or state.get('probeReferenceBinding') != binding or state.get('probeObjectLive') is not True
                    or state.get('probeObject') != binding['reference'] or state.get('probeEventCursor') != cursor
                    or world.get('cursor') != cursor):
                raise Blocked('Owned game or probe binding changed during lifecycle reconciliation')
            backend.remaining()
            world['cursor'] = state['probeEventCursor'] = events.cursor
            self.save()
            self.log('platform-current-world-validated', game=game, generation=generation, cursor=events.cursor,
                     port=state['port'], basis=key + ' and contiguous native lifecycle; probe reference bound',
                     probeBinding=binding)
            return batch
        except Exception as error:
            initial = state.get(binding.get('transitionKey'), {})
            if (binding.get('game') is not None and initial.get('afterGame') == binding['game']
                    and initial.get('worldGeneration') == binding.get('worldGeneration')):
                initial['worldInvalidated'] = True
            self.invalidate_probe_reference(str(error))
            if isinstance(error, Blocked):
                raise
            raise Blocked(str(error)) from error

    def tool(self, name, args, timeout=12, deadline=None):
        if self.heartbeat_failed.is_set() and not self.state.get('phase','').startswith('stop-and-restore'):
            raise Blocked('Executor heartbeat failed; refusing further test actions')
        if self.state.get('postStepsActive') and changes_reference_world(name, args):
            self.invalidate_probe_reference('potential world-changing request: ' + name)
        if (self.state.get('driverBackend') == 'hardware' and name == 'input'
                and args.get('device') == 'vrTrackedSet'
                and args.get('action', 'status') not in ('capabilities', 'status', 'observe', 'observeProvenance', 'observeDriverProvenance', 'reachStatus')):
            raise Blocked('Installed hardware routing permits only read-only tracked-set observations')
        if name == 'driver':
            if self.state.get('configuration', {}).get('game_edition', 'vr') == 'se':
                raise Blocked('VR driver commands are unavailable in a Skyrim SE attempt')
            return self.driver_tool(args, deadline=deadline)
        if name == 'platform':
            from .platform import execute
            started = time.monotonic()
            try:
                result = execute(self, args, deadline or (started + timeout))
            except Exception as error:
                self.log('tool-error', tool=name, args=args, error=str(error),
                         elapsedMs=int((time.monotonic() - started) * 1000))
                raise
            self.log('tool', tool=name, args=args, result=result)
            return result
        if name == 'native14':
            from .native14_live import execute
            started = time.monotonic()
            try:
                result = execute(self, args, deadline if deadline is not None else started + timeout)
            except Exception as error:
                self.log('tool-error', tool=name, args=args, error=str(error),
                         elapsedMs=int((time.monotonic() - started) * 1000))
                raise
            self.log('tool', tool=name, args=args, result=result)
            return result
        def bounded_timeout(limit):
            if deadline is None:
                return limit
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Tool readiness deadline exceeded: ' + name)
            return min(limit, remaining)
        port, fenced = devbench_endpoint(self)
        health = request(port, 'api/health', timeout=bounded_timeout(3))
        if health.get('pid') != self.state['game']['pid'] or not native.alive(self.state['game']):
            raise Blocked('DevBench identity no longer matches the owned game')
        if fenced:
            devbench_endpoint(self)
        official_menu = (name == 'menu' and args.get('action') == 'list' and
                         self.state.get('readinessApi', {}).get('contract') == 'official-menu-blockedBy')
        omitted_flags = official_menu and 'includeFlags' in args
        if omitted_flags:
            args = {key: value for key, value in args.items() if key != 'includeFlags'}
        measure_capture = (name == 'capture' and isinstance(args, dict)
                           and args.get('kind') not in ('providers', 'extensions')
                           and args.get('action') != 'status')
        diagnostics = {'port': port} if fenced else {}
        started = time.monotonic()
        request_id = uuid.uuid4().hex
        try:
            request_timeout = bounded_timeout(timeout)
            capture_start = start_capture_interval() if measure_capture else None
            try:
                result = request(port, f'api/tool/{name}', args, timeout=request_timeout)
            finally:
                if measure_capture:
                    diagnostics['captureOperationInterval'] = finish_capture_interval(capture_start)
        except Exception as error:
            if isinstance(error, HTTPResponseError):
                error.client_request_id = request_id
            self.log('tool-error', tool=name, args=args, clientRequestId=request_id,
                     error=str(error), elapsedMs=int((time.monotonic() - started) * 1000), **diagnostics)
            raise
        if official_menu and isinstance(result, dict):
            result = dict(result, menuObservationContract='official-menu-blockedBy')
            if omitted_flags:
                result['adapterWarnings'] = ['includeFlags unavailable in official DevBench; conservative menu names and blockedBy are used']
        self.log('tool', tool=name, args=args, result=result, clientRequestId=request_id, **diagnostics)
        if fenced:
            devbench_endpoint(self)
        if isinstance(result, dict) and (result.get('isError') or result.get('error')):
            raise ToolError(name, args, result, client_request_id=request_id)
        return result

    def bridge_profile(self, desired, restoring=False):
        """No writes to MO2's in-memory selected profile or settings on disk."""
        borrowed = self.state['borrowedMO2']
        if not native.alive(borrowed):
            raise Blocked('Borrowed MO2 identity changed')
        token = P.bridge_token.read_text().strip()
        expected = self.state['preflight']['bridgeSession']
        # MO2/Root Builder can remain locked briefly after the game exits.
        # Only restoration may wait; setup still refuses an occupied instance.
        idle_deadline = time.monotonic() + 30
        while True:
            if not native.alive(borrowed):
                raise Blocked('Borrowed MO2 identity changed during idle wait')
            actual = request(P.bridge_port, 'session', token=token, timeout=3)
            if any(actual.get(k) != expected.get(k) for k in ('mo2Pid', 'serverBootId', 'instanceId', 'profilesPath')):
                raise Blocked('MO2 Bridge session changed')
            procs = request(P.bridge_port, 'procs', token=token, timeout=3)
            if not (procs.get('busy') or procs.get('running') or procs.get('launchedByMO2')):
                break
            if not restoring:
                raise Blocked('MO2 is busy; profile selection refused')
            if any(p['name'].lower() in GAME_NAMES | VR_ACTIVE_NAMES for p in native.processes()):
                raise Blocked('Unexpected game/VR process during MO2 idle wait')
            if time.monotonic() >= idle_deadline:
                raise Blocked('MO2 remained busy after bounded restoration idle wait')
            self.log('bridge-restoration-idle-wait', procs=procs,
                     remainingSeconds=max(0, idle_deadline-time.monotonic()))
            time.sleep(.5)
        ping = request(P.bridge_port, 'ping', token=token)
        original = self.state['preflight']['originalBridgeProfile']
        allowed = {original, self.state.get('testProfileName')}
        if ping.get('profile') not in allowed:
            raise Blocked('Owner changed the MO2 profile; recovery must not override it')
        if ping.get('profile') != desired:
            self.state['bridgeSelectionIntent'] = {'from': ping['profile'], 'to': desired, 'restoring': restoring}
            self.save()
            body = {'profile': desired, 'expectedProfile': ping['profile'],
                    'expectedServerBootId': expected['serverBootId'], 'expectedInstance': expected['instanceId'],
                    'iUnderstandTheRisk': 'yes-I-read-the-docs-and-accept-irreversible-changes'}
            result = request(P.bridge_port, 'profiles/select', body, token=token, timeout=40)
            if result.get('applied') is not True or result.get('current') != desired:
                raise Blocked('MO2 did not confirm profile selection')
            self.log('bridge-profile-selected', result=result, restoring=restoring)
        ping = request(P.bridge_port, 'ping', token=token)
        if ping.get('profile') != desired or not native.alive(borrowed):
            raise Blocked('MO2 profile selection verification failed')

    def setup(self):
        # Missing/stale acquisition inputs must fail before profiles, plugins,
        # Root Builder or the stock SteamVR driver can be changed.
        from . import profile_inputs
        from .editions import target
        vr = target(P.snapshot())['edition'] == 'vr'
        hardware = vr and self.state['driverBackend'] == 'hardware'
        if hardware:
            from .vr_hardware import recheck_route
            recheck_route(self.state, before_setup=True)
        manifest = verified_driver_build() if vr and self.state['driverBackend'] == 'file' else None
        driver_archive = (stock_driver_archive(download='qualificationDriverArchiveSha256' not in self.state)
                          if vr and not hardware else None)
        self.phase('snapshot', 180)
        info = self.state['preflight']
        source_profile = P.profiles / info['profile']
        order_pins = info.get('profileHashes')
        source_order = profile_inputs.pinned_order_documents(source_profile, order_pins)
        order_evidence = {'sourceProfile': str(source_profile), 'files': dict(order_pins)}
        self.state['profileOrderInputs'] = order_evidence
        self.save()
        self.log('profile-order-source-verified', **order_evidence)
        reuse_profile = P.value.get('reuse_test_profile', False)
        if not reuse_profile and info.get('idleMO2'):
            self.state['reopenMO2'] = True
            self.save()
            self.log('idle-mo2-graceful-close', identity=info['idleMO2'],
                     request=native.close(info['idleMO2'], system_command=True))
            end = time.monotonic() + 30
            while native.alive(info['idleMO2']) and time.monotonic() < end:
                time.sleep(.5)
            if native.alive(info['idleMO2']):
                self.state['reopenMO2'] = False
                self.save()
                raise Blocked('Idle MO2 did not close gracefully; refusing to force it')
            profile_inputs.pinned_order_documents(source_profile, order_pins)
        if self.state.get('scenario', {}).get('requireSaveCustody') is True:
            from .save_protection import begin as capture_original_saves
            capture_original_saves(self)
            self.phase('snapshot', 180)
        if reuse_profile:
            self.state['borrowedMO2'] = info['idleMO2']
            self.save()
            self.bridge_profile(info['originalBridgeProfile'])
            profile_inputs.pinned_order_documents(source_profile, order_pins)
        if info.get('rootBuilder'):
            from . import root_builder
            fresh_contract = root_builder.preflight(P.snapshot(), source_profile)
            if fresh_contract != info['rootBuilder']:
                raise Blocked('Root Builder or source profile changed while closing idle MO2; a new plan is required')
            profile_inputs.pinned_order_documents(source_profile, order_pins)
            root_builder.prepare(self, info['rootBuilder'])
        if info.get('rootBuilderPassive'):
            from . import root_builder_passive
            root_builder_passive.before_setup_writes(self, info['rootBuilderPassive'])
        # Snapshot any Root Builder target including targets from disabled OCU.
        targets = {P.game / 'openvr_api.dll'} if vr and not info.get('rootBuilder') else set()
        for mod in ([] if info.get('rootBuilder') or info.get('rootBuilderPassive') else P.mods.iterdir()):
            root = mod / 'Root'
            if root.is_dir():
                for file in root.rglob('*'):
                    if file.is_file():
                        targets.add(P.game / file.relative_to(root))
        for path in sorted(targets):
            self.snapshot(path)
            if info.get('rootBuilderData'):
                self.snapshot(Path(info['rootBuilderData']) / 'Backup' / path.relative_to(P.game))
        if info.get('rootBuilderData') and not info.get('rootBuilder'):
            for file in (Path(info['rootBuilderData']) / 'Backup').rglob('*'):
                if file.is_file():
                    self.snapshot(file)
            for file in Path(info['rootBuilderData']).glob('*.json'):
                self.snapshot(file)
            for name in ('GameData.json', 'BuildData.json'):
                self.snapshot(Path(info['rootBuilderData']) / name)
        if not self.state.get('borrowedMO2'):
            self.snapshot(P.mo2_ini)
        if vr:
            self.snapshot(info['settings'])
        # Existing mod configuration may be rewritten by the game, even when
        # our APIs change settings only in memory. Preserve those inputs too.
        for path in P.extra_files:
            self.snapshot(path)
        for plugin in P.staged_plugins:
            source = Path(plugin['source'])
            target = staged_destination(P.overwrite, plugin['destination'])
            self.write(target, checked_payload(source, plugin['sha256'], 'Staged plugin hash mismatch'))
            self.state.setdefault('stagedPlugins', []).append({'destination': str(target), 'sha256': plugin['sha256']})
            self.save()
        for path, digest in info.get('configHashes', {}).items():
            if sha(path) != digest:
                raise Blocked('Mod configuration changed after preflight: ' + path)
            self.snapshot(path)
        if info.get('rootBuilderPassive'):
            from . import root_builder_passive
            root_builder_passive.prepare(self, info['rootBuilderPassive'])
        # Existing deployed OCU entries must not be merged into the test build and
        # harvested back into third-party mods when Root Builder clears it.
        old_build = Path(info['rootBuilderData']) / 'BuildData.json' if info.get('rootBuilderData') and not info.get('rootBuilder') else None
        if old_build and old_build.exists():
            old_build.unlink()
        # Isolated profile: never load or autosave over the owner's original saves.
        if self.state.get('borrowedMO2'):
            from . import profile_cache
            key, profile_name = profile_cache.identity(source_profile, P.profiles, order_snapshot=source_order)
            self.state['reusableProfile'] = {'key': key, 'name': profile_name}
            self.state['testProfile'] = str(P.profiles / profile_name)
            self.state['testProfileName'] = profile_name
            self.save()
            test_profile, reused = profile_cache.acquire(ROOT, P.profiles, key, profile_name,
                                                        self.state['id'], atomic_json)
            profile_cache.reset(test_profile, source_profile, self.dir / 'previous-profile', order_snapshot=source_order)
            self.log('reusable-profile-prepared', profile=profile_name, reused=reused)
        else:
            profile_name = 'Autotest-' + self.state['id']
            test_profile = P.profiles / profile_name
            if test_profile.exists():
                raise Blocked('Generated test profile already exists')
            self.state['testProfile'] = str(test_profile)
            self.state['testProfileName'] = profile_name
            self.save()
            test_profile.mkdir()
            (test_profile / 'saves').mkdir()
            profile_inputs.copy_profile_files(source_profile, test_profile, order_snapshot=source_order)
        profile_inputs.pinned_order_documents(test_profile, order_pins)
        order_evidence['verifiedCopyBeforePreparation'] = str(test_profile)
        self.save()
        self.log('profile-order-copy-verified', **order_evidence)
        settings_file = test_profile / 'settings.ini'
        settings_text = settings_file.read_text(encoding='utf-8-sig') if settings_file.exists() else '[General]\n'
        for key in ('LocalSaves', 'LocalSettings'):
            settings_text = set_ini(settings_text, 'General', key, 'true')
        settings_file.write_text(settings_text, encoding='utf-8')
        if not vr:
            prepared = []
            for name in ('Skyrim.ini', 'SkyrimCustom.ini'):
                path = test_profile / name
                before = sha(path) if path.is_file() else None
                text = path.read_text(encoding='utf-8-sig') if path.exists() else '[General]\n'
                path.write_text(set_ini(text, 'General', 'bAlwaysActive', '1'), encoding='utf-8')
                prepared.append({'path': str(path), 'beforeSha256': before, 'sha256': sha(path)})
            self.state['seBackgroundPreparation'] = {'files': prepared,
                'scope': 'owned copied profile only; source profile unchanged'}
            self.save()
            self.log('se-background-profile-prepared', files=prepared)
        if P.value.get('allow_owned_save_load') is True:
            owned_saves = test_profile / 'saves'
            from .profile_cache import regular_tree
            regular_tree(test_profile)
            ini = test_profile / 'Skyrim.ini'
            text = ini.read_text(encoding='utf-8-sig') if ini.exists() else '[General]\n'
            ini.write_text(set_ini(text, 'General', 'sLocalSavePath', str(owned_saves.resolve()) + '\\'), encoding='utf-8')
            self.state['ownedSaveDirectory'] = str(owned_saves.resolve())
            self.save()
            self.log('owned-save-directory-prepared', directory=self.state['ownedSaveDirectory'])
        fixture = self.state['scenario'].get('fixture')
        if fixture:
            from .fixture_files import stage

            source = P.fixture_dir or P.profiles / info['profile'] / 'saves'
            try:
                stage(source, test_profile / 'saves', fixture['saveStem'], fixture)
            except ValueError as error:
                raise Blocked(str(error)) from error
            self.state['fixture'] = fixture
            self.save()
        if P.value.get('allow_owned_save_load') is True:
            from .owned_saves import prepare_required_mapping_probe
            prepare_required_mapping_probe(self,test_profile/'saves')
        modlist = test_profile / 'modlist.txt'
        text = modlist.read_text(encoding='utf-8-sig')
        text = '\n'.join('-' + line[1:] if line.startswith('+') and line[1:] in OCU else line for line in text.splitlines()) + '\n'
        modlist.write_text(text, encoding='utf-8')
        if P.value.get('copied_profile_mods') is not None:
            from .copied_profile import apply as apply_copied_profile
            apply_copied_profile(self, P.snapshot(), source_order=source_order)
        if 'vr_virtual_calibration' in P.value:
            from . import virtual_calibration
            virtual_calibration.apply(self, P.snapshot(), source_profile, test_profile)
        prefs = test_profile / 'SkyrimPrefs.ini'
        if prefs.exists():
            text = prefs.read_text(encoding='utf-8-sig')
            for key in ('bSaveOnPause', 'bSaveOnTravel', 'bSaveOnWait', 'bSaveOnRest'):
                text = re.sub(r'(?im)^(\s*' + key + r'\s*=).*$', r'\g<1>0', text)
                text = set_ini(text, 'Main', key, '0')
            prefs.write_text(text, encoding='utf-8')
        if self.state.get('borrowedMO2') and self.state['scenario'].get('activationHandStartupFixture'):
            raise Blocked('Activation-hand self-test fixture is not qualified with reusable profiles')
        fixture_files=prepare_activation_profile(test_profile,self.state['scenario'],
                                                 P.profiles/info['profile'],self.state['id'])
        if fixture_files:
            self.state['activationHandStartupFixture']={'files':fixture_files,
                'scope':'explicit owned copied-profile self-test fixture; source profile unchanged'}
            self.save()
            self.log('activation-hand-copied-profile-fixture', files=fixture_files,
                     sourceProfileUnchanged=True, cleanup='ordinary restore/archive/removal')
        # MO2 stores its selected profile in memory, so only write while it is closed.
        if not self.state.get('borrowedMO2'):
            text = P.mo2_ini.read_bytes().decode('utf-8-sig')
            text = re.sub(r'(?m)^selected_profile=.*$', lambda _: 'selected_profile=@ByteArray(' + profile_name + ')', text)
            self.write(P.mo2_ini, text)
        if not vr:
            self.log('configured', gameEdition='se', profile=profile_name, vrResourcesTouched=False)
            return
        if hardware:
            route = recheck_route(self.state, before_setup=True)
            self.log('vr-hardware-configured', route=route, profile=profile_name)
            return
        runtime = Path(info['runtime'])
        driver = runtime / 'drivers/null'
        # Disable autobuild's redirect case: registered SKSE is already game-root based.
        self.write(P.game / 'openvr_api.dll',
                   checked_payload(info['stockOpenVR'], info['stockOpenVRHash'], 'Stock OpenVR hash mismatch'))
        with zipfile.ZipFile(io.BytesIO(driver_archive)) as archive:
            binary = archive.read('null/bin/win64/driver_null.dll')
            if hashlib.sha256(binary).hexdigest() != DRIVER_DLL_HASH:
                raise Blocked('Pinned driver DLL hash mismatch')
            for name in archive.namelist():
                relative = Path(name)
                if name.endswith('/'):
                    continue
                if relative.parts[0] != 'null' or '..' in relative.parts:
                    raise Blocked('Unsafe pinned driver archive member')
                self.write(driver / Path(*relative.parts[1:]), archive.read(name))
        if manifest is not None:
            build = ROOT / 'dependencies/driver-build'
            if verified_driver_build() != manifest:
                raise Blocked('External driver adapter changed during setup')
            self.write(driver / 'bin/win64/driver_null.dll',
                       checked_payload(build / 'driver_null.dll', manifest['dllSha256'], 'VR driver adapter hash mismatch'))
            signature = driver / 'bin/win64/driver_null.dll.sig'
            if signature.exists():
                signature.unlink()
            self.state['driverManifest'] = manifest
            from . import hardware
            with self.lock:
                self.snapshot(hardware.PATH)
                self.snapshot(hardware.PATH.with_suffix('.tmp'))
                self.snapshot(hardware.PATH.with_name('ack.txt'))
                self.snapshot(hardware.PATH.with_name('ack.tmp'))
                self.state['hardwareFrame'] = hardware.neutral()
                self.state['hardwareHoldUntilTickMs']=hardware.tick_ms()
                self.save()
                self.publish_hardware(self.state['hardwareFrame'], new_command=True)
        settings = read_json(info['settings']) if Path(info['settings']).exists() else {}
        settings.setdefault('driver_null', {}).update(enable=True)
        settings.setdefault('steamvr', {}).update(forcedDriver='null', requireHmd=True,
            activateMultipleDrivers=False, enableHomeApp=False, startDashboardFromAppLaunch=False)
        self.write(info['settings'], settings)
        if manifest is None:
            # The stock driver starts at the floor. The file adapter already
            # publishes the standing pose through its own protocol.
            actions = Path(os.environ['PROGRAMDATA']) / 'SkyrimVR Devkit/Actions'
            for name, xyz in [('headset', '0 1.65 0'), ('controller1', '-0.3 1.2 -0.35'), ('controller2', '0.3 1.2 -0.35')]:
                self.write(actions / f'{name}_position_changes.txt', xyz)
                self.write(actions / f'{name}_rotation_changes.txt', '0 0 0')
        self.log('configured', driverHash=DRIVER_DLL_HASH, stockDriverArchiveSha256=DRIVER_ZIP_HASH,
                 driverBackend=self.state['driverBackend'],
                 installedDriverSha256=manifest['dllSha256'] if manifest is not None else DRIVER_DLL_HASH,
                 initialPoseSource='owned-neutral-frame' if manifest is not None else 'stock-devkit-actions',
                 stockOpenVRHash=info['stockOpenVRHash'], profile=profile_name)

    def verify_prepared_inputs(self):
        configuration = self.state['configuration']
        plugins = configuration.get('staged_plugins', [])
        expected = []
        proof = {}
        if plugins:
            overwrite = Path(configuration['overwrite'])
            expected = [{'destination': str(staged_destination(overwrite, plugin['destination'])),
                         'sha256': plugin['sha256']} for plugin in plugins]
            if self.state.get('stagedPlugins') != expected:
                raise Blocked('Prepared plugin destinations differ from the approved staging plan')
            for plugin in expected:
                target = Path(plugin['destination'])
                if not target.is_file() or sha(target) != plugin['sha256']:
                    raise Blocked('Prepared plugin differs at SKSE dispatch: ' + str(target))
        fixture = self.state.get('scenario', {}).get('fixture')
        if fixture:
            from .fixture_files import verify

            if self.state.get('fixture') != fixture:
                raise Blocked('Owned save fixture was not prepared for this scenario')
            try:
                verify(Path(self.state['testProfile']) / 'saves', fixture['saveStem'], fixture)
            except (OSError, ValueError) as error:
                raise Blocked('Prepared save fixture failed SKSE dispatch verification: ' + str(error)) from error
        if 'qualificationProfileInputs' in self.state:
            from .qualification_inputs import verify_live_profile
            from .run_inputs import PROFILE_FIELD

            try:
                proof[PROFILE_FIELD] = verify_live_profile(self.state)
            except (OSError, ValueError) as error:
                raise Blocked('Qualification inputs changed before SKSE dispatch: ' + str(error)) from error
        if plugins or fixture or proof:
            proof.update(stagedPlugins=expected, fixture=fixture)
            self.state['preparedInputsAtDispatch'] = proof
            self.save()
            self.log('prepared-inputs-verified', **proof)

    def launch(self):
        from . import bridge_vfs, devbench_startup, launch_lineage, launch_receipts, launch_vfs, root_builder
        from .editions import target, runtime_candidates
        selected = target(P.snapshot())
        startup = None
        vr = selected['edition'] == 'vr'
        if vr:
            from . import vr_startup
            vr_startup.require_configuration(self.state.get('configuration', {}), self.state['preflight'])
            if 'vrSkseDispatch' in self.state or 'vr' in self.state['launchIntents']:
                raise Blocked('This Skyrim VR startup attempt is already reserved; recover its state')
        elif 'seSkseDispatch' in self.state or 'game' in self.state['launchIntents']:
            raise Blocked('This Skyrim SE startup attempt is already reserved; recover its state')
        if not vr or self.state['preflight'].get('loaderContract') is not None:
            from .editions import validate_mo2_loader
            contract = validate_mo2_loader(P.mo2_ini.read_text(encoding='utf-8-sig'), P.snapshot())
            if (not vr and self.state.get('borrowedMO2')) or contract != self.state['preflight'].get('loaderContract'):
                raise Blocked('Registered SKSE loader changed or cannot be verified for this MO2 instance')
        self.phase('start-mo2', 90)
        if self.state.get('borrowedMO2'):
            self.bridge_profile(self.state['testProfileName'])
        else:
            if self.state.get('rootBuilder'):
                root_builder.before_launch(self)
            if self.state.get('rootBuilderPassive'):
                from . import root_builder_passive
                root_builder_passive.before_launch(self)
            self.spawn([str(P.mo2_exe)], 'mo2', str(P.mo2))
        token_file = P.bridge_token
        end = time.monotonic() + 75
        ping = None
        while time.monotonic() < end:
            try:
                token = token_file.read_text().strip()
                ping = request(P.bridge_port, 'ping', token=token, timeout=3)
                if ping:
                    break
            except (OSError, ValueError, RuntimeError):
                pass
            time.sleep(1)
        if not ping:
            raise Blocked('MO2 bridge readiness timeout; inspect MO2 log/windows')
        self.log('mo2-ping', result=ping)
        if ping.get('profile') != self.state['testProfileName']:
            raise Blocked('MO2 selected profile does not match the isolated profile')
        if ping.get('game') != selected['bridgeGame'] or Path(ping.get('modsPath', '')).resolve() != P.mods.resolve():
            raise Blocked('MO2 bridge belongs to a different game/instance')
        bridge_identity = request(P.bridge_port, 'session', token=token, timeout=3)
        owned_mo2 = [row['identity'] for row in self.state['owned'] if row['role'] == 'mo2']
        if vr and self.state.get('borrowedMO2'):
            owned_mo2.append(self.state['borrowedMO2'])
        if (len(owned_mo2) != 1 or bridge_identity.get('mo2Pid') != owned_mo2[0]['pid'] or
                native.identity(owned_mo2[0]['pid']) != owned_mo2[0] or
                not bridge_identity.get('serverBootId') or not bridge_identity.get('instanceId') or
                Path(bridge_identity.get('profilesPath', '')).resolve() != P.profiles.resolve()):
            raise Blocked('SKSE startup requires the exact live owned MO2 Bridge boot and profile directory')
        manager = owned_mo2[0]
        bridge = {'session': bridge_identity, 'ping': ping}
        try:
            launch_lineage.verify_context(self.state, bridge, manager, native=native)
            launch_lineage.require_dispatch_capabilities(bridge_identity)
        except launch_lineage.Refused as error:
            raise Blocked('Skyrim launch capability: ' + str(error)) from error
        if self.state.get('rootBuilderPassive'):
            from . import root_builder_passive
            root_builder_passive.verify_boot(self, bridge_identity)
        requires_vfs = launch_vfs.required(self.state['configuration'])
        if requires_vfs:
            try:
                bridge_vfs.require_capability(bridge_identity.get('capabilities'), count=len(launch_vfs.plan(self.state)))
            except ValueError as error:
                raise Blocked('Skyrim predispatch VFS: ' + str(error)) from error
        if vr:
            self.phase('start-steamvr', 90)
            try:
                if self.state.get('driverBackend') == 'hardware':
                    from .vr_hardware import Admission
                    startup = Admission(self, native)
                else:
                    startup = vr_startup.Admission(self, native)
                self.spawn([str(Path(self.state['preflight']['runtime']) / 'bin/win64/vrstartup.exe')], 'vr')
                startup.ready()
            except (RuntimeError, OSError, ValueError) as error:
                raise Blocked('SteamVR startup admission: ' + str(error)) from error
        self.phase('start-skse', 180)
        launch_body = {'binary': 'SKSE', 'wait': False,
            'iUnderstandTheRisk': 'yes-I-read-the-docs-and-accept-irreversible-changes',
            'expectedServerBootId': bridge_identity['serverBootId'], 'expectedInstance': bridge_identity['instanceId'],
            'expectedProfile': self.state['testProfileName']}
        correlation = launch_receipts.reserve(self.state['id'], bridge_identity, manager, self.state['testProfileName'])
        launch_body.update(launch_receipts.fields(correlation))
        profile_check = (lambda: root_builder.verify_prelaunch_profile(self)) if self.state.get('rootBuilder') else None
        def send_launch(timeout):
            deadline = time.monotonic() + max(0, self.state['deadline'] - time.time())
            if startup:
                try:
                    deadline = min(deadline, time.monotonic() + startup.remaining())
                except vr_startup.Refused as error:
                    # The room deadline can expire after the durable VR
                    # reservation, before the registered transport is entered.
                    raise launch_receipts.DispatchNotSent(str(error)) from error
            def send(limit):
                return request(P.bridge_port, 'run', launch_body, token=token, timeout=limit)
            try:
                return launch_receipts.send_once(self, send, timeout, token, correlation, deadline,
                                                 bridge=bridge, request=request, native=native,
                                                 room_check=(startup.confirm_dispatch_room if startup and
                                                             self.state.get('driverBackend') != 'hardware' else None),
                                                 profile_check=profile_check,
                                                 **({'hardware_check': startup.confirm_dispatch}
                                                    if startup and self.state.get('driverBackend') == 'hardware' else {}))
            except launch_lineage.Refused as error:
                raise Blocked('Skyrim SKSE dispatch: ' + str(error)) from error

        if startup:
            try:
                launch = startup.dispatch(send_launch, P.game, correlation=correlation,
                                          verify_payload=self.verify_prepared_inputs)
            except vr_startup.Refused as error:
                raise Blocked('SteamVR startup admission: ' + str(error)) from error
        else:
            self.verify_prepared_inputs()
            with self.lock:
                at = time.time()
                dispatch = {'at': at, 'outcome': 'unknown', 'correlation': correlation, 'prelaunchTargetRequired': True}
                if requires_vfs:
                    dispatch['prelaunchVfsRequired'] = True
                self.state['seSkseDispatch'] = dispatch
                self.state['launchIntents']['game'] = {'at': at, 'directory': str(P.game)}
                self.save()
            launch, outcome = send_launch(30)
            with self.lock:
                dispatch['outcome'] = outcome
                self.save()
        self.log('mo2-launch', result=launch)
        if not launch.get('started') or launch.get('applied') is False:
            raise Blocked('MO2 did not start registered SKSE')
        try:
            launch_lineage.record(self, launch, bridge, manager, native=native)
        except launch_lineage.Refused as error:
            raise Blocked('Skyrim loader receipt: ' + str(error)) from error
        if self.state.get('rootBuilder'):
            root_builder.record_launch(self, launch, bridge_identity)
        self.phase('wait-devbench', 180)
        end = time.monotonic() + 150
        admission = devbench_startup.Admission(self, runtime_candidates(P.snapshot()), selected,
                                              request=request, native=native, deadline=end)
        while time.monotonic() < end:
            self.discover()
            if not self.state.get('game'):
                try:
                    child = launch_lineage.observe(self, token, end, request=request, native=native)
                except launch_lineage.Refused as error:
                    raise Blocked('Skyrim process handoff: ' + str(error)) from error
                if child is not None:
                    self.observe_game_exit('bridge-certified-game-before-devbench')
            accepted = admission.poll()
            if accepted is not None:
                self.state.update(game=accepted['game'], port=accepted['port'], devbenchStartup=accepted['evidence'])
                self.save()
                self.log('devbench-startup-admitted', evidence=accepted['evidence'], gameplayReady=False)
                if getattr(self, '_game_exit_identity', None) != accepted['game']:
                    self.observe_game_exit('matching-game-attached')
                if selected['edition'] == 'se':
                    from .se_startup import wait_main_menu
                    wait_main_menu(self)
                    try:
                        focus = native.focus_owned(self.state['game'], activate=False)
                    except Exception as error:
                        focus = {'available': False, 'error': str(error)}
                    self.log('se-startup-focus-observed', observation=focus)
                if vr and self.state.get('driverBackend') == 'hardware':
                    startup.confirm_game(accepted['game'], time.monotonic() + 15)
                self.complete_startup_admission(selected)
                if self.state.get('configuration', {}).get('crash_capture'):
                    from .crash_capture import start as start_crash_capture
                    self.phase('startup-crash-capture', 30)
                    start_crash_capture(self)
                return
            time.sleep(min(1, max(0, end - time.monotonic())))
        if not self.state.get('game'):
            raise Blocked('Registered SKSE responded, but MO2 did not certify an exact live Skyrim child')
        self.state['devbenchStartupFailure'] = {'polls': admission.polls, 'lastErrors': admission.last_errors[:8]}
        self.save()
        self.log('devbench-startup-unavailable', **self.state['devbenchStartupFailure'])
        raise Blocked('Fresh matching DevBench with advancing game frames not found')

    def complete_startup_admission(self, selected):
        from .se_startup import pinned_owned_fixture
        fixture_boot = selected['edition'] == 'se' and pinned_owned_fixture(self)
        if (selected['edition'] == 'se'
                and (self.state.get('configuration', {}).get('se_new_game_ui') is True or fixture_boot)):
            admission = self.state.get('seStartupAdmission', {})
            if admission.get('completed') is not True or admission.get('game') != self.state.get('game'):
                raise Blocked('SE initial world requires exact native startup admission')
            # Main Menu runs its own UI queue. The ordinary task queue is
            # qualified by bootstrap only after the actual New Game transition.
            self.log('task-queue-probe-deferred', until='pinned-fixture-load' if fixture_boot else 'native-new-game-transition',
                     admissionCursor=admission.get('cursor'))
            return
        self.wait_task_queue()

    def wait_task_queue(self):
        from .api_contract import CapabilityError, MINIMUM_DEVBENCH, qualify_readiness, require_devbench_release

        self.phase('wait-task-queue', 90)
        ready_end = time.monotonic() + 75
        while time.monotonic() < ready_end:
            try:
                state = self.tool('inspect', {'kind': 'state'}, timeout=8)
                try:
                    version = require_devbench_release(
                        state, pid=self.state['game']['pid'], port=self.state['port'],
                        edition=self.state['configuration'].get('game_edition', 'vr'))
                except CapabilityError as error:
                    self.log('devbench-release-refused', minimumVersion=MINIMUM_DEVBENCH, reason=str(error))
                    raise Blocked(str(error)) from error
                self.state['devbenchVersion'] = version
                self.log('devbench-release-admitted', minimumVersion=MINIMUM_DEVBENCH, version=version)
                self.log('task-queue-ready', state=state)
                break
            except HTTPResponseError as error:
                if error.status != 504:
                    raise
                self.log('task-queue-not-ready', error=str(error))
                time.sleep(1)
        else:
            raise Blocked('Game renders but SKSE task queue did not become ready')
        qualify_readiness(self)

    def collect(self, segment=None):
        from .collection import collect
        return collect(self, segment)

    def restore_file(self, snapshot):
        path = Path(snapshot['path'])
        if snapshot['exists']:
            backup = Path(snapshot['backup'])
            if sha(backup) != snapshot['sha256']:
                raise RuntimeError('Backup hash mismatch')
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.is_file() or sha(path) != snapshot['sha256']:
                shutil.copy2(backup, path)
            if sha(path) != snapshot['sha256']:
                raise RuntimeError('Restored file hash mismatch')
        elif path.exists():
            path.unlink() # Individually registered file only.

    def guard_shutdown(self):
        """A foreign game must not lose a shared VR runtime during our cleanup.

        This read never claims a process by path/time or closes a foreign game.
        Check before any shutdown, including again between owned role groups.
        """
        from .launch_lineage import recovery_uncertainty
        uncertainty = recovery_uncertainty(self.state)
        if uncertainty:
            self.state['startupRecoveryUncertainty'] = uncertainty
            self.save()
            self.log('startup-recovery-refused', **uncertainty)
            if uncertainty.get('processBindingPending'):
                raise RuntimeError('Correlated Skyrim launch lacks an exact live or closed child proof; restoration deferred')
            raise RuntimeError('Registered Skyrim launch lacks an exact loader receipt; shutdown and restoration deferred')
        owned = [row['identity'] for row in self.state.get('owned', [])
                 if row.get('role') in ('game', 'loader')]
        deadline = time.monotonic() + 2
        observations = 0
        while True:
            foreign, unresolved = [], []
            processes = native.processes()
            if not isinstance(processes, list) or not processes:
                raise RuntimeError('Process inventory unavailable; refusing owned shutdown and preserving shared runtime')
            for row in processes:
                if row['name'].lower() not in GAME_NAMES:
                    continue
                identity = native.identity(row['pid'])
                if identity is None and any(i['pid'] in (row['pid'], row.get('parent')) for i in owned):
                    # Toolhelp's complete snapshot may outlive the process it lists.
                    # An owned PID or its child permits bounded reobservation
                    # only: parentage never grants ownership or process action.
                    unresolved.append({**row, 'identity': None})
                elif identity is None or identity not in owned:
                    foreign.append({**row, 'identity': identity})
            if foreign:
                break
            if not unresolved:
                if observations:
                    self.log('shutdown-identity-settled', observations=observations,
                             basis='fresh complete inventory and exact identities; no unknown process acted on')
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0 or observations >= 40:
                foreign = unresolved
                break
            self.log('shutdown-identity-pending', processes=unresolved,
                     attempt=observations + 1, noProcessAction=True)
            observations += 1
            time.sleep(min(.05, remaining))
        if foreign:
            self.state['foreignGameShutdownRefused'] = foreign
            self.save()
            self.log('foreign-game-shutdown-refused', processes=foreign,
                     sharedVRRuntimePreserved=True, noForeignOwnershipInferred=True)
            raise RuntimeError('Unexpected session before owned shutdown; shared runtime preserved: ' + str(foreign))

    def cleanup(self):
        if self.state.get('setupStarted') is False and not any(self.state.get(key) for key in (
                'game', 'owned', 'snapshots', 'launchIntents', 'testProfile', 'hardwareFrame')):
            self.state.update(restored=True, restorationNotRequired=True)
            self.save()
            self.log('restoration-not-required', reason='The runner never started setup')
            return
        scenario = {name: self.state.get(name) for name in ('result', 'reason')}
        try:
            Session.observe_game_exit(self, 'before-cleanup')
            return Session._cleanup(self)
        finally:
            try:
                Session.observe_game_exit(self, 'cleanup-finally')
            finally:
                Session.close_game_exit_tracker(self)
            from .game_shutdown import classify_exit, vr_exit
            se = self.state.get('configuration', {}).get('game_edition') == 'se'
            if se:
                termination = classify_exit(self) if self.state.get('game') else None
            else:
                termination = vr_exit(self.state)
                if (termination is None and self.state.get('configuration', {}).get('vr_shutdown') == 'main-menu-v1'
                        and self.state.get('result') == 'passed'):
                    self.state.update(scenarioResult=scenario['result'], scenarioReason=scenario['reason'],
                                      result='failed', reason='Owned VR main-menu exit was not confirmed')
                    self.save()
            if termination is not None:
                if termination['kind'] != 'normal_close' and (not se or self.state.get('result') == 'passed'):
                    self.state.setdefault('scenarioResult', scenario['result'])
                    self.state.setdefault('scenarioReason', scenario['reason'])
                    self.state['result'] = 'failed'
                    if se:
                        code = termination['exitCodeHex'] or 'unavailable'
                        reason = f'All action checks completed; owned game shutdown was {termination["kind"]} ({code})'
                    else:
                        reason = f'Owned Skyrim VR process exited with {termination["exitCodeHex"]}'
                    previous = self.state.get('reason')
                    if not previous:
                        self.state['reason'] = reason
                    elif not previous.endswith(reason):
                        self.state['reason'] = f'{previous}. {reason}'
                self.state['gameTermination'] = termination
                self.save()
                self.log('game-termination-summary', termination=termination, subjectChecksUnchanged=True)

    def _cleanup(self):
        self.phase('stop-and-restore', 150)
        if self.state.get('hardwareFrame'):
            from . import hardware
            with self.lock:
                hardware.release(self.state['hardwareFrame'])
                self.publish_hardware(self.state['hardwareFrame'], new_command=True)
                self.save()
        from .launch_recovery import recover_pending
        recover_pending(self, request=request, native=native)
        self.discover()
        self.guard_shutdown()
        from .photography import cleanup as cleanup_photography
        cleanup_photography(self)
        self.discover()
        self.guard_shutdown()
        if self.state.get('game') and native.alive(self.state['game']):
            configuration = self.state.get('configuration', {})
            se = configuration.get('game_edition') == 'se'
            if se and configuration.get('se_shutdown') == 'window-close-v1':
                from .game_shutdown import request_and_wait
                request_and_wait(self, seconds=30, route='window-close')
            elif not self.state.get('port'):
                self.log('devbench-quit-unavailable', reason='Startup had no admitted DevBench endpoint')
            elif 'main-menu-v1' in (configuration.get('se_shutdown'), configuration.get('vr_shutdown')):
                from .menu_shutdown import request_and_wait
                request_and_wait(self)
            elif se or configuration.get('vr_shutdown') == 'console-qqq-grace-v1':
                from .game_shutdown import request_and_wait
                request_and_wait(self)
            else:
                try:
                    self.tool('console', {'action': 'exec', 'command': 'qqq'}, timeout=4)
                except Exception as e:
                    self.log('exit-request', error=str(e))
        roles = ('game', 'loader', 'mo2', 'vr')
        for role in roles:
            self.discover()
            self.guard_shutdown()
            if role == 'vr' and self.state.get('configuration', {}).get('vr_process_custody'):
                from . import vr_process_custody
                process_api = native
                if self.state.get('driverBackend') == 'hardware':
                    from .vr_hardware import CloseGuard
                    process_api = CloseGuard(self, native)
                vr_process_custody.shutdown(self, process_api, time)
                continue
            owned = [p['identity'] for p in self.state['owned'] if p['role'] == role and native.alive(p['identity'])]
            for ident in owned:
                self.guard_shutdown()
                prior_exit = self.state.get('gracefulGameExit', {})
                if (role == 'game' and prior_exit.get('game') == ident
                        and prior_exit.get('command') == 'window-close' and prior_exit.get('requestAttempted') is True):
                    self.log('owned-window-close-not-replayed', game=ident)
                else:
                    receipt = native.close(ident)
                    if role == 'game' and isinstance(receipt, dict):
                        self.log('owned-game-window-close', requested=receipt['requested'],
                                 accepted=any(row['accepted'] for row in receipt['windows']))
            end = time.monotonic() + (12 if owned else 0)
            while time.monotonic() < end and any(native.alive(i) for i in owned):
                time.sleep(.5)
            for ident in owned:
                if native.alive(ident):
                    self.guard_shutdown()
                    if role == 'mo2' and self.state.get('seSkseDispatch', {}).get('outcome') == 'bridge-refused-before-start':
                        raise RuntimeError('Owned MO2 did not accept graceful close after the Bridge refusal')
                    self.log('forced-stop', role=role, pid=ident['pid'])
                    if role == 'game':
                        self.state['forcedGameStop'] = True
                        self.save()
                    native.terminate(ident)
            end = time.monotonic() + 4
            while time.monotonic() < end and any(native.alive(i) for i in owned):
                time.sleep(.2)
            if any(native.alive(i) for i in owned):
                raise RuntimeError(f'Owned {role} process did not exit; refusing file restoration')
        Session.observe_game_exit(self, 'owned-processes-ended')
        if self.state.get('crashCapture'):
            from .crash_capture import stop as stop_crash_capture
            try:
                stop_crash_capture(self)
            except Exception as error:
                self.state['crashCaptureStopError'] = str(error)
                self.state['result'] = 'failed'
                self.state['reason'] = (self.state.get('reason', '') + '; crash capture completion failed: ' + str(error)).lstrip('; ')
                self.save()
                self.log('crash-capture-stop-error', error=str(error), restorationStillRequired=True)
        if self.state.get('restoringFiles'):
            # A partial restore may already have removed generated outputs.
            # Preserve collected evidence/errors; do not overwrite its manifest
            # or manufacture new missing-output errors from restored files.
            checkpoint=self.state.get('finalCollectionCheckpoint',{})
            manifest=self.dir/'evidence/manifest.json'
            if checkpoint.get('manifestSha256') and (not manifest.is_file() or sha(manifest)!=checkpoint['manifestSha256']):
                raise RuntimeError('Frozen pre-restoration collection manifest changed')
            self.log('recovery-collection-preserved',checkpoint=checkpoint,
                     legacyCheckpointUnavailable=not bool(checkpoint),
                     complete=self.state.get('collectionComplete'),errors=self.state.get('collectionErrors',[]))
        else:
            try:
                self.collect()
            except Exception as error:
                # Even an unexpected collector failure cannot prevent safe restoration.
                self.state.setdefault('collectionErrors', []).append(
                    {'path': 'collector', 'error': str(error), 'segment': None})
                self.state['collectionComplete'] = False
                self.log('collect-error', error=str(error), restorationStillRequired=True)
            manifest=self.dir/'evidence/manifest.json'
            self.state['finalCollectionCheckpoint']={'manifestSha256':sha(manifest) if manifest.is_file() else None,
                'collectionComplete':self.state.get('collectionComplete'),
                'collectionErrors':copy.deepcopy(self.state.get('collectionErrors',[])),
                'basis':'Collected before any file restoration; subsequent recovery preserves this evidence and its unavailable labels'}
            self.save()
        if self.state.get('collectionComplete') is False:
            self.state['result'] = 'failed'
            self.state['reason'] = (self.state.get('reason', '') + '; evidence collection incomplete').lstrip('; ')
            self.save()
        # New unrelated sessions block restore: never change settings under another game.
        busy = [p for p in native.processes() if p['name'].lower() in VR_ACTIVE_NAMES | GAME_NAMES | {'modorganizer.exe'}]
        # A refused graceful restart precedes every live setup mutation. Recovery
        # must preserve that exact preflight MO2 rather than treating it as an
        # unknown new session, but only when there is literally nothing to undo.
        idle = self.state.get('preflight', {}).get('idleMO2')
        pristine = (self.state.get('snapshots') == [] and self.state.get('owned') == [] and
                    self.state.get('launchIntents') == {} and not self.state.get('game') and
                    not self.state.get('testProfile') and not self.state.get('hardwareFrame') and
                    not self.state.get('reopenMO2'))
        if self.state.get('borrowedMO2'):
            borrowed = self.state['borrowedMO2']
            if not native.alive(borrowed):
                raise RuntimeError('Borrowed MO2 exited; recovery requires original Bridge instance')
            busy = [p for p in busy if not (p['name'].lower() == 'modorganizer.exe'
                    and p['pid'] == borrowed['pid'] and native.identity(p['pid']) == borrowed)]
            if busy:
                raise RuntimeError(f'Unexpected session before Bridge restoration: {busy}')
            self.bridge_profile(self.state['preflight']['originalBridgeProfile'], restoring=True)
        if pristine and idle and native.alive(idle):
            preserved = [p for p in busy if p['name'].lower() == 'modorganizer.exe' and
                         p['pid'] == idle['pid'] and native.identity(p['pid']) == idle]
            busy = [p for p in busy if p not in preserved]
            if preserved:
                self.log('unchanged-preflight-mo2-preserved', identity=idle,
                         noLiveSetupMutations=True, forcedStop=False)
        if busy:
            raise RuntimeError(f'Unexpected session after owned process shutdown: {busy}')
        if self.state.get('rootBuilder'):
            self.state['rootBuilderMO2Finished'] = {'verified': True, 'game': self.state.get('game'),
                'ownedMO2': [row['identity'] for row in self.state['owned'] if row['role'] == 'mo2'],
                'at': time.time()}
            self.save()
        with self.lock:
            self.state['restoringFiles'] = True
            self.save()
        if self.state.get('rootBuilderPassive'):
            from . import root_builder_passive
            try:
                root_builder_passive.restore_precheck(self)
            except Exception as error:
                self.state['restored'] = False
                self.state.setdefault('restoreErrors', []).append({'path': 'root-builder-passive-precheck', 'error': str(error)})
                self.save()
                raise
        from . import steam_restore
        steam_restore.prepare(self)
        errors = []
        # This scope is restored by its own validated lifecycle below. Do not
        # write it first through the legacy loop, bypassing its immutable checks.
        root_snapshots = {str(Path(path).resolve()).casefold()
                          for path in self.state.get('rootBuilder', {}).get('snapshotPaths', [])}
        root_snapshots.update(str(Path(path).resolve()).casefold()
                              for path in self.state.get('rootBuilderPassive', {}).get('snapshotPaths', []))
        for snapshot in reversed(self.state['snapshots']):
            path = Path(snapshot['path'])
            if str(path.resolve()).casefold() in root_snapshots:
                continue
            try:
                self.restore_file(snapshot)
            except OSError as e:
                try:
                    if not steam_restore.retry_locked_driver(self, path, e):
                        raise
                    self.restore_file(snapshot)
                except Exception as recovery_error:
                    errors.append({'path':str(path),'error':str(recovery_error),'originalError':str(e)})
            except Exception as e:
                errors.append({'path': str(path), 'error': str(e)})
        self.state['restoreErrors'] = errors
        self.state['restored'] = False
        self.save()
        if errors:
            raise RuntimeError(f'Restoration incomplete: {errors}')
        if self.state.get('rootBuilder'):
            from . import root_builder
            try:
                root_builder.restore(self)
            except Exception as error:
                self.state['restoreErrors'].append({'path': 'root-builder-managed-view', 'error': str(error)})
                self.save()
                raise
        if self.state.get('rootBuilderPassive'):
            from . import root_builder_passive
            try:
                root_builder_passive.restore(self)
            except Exception as error:
                self.state['restoreErrors'].append({'path': 'root-builder-passive-view', 'error': str(error)})
                self.save()
                raise
        if self.state.get('scenario', {}).get('requireSaveCustody') is True:
            from .save_protection import finish as verify_original_saves
            verify_original_saves(self)
        steam_restore.reopen(self)
        profile = self.state.get('testProfile')
        if self.state.get('reusableProfile'):
            from . import profile_cache
            value = self.state['reusableProfile']
            profile_cache.release(ROOT, P.profiles, value['key'], value['name'],
                                  self.state['id'], self.dir / 'test-profile', atomic_json)
            self.state['profileArchive'] = str(self.dir / 'test-profile')
            self.save()
        elif profile and Path(profile).exists():
            source = Path(profile).resolve()
            destination = (self.dir / 'test-profile').resolve()
            if source.parent != P.profiles.resolve() or source.name != 'Autotest-' + self.state['id'] or not destination.is_relative_to(RUNS.resolve()):
                raise RuntimeError('Refusing to archive a profile outside this run')
            if destination.exists():
                raise RuntimeError('Profile evidence archive already exists')
            shutil.move(str(source), str(destination))
            self.state['profileArchive'] = str(destination)
            self.save()
        self.state['restored'] = True
        self.save()
        self.log('restored', files=len(self.state['snapshots']))

    def report(self):
        if 'windowsFault' not in self.state:
            from .windows_fault import capture_windows_fault
            fault = capture_windows_fault(self.state)
            if fault is not None:
                self.state['windowsFault'] = fault
                self.save()
        status = self.state.get('result', 'blocked')
        from .editions import target
        from .run_review import summarize
        try:
            review = summarize(self.state, self.dir / 'steps.jsonl')
        except Exception as error:
            self.log('run-review-unavailable', reason=str(error), exceptionType=type(error).__name__)
            review = {'schemaVersion': 1, 'runId': self.state.get('id'), 'status': 'unavailable'}
        outcomes = review.get('outcomes')
        profile_startup = review.get('profileStartup')
        lines = [f'# Skyrim {target(self.state.get("configuration", {}))["edition"].upper()} run {self.state["id"]}', '', f'Result: **{status}**', '',
                 f'Profile: {(self.state.get("preflight") or {}).get("profile", "unavailable")}',
                 f'Restored: {self.state.get("restored", False)}',
                 f'Reason: {self.state.get("reason", "")}']
        if outcomes:
            subject = outcomes['subject']
            lines += ['', f'Subject verdict: **{subject["verdict"] or subject["status"]}**',
                      f'Game exit: **{outcomes["game"]["status"]}**',
                      f'Collection: **{outcomes["collection"]}**']
            if 'originalSaves' in outcomes:
                lines.append(f'Original saves: **{outcomes["originalSaves"]}**')
            if outcomes['game']['faultEvidence']:
                lines.append('Game fault evidence: ' + ', '.join(outcomes['game']['faultEvidence']))
        if profile_startup is not None:
            lines += ['', '## MO2 profile startup', '',
                      f'Profile verification **{profile_startup["verification"]}**',
                      f'Profile evidence recording **{profile_startup["recording"]}**']
            if profile_startup.get('changedOrderFiles'):
                lines.append('Changed order files ' + ', '.join(profile_startup['changedOrderFiles']))
        if (not outcomes or outcomes['subject']['status'] == 'unknown') and self.state.get('scenarioResult') is not None:
            lines.append(f'Scenario result: **{self.state["scenarioResult"]}**')
            if self.state.get('scenarioReason'):
                lines.append(f'Scenario reason: {self.state["scenarioReason"]}')
        lines += ['', '## Steps', '']
        for item in self.state.get('checks', []):
            lines.append(f'- {item["name"]}: {item["result"]}')
        observations = self.state.get('gameProcessObservations', [])
        if observations:
            from .exit_projection import terminal_exit_observation
            latest = observations[-1]
            terminal = terminal_exit_observation(observations, self.state.get('game'))
            observed = terminal or latest
            lines += ['', '## Game process observation',
                      f'Status: {observed.get("status", "unavailable")}',
                      f'Exit code: {terminal["exitCodeHex"] if terminal else "unavailable"}',
                      f'Observed at: {observed.get("stage", "unavailable")}',
                      'The OS observation does not determine the exit cause or prove an unforced exit.']
            if terminal is not None and terminal != latest:
                lines.append(f'Latest recovery observation: {latest.get("status", "unavailable")} '
                             f'({latest.get("stage", "unavailable")})')
        fault = self.state.get('windowsFault')
        if fault and fault['status'] == 'matched':
            lines.append(f'Windows Application Error record {fault["recordId"]}: '
                         f'{fault["module"]}+{fault["offsetHex"]} ({fault["exceptionHex"]})')
        (self.dir / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        result = {k: self.state.get(k) for k in ('id', 'result', 'reason', 'restored', 'checks', 'restoreErrors', 'preflight', 'collectionComplete', 'collectionErrors','heartbeatHealth','guardianRecovery','interactiveSession','interactiveArtifacts','interactiveActorFixtures','ownerSceneHandoff','ownerSceneCaptures','gameProcessObservations','gameProcessObservationError','crashCapture','crashCaptureStopError','gameTermination','gracefulGameExit','forcedGameStop')}
        result.update((key, self.state[key]) for key in (
            'scenarioResult', 'scenarioReason', 'launchNotice', 'devbenchStartup', 'devbenchStartupFailure',
            'vrSkseDispatch', 'seSkseDispatch', 'startupRecoveryUncertainty', 'launchReadbackRecovery',
            'vrHardwareGameOpenVR', 'vrHardwarePickup',
            'inspectDependencyAdmission', 'inspectDependencyFailure', 'inventoryEquipmentCapability', 'executionStages', 'manualRecovery',
            'seMotionCapability', 'seMotionAttempts', 'seLookCapability', 'seLookAttempts',
            'seInventoryActions', 'vrDriverQualification', 'vrMotionAttempts', 'qualificationModules', 'vrGripCapability', 'vrGripGeometry',
            'admissionId', 'dispatchInputs', 'guardianStartup', 'setupStarted', 'restorationNotRequired', 'saveCustody',
            'preparedInputsAtDispatch', 'profileOrderInputs', 'qualificationProfileInputs')
            if key in self.state)
        if outcomes is not None:
            result['outcomes'] = outcomes
        if profile_startup is not None:
            result['profileStartup'] = profile_startup
        atomic_json(self.dir / 'result.json', result)
        atomic_json(self.dir / 'run-review.json', review)

    def reopen_mo2(self):
        if self.state.get('reopenMO2') and self.state.get('restored'):
            self.state['launchIntents'] = {}
            self.state['reopenMO2'] = False
            self.save()
            subprocess.Popen([str(P.mo2_exe)], cwd=str(P.mo2),
                             creationflags=subprocess.CREATE_NO_WINDOW,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.log('original-mo2-reopened')


def _guardian_audit(directory, record):
    with (Path(directory) / 'guardian-decisions.jsonl').open('a', encoding='utf-8') as output:
        output.write(json.dumps(record, ensure_ascii=False) + '\n')
        output.flush()
        os.fsync(output.fileno())


def _manual_health_diagnostic(state):
    """Only an explicitly held manual world keeps health loss diagnostic."""
    settings = state.get('configuration', {}).get('interactive_session', {})
    return (isinstance(settings, dict) and settings.get('timeoutPolicy') == 'preserve-manual'
            and state.get('phase') == 'interactive-session'
            and state.get('gameplayBootstrap', {}).get('completed') is True
            and isinstance(state.get('interactiveSession'), dict))


_OWNER_EXIT_CLEANUP_GRACE_SECONDS = 6
_OWNED_GAME_UNAVAILABLE = 'Owned game process became unavailable'


def _guardian_recheck(directory, previous, last_health, health_changed, connection_failed):
    """Fresh evidence may cancel a candidate; a live owner alone never permits kill."""
    from . import runner_monitor
    from .game_restart import expected_restart
    state = read_json(Path(directory) / 'state.json')
    binding = ('id', 'runner', 'game')
    result = {'id': state.get('id'), 'runner': state.get('runner'), 'game': state.get('game'),
              'done': state.get('done', False), 'reasons': [], 'ownerAlive': None}
    if any(state.get(key) != previous.get(key) for key in binding):
        return dict(result, cancelled='ownership-binding-changed')
    if result['done']:
        return dict(result, cancelled='runner-completed')
    reason = None
    manual_health = _manual_health_diagnostic(state)
    diagnostics = []
    stopping = state.get('phase', '').startswith('stop-and-restore')
    restarting = expected_restart(state, time.time())
    if state.get('game') and not stopping and not restarting:
        result['gameAlive'] = native.alive(state['game'])
        if not result['gameAlive']:
            reason = _OWNED_GAME_UNAVAILABLE
            result['reasons'].append('owned-game-unavailable')
        elif state.get('port'):
            try:
                health = request(state['port'], 'api/health', timeout=2)
                result['health'] = health
                marker = (health.get('frame'), health.get('lastTaskFrame'))
                if health.get('pid') != state['game']['pid']:
                    reason = 'DevBench process identity changed'
                    result['reasons'].append('devbench-identity-changed')
                elif (marker == last_health and health.get('pendingTasks', 0) > 0
                      and time.monotonic() - health_changed > 20):
                    if manual_health:
                        diagnostics.append('pending-task-stall')
                    else:
                        reason = 'Game frames and SKSE task completion stalled with pending work'
                        result['reasons'].append('pending-task-stall')
            except (OSError, ValueError, RuntimeError) as error:
                result['healthError'] = str(error)
                if connection_failed is not None and time.monotonic() - connection_failed > 20:
                    if manual_health:
                        diagnostics.append('devbench-connection-lost')
                    else:
                        reason = 'DevBench connection lost while the owned game remains alive'
                        result['reasons'].append('devbench-connection-lost')
    # The health request can cross a phase transition or completion. Read the
    # bound state and heartbeat again after it, immediately before the decision.
    latest = read_json(Path(directory) / 'state.json')
    if any(latest.get(key) != state.get(key) for key in (*binding, 'phase', 'deadline', 'done', 'configuration')):
        return dict(result, reasons=[], cancelled='state-changed-during-recheck')
    if diagnostics:
        result['manualHealthDiagnostics'] = diagnostics
    timing = runner_monitor.guardian_deadlines(directory, latest)
    result['timing'] = timing
    result['reasons'].extend(timing['reasons'])
    if 'heartbeat-reported-failure' in timing['reasons']:
        reason = 'Executor heartbeat reported failure'
    elif reason is None and timing['reasons']:
        reason = 'Runner exceeded its phase deadline or heartbeat limit'
    result['ownerAlive'] = native.alive(latest.get('runner'))
    result['reason'] = reason or 'Runner is unavailable; independent guardian recovered the session'
    result['expired'] = bool(result['reasons'])
    return result


def guardian(directory, nonce=None):
    # Observe only; claim the same OS mutex after the owner dies or exits its scope.
    log = Path(directory) / 'guardian.log'
    last_health = None
    health_changed = time.monotonic()
    connection_failed = None
    since = 0
    exit_cleanup_grace = (None, 0.)
    from . import guardian_startup, runner_monitor
    awaiting_readiness = True
    registration_deadline = time.monotonic() + 10
    while True:
        state = read_json(Path(directory) / 'state.json')
        if state.get('done'):
            return
        intent = guardian_startup.startup_intent(state, nonce) if awaiting_readiness else None
        owner = state.get('runner')
        if intent is not None and intent.get('pid') is None:
            if time.monotonic() >= registration_deadline or not native.alive(owner):
                return  # The runner could never enter setup before admission.
            time.sleep(.05)
            continue
        reason = 'Runner died or exceeded its deadline; independent guardian recovered the session'
        timing = runner_monitor.guardian_deadlines(directory,state)
        pulse = timing['pulse']
        expired = bool(timing['reasons'])
        if pulse and not pulse['healthy'] and not state.get('phase','').startswith('stop-and-restore'):
            reason,expired='Executor heartbeat reported failure',True
        from .game_restart import expected_restart
        restarting=expected_restart(state,time.time())
        manual_health = _manual_health_diagnostic(state)
        if restarting:
            last_health=None;health_changed=time.monotonic();connection_failed=None;since=0
        if state.get('game') and not state.get('phase', '').startswith('stop-and-restore') and not restarting:
            if not native.alive(state['game']):
                reason, expired = _OWNED_GAME_UNAVAILABLE, True
            elif state.get('port'):
                try:
                    health = request(state['port'], 'api/health', timeout=2)
                    if health.get('pid') != state['game']['pid']:
                        reason, expired = 'DevBench process identity changed', True
                    connection_failed = None
                    marker = (health.get('frame'), health.get('lastTaskFrame'))
                    diagnostics = []
                    if marker != last_health:
                        last_health, health_changed = marker, time.monotonic()
                    elif health.get('pendingTasks', 0) > 0 and time.monotonic() - health_changed > 20:
                        if manual_health:
                            diagnostics.append('pending-task-stall')
                        else:
                            reason, expired = 'Game frames and SKSE task completion stalled with pending work', True
                    with (Path(directory) / 'health.jsonl').open('a', encoding='utf-8') as f:
                        record = {'at': time.time(), 'health': health}
                        if diagnostics:
                            record.update(diagnosticOnly=True, manualHealthDiagnostics=diagnostics)
                        f.write(json.dumps(record) + '\n')
                    events = request(state['port'], f'api/events?since={since}', timeout=2)
                    if events.get('events'):
                        with (Path(directory) / 'events.jsonl').open('a', encoding='utf-8') as f:
                            for event in events['events']:
                                f.write(json.dumps(event) + '\n')
                        since = max(e['seq'] for e in events['events'])
                except (OSError, ValueError, RuntimeError) as error:
                    connection_failed = connection_failed or time.monotonic()
                    if time.monotonic() - connection_failed > 20:
                        if manual_health:
                            with (Path(directory) / 'health.jsonl').open('a', encoding='utf-8') as f:
                                f.write(json.dumps({'at': time.time(), 'healthError': str(error),
                                    'diagnosticOnly': True,
                                    'manualHealthDiagnostics': ['devbench-connection-lost']}) + '\n')
                        else:
                            reason, expired = 'DevBench connection lost while the owned game remains alive', True
        owner_alive = native.alive(owner)
        if awaiting_readiness:
            if intent is not None and owner_alive and not expired:
                guardian_startup.acknowledge(directory, state, intent)
            awaiting_readiness = False
        if owner_alive and not expired:
            time.sleep(2)
            continue
        if not owner_alive and not expired:
            reason = 'Runner identity lookup was unavailable; fresh recovery decision required'
        candidate = {'at': time.time(), 'kind': 'recovery-candidate', 'id': state.get('id'),
                     'runner': owner, 'game': state.get('game'), 'ownerAlive': owner_alive,
                     'expired': expired, 'reason': reason, 'timing': timing,
                     'lastHealth': last_health, 'healthUnchangedSeconds': time.monotonic()-health_changed,
                     'connectionFailedSince': connection_failed}
        try:
            _guardian_audit(directory, candidate)
            decision = _guardian_recheck(directory, state, last_health, health_changed, connection_failed)
            decision.update(at=time.time(), kind='recovery-decision')
            if decision.get('done'):
                decision['action'] = 'completed'
            elif decision.get('cancelled') or (decision['ownerAlive'] and not decision['expired']):
                decision['action'] = 'cancelled'
            else:
                decision['action'] = 'terminate-expired-owner' if decision['ownerAlive'] else 'claim-recovery-mutex'
                if decision['ownerAlive'] and decision['reasons'] == ['owned-game-unavailable']:
                    # Give the healthy owner a single bounded interval to sample its retained game handle.
                    binding = (decision['id'], decision['runner'], decision['game'])
                    now = time.monotonic()
                    phase_remaining = decision['timing']['deadline'] - time.time()
                    if exit_cleanup_grace[0] != binding:
                        exit_cleanup_grace = (binding, now + min(_OWNER_EXIT_CLEANUP_GRACE_SECONDS, phase_remaining))
                    remaining = min(exit_cleanup_grace[1] - now, phase_remaining)
                    if remaining > 0:
                        decision.update(action='await-owner-exit-cleanup', exitCleanupSecondsRemaining=remaining)
            _guardian_audit(directory, decision)
        except (OSError, ValueError, RuntimeError):
            # Never kill from stale evidence when the fresh proof/audit failed.
            log.write_text(traceback.format_exc(), encoding='utf-8')
            time.sleep(2)
            continue
        if decision['action'] == 'completed':
            return
        if decision['action'] == 'cancelled':
            time.sleep(2)
            continue
        if decision['action'] == 'await-owner-exit-cleanup':
            time.sleep(min(2, decision['exitCleanupSecondsRemaining']))
            continue
        reason = decision['reason']
        if decision['ownerAlive'] and decision['expired']:
            native.terminate(owner)
        try:
            with native.SessionMutex():
                session = Session(directory)
                # The runner can finish between the observer read and mutex claim.
                if session.state.get('done'):
                    return
                if any(session.state.get(key) != state.get(key) for key in ('id', 'runner', 'game')):
                    _guardian_audit(directory, {'at': time.time(), 'kind': 'recovery-cancelled',
                        'action': 'cancelled', 'reason': 'ownership-binding-changed-before-mutex-claim'})
                    return
                previous = {'result': session.state.get('result'),
                            'reason': session.state.get('reason'),
                            'phase': session.state.get('phase')}
                session.state['guardianRecovery'] = {'trigger': reason, 'prior': previous, 'decision': decision}
                prior_reason = previous['reason'] or ''
                session.state.update(result='failed', reason=(prior_reason + '; ' + reason).lstrip('; '))
                from . import run_outcomes
                run_outcomes.interrupt(session, reason)
                run_outcomes.start(session, 'recovery')
                try:
                    session.cleanup()
                except Exception as error:
                    log.write_text(traceback.format_exc(), encoding='utf-8')
                    session.state['reason'] += '; recovery incomplete, run recover before retrying'
                    run_outcomes.fail(session, error, 'failed')
                else:
                    run_outcomes.complete(session)
                session.state['done'] = session.state.get('restored', False)
                session.save()
                session.report()
                session.reopen_mo2()
                return
        except RuntimeError:
            time.sleep(2)


def recover():
    # Recovery activates each abandoned session's durable environment only while
    # restoring that session. Historical runs must not overwrite the next run's
    # caller-selected configuration, staging list, tokens or runtime root.
    caller = copy.deepcopy(P.snapshot())
    scan_root = RUNS.resolve()
    try:
        with native.SessionMutex():
            directories = sorted(scan_root.glob('*'))
            for directory in directories:
                file = directory / 'state.json'
                if not file.exists():
                    continue
                state = read_json(file)
                if state.get('done'):
                    continue
                if native.alive(state.get('runner')):
                    raise Blocked('Runner is still alive; refusing recovery takeover', admission_code='runner_alive')
                session = Session(directory, state)
                from . import run_outcomes
                trigger = 'Recovered an abandoned session'
                prior = {key: session.state.get(key) for key in ('result', 'reason', 'phase')}
                session.state.setdefault('manualRecovery', {'trigger': trigger, 'prior': prior})
                previous = prior['reason'] or ''
                reason = f'{previous}; {trigger}' if previous and not previous.endswith(trigger) else previous or trigger
                session.state.update(result='failed', reason=reason)
                run_outcomes.interrupt(session, trigger)
                run_outcomes.start(session, 'recovery')
                try:
                    session.cleanup()
                except Exception as error:
                    run_outcomes.fail(session, error, 'failed')
                    try:
                        session.report()
                    except Exception as report_error:
                        error.add_note('Recovery report also failed: ' + str(report_error))
                    raise
                run_outcomes.complete(session)
                session.state['done'] = True
                session.save()
                session.report()
                session.reopen_mo2()
                configure(caller)
    finally:
        configure(caller)


def changes_reference_world(name, args):
    if name == 'game':
        return args.get('action') not in ('status', 'capabilities', 'save')
    if name == 'console':
        # Arbitrary console commands/batch files may perform a load. Invalidate
        # conservatively rather than attempting to parse an unsafe command text.
        return args.get('action') == 'exec'
    if name == 'papyrus' and args.get('action') == 'call':
        script, function = args.get('script'), args.get('function')
        return (script == 'Game' and function in ('LoadGame', 'StartNewGame', 'QuitToMainMenu')) or (script == 'ObjectReference' and function in ('MoveTo', 'MoveToNode', 'Delete', 'DeleteWhenAble'))
    return False


def guardian_command(directory, nonce=None):
    # A portable distribution started through absolute run.py need not be on the
    # child's default sys.path. Pass its verified package root as a plain argv.
    bootstrap = 'import sys; sys.path.insert(0, sys.argv[1]); from skyrim_autotest.cli import main; raise SystemExit(main(["guardian", *sys.argv[2:]]))'
    directory = Path(directory).resolve()
    cache = directory / ('.autotest-unused-cache-' + uuid.uuid4().hex)
    argv = [sys.executable, '-I', '-B', '-X', 'pycache_prefix=' + str(cache), '-c', bootstrap,
            str(Path(__file__).resolve().parent.parent), str(directory)]
    return argv if nonce is None else [*argv, nonce]


def run(profile, scenario_file, fault=None, restart_idle_mo2=False, order=None, driver_backend=None, input_backend=None,
        *, input_pins=None, launch_notice=None, terminal_sink=None):
    from .admission_receipts import Admission
    admission = Admission(P.snapshot(), profile, 'run', order)
    try:
        return _run(admission, profile, scenario_file, fault, restart_idle_mo2, order, driver_backend, input_backend,
                    input_pins, launch_notice, terminal_sink)
    except (Exception, KeyboardInterrupt) as error:
        directory = admission.registered_or_uncertain_directory()
        if directory is None:
            admission.refuse(error)
        else:
            error.run_directory = directory
        raise


def _run(admission, profile, scenario_file, fault, restart_idle_mo2, order, driver_backend, input_backend,
         input_pins=None, launch_notice=None, terminal_sink=None):
    from . import executor_sources, run_inputs

    package = Path(__file__).parent
    expected = {}
    if input_pins is not None:
        admission.stage = 'dispatch_inputs'
        expected = run_inputs.validate(input_pins)
    admission.stage = 'scenario_read'
    scenario_bytes = Path(scenario_file).read_bytes()
    scenario_hash = run_inputs.scenario_bytes_sha256(scenario_bytes)
    admission.data['scenarioSha256'] = scenario_hash
    if expected:
        admission.stage = 'dispatch_inputs'
        run_inputs.require(expected, {'scenarioBytesSha256': scenario_hash})
    admission.stage = 'scenario_decode'
    scenario = json.loads(scenario_bytes.decode('utf-8-sig'))
    admission.stage = 'executor_sources'
    source_snapshot = executor_sources.read(package)
    source_catalogue = executor_sources.catalogue(source_snapshot)
    executor_sources.require_compiled(package, source_catalogue)
    if expected:
        admission.stage = 'dispatch_inputs'
        observed = run_inputs.fingerprints(P.snapshot(), scenario, scenario_hash, source_catalogue)
        run_inputs.require(expected, observed)

    def require_current_sources(reason):
        try:
            executor_sources.require_current(package, source_catalogue, reason)
        except ValueError as error:
            raise Blocked(str(error)) from error

    admission.stage = 'scenario_validate'
    from .scenarios import validate
    validate(scenario, P.value)
    admission.stage = 'boundary_plan'
    from . import boundary_collection
    if 'boundary_collection' in P.value:
        boundary_collection.validate(P.value['boundary_collection'], scenario, scenario_hash)
    admission.stage = 'restart_plan'
    from .restart_budget import plan as restart_plan
    restart_budget = restart_plan(scenario)
    admission.stage = 'fixture_pins'
    fixture = scenario.get('fixture')
    if fixture:
        folder = P.fixture_dir or P.profiles / profile / 'saves'
        for ext in ('ess', 'skse'):
            file = folder / (fixture['saveStem'] + '.' + ext)
            if not file.is_file() or sha(file) != fixture[ext + 'Sha256']:
                raise Blocked('Missing or changed authorized fixture: ' + str(file))
    admission.stage = 'edition_and_backend'
    from .editions import input_route, target, validate_initial_world, validate_scenario
    selected = target(P.snapshot())
    if launch_notice is not None:
        from .dashboard import require_turn
        admission.stage = 'launch_board'
        require_turn(*launch_notice, selected['edition'])
    driver_backend, input_backend = input_route(P.snapshot(), driver_backend, input_backend)
    validate_scenario(P.snapshot(), scenario, driver_backend, input_backend)
    validate_initial_world(scenario)
    photography_config = P.value.get('photography', {})
    se_photography_policy = photography_config.get('seReadback')
    if se_photography_policy:
        from .photography import readback_steps
        photo_operations = readback_steps([*scenario.get('steps', []), *scenario.get('postSteps', [])])
    else:
        photo_operations = set()
    if selected['edition'] == 'se' and fault == 'while-held':
        raise Blocked('The while-held fault requires a physical VR probe')
    if scenario.get('allowBackgroundVR') and (input_backend != 'driver' or driver_backend != 'file'):
        raise Blocked('allowBackgroundVR requires the physical file-adapter backend')
    if input_backend == 'driver' and driver_backend != 'file':
        raise Blocked('Physical frame control requires the file adapter driver')
    admission.stage = 'extension_inputs'
    from . import test_extension
    extension_plan, extension_sources = test_extension.prepare(P.snapshot(), scenario)
    admission.stage = 'provider_plan'
    from .provider_plan import validate as validate_provider_plan
    validate_provider_plan(P.snapshot(), scenario, extension_plan)
    from .qualification_run import canonical_scenario
    qualifying = canonical_scenario(selected['edition'], scenario)
    expected_profile = run_inputs.PROFILE_FIELD in expected
    if expected_profile and not qualifying:
        raise Blocked('Approved profile fingerprint requires an exact full-cycle qualification scenario')
    if qualifying:
        from .qualification_inputs import plan as qualification_plan
        admission.stage = 'qualification_inputs'
        qualification_plan(P.snapshot(), scenario, extension_plan)
        if selected['edition'] == 'vr':
            verified_driver_build()
            stock_driver_archive()
    admission.stage = 'startup_policy'
    if selected['edition'] == 'vr':
        from .vr_startup import require_configuration
        require_configuration(P.snapshot())
    requested_configuration = P.snapshot()
    admission.stage = 'prior_recovery'
    recover()
    configure(requested_configuration)
    from .command_endpoint import managed_endpoint
    from contextlib import ExitStack
    admission.stage = 'session_lock'
    with ExitStack() as stack:
        stack.enter_context(native.SessionMutex())
        if launch_notice is not None:
            admission.stage = 'launch_board'
            admission.data['launchNotice'] = require_turn(*launch_notice, selected['edition'])
        admission.stage = 'command_endpoint'
        endpoint = stack.enter_context(managed_endpoint(P.value.get('interactive_session')))
        admission.stage = 'preflight'
        info = (preflight(profile, restart_idle_mo2, qualification=True) if qualifying
                else preflight(profile, restart_idle_mo2))
        if qualifying:
            from .qualification_inputs import profile_input_sha256, profile_inputs_from_preflight
            from .qualification_modules import preflight_pins

            admission.stage = 'qualification_preflight'
            if expected_profile:
                approved_profile = profile_inputs_from_preflight(P.snapshot(), selected['edition'], extension_plan, info)
                field = run_inputs.PROFILE_FIELD
                observed[field] = profile_input_sha256(approved_profile)
                run_inputs.require(expected, {field: observed[field]})
            else:
                preflight_pins(P.snapshot(), selected['edition'], extension_plan, info)
        admission.stage = 'run_state'
        run_id = time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
        directory = RUNS / run_id
        directory.mkdir(parents=True)
        state = {'id': run_id, 'runner': native.identity(os.getpid()), 'heartbeat': time.time(),
                 'deadline': time.time() + 180, 'snapshots': [], 'owned': [], 'launchIntents': {},
                 'preflight': info, 'checks': [], 'done': False, 'restored': False, 'setupStarted': False,
                 'admissionId': admission.data['requestId'],
                 'configuration': P.snapshot(), 'scenario': scenario, 'scenarioHash': scenario_hash}
        state['fault'] = fault
        state['gameEdition'] = selected['edition']
        state['ownedGameRestartBudget'] = restart_budget
        source = directory / 'executor-source'
        source.mkdir()
        executor_sources.preserve(source, source_snapshot)
        state['executorHashes'] = source_catalogue
        if expected:
            state['dispatchInputs'] = run_inputs.recorded(observed, expected)
        if expected_profile:
            state['qualificationProfileInputs'] = approved_profile
        if qualifying and selected['edition'] == 'vr':
            state['qualificationDriverArchiveSha256'] = DRIVER_ZIP_HASH
        state['driverBackend'] = driver_backend
        state['inputBackend'] = input_backend
        if launch_notice is not None:
            state['launchNotice'] = admission.data['launchNotice']
        if order:
            state['order'] = order
        session = Session(directory, state)
        test_extension.preserve(session, extension_plan, extension_sources)
        if endpoint is not None:
            admission.stage = 'command_endpoint'
            session.command_endpoint = endpoint
            state['commandEndpoint'] = endpoint.check()
            session.log('command-endpoint-ready', phase='before-setup', **state['commandEndpoint'])
        admission.stage = 'run_state'
        admission.pending_directory = directory
        session.save()
        admission.run_directory = directory
        heartbeat = None
        scenario_started = False
        from . import run_outcomes
        try:
            run_outcomes.start(session, 'initialization')
            session.phase('initialize-run-evidence', 30)
            (directory / 'scenario.json').write_bytes(scenario_bytes)
            boundary_collection.initialize(session, P.value.get('boundary_collection'))
            session.phase('start-independent-guardian', 30)
            from .guardian_startup import start as start_guardian
            start_guardian(session)
            session.phase('start-run-heartbeat', 15)
            heartbeat = threading.Thread(target=session.heartbeat, daemon=True)
            heartbeat.start()
            require_current_sources('Executor source changed before setup')
            run_outcomes.start(session, 'setup')
            state['setupStarted'] = True
            session.save()
            session.setup()
            if fault == 'after-setup':
                os._exit(99)  # Acceptance test: guardian must restore without finally.
            if endpoint is not None:
                session.state['commandEndpoint'] = endpoint.check()
                session.log('command-endpoint-ready', phase='before-launch', **session.state['commandEndpoint'])
            run_outcomes.start(session, 'launch')
            session.launch()
            if session.state.get('rootBuilder'):
                from . import root_builder
                root_builder.verify_started(session)
            require_current_sources('Executor source changed during startup; rerun with stable sources')
            if fault == 'after-ready':
                os._exit(99)  # Recovery acceptance with the actual game and compositor alive.
            from .scenarios import execute
            # Common launch/loading is platform work, before subject actions.
            from .bootstrap import prepare_gameplay
            run_outcomes.start(session, 'readiness')
            prepare_gameplay(session, scenario)
            run_outcomes.start(session, 'qualification')
            from .api_contract import qualify_declared_capabilities, qualify_inventory_equipment
            qualify_declared_capabilities(session)
            from .vr_save_mapping import qualify as qualify_vr_save_mapping
            qualify_vr_save_mapping(session)
            qualify_inventory_equipment(session, scenario)
            from .game_wait import qualify_scenario as qualify_game_wait
            qualify_game_wait(session, scenario)
            from .engine_hit_witness import qualify_scenario as qualify_engine_hit
            qualify_engine_hit(session, scenario)
            from .se_motion import qualify_scenario as qualify_motion_hold
            qualify_motion_hold(session, scenario)
            from .se_look import qualify_scenario as qualify_gameplay_aim
            qualify_gameplay_aim(session, scenario)
            from .vr_control import qualify_probe as qualify_vr_driver
            qualify_vr_driver(session, scenario)
            if photo_operations:
                from .se_photography import require as qualify_se_photography
                capture_provider = photography_config['captureProvider'] if 'capture_fixture_photo' in photo_operations else None
                qualify_se_photography(session, se_photography_policy, capture_provider)
            if P.value.get('inspect_dependencies'):
                from .inspect_dependencies import require as require_inspect_dependencies
                session.phase('qualify-inspect-dependencies', 25)
                require_inspect_dependencies(session, time.monotonic() + 20)
            if extension_plan:
                session.phase('qualify-test-extensions', 35)
                try:
                    test_extension.qualify(session, time.monotonic() + 30)
                except Exception as error:
                    session.log('test-extension-admission-refused', planSha256=state['testExtensionPlanSha256'],
                                errorType=type(error).__name__, reason=str(error))
                    raise Blocked(f'Test extension capability admission failed: {error}') from error
            from .platform import initialize_controllers
            initialize_controllers(session, P.snapshot())
            if qualifying:
                from .qualification_modules import capture as retain_qualification_modules
                session.phase('retain-full-cycle-loaded-modules', 35)
                try:
                    module_proof = retain_qualification_modules(session, selected['edition'])
                except (OSError, RuntimeError, ValueError) as error:
                    session.log('qualification-module-proof-refused', reason=str(error))
                    raise Blocked('Full-cycle module evidence unavailable: ' + str(error)) from error
                session.log('qualification-modules-retained', **module_proof)
                if selected['edition'] == 'vr':
                    from .vr_grip_observation import admit as admit_vr_grip_observer
                    session.phase('qualify-vr-grip-observer', 25)
                    try:
                        admit_vr_grip_observer(session, module_proof)
                    except (OSError, RuntimeError, TypeError, KeyError, ValueError, AssertionError) as error:
                        raise Blocked('VR grip geometry capability unavailable: ' + str(error)) from error
            require_current_sources('Executor source changed before subject dispatch')
            run_outcomes.start(session, 'scenario')
            scenario_started = True
            execute(session, scenario)
            if P.value.get('interactive_session'):
                from .interactive import run as interactive_run
                run_outcomes.start(session, 'interactive')
                interactive_result = interactive_run(session, P.value['interactive_session'])
                if interactive_result.get('uncertainCommandIds'):
                    raise Blocked('Manual owner finished with uncertain command outcomes; inspect retained evidence; no replay')
            from .actor_scene import finish_captures
            run_outcomes.start(session, 'evidence')
            finish_captures(session)
            require_current_sources('Executor source changed during the scenario; evidence needs a stable rerun')
            session.state['result'] = 'passed'
            run_outcomes.complete(session)
        except Blocked as e:
            session.state.update(result='blocked', reason=str(e))
            run_outcomes.fail(session, e, 'blocked')
            session.log('execution-blocked', exceptionType=type(e).__name__)
        except Exception as e:
            session.state.update(result='failed', reason=str(e))
            run_outcomes.fail(session, e, 'failed')
            session.log('exception', exceptionType=type(e).__name__, trace=traceback.format_exc())
        except BaseException as e:
            session.state.update(result='failed', reason=str(e) or type(e).__name__)
            run_outcomes.fail(session, e, 'interrupted')
            raise
        finally:
            if scenario_started and 'result' in session.state:
                session.state['scenarioResult'] = session.state['result']
                session.state['scenarioReason'] = session.state.get('reason')
            try:
                run_outcomes.start(session, 'cleanup')
                session.cleanup()
            except Exception as e:
                session.state.update(result='failed', reason=((session.state.get('reason') or '') + '; cleanup: ' + str(e)).lstrip('; '))
                run_outcomes.fail(session, e, 'failed')
                session.log('cleanup-error', trace=traceback.format_exc())
            else:
                run_outcomes.complete(session)
            session.finished.set()
            if heartbeat is not None and heartbeat.ident is not None:
                session.finish_heartbeat(heartbeat)
            session.state['done'] = session.state.get('restored', False)
            session.save()
            session.report()
            session.reopen_mo2()
        terminal = {'run': str(directory), 'admissionId': state['admissionId'], 'result': session.state['result'],
                    'restored': session.state['restored'], 'reason': session.state.get('reason', '')}
        if terminal_sink is None:
            print(json.dumps(terminal), flush=True)
        else:
            terminal_sink(terminal, session.state)
        return 0 if session.state['result'] == 'passed' and session.state['restored'] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog='skyrim-autotest', description=__doc__)
    subs = parser.add_subparsers(dest='command', required=True)
    for name in ('preflight', 'run'):
        item = subs.add_parser(name)
        item.add_argument('--profile', required=True)
        if name == 'run':
            item.add_argument('--scenario', type=Path, required=True)
            item.add_argument('--json', action='store_true', help='Write the terminal JSON to stdout and progress to stderr')
            item.add_argument('--expected-inputs', type=Path, help='JSON containing the approved run input pins')
            item.add_argument('--board-db', type=Path, help='Require an eligible request on this standalone launch board')
            item.add_argument('--launch-attempts', type=int, choices=range(1, 6),
                              help='Board launch attempts including the first (default 3)')
            item.add_argument('--board-id', help='Existing launch request ID')
            item.add_argument('--board-requester', help='Requester that posted the launch request')
            item.add_argument('--fault', choices=['after-setup', 'after-ready', 'while-held'])
            item.add_argument('--driver-backend', choices=['file', 'devkit', 'none', 'hardware'])
            item.add_argument('--input-backend', choices=['driver', 'devbench'], help='Compare injection with the same staged driver; default for legacy VR is the virtual file driver')
        item.add_argument('--restart-idle-mo2', action='store_true', help='Gracefully restart an idle MO2 and reopen it with its original settings after the test')
    subs.add_parser('recover')
    subs.add_parser('status')
    item = subs.add_parser('guardian')
    item.add_argument('directory', type=Path)
    item.add_argument('nonce', nargs='?')
    args = parser.parse_args(argv)
    if args.command == 'preflight':
        from .admission_receipts import Admission
        admission = Admission(P.snapshot(), args.profile, 'preflight')
        try:
            with native.SessionMutex():
                admission.stage = 'preflight'
                result = preflight(args.profile, args.restart_idle_mo2)
        except (Exception, KeyboardInterrupt) as error:
            admission.refuse(error)
            raise
        print(json.dumps(result, indent=2))
    elif args.command == 'run':
        launch_notice = (args.board_db, args.board_id, args.board_requester)
        if any(value is None for value in launch_notice):
            if any(value is not None for value in launch_notice):
                parser.error('--board-db, --board-id and --board-requester must be supplied together')
            launch_notice = None
        if args.launch_attempts is not None and launch_notice is None:
            parser.error('--launch-attempts requires a board request')
        from .run_inputs import validate
        input_pins = validate(read_json(args.expected_inputs)) if args.expected_inputs is not None else None
        progress = _progress_to_stderr.set(args.json)
        try:
            if launch_notice is not None:
                from .launch_attempts import run_on_board
                from .editions import target

                def once():
                    rows = []
                    run(args.profile, args.scenario, args.fault, args.restart_idle_mo2,
                        driver_backend=args.driver_backend, input_backend=args.input_backend,
                        input_pins=input_pins, launch_notice=launch_notice,
                        terminal_sink=lambda result, state: rows.append((result, state)))
                    return rows[0]

                try:
                    result = run_on_board(launch_notice, target(P.snapshot())['edition'], args.scenario,
                                          once, args.launch_attempts or 3)
                except (ValueError, OSError) as error:
                    if not hasattr(error, 'admission') and not hasattr(error, 'run_directory'):
                        from .admission_receipts import Admission
                        notice_admission = Admission(P.snapshot(), args.profile, 'run')
                        notice_admission.stage = 'launch_board'
                        notice_admission.refuse(error)
                    raise
                print(json.dumps(result), flush=True)
                return 0 if result['result'] == 'passed' and result['restored'] else 1
            return run(args.profile, args.scenario, args.fault, args.restart_idle_mo2, driver_backend=args.driver_backend,
                       input_backend=args.input_backend, input_pins=input_pins, launch_notice=launch_notice)
        finally:
            _progress_to_stderr.reset(progress)
    elif args.command == 'guardian':
        guardian(args.directory, args.nonce)
    elif args.command == 'recover':
        recover()
    else:
        for file in sorted(RUNS.glob('*/result.json')):
            result = read_json(file)
            print(json.dumps({k: result.get(k) for k in ('id', 'result', 'reason', 'restored')}))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (Blocked, native.Busy) as e:
        print(json.dumps({'result': 'blocked', 'reason': str(e)}))
        sys.exit(2)
