"""Certify a previous Windows boot for the VR 0.5.1 manual recovery path.

Run with the installed VR executor's isolated Python. No argument can launch a
game, close a process, restore a snapshot or change a Launch Queue ticket.
Only --record with a matching check digest appends evidence to this one run.
"""
import argparse
from copy import deepcopy
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from types import SimpleNamespace

ROOT = Path(r'D:\Skyrim Modding')
TICKS = 10_000_000
EPOCH = 11644473600 * TICKS
SKEW = 5 * TICKS
BASIS = 'recovery-previous-windows-boot-v1'
# A later manual recovery may have updated stateSavedAt. Neither this field
# nor a run directory name is evidence for the age of a process.
BOOT_QUERY = r"""
$ErrorActionPreference='Stop'
$boot=(Get-CimInstance -ClassName Win32_OperatingSystem -Property LastBootUpTime).LastBootUpTime
$event=Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-General';Id=12} -MaxEvents 1
$start=@(([xml]$event.ToXml()).Event.EventData.Data | Where-Object {$_.Name -eq 'StartTime'})
if ($start.Count -ne 1 -or $event.Id -ne 12 -or $event.ProviderName -ne 'Microsoft-Windows-Kernel-General') {throw 'boot event'}
$t=[DateTimeOffset]::Parse($start[0].'#text',[Globalization.CultureInfo]::InvariantCulture)
[Console]::WriteLine((@($boot.ToFileTimeUtc(),$t.UtcDateTime.ToFileTimeUtc(),$event.RecordId,$event.TimeCreated.ToFileTimeUtc()) -join ','))
"""


class Refusal(ValueError):
    """A diagnostic that contains no configuration or ticket secret."""


def require(ok, why):
    if not ok:
        raise Refusal(why)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode()


def ordinary(path, *, directory=False):
    """Only operate on local workspace paths without redirects or aliases."""
    path = Path(path)
    require(path.is_absolute() and path.is_relative_to(ROOT) and '..' not in path.parts
            and all(':' not in name and not name.endswith((' ', '.')) for name in path.parts[1:]),
            'Expected an absolute workspace path')
    for part in (path, *path.parents):
        if part == ROOT.parent:
            break
        require(not (part.lstat().st_file_attributes & 0x400), 'Redirected workspace input')
    require(path.resolve(strict=True) == path, 'Workspace path changed')
    require(path.is_dir() if directory else path.is_file() and path.stat().st_nlink == 1,
            'Unexpected directory, shared file or missing input')
    return path


def filetime(seconds):
    require(type(seconds) in (float, int) and math.isfinite(seconds) and seconds > 0,
            'Missing or invalid timestamp')
    return EPOCH + round(seconds * TICKS)


def verified_boot(cim, start, record, logged, now, uptime):
    require(all(type(x) is int and x > 0 for x in (cim, start, record, logged, now, uptime)),
            'Incomplete Windows boot evidence')
    require(EPOCH < start <= logged <= now and start < now and
            abs(start - cim) <= TICKS and abs(start - (now - uptime)) <= SKEW,
            'Windows boot event, CIM and uptime disagree')
    return dict(cimFileTime=cim, kernelStartFileTime=start, kernelRecordId=record,
                kernelEventFileTime=logged, observedFileTime=now, uptime100ns=uptime)


