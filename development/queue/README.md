# Skyrim Launch Queue 0.8.0

Windows x64 · Autotest built for Queue 0.8.0 · MO2 API Bridge 3.0.x · protocol `launch-queue/1`

Use this component once per Windows account. The broker, CLI and Dashboard
are modes of `SkyrimLaunchQueue.exe`. They do not require Python, a browser,
an administrator account or a Windows service. The Dashboard is a viewer.
Opening it does not start the broker.

### Upgrading from Queue 0.7.0

Use matching callers, including the in-game adapter. Versioned requests and
the private broker connection change together. A released Autotest build for
Queue 0.7.0 cannot participate in a Queue 0.8.0 run.

1. Finish all work, including recoveries and handoffs. Check the existing
   board, run `stop` and wait for the old broker to exit. Keep the old files.
2. With managers, games and SteamVR closed, stage the new program at the
   same location. Check `version` and `check-config <targets.json>`.
3. Run `upgrade-native --drained` once. The command checks for exclusive use
   and creates a new SQLite backup in the data directory. It compares the
   tickets, events, legacy history, permits and sequence numbers before
   switching to per-edition reservations. Retain the named backup.
4. Run `serve`, check `hello` for version 0.8.0 and policy `operation-scope/1`,
   then check `list`. Only one broker may use this pool.
5. To return to 0.7.0, drain and stop again, run `revert-native --drained`
   with **0.8.0** and verify success before putting back the old binaries.
   The downgrade preserves closed history and makes its own backup.
   Do not use the legacy 0.6 migration commands for this switch.

## Roles

The broker serializes requests and reserves the resources each test needs. Only the broker
writes the queue journal. The caller owns manager startup, Bridge requests,
testing and restoration. No Queue command launches, closes or modifies a
manager, a game, SteamVR or a mod profile.

The Windows provider observes MO2, Vortex, Skyrim, SKSE loaders and SteamVR.
Unknown ownership and incomplete observations prevent a fresh grant.
Vortex currently blocks new grants while present. Its own Bridge will be
needed before Queue can prove deployment, running game or handoff for it.

### Observing Vortex

Run `SkyrimLaunchQueue.exe history vortex` to see the last 50 process
observations, newest first. Pass the last returned `sequence` as the
next argument to continue. The native broker samples Windows processes
approximately every two seconds between requests, even with the Dashboard
closed. It stores a single row per Vortex image path, PID and exact process
creation time. All times are decimal strings in Windows FILETIME ticks.
`firstObserved`, `lastObserved` and `firstAbsent` describe complete samples.
A short process may escape observation. A null `firstAbsent` does not prove
the process is still alive. Consult `list` for current blockers.

The Dashboard and `list` distinguish `rootCandidate`, a probable main
process, from a `child` with an older matching Vortex parent, or
`unresolved` when parent identity is uncertain. History retains the initial
classification and matching configured `registeredTargets`. Multiple games
can use the same Vortex binary. A matching path cannot identify the active
game, instance, profile or launch. These remain unverified. Queue never
reads Vortex command arguments or treats a saved Bridge report as a live
reservation. Vortex observations stay in the local queue database through
a drained downgrade and upgrade. They do not grant rights or start games.

MO2 requires native API Bridge capabilities `observerAccess`,
`operationLookup`, `launchBinding`, `launchStatus` and `environmentReservation`.
Handoff also checks `downloadActivity`. The observer only reads the local
restricted token from the manager's runtime. Keep it out of arguments,
diagnostic logs and the game. The model uses its own authorized Bridge client
to perform manager operations.

## New installation or migration from 0.6.0

1. For the coordinated switch, first drain every existing ticket, cancel
   outstanding transfers and finish restoring environments. Check the old
   board and stop all old clients. A manual session always takes priority.
2. Keep the program in `%LOCALAPPDATA%\Skyrim Launch Queue\SkyrimLaunchQueue.exe`.
   Create `%LOCALAPPDATA%\Skyrim Launch Queue Data` separately. Copy
   `targets.example.json` there as `targets.json` and replace the examples
   with normalized absolute paths. Use unique target IDs. For MO2 set
   `wanted` to the configured port and `port` to the actual Bridge port.
   Set `steamVR` to the SteamVR installation root for VR handoff or null.
