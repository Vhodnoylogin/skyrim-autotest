# Launch Dashboard

Open `Dashboard.cmd` for the separate Windows queue viewer. Each installed
`Autotest.cmd run` posts a ticket automatically. Use `--requester NAME` to label
it. Requests wait in arrival order across SE and VR for up to 30 minutes. Only
one run can own Skyrim at once. A ticket advances after restoration. An
interrupted run can keep the slot until recovery. Closing the viewer leaves
the queue and the running game alone. The legacy `queue next` command keeps
its order pending if another installed run is ahead.

## Developer and standalone commands

Use a single local database path for everyone sharing a test stand. The default
is `~/.skyrim-autotest/launch-board.sqlite3`. Keep an independent board for
each stand that can run a game independently.

```powershell
$board = 'D:/Autotest/launch-board.sqlite3'
python run.py dashboard --db $board post --id se-001 --requester 'CLAW' --build 'CLAW 0.13.0' --edition se
python run.py dashboard --db $board post --id vr-001 --requester 'Autotest' --build 'VR candidate' --edition vr
python run.py dashboard --db $board list
python run.py dashboard --db $board list --json
```

The board shows the requester, build, game edition and place in the queue.
`ready` at position 0 is the scheduling turn. `queued` means wait for the
older requests. SE and VR share the same queue. The Dashboard command exits
after reading or updating SQLite. A caller starts the executor separately.
Check the JSON state even when the Dashboard command returns exit code 0.
On a standalone shared stand, pass the same notice to the executor so it can
check the request and game edition before native preparation and again while
it holds the exclusive session lock.

```powershell
python run.py --config C:/Autotest/se/config.json run --json --profile 'TEST SE' --scenario C:/Autotest/se/test.json --board-db $board --board-id se-001 --board-requester 'CLAW'
```

If the notice is still queued, the command returns exit code 2 and a JSON
refusal with `admission.failure.code` set to `launch_queued` and the current
position. Wait for the notice to reach position 0 before trying again. Use the
same board path for every participating caller on that PC.

The standalone run command makes up to three attempts including the first.
Use `--launch-attempts 1` to disable retries or choose a limit from 1 to 5.
Only startup or readiness failures before subject checks qualify for another
attempt, and only after complete cleanup and restoration. Each attempt starts
from the original scenario and creates its own run directory. A failed assertion,
manual interruption or incomplete cleanup ends the series immediately.

A caller that acquired its turn closes its own notice on completion, even
when no game started. The final JSON includes `launchAttempts` and
`launchNoticeClosed`. A waiting request stays queued. Closing a notice does
not bypass native process and recovery checks. For cancellation before launch,
close the notice explicitly:

```powershell
python run.py dashboard --db $board close --id se-001 --requester 'CLAW'
```

The next request advances. A replay with the original ID and identical fields
returns its current state, including `closed`. Use a new ID for a new attempt.
The same commands are available through the installed `skyrim-autotest` CLI.

Use the separate reset script only on a direct instruction from the owner.
Run it from the portable directory or from the environment with the wheel
installed.

```powershell
python -m skyrim_autotest.dashboard_reset --db $board --confirm
```

Reset closes all open notices in one transaction and prints their IDs. It
keeps notice history and refuses to run while a Skyrim Autotest run or recovery
holds the Windows session mutex. Use the executor's `recover` command to
restore an interrupted run before closing its notice.
