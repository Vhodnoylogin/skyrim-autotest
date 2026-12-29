# Skyrim Launch Queue 0.5.5 (Dashboard)

Dashboard coordinates access to Skyrim, SteamVR and MO2 when multiple agents share one Windows account. It owns the launch queue, including reservations, recovery and the optional viewer. Install it once for the whole machine's test account. Run as the MO2 user, with access to the host process list. A grant coordinates access only. It does not authorize a test.

## 1. Discover or install once

Skyrim Autotest works on its own. Without Dashboard, a managed run launches directly after the usual host checks. To coordinate several agents, install this separate download outside MO2, the game and Data. Use a 64-bit Windows CPython 3.11 or newer. No additional Python packages are needed.

The installer preserves verified installations from 0.5.1 through 0.5.4. They still coordinate turns. For download notifications, upgrade to 0.5.5 only after every installed caller accepts this version and its digest. See Maintenance below. For a new installation, extract the full Skyrim-Launch-Queue ZIP. Run the following in its extracted directory. For a custom destination, pass the absolute directory to `install.py` and point every client’s `SKYRIM_LAUNCH_QUEUE` environment variable at that installed folder.

```powershell
python -I -B -X utf8 .\install.py
if ($LASTEXITCODE) { throw 'Check the installation before continuing' }
$q = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue\run.py'
```

Autotest checks the installation on disk without contacting the queue. Confirm `installation.launchQueue.mode` is `queue` in `autotest_guide` on each profile, or check `launchQueue` in `autotest_check`. Neither operation requests a turn. An explicit Dashboard call such as the optional check below does access the shared queue.

```powershell
$board = python -I -B -X utf8 $q list --json | ConvertFrom-Json
$expected = Join-Path $env:USERPROFILE '.skyrim-autotest\launch-board.sqlite3'
if ($LASTEXITCODE -or $board.database -ne $expected) { throw 'Check host account and queue path' }
$board
```

Start managed runs with `autotest_start` or `run --requester NAME`. Autotest requests one turn automatically when Dashboard is installed. Verify `restored` and `launchNoticeClosed` afterwards. Never reserve a second turn around a managed run. Never split the shared queue by edition, profile or agent, or pass `--db` on a real stand.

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
python -I -B -X utf8 $q request --token $key --edition se --requester Player --build smoke
python -I -B -X utf8 $q status --token $key
```

## 3. Acquire before touching the shared setup

Each call exits immediately. While queued, wait 10 seconds and repeat status with the same key. Position zero or ready only means you are first. When ready, run this once.

```powershell
$grant = python -I -B -X utf8 $q acquire --token $key | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $grant.status -ne 'acquired' -or $true -ne $grant.canLaunch) { throw 'Do not launch' }
```

Only a fresh successful acquire with JSON boolean canLaunch=true grants one test. On busy, wait 10 seconds and recheck status. On errors, missing JSON or unknown states, stop. To withdraw before acquisition use `python -I -B -X utf8 $q cancel --token $key`. Never close another agent's processes or tickets.

## Check downloads before closing your own MO2

In the same Windows session, a running Bridge with `downloadActivity` support publishes a small memory snapshot and signals transitions. No viewer, network connection, file name, token or additional database is needed. `watch`, `list --json`, `status` and a busy `acquire` or `release` show the observed MO2 states. To wait for the instance you own, pass its PID from your launch receipt.

```powershell
$transfer = python -I -B -X utf8 $q downloads --pid $mo2Process.Id --timeout 120 | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $false -ne $transfer.closeBlocked) { throw 'Preserve MO2 and the reservation' }
```

The default timeout is zero for one observation. A positive timeout (up to 3600 seconds) waits through `busy` and `settling`, including pending requests and final metadata work. Exit 0 means `idle`. Exit 1 blocks automated close on active, pending, paused, failed, unknown, stale or timed-out observations. Exit 2 indicates an invocation error. Check `state`, counts and any `reason` or `timedOut`. Never acknowledge a download interruption prompt, kill MO2, release an occupied slot or retry indefinitely. If your process is still open at the deadline, report its state and keep recovery possible.

An idle notification clears only the download barrier. It never grants a launch or proves ownership or archive success. Check the exact PID, creation time, instance and Bridge boot again before a graceful close. The queue continues to count every live MO2 as an occupant until it exits. For someone else's MO2, contact that owner or withdraw your unacquired request when the wait expires.

## 4. Restore and release

Close your own processes, restore files and profile, and verify cleanup before confirming restoration.

```powershell
$result = python -I -B -X utf8 $q release --token $key --restored | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $result.status -ne 'closed') { throw 'Slot not released' }
Remove-Item -LiteralPath $keyFile
```

If busy, inspect busy processes and retry release after cleanup. After interruption check status first. An acquired ticket survives process exit and has no timeout. Never replay a launch. Inspect the run, restore and release. If the key is lost, stop and contact the operator. Older clients may show recovery. Never force close or delete the database.

## Maintenance and manual use

For upgrades, coordinate a pause in requests, verify empty notices and viewerOpen=false, rename the installed folder to a unique backup and run the new installer. On failure move the new folder aside and restore the backup. Never overwrite unknown files or downgrade a newer version. Keep the shared database and history during upgrades and uninstall. Redirect old Skyrim Dashboard shortcuts to the installed launcher.

Use `python -I -B -X utf8 $q watch` to view the queue. Ctrl+C closes the viewer without cancelling tickets. Interactive hold is separate from short calls and managed runs.
