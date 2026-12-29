"""Opt-in graceful client restart for our staged driver, never process ownership.

Steam can retain a loaded driver after the owned VR processes have stopped.
Only its exact preflight client may receive one ordinary shutdown request.
"""
import hashlib
import os
from pathlib import Path
import subprocess
import time

from .session_guard import Blocked
from .storage import sha as digest
from . import native

HELPERS = {'steamwebhelper.exe', 'steamerrorreporter.exe', 'steamerrorreporter64.exe'}
VR_GAME_NAMES = {'skyrimvr.exe', 'sksevr_loader.exe', 'vrserver.exe', 'vrmonitor.exe',
                 'vrcompositor.exe', 'vrstartup.exe', 'vrdashboard.exe', 'vrwebhelper.exe', 'vrprismhost.exe',
                 'steamvr_room_setup.exe'}


class ClientBusy(RuntimeError):
    """An earlier game may still be leaving the Steam running-app list."""


class ClientInventoryUnavailable(RuntimeError):
    """Unknown identity, never evidence that the client is absent."""


def running_apps():
    """Steam's current-user running-app hints supplement process ancestry."""
    import winreg
    out = []
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam\Apps') as key:
        for i in range(winreg.QueryInfoKey(key)[0]):
            app = winreg.EnumKey(key, i)
            with winreg.OpenKey(key, app) as sub:
                try:
                    value, kind = winreg.QueryValueEx(sub, 'Running')
                except FileNotFoundError:
                    continue
                if kind != winreg.REG_DWORD or type(value) is not int or value not in (0, 1):
                    raise RuntimeError('Steam running-app state is unavailable')
                if value:
                    out.append(app)
    return out


def clients(exe):
    # Toolhelp rows can outlive their process during graceful exit. An unknown
    # row is never treated as absence: obtain a fresh complete inventory first.
    for attempt in range(3):
        out, unavailable = [], False
        for row in native.processes():
            if row['name'].lower() != 'steam.exe':
                continue
            ident = native.identity(row['pid'])
            if ident is None:
                unavailable = True
                break
            if Path(ident['path']).resolve() != Path(exe).resolve():
                raise RuntimeError('Different Steam client executable identity')
            out.append(ident)
        if not unavailable:
            if len(out) > 1:
                raise RuntimeError('Multiple Steam clients prevent graceful restoration')
            return out
        if attempt < 2:
            time.sleep(.05)
    raise ClientInventoryUnavailable('Unavailable Steam client identity persisted after bounded resampling')


def preflight(configuration):
    if not configuration.get('allow_steam_client_restart', False):
        return None
    exe = Path(configuration['steam_exe']).resolve()
    if exe.name.lower() != 'steam.exe' or not exe.is_file():
        raise Blocked('Configured Steam client executable unavailable', admission_code='steam_client')
    # Steam can keep the previous game's Running bit after the game and MO2
    # have exited. Only re-observe a positive busy signal, never infer idleness
    # from failed reads, changed identities or missing descendants.
    identity = None
    for attempt in range(21):
        try:
            found = clients(exe)
            if len(found) != 1 or (identity is not None and found[0] != identity):
                raise Blocked('Opt-in Steam restoration requires one unchanged client', admission_code='steam_client')
            identity = found[0]
            inventory = idle_inventory(identity)
        except ClientBusy as error:
            if attempt == 20:
                raise Blocked(str(error), admission_code='steam_active_apps') from error
            time.sleep(.5)
            continue
        except Blocked:
            raise
        except (RuntimeError, OSError) as error:
            raise Blocked('Steam idle inventory could not be verified', admission_code='steam_inventory') from error
        try:
            temp = client_temp(configuration)
        except (ValueError, RuntimeError, OSError) as error:
            raise Blocked('Steam temporary directories could not be verified', admission_code='steam_client_temp') from error
        return {'identity': identity, 'executableSha256': digest(exe), 'idleInventory': inventory,
                'idleRechecks': attempt, 'clientTemp': temp,
                'authority': 'Explicit allow_steam_client_restart configuration; graceful driver restoration only'}


