# Skyrim Autotest release plan, 2027-01-02

[Goal register](../../goals.md) tracks individual outcomes. Blank completion means open.
Versions are targets. Ship SE/AE and VR together with the same number. Publication,
main and develop require explicit release approval. Requalify changed archives.

## Released baseline for 0.10.0 with Queue 0.7.0 and MO2 API Bridge + Research 3.0.0

The [integrated tests](native-rc-acceptance.md) used Autotest `30efcc5`,
Queue `c999995` and Bridge `7d09da5`. The released Autotest tag is
`v0.10.0` at `9470105`. The shared queue runs 0.7.0. Keep the 0.8.0
administrative broker and its Bridge admission work isolated until a coordinated cutover.

Initial reference commits were Autotest 8a3b60d and Bridge e48c353.
[Previous acceptance](native-bridge-acceptance.md) covers the old client and DevBench
1.44.0. The original development and release checklist follows. Vortex
requires its own live Bridge contract.

1. Freeze a baseline. DevBench 1.46.0 from Nexus 181326 is installed separately on
   SE Test and VR Test in Skyrim Autotest SE/VR and their Observers variants.
   Seven files each matched the unpacked archive, DLL version 1.46.0.0.
   See devbench146-install for hashes. Retain the disabled 1.44.0 mods and
   leave other profiles on their selected versions. Regenerate test pins, compare
   headers from matching SDKs when available, live extension descriptors, health,
   supported operations and config rewrites. Do not infer an ABI from the version.
2. Freeze sanitized success and refusal traces with Bridge. List each manager
   assumption in connection, runner, guardian, queue handoff and recovery.
   For a missing operation send Bridge the smallest reproducer and propose
   a capability. Prove the interface with a fake provider lacking MO2 paths.
3. Build a C++ library without a game SDK, plus distinct game and transport
   adapters. Only the Skyrim adapter may use SKSE or CommonLib. Keep all
   platform calls outside the reusable executor. No Autotest executable.
   The model uses Bridge directly for preparation, launch, restart, crash
   recovery and post-exit verification. Queue coordinates access only.
   The first [native API](native-actions.md) now covers scene, reference pose,
   node transforms, menu state and player inventory. It calls game APIs via
   [Game](../products/autotest/core/README.md) on the game thread. Compare observations with
   the previous implementation during live qualification. Preserve permission
   checks and deny unknown actions.
4. Extend the native path through session ownership, typed action registry,
   versioned JSON input, timeouts, lifecycle, recovery and evidence writing.
   Run new game, inventory change, save, reload, process restart, second load
   and restoration without invoking Autotest Python code for that script.
   Track remaining Python paths by feature. Keep the old client as a test
   reference only. No cross-version compatibility requirement.
5. Build a paired candidate and rerun script and live agent on SE and VR Test
   through the shared queue. Verify process birth, actual game image, advancing
   game frames, VFS receipts, both save pairs, control transfer, unchanged
   originals and cleanup. Include negative tests for missing capabilities,
   older runtimes, imported saves, protected screenshots and VR controllers.
   Separately record virtual and hardware coverage and actual manager combinations.
   Root Builder and RootDNA are alternatives. Test Watchdog with supported
   setups and no manager of root files where applicable. Never disable a user's
   protection to obtain a pass. Report unsupported combinations explicitly.
6. Freeze hashes, migration guide, supported versions and rollback for both
   projects. Stage matching GitHub and Nexus descriptions with cross-links.
   After owner approval coordinate one release window, verify both dependencies
   are obtainable before announcing. If a package fails, hold the announcement.

### Launcher contract and ownership

The model selects the source, temporary session, game, workload and resources
outside the game. The in-game core has no manager, profile or launch API.
Adapters expose discover, capabilities, prepare, verify, launch, observe,
saveCandidates, checkpoint, restore and recover. Each response carries provider
identity, session identity and availability or a concrete reason. The host
binds game identity independently. Only the MO2 adapter knows runtime-layout,
session/ping, environment, resources, sourceOrder, prepare, run, operations,
procs, checkpoint, restore, instance, boot, profile, lease and operation identifiers.
Bridge checks order, VFS, source protection, deployment and return. The model
chooses when to create and release the copy and stores Autotest results outside
the mod and Overwrite. For client-save-pairs/2 copy only checkpointed pairs to
runs/<id>/saves, verify sizes and digests, then send saveReceipt before removal.

Bound reads may wait on incompleteSaveObservation, restoring and awaitingCheckpoint
with matching identity and a deadline. Reconcile a lost write response by reading
state. No blind replay. Test client crash with persisted ownership, boot change,
foreign files and interrupted restoration. Unknown ownership preserves data and
blocks automatic continuation. Vortex Bridge must prove equivalent readiness
and rollback using its own deployment semantics. No VFS or MO2 layout assumption
in core and no second deployment implementation in Autotest.

### Catalogue contract

Each action declares stable ID, typed arguments, units, coordinate space, allowed
modes, mutability, required capabilities, deadline and result schema. Discover
live adapters and intersect their capabilities with session policy. Return
unavailable reasons before dispatch. Attach run, step, world generation, clock,
optional frame, validity and raw artifact reference to compact results. Generate
MCP schemas and help from this registry. Compare identical requests across modes,
including rejections, timeout, stale readings and duplicate command IDs.

## Following paired cores

