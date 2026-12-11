# Launch Dashboard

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
older requests. SE and VR share the same queue. The board performs no game
launch. The normal executor checks the runtime and profile when invoked to
start the game.

Close your request after cancellation or once the stand has been restored:

```powershell
python run.py dashboard --db $board close --id se-001 --requester 'CLAW'
```

The next request advances. A replay with the original ID and identical fields
returns its current state, including `closed`. Use a new ID for a new attempt.
The same commands are available through the installed `skyrim-autotest` CLI.
