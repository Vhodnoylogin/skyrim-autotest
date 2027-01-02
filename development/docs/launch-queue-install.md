# Skyrim Launch Queue 0.6.0 (Dashboard)

> Use this guide only with the 0.6.0 scheduler. For the native 0.7.0
> broker, CLI, Dashboard and rollback procedure see [Queue](../queue/README.md).

Dashboard coordinates access to Skyrim, SteamVR and MO2 when multiple agents share one Windows account. It owns the launch queue, including reservations, recovery and the optional viewer. Install it once for the whole machine's test account. Run as the MO2 user, with access to the host process list. A grant coordinates access only. It does not authorize a test.

## 1. Discover or install once

Skyrim Autotest works on its own. Without Dashboard, a managed run launches directly after the usual host checks. To coordinate several agents, install this separate download outside MO2, the game and Data. Use a 64-bit Windows CPython 3.11 or newer. No additional Python packages are needed.

The installer recognizes 0.5.1 through 0.5.5 and preserves the existing queue. Upgrade Autotest clients first. The 0.7.0 client accepts the previous Dashboard versions and 0.6.0. The 0.6.4 client rejects the new Dashboard. See Maintenance below. For a new installation, extract the full Skyrim-Launch-Queue ZIP. Run the following in its extracted directory. For a custom destination, pass the absolute directory to `install.py` and point every client’s `SKYRIM_LAUNCH_QUEUE` environment variable at that installed folder.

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

### Reuse an open MO2 or SteamVR

For a session that can continue on the same setup, use this form **instead of** the request above. Both adjacent callers must declare their destinations before the first releases its ticket. Supply the actual portable instance directory and the profile already available in its profile menu.

```powershell
python -I -B -X utf8 $q request --token $key --edition vr --requester Player --build headset --mo2 'D:\MO2 VR Test' --profile 'Headset Male' --vr-mode hardware
```

- `list --json` and `watch` report the running game version and MO2 directories separately from planned `target` entries. `handoff.mo2` and `handoff.steamVR` show what the next ticket can reuse. Only `acquire` grants permission.
- SteamVR can stay up across two external VR tickets with the same game executable, version, runtime and driver mode. Different MO2 directories are fine. Use `hardware` for the owner's headset, `virtual` for a persistent null driver, or `none` for a tool that requires SteamVR to exit. For VR the default with `--mo2` is `hardware`. On a first reservation, use `acquire --owner-steamvr` only with the owner's permission to use an already running physical headset.
- MO2 can stay open for the same game and portable instance, independently of SteamVR. The receiver rechecks the PID, creation time, Bridge boot, instance, directories, current profile, running tools and downloads. With `--profile` the receiver asks Bridge to select that profile once if needed. Without it the profile stays unchanged. An active load, unknown state or changed process prevents transfer.
- The previous holder must first finish the game, verify restoration and release. A successful `release` lists `transferred` resources. A successful `acquire` lists live resources in `reuse`. Never start a second copy of these applications or assume permission to close a borrowed process. A failed or uncertain profile switch returns `canLaunch=false`. If `status` is `acquired`, the receiver must resolve and restore that session.
- Automatic Autotest tickets report their own target. A configured reusable MO2 can be handed off after the original profile is restored. Private driver staging and cold Root Builder sessions require teardown before restoring their files. Untyped tickets and `hold` retain exclusive cold-start behavior.

## 3. Acquire before touching the shared setup

Each call handles a single request. A handoff may wait for a bounded Bridge response. While queued, wait 10 seconds and repeat status with the same key. Position zero or ready only means you are first. When ready, run this once.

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

An idle notification clears only the download barrier. It never grants a launch or proves ownership or archive success. Check the exact PID, creation time, instance and Bridge boot again before a graceful close. An open MO2 keeps the stand busy unless both adjacent tickets explicitly allow the same instance. For someone else's MO2, contact that owner or withdraw your unacquired request when the wait expires.

## 4. Restore and release

Exit the game and loader first. Check `status` before sending any close command. Leave compatible resources available to the next ticket and shut down only your own incompatible processes. Restore files and profile and verify cleanup. If a MO2 close has already been sent or could still be pending, include `--closing-mo2` with `release --restored`. That application cannot be passed on. On Bridge versions without a pending-close indicator, only the holder knows whether it has issued a close. Do not release while a close request has an uncertain outcome.

```powershell
$result = python -I -B -X utf8 $q release --token $key --restored | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $result.status -ne 'closed') { throw 'Slot not released' }
Remove-Item -LiteralPath $keyFile
```

If busy, inspect busy processes and retry release after cleanup. After interruption check status first. An acquired ticket survives process exit and has no timeout. Never replay a launch. Inspect the run, restore and release. If the key is lost, stop and contact the operator. Older clients may show recovery. Never force close or delete the database.

## Maintenance and manual use

For upgrades, coordinate a pause in requests, verify empty notices and viewerOpen=false, rename the installed folder to a unique backup and run the new installer. On failure move the new folder aside and restore the backup. Never overwrite unknown files or downgrade a newer version. Keep the shared database and history during upgrades and uninstall. Redirect old Skyrim Dashboard shortcuts to the installed launcher.

Use `python -I -B -X utf8 $q watch` to view the queue. Ctrl+C closes the viewer without cancelling tickets. Interactive hold is separate from short calls and managed runs.
