# Skyrim Launch Queue 0.5.3 | Windows x64 agent guide

Use one queue per Windows account for all agents, profiles, MO2 instances, Skyrim SE and VR. Run in the same Windows account as MO2 with access to the host process list. Never pass --db or create a private installation. No viewer, service, administrator rights or separate Python installation is required. Direct launches bypass the queue. A grant coordinates access only. It does not authorize a test.

## 1. Discover or install once

Both Skyrim Autotest editions include the same installer. From the physical mod folder use `.\SKSE\SkyrimAutotest\queue\Install.cmd --quiet`. It installs a standalone copy, reuses a verified 0.5.1, 0.5.2 or 0.5.3 installation and refuses modified folders. Disabling or removing a mod has no effect on the queue. Never register a second instance with MO2.

For a standalone download, run this PowerShell block. If the launcher is missing, first verify the standalone Skyrim-Launch-Queue-0.5.3.zip against the trusted SHA256SUMS.txt, extract the entire archive into a temporary folder and run the block from the directory containing Install.cmd, install.py, manifest.json and app. Keep the installation outside MO2, Data and game folders.

```powershell
$ErrorActionPreference = 'Stop'
$q = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue\Dashboard.cmd'
if (-not (Test-Path -LiteralPath $q -PathType Leaf)) {
    & .\Install.cmd --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Installation failed' }
}
$version = & $q --version
if ($LASTEXITCODE -ne 0 -or $version -notin @('0.5.1','0.5.2','0.5.3')) { throw 'Check installed version before proceeding' }
$board = & $q list --json | ConvertFrom-Json
$expected = Join-Path $env:USERPROFILE '.skyrim-autotest\launch-board.sqlite3'
if ($LASTEXITCODE -ne 0 -or $board.database -ne $expected) { throw 'Check host account and queue path' }
$board
```

Verify that each installed Autotest.cmd dashboard list --json reports the same database. Stop on mismatch. For managed Autotest runs, use the normal run command with --requester NAME. It queues automatically. Check restored and launchNoticeClosed afterwards. Never wrap it in a second reservation.

### Waiting for a managed run

Check the Autotest runner's `run --help`. Where available, `--queue-timeout 5400` allows up to 90 minutes for an automatic ticket. The default is 1800 seconds. Use a positive integer. This setting covers the queue and the usual idle-host check under one deadline. It does not change the scenario, restore, heartbeat or external reservation timeouts. It cannot be combined with a manually posted ticket.

If the deadline expires before dispatch, the runner exits with code 2 and reports `code=queue_wait_expired`, `launchAttempts=[]` and `queueWait` with the ID, phase (`queue` or `host`), timeout and withdrawal status. A first-place ticket may still be waiting on a busy host. When `queueWait.withdrawn` is false, verify the ticket on the shared board before retrying. Never close an occupied ticket.

## 2. Request one external test

For standalone MO2 or game tests, replace Player and smoke with your agent and build names. Use vr for VR. Create one private key per test. Record the file path in your private task state before requesting. Never print or share the key.

```powershell
$keyFile = Join-Path $env:LOCALAPPDATA "Skyrim-ticket-$([guid]::NewGuid()).txt"
[guid]::NewGuid().ToString('N') | Set-Content -LiteralPath $keyFile -Encoding ascii
$keyFile
```

In a new shell restore $q and $keyFile first. If the request response is lost, repeat with identical arguments and key.

```powershell
$key = Get-Content -LiteralPath $keyFile
& $q request --token $key --edition se --requester Player --build smoke
& $q status --token $key
```

## 3. Acquire before touching the shared setup

Each call exits immediately. While queued, wait 10 seconds and repeat status with the same key. Position zero or ready only means you are first. When ready, run this once.

```powershell
$grant = & $q acquire --token $key | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $grant.status -ne 'acquired' -or $true -ne $grant.canLaunch) { throw 'Do not launch' }
```

Only a fresh successful acquire with JSON boolean canLaunch=true grants one test. On busy, wait 10 seconds and recheck status. On errors, missing JSON or unknown states, stop. To withdraw before acquisition use `& $q cancel --token $key`. Never close another agent's processes or tickets.

## 4. Restore and release

Close your own processes, restore files and profile, and verify cleanup before confirming restoration.

```powershell
$result = & $q release --token $key --restored | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $result.status -ne 'closed') { throw 'Slot not released' }
Remove-Item -LiteralPath $keyFile
```

If busy, inspect busy processes and retry release after cleanup. After interruption check status first. An acquired ticket survives process exit and has no timeout. Never replay a launch. Inspect the run, restore and release. If the key is lost, stop and contact the operator. Older clients may show recovery. Never force close or delete the database.

## Maintenance and manual use

For upgrades, coordinate a pause in requests, verify empty notices and viewerOpen=false, rename the installed folder to a unique backup and run the new installer. On failure move the new folder aside and restore the backup. Never overwrite unknown files or downgrade a newer version. Keep the shared database and history during upgrades and uninstall. Redirect old Skyrim Dashboard shortcuts to the installed launcher.

Manual users can double-click Install.cmd in the extracted folder. Open %LOCALAPPDATA%\Skyrim Launch Queue\Dashboard.cmd to view the queue. Ctrl+C closes the viewer without cancelling tickets. Interactive hold is separate from short calls and managed runs.