def idle_inventory(ident):
    """Reject any current game/VR or non-helper descendant; no name-only takeover."""
    previous_rows, resampled = {}, {}
    for attempt in range(3):
        inventory, unavailable = _idle_snapshot(ident, previous_rows)
        if inventory is not None:
            if resampled:
                inventory['resampledHelpers'] = list(resampled.values())
            return inventory
        resampled.update(unavailable)
        if attempt < 2:
            time.sleep(.05)
    pids = ', '.join(str(pid) for pid in sorted(unavailable))
    raise RuntimeError(f'Steam helper identity unavailable after bounded resampling (PIDs {pids})')


def _require_idle(items):
    if any(row['name'].lower() in VR_GAME_NAMES for row in items):
        raise RuntimeError('Game/VR still running before graceful Steam shutdown')
    if running_apps():
        raise ClientBusy('Steam reports running applications; shutdown refused')


def _verify_excluded_edges(items, descendants, edges):
    # Toolhelp retains the numeric creator PID even after its reuse. Confirm
    # the same rows and live identities before relying on their birth order.
    fresh = native.processes()
    _require_idle(fresh)
    before, after = (
        {row['pid']: row for row in snapshot
         if row['pid'] in descendants or row['parent'] in descendants}
        for snapshot in (items, fresh)
    )
    if before != after:
        raise RuntimeError('Steam process rows changed while checking reused parent PIDs')
    identities = [*descendants.values(), *(edge['identity'] for edge in edges)]
    for ident in identities:
        row = before.get(ident['pid'])
        if (row is None or Path(ident['path']).name.casefold() != row['name'].casefold()
                or not native.alive(ident)):
            raise RuntimeError(f'Steam ancestry identity changed while checking PID {ident["pid"]}')


def _idle_snapshot(ident, previous_rows):
    items = native.processes()
    _require_idle(items)
    if not native.alive(ident):
        raise RuntimeError('Steam identity changed during idle inventory')
    if any(row['pid'] in previous_rows and row != previous_rows[row['pid']] for row in items):
        raise RuntimeError('Steam helper process row changed during resampling')

    descendants = {ident['pid']: ident}
    unavailable = {}
    parent_pids = {row['parent'] for row in items}
    remaining = list(items)
    evidence = []
    excluded = []
    while True:
        changed = False
        for row in remaining[:]:
            if row['pid'] == ident['pid'] or row['parent'] not in descendants:
                continue
            parent = descendants[row['parent']]
            child = native.identity(row['pid'])
            if not native.alive(parent):
                raise RuntimeError(f'Steam helper parent is no longer verified (PID {row["parent"]})')
            remaining.remove(row)
            if child is None:
                if row['name'].lower() not in HELPERS or row['pid'] in parent_pids:
                    raise RuntimeError(f'Steam descendant identity cannot be resampled (PID {row["pid"]})')
                # Only a complete fresh snapshot may account for this leaf.
                unavailable[row['pid']] = row
                continue
            if child['birth'] < parent['birth']:
                excluded.append({'identity': child, 'parent': parent, 'row': row,
                                 'reason': 'child-predates-current-parent'})
                continue
            path = Path(child['path']).resolve()
            if path.name.lower() not in HELPERS or not path.is_relative_to(Path(ident['path']).resolve().parent):
                raise RuntimeError('Non-helper Steam descendant; graceful shutdown refused')
            descendants[row['pid']] = child
            evidence.append({'identity': child, 'parent': parent})
            changed = True
        if not changed:
            break
    if not native.alive(ident):
        raise RuntimeError('Steam identity changed during idle inventory')
    # A helper can gain a child between snapshots and then disappear. An
    # orphaned live row must not fall out of the verified Steam tree silently.
    orphaned = previous_rows.keys() - descendants.keys() - unavailable.keys()
    if any(row['pid'] in orphaned or row['parent'] in orphaned for row in items):
        raise RuntimeError('Steam helper or descendant remains outside the verified ancestry')
    if unavailable:
        # Track the whole inspected tree so a vanished intermediate helper
        # cannot hide a surviving descendant in the next snapshot.
        previous_rows.update((row['pid'], row) for row in items
                             if row['pid'] in descendants or row['pid'] in unavailable)
        previous_rows.pop(ident['pid'], None)
        return None, unavailable
    inventory = {'helpers': evidence, 'runningAppHints': [], 'processCount': len(items),
                 'basis': 'Current process/ancestry and registry snapshots; later external launches remain unobserved; shutdown is graceful only'}
    if excluded:
        _verify_excluded_edges(items, descendants, excluded)
        inventory['excludedParentEdges'] = excluded
    return inventory, {}


