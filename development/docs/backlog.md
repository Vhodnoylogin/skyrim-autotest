# Development backlog

## Launch Queue 0.8.0 - block only conflicting resources

Track administrative admission, conflicting resources and Vortex under
[queue-admin, queue-resources and queue-vortex-observer](../../goals.md).
Queue 0.7.0 requires an empty process list at acquisition and return.
An unrelated VR session currently blocks even a background SE test.
The separate [0.8.0 branch](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/bde7e786bf891e9bc90326a5420b1b1204f4199e/development/docs/queue-target.md)
schedules requests against declared resources. Bridge owns the technical
checks in the following end-to-end requirements.

The Bridge team independently repeated the isolated test against host
`51b61fbc` using the same broker and game probe. Each of the three modes
completed two launches and two checkpoints, recovered six lost HTTP
responses, returned the save pair and released the ticket. These were
stand-in processes. Live Vortex admission and simultaneous VR play remain open.

- Derive requirements from the target and actual operations. A background
  SE/AE run with no shared input, focus, deployment or performance claims
  must be able to acquire, bind, run, restart and return while another VR
  game uses SteamVR. Verify uninterrupted VR input, focus and process identity.
- Block a VR driver replacement during a manual headset session. Block a
  shared game root, profile, exclusive input, conflicting deployment or
  benchmark isolation claim. Show the precise resource and reason.
- Recheck the same rules on queue admission, changes during play, handoff,
  exit and recovery. A foreign session must never be adopted or closed.
  Keep an unresolved conflicting resource reserved while unrelated work
  proceeds. Test a VR session starting and ending during an SE run.

See [Queue design](queue-target.md) for fairness and recovery.

## Offline SKSE co-save inventory

Implemented as [Save Inspector](../products/plugins/save-inspector/START-HERE.md) and the [C++ SDK](../products/plugins/save-inspector/SDK.md) for the 0.11.0 cycle. Read a verified copy of a .skse file
without starting the game or writing to the source. Emit deterministic JSON
keyed by numeric serialization ID, record type and version. Preserve unknown
IDs. Include input identity and size, record counts, payload sizes, separate
file, plugin and record header sizes, and the total accounted bytes. Require
an exact end-of-file match. Reject unsupported formats, overflows, incomplete
headers, impossible counts and lengths, unclaimed bytes and truncated payloads.
Report the offset and reason without returning a successful partial inventory.
Test empty groups, repeated types, multiple versions, unknown IDs, a large
record and truncations at each boundary. Compare two inventories for added,
removed or growing groups. A record count alone says nothing about the number
of actors. The client interprets subject-specific payloads such as CLAW CWLD.

## Live shape and material evidence

Extend `spatial-shape` in goals.md. Collect the actual loaded shape names,
material slots and diffuse textures for each reference, including body, head
and mane where present. Keep source NIF, configured paths, VFS winners and
observed material paths distinct. Mark unavailable evidence explicitly. Tie
samples to process, world generation and observed 3D identity. Invalidate
stale samples on replacement or load. Check two different actors alternating
forms, a location change, a reload and missing or incompatible assets. Keep
expected appearance, fallback policy and log analysis with the subject.

## Identity and provider checks requested by CLAW

Use `spatial-placement` for actor identity. Distinguish the same live reference
with an absent 3D tree, a detached cell, a disabled reference, a deletion flag,
confirmed removal and an unresolved lookup. None follows from a missing node.
Record the actor base and provenance. Resolve dynamic references afresh after
load. Require an independent mapping before comparing old and new handles.

Track `actor-morph-source` for repeatable OBody and SKEE evidence. Extend the
existing read-only world observer. On SE 1.7.104.0, compare player and NPC
under stock OBody A → B → A, a transformation, a reload and a direct-edit
control. Correlate assignment, native event origin, provider epoch and gaps
with SKEE presence, aggregate and individual key values. Recheck stable
samples. A zero value can be present. A callback alone proves neither final
geometry nor settled morphs. Keep provider absence and incomplete evidence
visible. The test client drives preset selection and mod-specific actions.

### First diagnostic consumer

CLAW compares 0.16.0 with its 0.16.1 candidate on the same SE route. Start
from fresh pairs. Save repeatedly without changing the world, visit new NPCs,
return, transform individual NPCs, leave and re-enter the cell, remove only
confirmed owned fixtures, then save and load both in process and after restart.
Use verified copies for migration. Correlate run, operation, process birth,
generation, tag, paired ESS and SKSE byte counts and SHA-256 at each checkpoint.
Compare totals by serialization ID and record type. CLAW interprets CWLD,
checks actor uniqueness, persistence and the state limit, and defines the
route, logging thresholds, negative controls and expected appearances.
Autotest supplies reusable evidence. No diagnostic changes the input files.

## Retired control modes

The Python runtime, Polygon and the former Dashboard are no longer built.
The native catalogue covers scripted and agent requests. Use the same action
schema in both modes. Future text assistance must keep the user in control.

## Run test scenarios through Vortex

**Planned.** [Requested on Nexus](https://www.nexusmods.com/skyrimspecialedition/mods/194830?tab=posts&comment_id=182821875).

A mod author who uses Vortex should be able to run an Autotest scenario through
the same local API without installing MO2. Downloading the ZIP through the
Vortex button is already possible. Running a scenario currently requires MO2.

1. Check which supported Vortex interfaces can identify the selected game,
   active profile, deployment, conflicts, downloads and running processes.
   Verify whether a test deployment and its saves can be isolated and restored
   without disturbing a playthrough. Document any gaps before implementing a launch.
2. Isolate manager-specific discovery, deployment, file checks, launch and
   restoration behind an adapter. Keep one scenario format, one DevBench
   client, the same evidence checks and the existing optional Launch Queue.
3. Exercise the adapter first on disposable installations. Verify the
   effective files and load order before SKSE starts. On ambiguous ownership
   or an outstanding deployment, leave the user's processes and files alone
   and report what prevented the run.

Acceptance requires repeatable SE/AE and VR runs, failed and interrupted run
recovery, and before/after checks on the original profile, deployment, saves
and active downloads. Check the existing MO2 workflow for regressions.

## Benchmark scenarios as a separate plugin

**Planned.** [Requested on Nexus](https://www.nexusmods.com/skyrimspecialedition/mods/194830?tab=posts&comment_id=182822481).

Follow the [paired release plan](release-roadmap.md). Use native actions to offer repeatable
measurement scenarios. Keep benchmark content and measurement overhead
out of ordinary Autotest runs.

- Start with a fixed route through Riften and capture frame times along the route.
- Add separate stress scenarios that increase actor or object counts in batches.
  Record the actual counts and stop if a batch cannot be verified.
- Keep edition, load order, save, weather, camera path, settings, warm-up
  and sampling windows with the results. Compare repeated runs on the same
  setup. Report interrupted runs separately.
- Demonstrate setup, a run and interpretation of the results.

Verify cleanup and unchanged original saves after success, failure and
interruption before qualifying a preset.
