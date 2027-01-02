# Skyrim Launch Queue 0.8.0

Windows x64 development build. A single per-user broker grants turns, tracks
ownership and records returns. The executable also provides a CLI and a
read-only Dashboard. It never starts a manager, game or VR runtime.

Use only with a matching 0.8.0 client and a Bridge that implements
`queueAdmission=bridge-admission/1`. The 0.7.0 broker and Bridge 3.0.0 cannot
run this workflow. A Vortex entry in the registry describes a target. Live
Vortex session and deployment support still require its own Bridge provider.

## Operator setup

Keep the program at `%LOCALAPPDATA%\Skyrim Launch Queue\SkyrimLaunchQueue.exe`.
Keep runtime data at `%LOCALAPPDATA%\Skyrim Launch Queue Data`. Do not put the
database, private tickets or generated files inside an installed package.

1. Arrange a common maintenance window. Drain every ticket, transfer and
   recovery first. Stop the broker and all clients. Never switch versions during
   a manual session or open a second scheduler for the same pool.
2. Preserve the original executable, configuration, data and board snapshots.
   Copy `targets.example.json` to the runtime as `targets.json`. Replace each
   example with the actual IPC peer image. Use unique IDs, a normalized drive
   path, `se` or `vr`, provider `mo2` or `vortex`, and a lowercase resource
   label of at most 64 characters using letters, digits, dots, dashes and
   underscores. Give aliases of the same resource the same label.
3. Run `check-config <absolute-targets-file>`. This checks the declaration
   only. Restart the broker to pick up a changed registry.
4. For an existing native 0.7.0 board use `upgrade-native --drained`. A fresh
   setup or the 0.6.0 import uses `migrate --drained`. Preserve the previous
   database and the original `%USERPROFILE%\.skyrim-autotest\launch-board.sqlite3`.
   Stop on a mismatch. Never delete the live board to resolve a migration error.
5. Run `serve`, then verify `hello` from a second client. Check version
   `0.8.0`, protocol `launch-queue/1`, policy `declared-resources/1` and
   `bridgeAdmission=bridge-admission/1`. Use `list`, `dashboard` or
   `history events` for status. The `legacy` and `vortex` history views expose
   archived records only. A cursor is an exclusive upper sequence bound.
6. To roll back, drain, run `stop` and confirm exit. Use the 0.8.0 executable
   for `revert-native --drained` to 0.7.0 or `rollback --drained` for a legacy
   migration. Restore the matching configuration and executable together.

## Requesting a turn

Each owner keeps its ticket file private. Do not send it to the game, pass
its contents as command-line arguments, log it or give it to Bridge.
Commands accepting JSON read one object from standard input.

```powershell
$q = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue\SkyrimLaunchQueue.exe'
$ticket = Join-Path $privateDirectory 'se-test.json'
& $q new-ticket $ticket
@{
    requester = 'autotest'
    target = 'se-test'
    edition = 'se'
    mode = 'flat'
    access = 'background'
    handoff = $false
} | ConvertTo-Json -Compress | & $q request $ticket
& $q status $ticket
& $q acquire $ticket
```

Set `$privateDirectory` to an existing private directory and use a fresh file.
SE uses `flat`. VR uses `virtual` or `hardware`. Default `interactive` requests
share an exclusive foreground input slot. Use SE-only `background` only if the
client can avoid shared input and focus. It does not guarantee that Windows or
Skyrim will keep the focus unchanged. `benchmark` needs the whole pool.

A waiting request can report `ready` without owning a turn. Wait for a successful
`acquire` and `state=acquired` before opening the manager. An `earlierTicket`
response identifies the other ticket and conflicting resource. Keep the same
request while waiting. Use `cancel` only for a queued request.

## Working with Bridge

1. Refresh the owner heartbeat with `heartbeat <ticket>` every 30 seconds.
   After acquiring, open the intended manager and verify its identity. Use
   `delegate <ticket>` with `pid`, `creationTimeText` (decimal Windows FILETIME),
   `instanceId`, `serverBootId` and a fresh delegation `operationId`. A pre-existing
   manager requires an accepted handoff.
2. Pass only `queue={id,operationId}` in Bridge preparation. Bridge identifies
   the actual resource, claims the turn and checks the installation. It reports
   the lease and profile when ready. It checks the deployment again before
   launch. A queue grant alone never permits a game launch or a deployment.
3. After the requested launch, wait for `admission.phase=running` and the exact
   launch key. Use `bind <ticket>` with the binding reported for that game, then
   `permit <ticket>` with the exact command. The game adapter must prove its
   own identity to consume a mutation. Never reissue an uncertain action.
4. Between launches, wait for Bridge to confirm exit and revalidate the lease.
   A new launch needs its own operation ID and binding. Keep the same ticket.
5. Return the entire environment through Bridge. After its verified
   `restored` or `persistent` result, run `release <ticket> --restored`.
   Check that the ticket is closed. If no claim was ever accepted, use
   `abandon` after confirming the manager is safe to leave. It cannot close
   an accepted claim.

## Interrupted sessions and transfers

- After a lost reply, read owner status and the Bridge receipt. An unknown
  result does not authorize a retry of a launch, mutation or transfer.
- A lost owner or Bridge, or a broker restart during ownership, can leave a
  reservation in `recovery`. Resolve the entire pending deployment. On a new
  manager boot use `reconcile` with the same instance and new manager identity,
  boot and delegation ID. This permits a verified return only. Confirm a pending
  game exit through Bridge before finishing. Once the full return is proved,
  close with `recover <ticket> --restored`.
- Handoff requires two compatible opt-in requests, the next contender, unchanged
  manager identity and a verified return. Submit `offer` with `next`,
  `restored=true`, `ownershipConfirmed=true`. The manager must acknowledge
  the specific next ticket via `bridgeHandoff` before that owner acquires.
  A stale offer can be withdrawn with `retract`. Stop if ownership is uncertain.
