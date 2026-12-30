"""Local agent API. The host chooses the profile and paths, the agent submits scenarios.

The isolated runner remains the process owner. A caller cannot use MCP to set
CLI flags, run shell commands, replace a configuration or choose another game.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from uuid import uuid4

from . import __version__, agent_tools, component_selection, installation, model_guide, run_inputs
from .command_bus import BusError, external_path
from .command_bus_mcp import StdioBridge, serve_local
from .storage import atomic_write, json_checks, read_json

RUN_ID = re.compile(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}")


def _entry():
    root = Path(__file__).resolve().parents[1]
    path = root / 'run.py'
    if not path.is_file() and root.name == 'main' and root.parent.name == 'src':
        path = root.parents[2] / 'tools/build/run.py'
    if not path.is_file():
        raise ValueError('Use the installed Autotest core or the full developer kit')
    return [sys.executable, '-I', '-B', '-X', 'utf8', str(path)]


def _decode(raw):
    value = json.loads(raw.decode('utf-8-sig'), **json_checks())
    if type(value) is not dict:
        raise ValueError('Expected one JSON object')
    return value


def _read(*args):
    """One isolated, non-game invocation. No process-global runner configuration."""
    result = subprocess.run([*_entry(), *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    if not result.stdout:
        raise ValueError('Autotest could not read the requested setup. Check the host arguments.')
    reply = _decode(result.stdout)
    if result.returncode:
        raise ValueError(reply.get('reason') or 'Setup or scenario check failed')
    return reply


def _binding(pins):
    result = run_inputs.validate(pins)
    if set(result) != {'schemaVersion', *run_inputs.FIELDS}:
        raise ValueError('Incomplete check result')
    return result


class Agent:
    """One local client. Use a distinct work directory per project."""

    def __init__(self, *, work, profile, mo2=None, runtime=None, configuration=None, scenario=None,
                 edition=None, mode='script', requester='Autotest API', queue_timeout=1800):
        if (not isinstance(profile, str) or not profile.strip() or profile in ('.', '..')
                or any(c in profile for c in '/\\:\r\n\0')):
            raise ValueError('Choose one profile by name')
        if (not isinstance(requester, str) or not requester.strip() or mode not in ('agent', 'script')
                or type(queue_timeout) is not int or not 0 < queue_timeout <= sys.maxsize):
            raise ValueError('Invalid requester, interaction mode or queue timeout')
        if configuration and mo2:
            raise ValueError('Select either a host configuration or MO2 discovery')
        self.work = external_path(work, 'agent work directory')
        self.profile = profile
        self.mode = mode
        self.requester = requester
        self.timeout = queue_timeout
        self.mo2 = Path(mo2).resolve() if mo2 else None
        self.configuration = Path(configuration).resolve() if configuration else None
        self.scenario_file = Path(scenario).resolve() if scenario else None
        self.runtime = external_path(runtime, 'runtime') if runtime else None
        if not edition and self.configuration:
            edition = read_json(self.configuration)['game_edition']
        self.edition = edition or component_selection.default_edition()
        if self.edition not in component_selection.EDITIONS:
            raise ValueError('Select a supported edition')
        component_selection.require(self.edition)
        self.job = None
        self.process = None
        self.terminal = None
        self._lock = threading.Condition()

    def guide(self, *, section='all'):
        if section not in model_guide.SECTIONS:
            raise ValueError('Unknown guide section')
        args = ['guide', '--json', '--edition', self.edition]
        if section != 'all':
            args.extend(['--section', section])
        if section in ('all', 'setup') and installation.application() and not self.configuration:
            args.append('--profile=' + self.profile)
            if self.mo2:
                args.extend(['--mo2', str(self.mo2)])
        data = _read(*args)
        data['agent'] = dict(mode=self.mode, profile=self.profile, fixedScenario=bool(self.scenario_file))
        return data

    def example(self, name):
        return model_guide.example(self.edition, name)

    def _prepare(self, directory):
        args = ['--config', str(self.configuration)] if self.configuration else []
        args.extend(['connect', '--edition', self.edition, '--mode', self.mode,
                     '--profile=' + self.profile, '--directory', str(directory)])
        if self.mo2:
            args.extend(['--mo2', str(self.mo2)])
        if self.runtime or not self.configuration:
            args.extend(['--runtime', str(self.runtime or self.work / 'runtime')])
        connection = _read(*args)
        if (connection['profile'] != self.profile or connection['edition'] != self.edition
                or connection['mode'] != self.mode or Path(connection['configuration']) != directory / 'config.json'):
            raise ValueError('Configuration does not belong to this API session')
        return directory / 'config.json'

    def check(self, scenario=None):
        """Prepare private settings and return the exact four run pins. Never ask for a ticket."""
        with self._lock:
            if self.process and (not self.terminal or not self.terminal['readyForNext']):
                raise ValueError('Finish or verify recovery of the previous run first')
            self.job = self.process = self.terminal = None
            if self.scenario_file:
                if scenario is not None:
                    raise ValueError('The host already selected a scenario')
                raw = self.scenario_file.read_bytes()
                _decode(raw)
            elif type(scenario) is dict:
                raw = json.dumps(scenario, ensure_ascii=False, allow_nan=False).encode('utf-8')
            else:
                raise ValueError('Supply a scenario object or set --scenario on the host')
            key = uuid4().hex
            folder = self.work / key
            config = self._prepare(folder)
            path = folder / 'scenario.json'
            atomic_write(path, raw)
            report = _read('--config', str(config), 'config-check', '--scenario', str(path))
            if report.get('configurationValid') is not True or report.get('scenarioValid') is not True:
                raise ValueError('No valid scenario check')
            pins = _binding(report['runInputPins'])
            if pins['scenarioBytesSha256'] != run_inputs.scenario_bytes_sha256(raw):
                raise ValueError('Scenario changed during check')
            self.folder = folder
            self.run_root = Path(report['runtime']) / 'runs'
            self.pins = pins
            self.directory = self.identity = None
            self.job = key
            return dict(report, checkId=key, profile=self.profile, configuration=str(config))

    def _check_id(self, checkId):
        if not self.job or self.job != checkId:
            raise ValueError('Use the current checkId from a successful check')

    def start(self, checkId):
        """Exactly one dispatch per check, even on duplicate calls. No shell or retry."""
        with self._lock:
            self._check_id(checkId)
            if self.process is None:
                command = [*_entry(), '--config', str(self.folder / 'config.json'), 'run', '--json',
                           '--profile=' + self.profile, '--scenario', str(self.folder / 'scenario.json'),
                           '--expected-inputs-json', json.dumps(self.pins, separators=(',', ':')),
                           '--launch-attempts', '1', '--requester=' + self.requester,
                           '--queue-timeout', str(self.timeout)]
                self.before = (set(map(os.path.normcase, os.listdir(self.run_root)))
                               if self.run_root.is_dir() else set())
                self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                stderr=subprocess.PIPE)
                # Drain both pipes, including after an MCP disconnect. The runner
                # keeps its own guardian, time limits and recovery obligations.
                threading.Thread(target=self._collect, name='Autotest result', daemon=False).start()
                if self.mode == 'agent' and os.name == 'nt':
                    from .native import identity
                    self.identity = identity(self.process.pid)
            return self.status(checkId)

    def _evidence(self, reply):
        """Return only check labels and outcomes. Never pass private game observations or configuration."""
        run = Path(reply['run'])
        if (run.parent != self.run_root or not RUN_ID.fullmatch(run.name) or os.path.normcase(run.name) in self.before
                or not reply.get('admissionId')):
            raise ValueError('Unexpected run path')
        path = external_path(run / 'result.json', 'owned result')
        if path.stat().st_nlink != 1:
            raise ValueError('Unexpected result link')
        verified = _decode(path.read_bytes())
        if (verified.get('id') != run.name or verified.get('admissionId') != reply['admissionId']
                or verified.get('dispatchInputs') != run_inputs.recorded(self.pins, self.pins)
                or verified.get('restored') is not reply['restored'] or verified.get('result') != reply['result']):
            raise ValueError('Unrelated result')
        checks = verified['checks']
        if type(checks) is not list:
            raise ValueError('Missing check results')
        counts, failures = Counter(), []
        for check in checks:
            if type(check) is not dict:
                raise ValueError('Missing check results')
            outcome = check.get('result', 'unknown')
            counts[str(outcome)] += 1
            if outcome != 'passed' and len(failures) < 10:
                failures.append(str(check.get('name', ''))[:200])
        return dict(runId=run.name, scenario=verified.get('scenarioResult'), checks=len(checks),
                    counts=dict(counts), firstUnsuccessful=failures,
                    gameExit=verified.get('outcomes', {}).get('game', {}).get('status'),
                    originalSaves=(verified.get('saveCustody') or {}).get('status'),
                    collectionComplete=verified.get('collectionComplete'),
                    restoreErrors=len(verified['restoreErrors']) if type(verified.get('restoreErrors')) is list else None)

    def _collect(self):
        done = dict(terminal=True, readyForNext=False, checkId=self.job)
        try:
            raw, _ = self.process.communicate()
            reply = _decode(raw)
            done.update(exitCode=self.process.returncode, result=reply)
            if reply.get('run'):
                evidence = self._evidence(reply)
                done['evidence'] = evidence
                closed = (reply.get('launchMode') == 'direct' or
                          (reply.get('launchMode') == 'queue' and reply.get('launchNoticeClosed') is True))
                done['readyForNext'] = closed and reply.get('restored') is True and evidence['restoreErrors'] == 0
            if reply.get('code') == 'queue_wait_expired':
                done['readyForNext'] = reply.get('queueWait', {}).get('withdrawn') is True
        except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
            done['error'] = 'No valid terminal receipt. Check the original runtime before a new launch.'
        with self._lock:
            self.terminal = done
            self._lock.notify_all()

    def _live(self):
        if (not self.identity or self.process.poll() is not None or not self.run_root.is_dir()):
            return None
        if self.directory:
            candidates = (self.directory,)
        else:
            candidates = (self.run_root / name for name in os.listdir(self.run_root)
                          if os.path.normcase(name) not in self.before)
        for entry in candidates:
            if not RUN_ID.fullmatch(entry.name):
                continue
            try:
                state = read_json(external_path(entry / 'state.json', 'owned run'))
            except (FileNotFoundError, PermissionError):
                continue
            if (type(state) is dict and type(state.get('configuration')) is dict
                    and state.get('id') == entry.name and state.get('runner') == self.identity
                    and state.get('dispatchInputs') == run_inputs.recorded(self.pins, self.pins)
                    and state.get('done') is False and state.get('configuration', {}).get('runtime') == str(self.run_root.parent)):
                self.directory = entry
                return state
        return None

    def status(self, checkId, *, waitMs=0):
        """Read once by default. Waiting neither issues commands nor extends a run."""
        deadline = time.monotonic() + agent_tools.wait_seconds(waitMs)
        with self._lock:
            while True:
                self._check_id(checkId)
                if self.terminal:
                    return deepcopy(self.terminal)
                data = dict(checkId=checkId, terminal=False, started=bool(self.process), interactive=False)
                if not self.process:
                    return data
                if self.mode == 'agent' and (state := self._live()):
                    data.update(runId=state['id'], phase=state.get('phase'),
                                interactive=type(state.get('interactiveSession')) is dict
                                and state['interactiveSession'].get('ready') is True
                                and str(state.get('phase')).startswith('interactive-'))
                remaining = deadline - time.monotonic()
                if remaining <= 0 or data['interactive']:
                    return data
                # The collector wakes script callers directly. Only an agent
                # hold also needs to check the runner's live file for readiness.
                self._lock.wait(min(remaining, .25) if self.mode == 'agent' else remaining)

    def _hold(self, checkId):
        if self.mode != 'agent' or not self.status(checkId).get('interactive'):
            raise ValueError('This job has no live agent session')
        return self.directory

    def action(self, checkId, event, action):
        from .agent_action import act
        if type(event) is not str or not event.strip():
            raise ValueError('Supply a unique event ID')
        with self._lock:
            return act(self._hold(checkId), event, action, 30)

    def finish(self, checkId):
        from .interactive import request_owner_finish
        with self._lock:
            return request_owner_finish(self._hold(checkId))


class AgentBridge(StdioBridge):
    server_info = {'name': 'skyrim-autotest', 'version': __version__}

    def __init__(self, bus, *, voice=None):
        if bus is None and voice is None:
            raise ValueError('Select an agent profile or a manual voice session')
        super().__init__(bus)
        self.voice = voice
        self._tools = agent_tools.registry(mode=bus.mode if bus else 'voice',
                                           fixed_scenario=bool(bus and bus.scenario_file), voice=voice)

    @staticmethod
    def document_root(value):
        """Count the eight JSON levels from the same root as a file-based scenario.

        The RPC envelope and every other field retain the ordinary limit.
        Byte limits, JSON checks and all tool validation apply to the whole call.
        """
        if type(value) is dict and value.get('method') == 'tools/call':
            params = value.get('params')
            if type(params) is dict and type(params.get('arguments')) is dict:
                if params.get('name') == 'autotest_check':
                    return params['arguments'].get('scenario')
                if params.get('name') == 'autotest_action':
                    return params['arguments'].get('action')

    def tools(self):
        return [tool.describe() for tool in self._tools.values()]

    def accepts(self, name):
        return name in self._tools

    def call(self, name, arguments):
        tool = self._tools.get(name)
        if tool is None:
            raise BusError('Unknown tool')
        tool.validate(arguments)
        try:
            return getattr(self.voice if tool.voice else self.bus, tool.method)(**arguments)
        except BusError:
            raise
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            raise BusError(str(error), getattr(error, 'code', 'autotest_error')) from error


def parser():
    cli = argparse.ArgumentParser(prog='skyrim-autotest api',
                                  description='Local MCP stdio for one MO2 test profile or supervised voice.')
    cli.add_argument('--profile', help='Required for script and agent modes')
    cli.add_argument('--work', required=True, type=Path, help='Private external settings and scenarios folder')
    cli.add_argument('--runtime', type=Path, help='External directory for managed runs and recovery')
    cli.add_argument('--mo2', type=Path)
    cli.add_argument('--edition', choices=component_selection.EDITIONS)
    cli.add_argument('--scenario', type=Path, help='Fix the scenario file instead of accepting inline scenarios')
    cli.add_argument('--mode', choices=('script', 'agent', 'voice'), default='script',
                     help='Voice mode has no game launch or profile tools')
    cli.add_argument('--voice-config', type=Path, help='Opt into voice with a private local settings file')
    cli.add_argument('--requester', default='Autotest API')
    cli.add_argument('--queue-timeout', type=int, default=1800)
    return cli


def main(argv, configuration=None):
    from contextlib import ExitStack

    cli = parser()
    args = vars(cli.parse_args(argv))
    settings = args.pop('voice_config')
    manual = args['mode'] == 'voice'
    if manual:
        if (not settings or configuration is not None
                or any(args[key] is not None for key in ('profile', 'mo2', 'runtime', 'scenario', 'edition'))):
            cli.error('Voice mode uses --work and --voice-config only')
        host = None
    else:
        if args['profile'] is None:
            cli.error('--profile is required for game modes')
        host = Agent(**args, configuration=configuration)
    with ExitStack() as stack:
        voice = None
        if settings:
            from .voice_session import VoiceSession
            voice = stack.enter_context(VoiceSession(settings, args['work'], manual=manual))
        serve_local(AgentBridge(host, voice=voice))
    return 0
