"""Durable technical refusals before an owned run exists."""
from hashlib import sha256
from json import JSONDecodeError
from pathlib import Path
import re
import time
import uuid

from .session_guard import Blocked, HTTPResponseError, ToolError
from .storage import atomic_json
from .editions import INITIAL_WORLD_REQUIREMENT


STAGES = {
    'scenario_read': 'The scenario file could not be read',
    'dispatch_inputs': 'The approved run inputs do not match executor intake',
    'executor_sources': 'The executor source catalogue could not be read',
    'scenario_decode': 'The scenario must be UTF-8 JSON',
    'game_wait_inputs': 'Check the Skyrim SE runtime and the pinned AutotestSEWait.dll for the wait scenario',
    'scenario_validate': 'The scenario fields or step route are invalid',
    'boundary_plan': 'Boundary collection does not match the selected scenario',
    'restart_plan': 'A stable restart plan could not be derived',
    'fixture_pins': 'The authorized ESS or SKSE fixture is missing or changed',
    'edition_and_backend': 'The selected edition, startup world or input backend is incompatible with this scenario',
    'launch_board': 'The launch board has no eligible request for the given ID, requester and edition',
    'extension_inputs': 'The declared test extension inputs could not be verified',
    'provider_plan': 'The selected DLL providers require inconsistent module fingerprints',
    'qualification_inputs': 'The full-cycle qualification inputs could not be verified',
    'startup_policy': 'The required startup policy could not be verified',
    'prior_recovery': 'Recovery of a previous session did not complete',
    'session_lock': 'The exclusive test session could not be acquired',
    'command_endpoint': 'The configured command endpoint could not be admitted',
    'preflight': 'The host, profile or runtime did not pass preflight',
    'qualification_preflight': 'The full-cycle profile or module fingerprints could not be verified',
    'run_state': 'The new run state could not be persisted',
}
REASONS = {
    'invalid_profile': 'The source profile name is invalid',
    'staged_plugin_pin': 'A staged plugin is missing or does not match its pinned hash',
    'missing_mo2': 'The configured Mod Organizer executable is missing',
    'missing_mo2_ini': 'The configured Mod Organizer INI is missing',
    'missing_game': 'The game executable for this edition is missing',
    'missing_loader': 'The SKSE loader for this edition is missing',
    'missing_modlist': 'The source profile modlist is missing',
    'loader_contract': 'The registered SKSE executable does not match the selected game',
    'foreign_session': 'A live MO2, Skyrim or SteamVR session blocks ownership',
    'foreign_mo2': 'The running MO2 belongs to a different installation',
    'mo2_busy': 'MO2 still owns an active or launched process',
    'missing_required_mods': 'Required mods are disabled or missing in the source profile',
    'root_builder': 'The configured Root Builder policy could not be verified',
    'missing_steamvr_custody': 'VR requires vr_process_custody. Run prepare-vr and add its output to the VR configuration',
    'steamvr': 'The configured SteamVR runtime or input profile could not be verified',
    'steam_client': 'Opt-in Steam restoration requires one unchanged configured Steam client',
    'steam_client_temp': 'Steam requires persistent TEMP and TMP directories outside the runtime, game and MO2',
    'steam_active_apps': 'Steam still reports running applications after waiting for the previous game to exit',
    'steam_inventory': 'Steam client identity, helper ancestry or running-app data could not be verified',
    'runner_alive': 'A prior runner is still alive and keeps ownership',
    'missing_initial_world': 'Declare a gameplay cell, pinned save or explicit New Game',
    'startup_screen_as_world': 'VRPlayroom01 is a startup screen',
    'owned_save_not_authorized': 'The scenario requires allow_owned_save_load:true',
    'skyrim_se_required': 'The se-gameplay domain requires Skyrim SE',
}
STATIC_VALIDATION = {
    'Gameplay scenario requires an initial cell or pinned save': 'missing_initial_world',
    INITIAL_WORLD_REQUIREMENT: 'missing_initial_world',
    'VRPlayroom01 is a startup screen, not a gameplay cell': 'startup_screen_as_world',
    'Scenario owned-save operations require allow_owned_save_load:true': 'owned_save_not_authorized',
    'The se-gameplay domain requires the Skyrim SE target': 'skyrim_se_required',
}
BRIDGE_ROUTES = {'procs', 'ping', 'session', 'profiles/capabilities'}


