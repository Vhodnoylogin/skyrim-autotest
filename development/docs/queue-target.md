# Launch Queue target architecture

Develop 0.7.0 in C++ alongside Autotest 0.10.0. Use isolated fixtures for development.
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

## Migration and 0.8.0

0.6.0 clients pin Python source hashes and import the API. There is no cross-version
compatibility commitment. Ship matched clients and broker with a protocol handshake.
Refuse mismatches without bypassing scheduling. Drain existing tickets before switching.
Use one executable for broker, CLI and Dashboard modes where feasible. Rehearse
with a copied database and recorded traces. Require quiescence, verified backup,
single-writer switch, history and ordering checks, rollback drill and refusal of
incompatible clients. Never operate two live schedulers for one resource pool.
Keep global serialization until these checks pass.

0.8.0 adds all-or-nothing claims on canonical physical game root, deployment
and profile stores, saves, manager, SteamVR, foreground input and performance
isolation. Group aliases and shared roots across managers. Permit concurrency
only for proven disjoint claims or compatible reads. Preserve FIFO for each
contested resource and cap bypass of older requests. Benchmark claims exclude
other load generators. Test collisions, manager restart, stale snapshots,
simultaneous grants, lost responses, blocked downloads, handoff, manual VR,
recovery and starvation with simulated providers before live acceptance.
