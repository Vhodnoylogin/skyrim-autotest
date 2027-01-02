# Skyrim Launch Queue 0.7.0

Private development build for Windows x64. No production cutover has been
approved. Keep the installed scheduler and its clients together until the
whole group can move. Running `version` and `check-config` is safe offline.

## Roles

One executable contains the broker, JSON client and read-only Dashboard.
The broker serializes all tickets across both editions. Only the broker
writes the queue journal. The caller owns manager startup, Bridge requests,
testing and restoration. No Queue command launches, closes or modifies a
manager, a game, SteamVR or a mod profile.

The Windows provider observes MO2, Vortex, Skyrim, SKSE loaders and SteamVR.
Unknown, changing, manual and unrelated processes prevent a fresh grant.
Vortex currently blocks new grants while present. Its own Bridge will be
needed before Queue can prove deployment, running game or handoff for it.

MO2 requires native API Bridge capabilities `observerAccess`,
`operationLookup`, `launchBinding`, `launchStatus` and `environmentReservation`.
Handoff also checks `downloadActivity`. The observer only reads the local
restricted token from the manager's runtime. Keep it out of arguments,
diagnostic logs and the game. The model uses its own authorized Bridge client
to perform manager operations.

## Installation and cutover rehearsal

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
   next ticket cannot bypass the recovery.
4. The caller prepares and launches through Bridge. Once exactly one related
   game is alive and the loader has exited, send the following fields to
   `bind <file>` using the current receipt. Replace every example value.

```json
{"run":"20270102-120000-abc123","instanceId":"manager-instance","serverBootId":"manager-boot","leaseId":"00000000000000000000000000000000","operationId":"current-launch","profile":"Autotest-20270102-120000-abc123"}
```

5. For a script containing a write, first send its full, unchanged Autotest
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
