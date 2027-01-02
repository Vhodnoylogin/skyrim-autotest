# Launch Queue target architecture

Queue 0.7.0 is the installed baseline. Develop 0.8.0 on isolated fixtures.
For live acceptance, drain the shared scheduler, switch the entire pool
for a coordinated window and return it after verification.

## 0.7.0

One per-user broker owns scheduling and durable transactions. The broker,
CLI and read-only Dashboard are modes of one executable. Its clients use
versioned local IPC restricted to that user.
Keep service data outside installed binaries. Provide short request/status/
acquire/release/cancel/list calls, caller keys, issue order and recovery.
Keep explicit client and server version negotiation. A queue grant is not
authorization to start programs, edit profiles or close windows.

Provider adapters observe MO2, Vortex, games and SteamVR concurrently. Each
snapshot identifies provider, installation, PID/birth, boot if supported,
observation age, profile, pending work, transfers, dialogs, manual use,
recovery and deployment state. Show reason, owning requester, blockers and
age, never credentials or download names. An unavailable provider differs
from an inactive one. Unknown or stale activity on an overlapping resource
blocks a grant. Require a fresh observation at acquisition. Monitor Vortex
processes conservatively until its Bridge proves deployment state. A manager
adapter never deploys files. Show both managers even under global exclusion.

Ticket states: queued, ready, acquired, returning, closed. Allow cancellation
before ownership and recovery on ambiguous return. Ready is advisory.
Reconcile an interrupted write by key. Persist owner identity and heartbeat,
verify children after a crash and require recovery before reuse. A handoff
needs exact compatible resources, fresh idle state and no pending close.
A successful binding or handoff records the specific manager identity.
An observed replacement boot moves that ticket to recovery. An unknown
observation blocks transfer without asserting a boot change.
A manual session always wins. Do not force-close processes to clear a queue.

## Resource scheduling in 0.8.0

Classify an operation from the registered target and the requested access mode.
Resolve each physical directory through Windows directory handles. Hold IDs for
game, manager, both Bridge ports and the optional complete set of data, profile,
mod, output, Documents and save locations. Detect aliases and containment in both
directions. Keep paths and reservation evidence out of public ticket data.

A waiting request reserves no files. An older eligible contender retains FIFO
priority. Only an independently eligible background flat test can pass a
foreground request blocked by manual SteamVR. Once the runtime exits, that
exception disappears, including between a ready observation and acquisition.
No bypass is possible for overlapping active, returning or recovery grants.
A performance test is exclusive with respect to monitored work.

The per-edition unique reservation and ticket change commit together. At
startup, verify both directions of the reservation relationship and require
recovery for all previous owners. Validate identity and deployment evidence
again at binding, permission and action authorization. Do not infer manager
ownership from a path or game ownership from an image name. Preserve the
original game identity and manager boot until an explicit verified rebind.

Manual SteamVR remains visible to the Dashboard. Filter only registered
runtime images from a background SE operation. Never transfer that runtime
as part of an SE handoff. Check foreground process ownership while the
runtime is present. There is no focus guarantee at manager launch. Measure
focus, controller continuity and restoration with a willing operator before
claiming live headset coexistence.

See [the operator guide](../queue/README.md) for the request, registration
and reversible 0.7.0 migration. Both native binaries and callers must agree
on the same version. Retain one active broker per resource pool.

The portable and Windows fixtures exercise nested stores, transfers, loss of
responses, simultaneous grants, history, download activity and recovery. The
Bridge model uses stand-in game processes and synthetic SteamVR rows. It
cannot establish the behavior of a real headset or prove absence of stutter.

## Offline acceptance

Run CTest in a private build directory. The optional test
`upgrade_tests.exe --native-snapshot <legacy-board> <native-data-directory>`
opens three existing sources read-only and runs the upgrade, scheduler check
and downgrade only on SQLite copies in its current scratch directory. Run it
on a drained board. Never post a journal or ticket credentials in a report.

For a Queue-only test artifact, build with `development/queue/tools/build.py`,
then use `development/tools/build/package_native.py --queue-only` with
`--queue-source`, `--queue-build` and a fresh `--output`. Verify with
`verify_native.ps1 -QueueOnly -Packages <output> -QueueBuild <build> -Scratch <private-dir>`.
The standalone archive contains no game client or game qualification.