3. Run `check-config <targets.json>` to validate the file format. This does
   not assert that the paths exist or Bridge is reachable. The broker reads
   that configuration once at startup. Stop it before changing targets.
4. From the installed location run `migrate --drained` once. It locks the
   old session, checks for pending notices or owners, snapshots the closed
   history in `board-before-0.7.sqlite3`, compares every record, and disables
   0.6 by changing its board schema last. It also initializes an empty board
   on a fresh installation. Preserve both databases and the original board
   at `%USERPROFILE%\.skyrim-autotest\launch-board.sqlite3`. Do not delete
   a backup on a mismatch or initialize another scheduler for this pool.
5. Run `serve` in its own process for the duration of use. Confirm `hello`
   and `list`. Launch `dashboard` or double-click the executable to view
   current requests, age and blocking reasons. `history events` shows native
   events. `history legacy` shows imported records in their original order
   with newest first. Supply the last sequence as the next exclusive cursor.
6. To revert, fully restore, drain, run `stop`, wait for broker exit, then run
   `rollback --drained`. The native archive stays in the data directory.
   A changed legacy history after rollback requires a new reviewed snapshot.
   No two scheduler versions may run for the same pool.

### First use in PowerShell

After step 3, from an idle account, use one terminal for the broker.

```powershell
$queue = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue\SkyrimLaunchQueue.exe'
$targets = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue Data\targets.json'
& $queue check-config $targets
if ($LASTEXITCODE -ne 0) { throw 'Review targets.json' }
& $queue migrate --drained
if ($LASTEXITCODE -ne 0) { throw 'Inspect migration result before starting' }
& $queue serve
```

On later starts run only `serve` at that location. In another terminal run
`hello`, `list` or `dashboard`. Preserve a separate absolute ticket path for
each test. If the broker stops, use the retained ticket to inspect recovery
before scheduling new work. Never remove a board or key to unblock a run.

## Choosing an access mode

A background SE request can look like this.

```json
{"requester":"Scene checks","target":"se-test","edition":"se","mode":"flat","access":"background","handoff":false}
```

| Access | When to use it | What waits |
| --- | --- | --- |
| `interactive` (default) | Foreground, manual input or any VR test | A busy VR runtime or another foreground session |
| `background` | Flat SE only, through an API with no simulated desktop input or focus requests | Conflicting storage, games, unverified processes or ownership |
| `benchmark` | Timings or GPU/CPU load measurements | Other monitored work, including SteamVR |

The broker recognizes SteamVR by its registered paths and observed process
identities. Set `steamVR` on a VR target even when the test uses flat SE.
The Dashboard still lists the running processes. An unrelated headset session
stays under its owner's control. Waiting interactive tests keep their order
when the runtime exits. While it is active, an eligible background SE ticket
may pass a waiting foreground test. An existing grant always retains its
resources until verified release, recovery or transfer.

A grant makes no promises about Windows focus, audio mixing or GPU headroom.
Bridge starts MO2 applications through the normal launcher. The broker cannot
prevent focus changes on startup. If SteamVR is present, binding or authorizing
a background game requires known foreground ownership outside that MO2 and
Skyrim process. The caller must avoid desktop input, pause on a focus conflict
and preserve the same ticket. Never close the other application to resolve it.

### Two managed sessions

Manual SteamVR alongside background SE does not need a second Queue ticket.
Concurrent *managed* SE and VR work also requires separate, verified storage.
In each MO2 target an operator can register the following `storage` object.

```json
{"profiles":"D:/Example/MO2 SE Test/profiles","mods":"D:/Example/MO2 SE Test/mods","overwrite":"D:/Example/MO2 SE Test/overwrite","documents":"D:/Example/Documents/My Games/Skyrim Special Edition","saves":"D:/Example/Documents/My Games/Skyrim Special Edition/Saves"}
```

All five paths must exist. Use the actual Documents and saves roots, including
any redirection. Bridge reports the profile, mod and overwrite paths. Operators
supply Documents and saves. The broker checks directory identities and their
ancestors, the manager and game roots, Data and both ports. A shared folder,
junction alias or nested folder across targets is a conflict. Paths belong
only in the broker configuration. Never add storage overrides to requests.

