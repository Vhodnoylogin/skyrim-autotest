# Launch Queue responsibilities

The installed 0.7.0 broker uses the original global process gate and observer
API. The independent 0.8.0 candidate works with administrative reservations.
See the [CLI and operator guide](../products/queue/README.md).

## Division of responsibility

| Component | Authority |
| --- | --- |
| Controller | Selects a declared target, keeps the private ticket, opens the manager after acquisition, delegates, drives the scenario and collects results. |
| Queue | Schedules declared conflicts, authenticates local participants, records reservations and decisions, issues one-use action rights and requires a confirmed return. |
| Bridge | Determines the actual resource, sees manual and concurrent use, verifies the requested deployment and its availability before changing it and before launch, proves the game relationship, checks exit and restores its changes. |
| Game adapter | Binds the current process and session to the action and verifies its right immediately before execution. |

Queue has no manager HTTP client, game tree scanner, mod catalogue, driver
switcher or physical directory lock. OS checks identify the delegated peer
and the game communicating over IPC. Bridge can guard its own writes and
explicitly protected originals. A reservation is no substitute for checking
an unknown or manually occupied installation. Missing evidence blocks action.

## Scheduling

A ticket describes a registered target, edition, mode, intended access and
handoff preference. The broker enforces FIFO among conflicting requests.
The first conflict is reported as performance isolation, declared resource,
manager, game session or foreground input. A recovery reservation continues
to block competitors. A later disjoint request may proceed. Once claimed,
equal opaque Bridge resource IDs conflict even for different labels.
A Vortex target uses the same registry shape, but the current diagnostic
extension does not establish a live binding. The older process observations
remain available through history. No new process sampling occurs here.

The intended example is a background SE test during another VR application.
SteamVR alone no longer vetoes a Queue request. The controller and Bridge
must still establish that the actual operations avoid shared input and
conflicting resources. Neither a ticket nor a minimized loader proves this.
A simultaneous run with a physical headset and a focus check is outstanding.

## Bridge admission version 1

Use one UTF-8 JSON request (up to 65,536 bytes) and one response (up to 262,144
bytes) per local message-mode pipe connection. The client acknowledges the
response with a single `+` byte. The production pipe is
`\\.\pipe\Skyrim.LaunchQueue.1.<user SID>`. The expected broker image is
`%LOCALAPPDATA%\Skyrim Launch Queue\SkyrimLaunchQueue.exe`. A private fixture
uses its own test channel and broker. Never pass the ticket owner key to
Bridge or a Bridge access token to the game.

Every request from Bridge contains exactly `protocol="launch-queue/1"`,
`version="0.8.0"`, `op`, `id` (ticket), `instanceId`, `serverBootId`,
`operationId` (delegation), `resourceId` (64 lowercase hex digits) and the
extra fields below. Only the delegated process can speak for that ticket.
The manager path must match its registration. PID and decimal FILETIME
must match the process on the channel.

| Operation | Extra fields | Effect |
| --- | --- | --- |
| `bridgeCheck` | None | Read the last receipt and keep an active reservation alive. |
| `bridgeClaim` | None | Reserve the opaque resource, transitioning from delegated to claimed. |
| `bridgeReady` | `leaseId`, `profile` | Confirm preparation. Only this ready state grants launch rights. |
| `bridgeGame` | `binding`, `launchKey`, `game`, `loaderPid`, `loaderBirth` | Record a single confirmed child for the launch. |
| `bridgeExited` | `launchKey` | Clear that game and associated rights. Return to ready only while active. |
| `bridgeFinish` | `outcome` | Confirm a full return, verified stable deployment or need for recovery. |
| `bridgeHandoff` | `next` | Confirm the exact offered recipient on the same manager. Valid for five seconds. |

The game descriptor contains `pid`, `creationTimeText` and absolute `path`.
Both birth times are decimal FILETIME strings. The binding has `instanceId`,
`serverBootId`, `leaseId`, `profile`, `run` and a separate `operationId` for
the actual launch. The owner must bind that exact observation. Reusing a
launch identity or an obsolete game process must fail.

Responses have `protocol`, `version` and `ok`. On failure read `error`.
A successful admission has schema `bridge-admission/1`, ticket ID, target,
edition, mode, access, delegation identifiers, state, phase, resource,
lease, profile, launch and last exited launch keys, `canChange` and
`canLaunch`. The resource field is null until claim. Lease and profile
are null until ready. Only the current game has a launch key.
Read back missing replies with `bridgeCheck` and owner status.
Recover missing HTTP operation results by route and client operation ID
under the same instance and boot. Never infer success from a timeout.

## Return and recovery

Refresh the owner and Bridge independently every 30 seconds. Expiry after
120 seconds, manager loss or broker interruption prevents normal continuation.
Use `reconcile` only after a confirmed claim with an outstanding recovery, on
the same instance and a fresh boot with a new delegation ID. Recovery retains
the previous resource, lease and any outstanding game key. Both readiness
flags are false. Verify the exit before `bridgeExited` and return all owned
state before `bridgeFinish`. A partial root repair leaves the ticket in recovery.
A verified `restored` or `persistent` finish allows the owner to close the
ticket. An explicit `recovery` outcome blocks further use.

## Evidence

The private Windows broker and Bridge 3.1.0 test host `02cf2a2e` exercised SE,
VR hardware mode and virtual VR mode with stand-in processes. Each mode ran
two process bindings, scripted and agent commands, two checkpoints, client
save collection, restoration and release. A subsequent ticket acquired only
after release. A live manager transfer was outside this test. The controller recovered 18 lost
HTTP responses through GET without repeating a POST. These checks do not
establish behavior with real games, Vortex or physical VR. The live pool
remains on 0.7.0.