def boot_sample():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    system = ctypes.create_unicode_buffer(32768)
    require(0 < kernel.GetSystemDirectoryW(system, len(system)) < len(system), 'System directory unavailable')
    powershell = Path(system.value) / 'WindowsPowerShell/v1.0/powershell.exe'
    tmp = ordinary(ROOT / 'Local/tmp', directory=True)
    result = subprocess.run([str(powershell), '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', BOOT_QUERY],
                            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                            env=dict(os.environ, TEMP=str(tmp), TMP=str(tmp)), timeout=25)
    require(result.returncode == 0 and re.fullmatch(rb'\d+,\d+,\d+,\d+', result.stdout.strip()),
            'Cannot verify CIM and Kernel-General event 12 on this host')
    kernel.GetTickCount64.restype = ctypes.c_ulonglong
    return verified_boot(*map(int, result.stdout.strip().split(b',')),
                         time.time_ns() // 100 + EPOCH, kernel.GetTickCount64() * 10_000)


def absent(kernel, pid):
    # A failed identity lookup alone includes permission failures. Require
    # ERROR_INVALID_PARAMETER for a previously valid PID on both passes.
    ctypes.set_last_error(0)
    handle = kernel.OpenProcess(0x1000 | 0x00100000, False, pid)
    error = ctypes.get_last_error()
    if handle:
        kernel.CloseHandle(handle)
        raise Refusal('Original PID is queryable or reused')
    require(error == 87, 'OpenProcess did not prove absence (error %d)' % error)


def inventory_check(api, pids):
    rows = api.custody.inventory(api.native.processes())
    require(0 in rows and rows[0]['name'] == '[System Process]' and 4 in rows and
            rows[4]['name'].casefold() == 'system' and os.getpid() in rows,
            'No full host inventory (sandbox or unavailable system processes)')
    forbidden = api.runner.GAME_NAMES | api.runner.VR_ACTIVE_NAMES | set(api.custody.IMAGES) | {'modorganizer.exe'}
    require(not (pids & rows.keys()) and
            not any(row['name'].casefold() in forbidden for row in rows.values()),
            'A recorded PID or conflicting game, MO2 or SteamVR process is present')
    return len(rows)


def sample(api, pids):
    boot = boot_sample()
    first = inventory_check(api, pids)
    for pid in sorted(pids):
        absent(api.native.K, pid)
    second = inventory_check(api, pids)
    return dict(boot=boot, inventorySizes=[first, second], openProcessError=87, pids=sorted(pids))


def validate_samples(samples, identities, timestamps):
    require(len(samples) == 2, 'Two independent passes required')
    a, b = (v['boot'] for v in samples)
    require(all(a[k] == b[k] for k in ('cimFileTime', 'kernelStartFileTime', 'kernelRecordId', 'kernelEventFileTime'))
            and b['observedFileTime'] > a['observedFileTime'] and b['uptime100ns'] > a['uptime100ns'],
            'Windows boot evidence changed')
    upper = min(a['cimFileTime'], a['kernelStartFileTime']) - SKEW
    require(all(EPOCH < ident['birth'] < upper for ident in identities) and
            all(filetime(t) < upper for t in timestamps),
            'Not all process births and original launch evidence predate this Windows boot')
    pids = sorted(i['pid'] for i in identities)
    require(len(set(pids)) == len(pids) and all(v['pids'] == pids and v['openProcessError'] == 87
            and len(v['inventorySizes']) == 2 and min(v['inventorySizes']) >= 3 for v in samples),
            'Incomplete or ambiguous process evidence')


def validate_ledger(api, state, ready, executable):
    vc = api.custody
    cfg, start = state['configuration'], state['guardianStartup']
    runner, guardian = vc.identity(state['runner']), vc.identity(start['identity'])
    require(start['status'] == 'ready' and start['pid'] == guardian['pid']
            and re.fullmatch('[0-9a-f]{32}', start['nonce'])
            and ready == dict(schemaVersion=1, runId=state['id'], nonce=start['nonce'],
                              runner=runner, guardian=guardian)
            and Path(guardian['path']) == Path(runner['path']) == executable,
            'Guardian, runner or executor mismatch')
    lineage = state['launchLineage']
    dispatch = state.get('vrSkseDispatch')
    require(isinstance(dispatch, dict) and api.lineage.matches_dispatch_operation(dispatch, lineage)
            and lineage['runId'] == state['id'] and lineage['status'] == 'admitted'
            and not api.lineage.recovery_uncertainty(state), 'Unresolved launch lineage')
    certificate = lineage['certificate']
    require(certificate['noRestartOrReplay'] is True
            and all(api.lineage._same(certificate[k]['game'], state['game'])
                    for k in ('proof', 'initialNative', 'finalNative'))
            and api.lineage._same(certificate['proof']['loader'], lineage['loader']),
            'Missing the admitted game and loader certificate')
    intents = state['launchIntents']
    require(set(intents) == {'mo2', 'vr', 'game'} and
            start['requestedAt'] <= start['readyAt'] <= intents['mo2']['at'] <=
            intents['vr']['at'] <= intents['game']['at'], 'Invalid launch order')
    require(runner['birth'] <= guardian['birth'] <= filetime(start['readyAt']),
            'Guardian lifetime is inconsistent with its readiness')
    actors = [runner, guardian]
    vr = []
    roles = {'mo2': (lineage['manager'], Path(cfg['mo2_exe'])),
             'loader': (lineage['loader'], Path(cfg['game']) / 'sksevr_loader.exe'),
             'game': (state['game'], Path(cfg['game']) / 'SkyrimVR.exe')}
    for item in state['owned']:
        role, ident = item['role'], vc.identity(item['identity'])
        actors.append(ident)
        require(role in ('mo2', 'loader', 'game', 'vr'), 'Unsupported process role')
        intent = intents['game' if role == 'loader' else role]
        require(ident['birth'] >= filetime(intent['at']) and runner['birth'] <= ident['birth'],
                'Owned process predates its launch intent')
        if role == 'vr':
            vr.append(ident)
        else:
            require(role in roles and roles.pop(role) == (ident, Path(ident['path'])),
                    'Missing or mismatched launch identity')
    pids = {i['pid'] for i in actors}
    require(not roles and vr and len(pids) == len(actors) and max(pids) <= 0xffffffff,
            'Incomplete or duplicate process ledger')

    custody = state['vrProcessCustody']
    policy = vc.configuration(vc._policy(SimpleNamespace(state=state)))
    require(custody['mode'] == vc.MODE and not custody['shutdownIntents']
            and 'shutdownDeadline' not in custody
            and vc.preflight(cfg['vr_process_custody'], state['preflight']['runtime'])
            == state['preflight']['vrProcessCustody'], 'Changed SteamVR inputs or pending shutdown')
    expected = vc.catalogue(policy)
    members = custody['members']
    require([m['identity'] for m in members] == vr, 'SteamVR membership differs from owned ledger')
    for number, member in enumerate(members):
        name, ident, parent = member['name'], member['identity'], member['parent']
        require(name in expected and vc.normalized(ident['path']) == expected[name]
                and member['imageSha256'] == policy['images'][name]
                and member['kind'] == vc.IMAGES[name][1], 'Invalid SteamVR catalogue binding')
        if not number:
            require(name == 'vrstartup.exe' and member['origin'] == 'original-explicit-spawn'
                    and parent == runner, 'Original VR launch binding missing')
        else:
            require(name != 'vrstartup.exe' and parent in vr[:number]
                    and member['origin'] in ('fresh-live-owned-parent', vc.RETAINED_PARENT)
                    and parent['birth'] <= ident['birth'], 'Invalid SteamVR ancestry')
    remaining = vr.copy()
    for row in custody.get('retired', []):
        old, proof = row['identity'], row.get('proof', {})
        require(old in remaining and row['reason'] == 'exact-exit' and proof.get('identity') == old
                and proof.get('identityVerified') is True and proof.get('status') == 'exited',
                'Inconsistent prior retirement or already recorded')
        remaining.remove(old)
    stages = state.get('executionStages')
    require(isinstance(stages, list) and stages, 'Missing the last recovery attempt')
    stage = stages[-1]
    failure = stage['failure']
    prefix = 'SteamVR custody refused: '
    require(stage['name'] == 'recovery' and stage['status'] == 'failed'
            and failure['exceptionType'] == 'Refused' and failure['reason'].startswith(prefix),
            'Last failure is not a manual SteamVR recovery refusal')
    refusal = json.loads(failure['reason'][len(prefix):], **api.storage.json_checks())
    require(refusal['stage'] == 'exit' and refusal['reason'] == 'Exact owned exit is UNKNOWN; no retirement'
            and refusal['row'] is None and refusal['identity'] in remaining,
            'Recovery did not stop at the affected unknown-exit check')
    # Include any identities nested in receipts and historical observations.
    def check_nested(value):
        if isinstance(value, dict):
            if 'pid' in value and 'birth' in value:
                require(any(value['pid'] == i['pid'] and value['birth'] == i['birth']
                            and value.get('path', i['path']) == i['path'] for i in actors),
                        'Unbound process in run evidence')
            for child in value.values():
                check_nested(child)
        elif isinstance(value, list):
            for child in value:
                check_nested(child)
    check_nested(state)
    times = [start['requestedAt'], start['readyAt'], state['heartbeat'], *(v['at'] for v in intents.values())]
    return actors, remaining, times


def verify_files(api, directory, state, package):
    pins = state['executorHashes']
    api.sources.require_current(package, pins, 'Installed executor changed')
    archive = ordinary(directory / 'executor-source', directory=True)
    captured = list(archive.iterdir())
    require(pins and {p.name for p in captured} == set(pins) and
            all(api.storage.sha(ordinary(p)) == pins[p.name] for p in captured),
            'Captured executor differs from installation')
    paths = set()
    backups = 0
    for number, row in enumerate(state['snapshots']):
        target = Path(row['path'])
        require(target.is_absolute() and target not in paths and type(row['exists']) is bool,
                'Invalid or duplicate saved target')
        paths.add(target)
        if row['exists']:
            backup = directory / 'backups' / str(number)
            require(Path(row['backup']) == backup and api.storage.sha(ordinary(backup)) == row['sha256'],
                    'Backup path or SHA-256 mismatch')
            backups += 1
        else:
            require(set(row) == {'path', 'exists'}, 'Unexpected backup for an absent target')
    require(paths and backups and len(list((directory / 'backups').iterdir())) == backups,
            'Snapshot inventory is empty or inconsistent')
    return backups


def load_api():
    require(os.name == 'nt' and sys.flags.isolated and sys.dont_write_bytecode,
            'Use the installed VR Python with -B -I')
    executable = ordinary(Path(sys.executable))
    base = executable.parent.parent
    package = ordinary(base / 'skyrim_autotest', directory=True)
    require(executable == base / 'python/python.exe' and base.name == 'SkyrimAutotest',
            'Use the Python embedded in the VR mod')
    # Only import the trusted, installed executor. Never load archived run code.
    sys.path.insert(0, str(base))
    import skyrim_autotest
    from skyrim_autotest import (config, executor_sources, launch_lineage, native,
                                 runner, runner_monitor, storage, vr_process_custody)
    require(skyrim_autotest.__version__ == '0.5.1' and Path(skyrim_autotest.__file__).parent == package,
            'This adapter is for installed Autotest 0.5.1 only')
    return SimpleNamespace(config=config, sources=executor_sources, lineage=launch_lineage, native=native,
                           runner=runner, monitor=runner_monitor, storage=storage, custody=vr_process_custody,
                           package=package, executable=executable)


def read_input(api, path):
    raw = ordinary(path).read_bytes()
    return digest(raw), json.loads(raw.decode('utf-8-sig'), **api.storage.json_checks())


def inspect_run(api, args):
    config = ordinary(args.config)
    cfg_hash, _ = read_input(api, config)
    cfg = api.config.load(config)
    require(cfg['game_edition'] == 'vr' and cfg['vr_process_custody'] == {'mode': api.custody.CURRENT_MODE},
            'Only VR current SteamVR custody is supported')
    require(re.fullmatch(r'\d{8}-\d{6}-[a-f0-9]{6}', args.run_id) and
            re.fullmatch(r'vr-[0-9a-f]{32}', args.ticket), 'Invalid run ID or ticket ID')
    runs = ordinary(Path(cfg['runtime']) / 'runs', directory=True)
    directory = ordinary(runs / args.run_id, directory=True)
    require(list(runs.iterdir()) == [directory], 'Use only a dedicated single-run runtime')
    pins = {config: cfg_hash}
    def read(name):
        path = directory / name
        pins[path], data = read_input(api, path)
        return data
    state = read('state.json')
    notice = state['launchNotice']
    require(state['id'] == args.run_id and notice['id'] == args.ticket
            and notice['build'] == '0.5.1' and notice['edition'] == state['gameEdition'] == 'vr'
            and canonical(state['configuration']) == canonical(cfg), 'Run, ticket or original configuration mismatch')
    require(state['done'] is False and state['restored'] is False and state['setupStarted'] is True
            and state['result'] == 'failed' and state['phase'] == 'stop-and-restore'
            and state['driverBackend'] == 'file' and not state['preflight'].get('idleMO2')
            and 'previousBootRecovery' not in state
            and not any(state.get(k) for k in ('borrowedMO2', 'reopenMO2', 'restoringFiles',
                                               'crashCapture', 'reusableProfile', 'gameRestartTransition',
                                               'ownedGameRestartCount', 'seSkseDispatch')),
            'Unsupported recovery phase, external owner or completed session')
    identities, pending, times = validate_ledger(api, state, read('guardian-ready.json'), api.executable)
    for name in ('heartbeat.json', 'input-state.json'):
        pulse = read(name)
        require(api.monitor.read(directory, state, name) == pulse and pulse['recovery']['owned'] == state['owned'],
                'Heartbeat or input ledger is inconsistent')
        times.append(pulse['at'])
    count = verify_files(api, directory, state, api.package)
    return directory, state, identities, pending, times, pins, count


def execute(api, args):
    with api.native.SessionMutex():
        directory, state, actors, pending, times, pins, backups = inspect_run(api, args)
        pids = {i['pid'] for i in actors}
        first = sample(api, pids)
        before = canonical(state)
        session = api.runner.Session(directory, state)
        require(canonical(session.state) == before and api.runner.RUNS.resolve() == directory.parent,
                'Session replay altered the durable inputs')
        require(verify_files(api, directory, state, api.package) == backups, 'Recovery files changed')
        second = sample(api, pids)
        validate_samples([first, second], actors, times)
        binding = dict(schema=BASIS, runId=args.run_id, ticket=args.ticket,
                       inputs={str(p): h for p, h in pins.items()},
                       bootStart=first['boot']['kernelStartFileTime'], recordId=first['boot']['kernelRecordId'])
        fingerprint = digest(canonical(binding))
        require(not args.record or args.record == fingerprint, 'Changed recovery binding, check again')
        def recheck():
            require(list(directory.parent.iterdir()) == [directory], 'Runtime changed')
            for path, pin in pins.items():
                require(api.storage.sha(ordinary(path)) == pin, 'Recovery input changed before commit')

        result = dict(runId=args.run_id, status='verified', check=fingerprint, bootFileTime=binding['bootStart'],
                      bootRecord=binding['recordId'], identities=len(actors), pendingVR=len(pending),
                      snapshots=len(state['snapshots']), backups=backups,
                      inventories=first['inventorySizes'] + second['inventorySizes'],
                      processActions=0, restored=False)
        if not args.record:
            recheck()
            return result
        # Use the executor's normal atomic checkpoint under the recovery mutex.
        # Keep all ownership, all earlier proofs and the failed outcome intact.
        with session.lock:
            state['previousBootRecovery'] = dict(binding=binding, check=fingerprint, observations=[first, second],
                                                 identities=actors, processActions=0, exactExitObserved=False)
            for ident in pending:
                state['vrProcessCustody'].setdefault('retired', []).append(
                    dict(identity=deepcopy(ident), reason=BASIS, previousBootCheck=fingerprint))
            require(not api.custody.active_members(session) and
                    not any(r['role'] == 'vr' for r in api.custody.active_owned(session)), 'VR ledger incomplete')
            inventory_check(api, pids)
            recheck()
            session.save()
        require(read_input(api, directory / 'state.json')[1] == state, 'Checkpoint readback failed')
        return dict(result, status='recorded', next='Run the installed recover with the same config')


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--ticket', required=True, help='Original VR ticket ID, never the key')
    parser.add_argument('--record', metavar='CHECK', help='Append prior-boot evidence for this verified check')
    args = parser.parse_args()
    try:
        require(args.record is None or re.fullmatch('[0-9a-f]{64}', args.record), 'Invalid check digest')
        print(json.dumps(execute(load_api(), args)))
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, IndexError, AttributeError,
            OverflowError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status='refused', error=type(exc).__name__,
                              reason=str(exc) if isinstance(exc, Refusal) else 'Unverified input or host operation')))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