def failure(stage, error):
    from . import native
    from .queue_client import queued
    from .run_inputs import InputMismatch

    result = {'code': stage, 'reason': STAGES[stage], 'exceptionType': type(error).__name__}
    if queued(error):
        result.update(code='launch_queued', reason=str(error), position=error.position)
    elif isinstance(error, InputMismatch):
        result.update(inputField=error.field, expectedSha256=error.expected, observedSha256=error.observed)
    elif isinstance(error, HTTPResponseError):
        result.update(code='http_failure', reason='A required endpoint returned an HTTP error', httpStatus=error.status)
        if error.route in BRIDGE_ROUTES:
            result['route'] = error.route
    elif isinstance(error, ToolError):
        result.update(code='tool_failure', reason='A required tool returned an error')
    elif isinstance(error, native.Busy):
        result.update(code='session_busy', reason='Another Autotest runner or recovery owns the session mutex')
    elif isinstance(error, JSONDecodeError):
        result.update(code='invalid_json', line=error.lineno, column=error.colno)
    elif isinstance(error, OSError):
        for key in ('errno', 'winerror'):
            value = getattr(error, key, None)
            if type(value) is int:
                result[key] = value
    elif isinstance(error, KeyboardInterrupt):
        result.update(code='interrupted', reason='The operator interrupted executor admission')
    elif isinstance(error, (ValueError, Blocked)):
        code = error.admission_code if isinstance(error, Blocked) else STATIC_VALIDATION.get(str(error))
        if code in REASONS:
            result.update(code=code, reason=REASONS[code])
    return result


class Admission:
    def __init__(self, configuration, profile, command, order=None):
        from .config import REQUIRED

        edition = configuration.get('game_edition', 'vr')
        required = REQUIRED - ({'openvr_paths'} if edition == 'se' else set())
        self.runtime = Path(configuration['runtime']) if required <= configuration.keys() else None
        self.run_directory = None
        self.pending_directory = None
        self.stage = 'scenario_read' if command == 'run' else 'session_lock'
        self.data = {'schemaVersion': 1, 'requestId': uuid.uuid4().hex, 'command': command,
                     'edition': edition, 'startedAt': time.time()}
        if isinstance(profile, str):
            self.data['profileSha256'] = sha256(profile.encode('utf-8', errors='surrogatepass')).hexdigest()
        order_id = order.get('id') if isinstance(order, dict) else None
        if isinstance(order_id, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', order_id):
            self.data['orderId'] = order_id

    def registered_or_uncertain_directory(self):
        if self.run_directory is not None or self.pending_directory is None:
            return self.run_directory
        # The process can receive an interrupt after replace succeeds but before
        # Session.save returns. An unreadable state also requires reconciliation.
        try:
            (self.pending_directory / 'state.json').stat()
        except FileNotFoundError:
            return None
        except OSError:
            pass
        return self.pending_directory

    def refuse(self, error):

        diagnosis = failure(self.stage, error)
        details = {'requestId': self.data['requestId'], 'stage': self.stage, 'failure': diagnosis}
        error.admission = details
        if self.runtime is None:
            return
        path = self.runtime / 'admission-receipts' / (self.data['requestId'] + '.json')
        receipt = dict(self.data, stage=self.stage, finishedAt=time.time(), failure=diagnosis,
                       runRegistered=False, gameLaunchDispatched=False, subjectStarted=False)
        try:
            atomic_json(path, receipt)
        except Exception as write_error:
            details['receiptWriteError'] = type(write_error).__name__
        else:
            details['receipt'] = str(path)