Only one grant per edition is possible. The second manager waits until the
first has a bound launch. A different manager boot, a replaced child or an
unverified loader cannot inherit an exemption. Missing storage information
disables concurrent managed use. Keep database files and all five paths
stable until the last owner finishes.

## Caller protocol

Commands return one JSON object with success exit code 0 or a refusal with
exit code 2. Use UTF-8. A payload goes to stdin followed by EOF. Use the
same executable for all clients. A short-call client never needs to load
another product's source code.

1. Use `new-ticket <absolute-private-file>` with a new file under a private
   run directory outside the installation. Retain it until final closure.
   Its contents include an owner key. Never send that key to the game.
2. Send the following payload to `request <file>`. SE uses `flat`. VR uses
   `hardware` or `virtual`. Both neighbours must explicitly opt into handoff.

```json
{"requester":"Test operator","target":"se-test","edition":"se","mode":"flat","handoff":false}
```

3. Inspect `status <file>` or `list`. Only success from `acquire <file>`
   grants the turn. A ready observation is advisory. Keep the same ticket
   during a wait. Use `cancel <file>` to withdraw before acquisition.
   Send `heartbeat <file>` regularly throughout ownership, including while
   waiting for a transfer. A gap over 120 seconds, a broker restart or a
   confirmed replacement of the manager bound to a launch or handoff
   requires recovery. A different boot cannot inherit the grant. Stale
   observations block transfer without claiming a manager change. The
   next ticket cannot bypass recovery on a conflicting resource.
4. The caller prepares and launches through Bridge. Once exactly one related
   game is alive and the loader has exited, send the following fields to
   `bind <file>` using the current receipt. Replace every example value.

```json
{"run":"20270102-120000-abc123","instanceId":"manager-instance","serverBootId":"manager-boot","leaseId":"00000000000000000000000000000000","operationId":"current-launch","profile":"Autotest-20270102-120000-abc123"}
```

5. For a script or agent command containing a write, first send its full, unchanged Autotest
   JSON command to `permit <file>`. An approval lasts 60 seconds and covers
   that launch, command digest and increasing step indices only. A read
   still requires a bound launch. On restart bind the new operation, keeping
   the same run and lease. Request a new game catalogue and use fresh IDs.
   Recover missing responses by status or receipt before considering any
   further action. Never replay an uncertain mutation.
6. After all processes have exited and the original state is verified, use
   `release <file> --restored`. For a recovery ticket reconcile the actual
   process identities, Bridge state, saves and settings first, then use
   `recover <file> --restored`. Never assert restoration to clear a blocker.
   Verify the final closed state with `status <file>`.

### Optional adjacent handoff

Once Bridge confirms restoration, a caller that owns a transferable, idle
manager may use `offer <file>` with the next ticket ID and both confirmations.

```json
{"next":"00000000000000000000000000000000","restored":true,"ownershipConfirmed":true}
```

The next ticket must acquire freshly. Profile, process creation time, boot,
download sequence and all relevant idle signals must still match. Transfer of
a VR runtime additionally requires that same manager and verified VR paths,
roles and driver set. Use `retract <file>` if the offer is stale or declined.
After successful transfer the previous owner must leave the manager alone.

## Diagnosing a wait

| Result | Next check |
| --- | --- |
| `earlierTicket` | Watch the same request. The preceding owner may be restoring or recovering. |
| `processesPresent` | Inspect the processes and their owners. Leave manual sessions untouched. |
| `unknownHost` | Wait for a complete current observation. Do not start another manager. |
| `noBoundLaunch` | Check the current Bridge operation and live child before binding. |
| `versionMismatch` | Check the installed client and broker versions before submitting work. |
| Recovery after restart or replacement | Reconcile saved identities and environment evidence. Never repeat a launch to reconstruct a response. |

Vortex deployment requires a separate provider and is currently unavailable.
Keep target definitions, tickets, journals and results outside the program
directory. See `LICENSE` and `licenses/nlohmann-json/LICENSE.MIT` in the archive.