| Target | Scope and exit criteria |
|---|---|
| [0.11.0](acceptance-0.11.0.md) | Main menu, saves, vanilla and alternate start, creation, dialogs and notifications. Test vanilla, RaceMenu, VR, SkyUI, MCM, Scaleform and [SKSE Menu Framework](https://www.nexusmods.com/skyrimspecialedition/mods/120352) separately where available. Discover controls, read, select, verify and report unsupported surfaces. |
| 0.12.0 | Player movement, navigation, virtual devices and inventory. Prove actual input and arrival. Forced setup cannot satisfy a player action. |
| 0.13.0 | Spatial and continuous telemetry. Retire duplicate Geometry in coordination with Physics. See the two independent tests below. |
| 0.14.0 | Script, Agent and text Assisted use the same contracts. Replace assist with migration guidance after parity. [Speech](speech-broker-requirements.md) is optional. |
| 0.15.0 | Finish C++ migration including MCP, archive verifier and reports. Test on a clean host without system Python. Python can remain in development tests, build tools and optional external examples. |
| 1.0.0 | Validate installation, upgrades, performance, capability matrix, supported managers, hardware and virtual VR, examples and stable APIs. Record a real setup-to-restoration demo after major fixes. |

For UI provenance separate initiator, MESG origin and override, Papyrus or DLL
call site and SWF supplier. Only a correlated event proves a caller. Record
inferred or unknown when ambiguous. Never choose a button based on wording alone.

Spatial acceptance A: move a reference while holding the camera fixed, then
change camera and pose without moving the reference. Check expected world,
cell, position, angular wrap and tolerances against the reference itself.
Spatial acceptance B: fix the reference and change a pose, morph or garment.
Compare matched bone-relative and world vertices at known times, dimensions
and penetration against a control without screenshots. Track mesh identity,
perspective and sample gaps. Label pre-skin CPU, estimated deformation and
observed final vertices separately. Missing final GPU evidence stays unknown.
Geometry alone cannot establish lighting, textures or occlusion.

## Paired core and add-on targets

Each row is a planning target. It becomes a supported combination after tests on the
specified core build. Version numbers in the add-on columns belong to those tools.
Do not treat the old Python prototypes as releases of the matching native versions.

| Autotest | Physics | Video | Benchmark | Diagnostics |
|---|---|---|---|---|
| 0.11.0 | — | — | — | Save Inspector, offline C++ library and CLI on the hub |
| 0.12.0 | 0.8.0 unified reads | 0.1.0 native recording | 0.1.0 Riften camera and Stress | — |
| 0.13.0 | 0.9.0 Geometry moves to core | 0.2.0 only for verified compatibility fixes | 0.2.0 walking and camera routes | — |
| 0.14.0 | 0.10.0 supported controls | 0.3.0 audio and synchronized clips | 0.3.0 comparisons | — |
| 0.15.0 | 0.11.0 GPU capabilities | — | 0.4.0 expanded Stress | — |
| 1.0.0 | 1.0.0 stable API | Requalify | Requalify | Recheck format and reports |

The first native trio shares the 0.12.0 action catalogue and input adapters.
The 0.13.0 move needs world and shape measurements plus continuous telemetry.
A dash means no feature release scheduled. Retest carried versions or identify
them as unavailable for that core. Before recommending an in-game package,
record both source revisions, package hashes, API version and required actions.
Check discovery, signatures, units, unavailable-provider errors and one positive
scenario per supported edition against the actual archives. Reject an incompatible
pair before dispatch. An observed capability takes precedence over a version guess.

Save Inspector ships separately. Its pairing covers the exported co-save format
and report schema in the indicated release cycle. It remains usable with the game
closed, with no installed Autotest core. An in-game caller requires its own tests.

## Component scope

- [Queue design](queue-target.md). Native development starts alongside 0.10.0.
- Physics 0.8.0 unifies reads, 0.9.0 moves geometry to core, 0.10.0 adds supported
  controls, 0.11.0 probes GPU support and 1.0.0 stabilizes. Havok and CBPC are
  distinct adapters. Expose Bullet observations through the actual SMP provider.
- Video 0.1.0 starts in C++ using the tested Python prototype as an oracle.
  Include encoder discovery, quality settings and long recordings immediately.
  Reserve 0.2.0 for measured compatibility fixes only if needed. 0.3.0 adds
  opt-in game audio and synchronized clips. Package reproducible FFmpeg/ffprobe
  separately within Video only after source, license, build flag, patent and
  Nexus review. No nonredistributable builds or GPU drivers.
- Benchmark 0.1.0 unifies camera and Stress. 0.2.0 pairs walking and flight
  on each route: Riften gate-market, market-keep, lower canals; Whiterun
  gate-market, market-Dragonsreach, homes-Jorrvaskr; Winterhold approach-center,
  center-bridge, ruins-outskirts. Verify paths in game. 0.3.0 compares runs
  and segments. 0.4.0 expands Stress. Telemetry levels belong to core.
- [Nexus add-on hub](https://www.nexusmods.com/skyrimspecialedition/mods/207361) is a draft.
  Its primary file is Save Inspector 0.1.0 (standalone CLI and SDK).
  Physics 0.7.1 is in Old on the hub and archived on the core page.
  Keep the old Video, Riften and Stress prototypes offline. Preserve
  update paths and links, review each package independently. Core LICENSE
  already says MIT. Changing page permissions does not relicense dependencies.
  Keep the hub unpublished pending approval.
- Future shared Bethesda core retains game-independent contracts and per-game
  builds. Skyrim bindings stay in the Skyrim adapter.