def _windows_user_temp():
    """Expand the two variables against the Windows profile, not the runner environment."""
    import ctypes as c
    from ctypes import wintypes as w

    kernel = c.WinDLL('kernel32', use_last_error=True)
    open_token = c.WinDLL('advapi32', use_last_error=True).OpenProcessToken
    open_token.argtypes = (w.HANDLE, w.DWORD, c.POINTER(w.HANDLE))
    open_token.restype = w.BOOL
    expand = c.WinDLL('userenv', use_last_error=True).ExpandEnvironmentStringsForUserW
    expand.argtypes = (w.HANDLE, w.LPCWSTR, w.LPWSTR, w.DWORD)
    expand.restype = w.BOOL
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    token = w.HANDLE()
    # TOKEN_QUERY | TOKEN_DUPLICATE | TOKEN_IMPERSONATE, required by the userenv API.
    if not open_token(kernel.GetCurrentProcess(), 0x0008 | 0x0002 | 0x0004, c.byref(token)):
        raise c.WinError(c.get_last_error())
    try:
        values = {}
        buf = c.create_unicode_buffer(32768)
        for key in ('TEMP', 'TMP'):
            if not expand(token, '%' + key + '%', buf, len(buf)):
                raise c.WinError(c.get_last_error())
            values[key] = buf.value
        return values
    finally:
        kernel.CloseHandle(token)


def client_temp(configuration):
    """Keep only two directory paths as evidence. Never persist the environment."""
    fixed = configuration.get('steam_client_temp')
    values = _windows_user_temp() if fixed is None else {'TEMP': fixed, 'TMP': fixed}
    excluded = [Path(configuration[key]).resolve() for key in
                ('runtime', 'game', 'mods', 'profiles', 'overwrite', 'mo2') if configuration.get(key)]
    paths = {}
    for key in ('TEMP', 'TMP'):
        path = Path(values[key])
        if not path.is_absolute():
            raise ValueError('Steam needs absolute temporary paths')
        path = path.resolve(strict=True)
        if not path.is_dir() or any(path.is_relative_to(folder) for folder in excluded):
            raise ValueError('Steam needs a persistent directory outside the runtime, game and MO2')
        paths[key] = str(path)
    return paths


def _checked_temp(session):
    # Also supports older interrupted sessions, which did not record the user paths.
    grant = session.state['preflight']['steamClientRestart']
    paths = client_temp(session.state.get('configuration', {}))
    if grant.get('clientTemp', paths) != paths:
        raise RuntimeError('Steam temporary directory changed since preflight')
    return paths


def launch(command, *, temp):
    # A preexisting client never enters owned[] and is never force-terminated.
    # Both the short shutdown client and the reopened client may start helpers.
    # Never change os.environ in the runner or its guardian.
    env = {k: v for k, v in os.environ.items() if k.upper() not in ('TEMP', 'TMP', 'TMPDIR', 'TEMPDIR')}
    env.update(TEMP=temp['TEMP'], TMP=temp['TMP'])
    return subprocess.Popen(command, cwd=str(Path(command[0]).parent), env=env,
                            creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def observe_module(ident, target):
    """Allow Steam's delayed watchdog transition before deciding no lock exists."""
    started = time.monotonic()
    wanted = Path(target).resolve()
    observed = wanted in {Path(p).resolve() for p in native.modules(ident)}
    while not observed and time.monotonic() - started < 8:
        time.sleep(.25)
        observed = wanted in {Path(p).resolve() for p in native.modules(ident)}
    return {'identity': ident, 'modulePath': str(wanted), 'observed': observed,
            'elapsedSeconds': time.monotonic()-started, 'maximumWaitSeconds': 8,
            'basis': 'Identity-bracketed module snapshots during delayed Steam watchdog startup; later loads remain possible'}


def staged_digest(session, target):
    actual = digest(target)
    if session.state.get('driverBackend') != 'file':
        raise RuntimeError('Staged driver identity unavailable for graceful Steam restoration')
    if actual == session.state.get('driverManifest', {}).get('dllSha256'):
        return actual
    # Setup first unpacks the hash-pinned upstream archive, then replaces its
    # DLL with our adapter. An interrupted pre-launch setup can leave this
    # intermediate, equally identified payload. Do not invent an adapter
    # manifest or accept arbitrary bytes to recover that state.
    from . import runner
    archive = runner.ROOT / 'dependencies/driver-dedb8ab.zip'
    if (session.state.get('owned') or session.state.get('launchIntents') or
            session.state.get('game') or session.state.get('hardwareFrame') or
            actual != runner.DRIVER_DLL_HASH or not archive.is_file() or
            digest(archive) != runner.DRIVER_ZIP_HASH):
        raise RuntimeError('Staged driver identity unavailable for graceful Steam restoration')
    import zipfile
    member = 'null/bin/win64/driver_null.dll'
    with zipfile.ZipFile(archive) as z:
        if z.namelist().count(member) != 1 or hashlib.sha256(z.read(member)).hexdigest() != actual:
            raise RuntimeError('Pinned intermediate driver payload mismatch')
    session.log('steam-driver-intermediate-identity', driverSha256=actual,
                archiveSha256=runner.DRIVER_ZIP_HASH, noLaunchIntent=True,
                basis='Exact pinned upstream archive/DLL during interrupted pre-launch staging')
    return actual


def prepare(session):
    grant = session.state.get('preflight', {}).get('steamClientRestart')
    if not grant:
        return
    target = Path(session.state['preflight']['runtime']) / 'drivers/null/bin/win64/driver_null.dll'
    snapshot = next((x for x in session.state['snapshots'] if Path(x['path']).resolve() == target.resolve()), None)
    if not snapshot or not target.is_file():
        return
    original = snapshot['sha256'] if snapshot['exists'] else None
    if digest(target) == original:
        return # Already restored, including after an interrupted client reopen.
    if snapshot['exists'] and digest(snapshot['backup']) != original:
        raise RuntimeError('Driver backup changed before graceful Steam restoration')
    staged = staged_digest(session, target)
    ident = grant['identity']
    found = clients(ident['path'])
    lifecycle = session.state.get('steamClientRestore')
    if lifecycle:
        if found:
            raise RuntimeError('Steam shutdown intent already issued or foreign client appeared; never replay shutdown')
        lifecycle['shutdownObserved'] = True
        session.save()
        return
    if not found:
        return # Owner already closed it; no restart was requested by us.
    if found != [ident] or not native.alive(ident) or digest(ident['path']) != grant['executableSha256']:
        raise RuntimeError('Preflight Steam identity/executable changed; shutdown refused')
    module = observe_module(ident, target)
    session.log('steam-driver-module-observation', **module)
    if not module['observed']:
        return # No observed owned-driver module: do not gratuitously restart Steam.
    temp = _checked_temp(session)
    inventory = idle_inventory(ident)
    if clients(ident['path']) != [ident] or not native.alive(ident) or digest(target) != staged:
        raise RuntimeError('Steam identity changed before graceful shutdown')
    lifecycle = {'before': ident, 'target': str(target), 'driverSha256': digest(target),
                 'inventory': inventory, 'moduleObservation': module, 'shutdownRequested': True, 'shutdownObserved': False,
                 'shutdownCommand': [ident['path'], '-shutdown'], 'forced': False, 'clientTemp': temp}
    session.state['steamClientRestore'] = lifecycle
    session.save() # Record intent before mutation; interruption cannot replay it.
    session.log('steam-driver-graceful-shutdown-requested', **lifecycle)
    launch(lifecycle['shutdownCommand'], temp=temp)
    end = time.monotonic() + 45
    observed = False
    while time.monotonic() < end:
        if not native.alive(ident):
            try:
                found = clients(ident['path'])
            except ClientInventoryUnavailable as error:
                session.log('steam-client-inventory-unavailable', phase='shutdown-observation', error=str(error), absenceObserved=False)
            else:
                if found:
                    raise RuntimeError('Foreign Steam client appeared during shutdown; no force or replay')
                observed = True
                break
        time.sleep(.25)
    if not observed:
        raise RuntimeError('Graceful Steam shutdown not observed; no force or replay')
    lifecycle['shutdownObserved'] = True
    session.save()
    session.log('steam-driver-graceful-shutdown-observed', identity=ident, forced=False)


def retry_locked_driver(session, path, error):
    """One guarded restoration retry for a driver loaded after initial inspection."""
    if getattr(error, 'winerror', None) != 32 or not session.state.get('preflight', {}).get('steamClientRestart'):
        return False
    target = Path(session.state['preflight']['runtime'])/'drivers/null/bin/win64/driver_null.dll'
    if Path(path).resolve() != target.resolve() or session.state.get('steamDriverCopyRetryIssued'):
        return False
    session.log('steam-driver-restore-sharing-violation', path=str(target), error=str(error), winerror=32)
    prepare(session)
    if not session.state.get('steamClientRestore', {}).get('shutdownObserved'):
        return False
    session.state['steamDriverCopyRetryIssued'] = True
    session.save()
    session.log('steam-driver-restore-retry-issued', path=str(target), originalError=str(error), maximumRetries=1)
    return True


def reopen(session):
    lifecycle = session.state.get('steamClientRestore')
    if not lifecycle or not lifecycle.get('shutdownObserved'):
        return
    before = lifecycle['before']
    grant = session.state['preflight']['steamClientRestart']
    if digest(before['path']) != grant['executableSha256']:
        raise RuntimeError('Steam executable changed before reopening')
    found = clients(before['path'])
    if lifecycle.get('reopened'):
        if found != [lifecycle['after']]:
            raise RuntimeError('Restored Steam client identity changed')
        return
    if not lifecycle.get('reopenRequested'):
        if found:
            raise RuntimeError('Foreign Steam client appeared before reopening')
        temp = _checked_temp(session)
        if lifecycle.get('clientTemp', temp) != temp:
            raise RuntimeError('Steam temporary directory changed during restoration')
        lifecycle['reopenRequested'] = True
        lifecycle['clientTemp'] = temp
        session.save()
        session.log('steam-driver-client-reopen-requested', executable=before['path'])
        launch([before['path'], '-silent'], temp=temp)
    end = time.monotonic() + 25
    while not found and time.monotonic() < end:
        time.sleep(.25)
        try:
            found = clients(before['path'])
        except ClientInventoryUnavailable as error:
            session.log('steam-client-inventory-unavailable', phase='reopen-observation', error=str(error), absenceObserved=False)
    if len(found) != 1 or found[0] == before:
        raise RuntimeError('New matching Steam client not observed; no launch replay')
    lifecycle.update(reopened=True, after=found[0],
                     reopenBasis='Exact matching client presence after durable reopen intent; no ownership or readiness claim')
    session.save()
    session.log('steam-driver-client-reopened', identity=found[0], ownershipClaimed=False)
