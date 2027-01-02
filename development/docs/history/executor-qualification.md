> Historical reference. For current commands see the [native guide](../native-actions.md).

# Executor qualification in Skyrim SE and VR

Use an authorized Polygon window and a disposable profile for the selected
edition. Bring the matching portable archive and pin the native binaries and
winning VFS inputs in the operator configuration. The [example provider
recipe](owned-snapshot-example.md) builds a standalone `AutotestExampleObserver`
and prepares its edition-specific ABI 1 manifest and staging entries. These
scenarios expect `example.owned-snapshot` version `1.0.0`.

If the Polygon lease or claim fails its final local check, the integration
records the reserved SKSE dispatch as `not-sent` at `transport-admission`.
This outcome permits ordinary recovery under the remaining process and file
custody checks. A missing response after calling the POST transport still
requires Bridge operation readback and leaves the launch unresolved without
an exact receipt.

## Skyrim SE

Use [the full SE scenario](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/se-full-cycle.scenario.json)
with Skyrim SE 1.7.104.0 and the [combined DevBench recipe](devbench-136-se-combined.md).
Pin this same DevBench image for `se_look`, `se_motion` and `engine_hit_witness`.
Stage the independent aim and locomotion providers and the exact winning SkyUI
6.11 SE interface described in the [Inventory recipe](devbench-136-inventory-menu.md).
Set the required `inventory_movie.sha256` to that recipe's SWF hash. The native
provider checks the resource resolved by Skyrim before inventory input and
records the active Scaleform URL while Inventory is open.
Select `se_new_game_ui: true`, `se_fixture_transition: "qasmoke-marker-moveto-v1"`,
`se_fixture_anchor: "qasmoke-west-navmesh-v1"`, `allow_owned_save_load: true`
and `se_shutdown: "window-close-v1"` on that profile. Native New Game and the
transfer are part of the executor's common preparation.

For the standard timed SE candidate, prepare the scenario with `--standard-se`
and use `se_shutdown: "main-menu-v1"` with the pinned native SE camera observer.
Ordinary movement precedes the stock combat lane preparation. The executor
checks the level native view and exact selected target before a single attack.
The timed example follows the owned load and precedes the return to the startup
anchor. Acceptance requires the stock menu confirmation and retained exit code
zero in addition to the gameplay and restoration evidence.

The scenario verifies forward travel and neutral input, off-axis targeting and
ordinary pickup of one dagger, equipment through Inventory, a weapon draw and
one native hit to an exact actor, and same-process save/load. Equipment is
changed between save and load, then observed restored. The independent ABI
observation runs on both world generations.

For forward travel, archive acceptance recomputes net horizontal displacement
from original native samples bracketed by the same live keyboard lease.
It checks the observed Forward mapping, the provider and input registries,
one press, its generation-fenced release, a neutral keyboard, and two
consecutive settled samples. It does not infer world heading or uninterrupted
activity between samples.

The SE archive check also validates the original look-provider registration,
pin, nonce-bound camera geometry and exact native mouse acknowledgements.
The off-axis dagger must produce observed camera rotation. A combat target
already on the crosshair can be confirmed by two consecutive snapshots.
Immediately before Activate or Attack, the executor independently checks
the same runtime reference again. Pickup needs the original inventory and
reference readbacks. Attack needs independent health loss and one matching
hit in the recorded native capture window. The window uses the locally
recorded dispatch timestamp and original native QPC data. It does not
establish the exact order of the hit relative to processing the input edge.

## Skyrim VR

Use [the full VR scenario](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/vr-full-cycle.scenario.json)
with the [room-first startup and process custody configuration](vr-startup.md),
the [file adapter](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/docs/driver-protocol.md), Skyrim VR 1.4.15, a Realm of Lorkhan
profile, the core's verified native player and crosshair observations,
and the approved VRIK and HIGGS files needed by the virtual controller fixture. Configure
`vr_shutdown: "console-qqq-grace-v1"` and [read-only save mapping](vr-save-mapping.md).
The common executor selects New Game, confirms playable Realm of Lorkhan, and
proves MO2's copied-profile save mapping before the physical probe.

The probe checks both controllers and motion in the Realm, ordinary inventory
pickup, and exact HIGGS hold and release in QASmoke. Jump is diagnostic.
Before the grip fixture exists, the executor observes a neutral-input pose
with the right controller aimed away from the drop site. After dropping the
item, it restores that pose and verifies a ready world and two independent
target-free readings before retiring the fixture. The continuation observes
one picked-up firewood
(`Skyrim.esm:06F993`) in QASmoke, saves, removes the firewood through an owned
fixture action, and independently reads its restored count after a
same-process load. Use a fresh profile with no starting firewood so the
successful pickup yields exactly one. The scenario stops if it observes any
other count. The independent ABI example reads the player before and after the
load. A separate [virtual controller scenario](https://github.com/Vhodnoylogin/Skyrim-Autotest/blob/947010578cdd527e57bc255ee949c67b12e5ebd9/development/common/src/main/skyrim_autotest/examples/vr-physical-cycle.scenario.json)
covers controller gameplay without the save/load check.

For an isolated candidate with a direct controller `Activate` action, use the
[VR pickup qualification](vr-pickup.md). The same explicit mapping option can
run with the full scenario once its staged control-map pin is included.

Retain the raw physical input, inventory counts, and HIGGS hold/release
observations with the exact owned save pair and load lifecycle.
Pickup acceptance links the last pre-press selection, one driver pulse,
the observed neutral release and the final paired inventory and reference reads.
An intervening command that can account for the effect independently invalidates
the pickup evidence. Ordinary readback polling is supported.
The full probe also admits the core's pinned reference and node
schema before scenario actions. It logs one main-thread sample of the
player, first-person right hand, and exact loaded object before grip, during
the verified hold, and after release. The archive matches the three raw
replies to the controller phases, the same world and the object's runtime
handle. The positions describe scene geometry and the distance from the
hand node to the object's scene origin. Havok contacts and continuous
attachment require their own observations.

## Evidence and result

Use the [timed native fixture preparation](owned-snapshot-example.md#build-the-timed-actor-example)
to add source-timestamped action evidence to the full qualification. Its
`--timing --full-cycle` mode preserves the edition's gameplay and save/load
checks and adds four steps in the resulting QASmoke world. The timed DLL and
Papyrus script are separately pinned inputs to the operator's configuration.

Before submitting through Polygon, validate the exact extracted package and
the local operator inputs with:

```powershell
python run.py --config <operator.json> config-check --qualification --scenario <full-cycle.scenario.json>
```

This verifies the required launch and shutdown policies, declared module pins,
the standalone example provider's exact ABI contract, and staged source files.
For VR it also verifies the registered SteamVR images, the pinned stock
driver archive and the prepared file adapter. See [VR startup](vr-startup.md)
for the local archive path. Add `--profile "<source profile name>"` to verify the
named local profile, exact SKSE registration, Root Builder inputs, original
profile for save custody, and installed VR fixture pins. With
`copied_profile_mods` it also computes the disposable copy's exact mod and
plugin lists and their hashes. The receipt describes the local files checked.
`qualificationProfile.sourceProfileSelection` compares the named source with
the selection stored in `ModOrganizer.ini`. `persisted-selection-differs`
identifies a mismatch in those files. Polygon checks the actual active
selection at dispatch. An order for a different active profile needs the
existing authorization for exclusive selection.
The named-profile check adds `qualificationProfileSha256` to the dispatch
inputs. This fingerprint covers the edition, profile name and path, three
source order documents and required native module hashes. The executor checks
it before setup and rechecks the order and module files before SKSE dispatch.
The run archive retains both receipts. The Bridge separately observes the
declared VFS winners from the prepared copy.
Bridge ownership, VFS winners and loaded DLLs require their normal runtime checks.
Plain `config-check --scenario <file>` remains available for general scenarios
and can validate a draft whose dependencies are not yet prepared.

To diagnose an already prepared automatic order, review its exact draft files
without registering the order or connecting to MO2 or the game:

```powershell
python run.py review-draft --draft 'D:\path\to\se.order.draft.json'
python run.py review-draft --draft 'D:\path\to\vr-stock.order.draft.json' `
  --installation 'D:\path\to\installation.json' --installation-sha256 <receipt SHA-256>
```

`current.files` identifies matched, changed, missing or unreadable inputs by
path and SHA-256. An `observed` file has no applicable expected digest; for
example, an older draft may reference a local copy of the scenario at a different
path from the one pinned by the current installation. Paths that are links or
reparse points are refused. If the configuration is unavailable or its pinned
bytes changed, the other input files are listed as `not-inspected`.
`current.profile` reads the requested and persisted selection using the same
INI bytes that were hashed. `current.rootBuilder` checks only the explicit copy
directory for `BuildData.json` and `Backup`; use `config-check --qualification`
for the separate passive or full Root Builder checks.

`recordedAdmission` comes from exactly one matching draft path and hash in the
optional pinned installation receipt. The `current` observations are independent
of that historical decision. Exit 0 means the reported local checks passed;
exit 2 means an input was invalid or a local check failed. File observations
are per-file snapshots. Polygon still controls dispatch and preserves its own
holds. This command always reports `authorizesRun: false` for a valid review.

After a live attempt, keep the complete run directory. Use the same extracted
executor that produced it to verify the original archive without opening a game,
profile manager or live endpoint:

```powershell
python run.py qualify-run --edition se --run-directory 'D:\path\to\runs\20261122-140005-5152da'
```

Select `--edition vr` for the separate VR run. The verifier reports each gate in
JSON and exits with code 0 for `verified` or 2 for `not-qualified`. It requires
the exact packaged scenario (including the documented direct-binding variant
for VR and the timed variants), the run's executor source hashes, and the
original artifacts. A full scenario also records the exact loaded module paths and their pinned image
hashes in `qualification-modules.json` after world readiness. Preserve this
receipt with `state.json`, `result.json`, `steps.jsonl`, `run-review.json`, the
step receipts and raw replies, the collected logs, the owned profile archive,
and the pinned manifest in `test-extensions/`. The `declared-gameplay` gate
joins both example samples to the original registry, capability replies,
loaded DLL and process. It checks the native snapshot epoch and sequence
against the two verified worlds on either side of the owned save load.
The `owned-launch` gate verifies the original DevBench inspection and release
admission before the scenario. For a managed VR Root Builder profile it also
replays the original cold and post-boot order documents bound to the SKSE
operation.
Archive verification checks consistency of the recorded evidence. It cannot
authenticate a deliberately rewritten archive or replace a live run.

## Recheck the release candidate across editions

Run this command from the candidate checkout or its portable distribution
after Polygon has retained the final timed full-cycle packets for SE and VR.
Keep `packet.json`, its original qualification receipts and the complete run
archive at their pinned paths. Obtain their SHA-256 values and the distribution
manifest hash from the independently retained records.

```powershell
python -I -B -X utf8 tools/qualify_release.py --distribution 'D:\candidate' `
  --manifest-sha256 '<manifest sha256>' `
  --se-packet 'D:\polygon\se\packet.json' --se-packet-sha256 '<SE packet sha256>' `
  --vr-packet 'D:\polygon\vr\packet.json' --vr-packet-sha256 '<VR packet sha256>'
```

The command verifies the three distributable archives, then replays both
native verifiers with the exact executor source catalogue. Each edition must
have its own Polygon attempt, one game start, complete restoration, and all
timed full-cycle proofs. The original input receipt links source profile order,
loaded module hashes, the staged DLL and PEX, and the dispatch fingerprints to
the archive. Retain the report with the candidate manifest.

Omit an edition's two packet arguments to see the pending gate. Exit 0 reports
`qualified` for this scoped evidence pair. Exit 2 reports missing or unverified
evidence. The `controlEvidence` of each verified edition identifies the route
and the covered player actions separately from owned save/load. The VR timed
scenario uses virtual OpenVR controllers and exercises tracking, movement,
pickup targeting and HIGGS grip and release. DevBench can label this in-process
OpenVR transport `physical_openvr` while SteamVR is supplying virtual devices.
VR Inventory UI, equipment, weapon draw and combat need their own runs.
`additionalAcceptanceRequired` lists independent scopes including physical VR
hardware, owner handoff, live text and speech, original PNG capture and actual
Polygon delivery to the origin. A qualified timed pair covers its tested
configurations and ABI example. Other mods need their own verification.
Publication and subsequent game launches remain separate owner decisions.

For a regular SE scenario with `move-hold` steps, use the read-only motion verifier:

```powershell
python run.py verify-motion --run-directory 'D:\path\to\runs\20261123-120000-abcdef'
```

The command requires a finalized archive with all declared step receipts and the
preserved executor source catalogue. It checks each motion step against the
original journal, including the DevBench registry, OS module image receipts,
the native player's identity, the timed keyboard lease, and neutral release.
The holds must occur in the same initial playable cell. Original world-event
envelopes marked with `transitionKey: initialWorldTransition` must cover the
interval through the final hold. Standalone save readers may observe the same
events without advancing this cursor. The command exits 0 with `verified` or 2
with `unverified` and a refusal reason. It works with any initial cell that
provides the evidence above and has no game or MO2 dependency.

`sampledMovementNs` sums movement supported by native samples inside each hold.
It excludes time between holds and does not claim continuous movement. The motion
result is independent of the mod verdict and the full-cycle `qualify-run` result.

For a declared same-process `load_game` or explicit `restart_game` in SE or VR:

```powershell
python run.py verify-load --run-directory 'D:\path\to\runs\20261123-120000-abcdef' --section steps --index 10
```

The index is zero-based. Use `--section postSteps` for a VR continuation. Keep
both original step receipts and replies, the executor source catalogue, the
journal and the original ESS/SKSE under the run's `test-profile/saves`. The
verifier links the declared save and load to their original queued requests,
exact archived pair, world guards, unique native lifecycle events and the
observed playable destination. With multiple loads, select each load by index.
The generation advances from the world active at dispatch. The save may have
been created in an earlier generation.

The command exits 0 with `verified` or 2 with `unverified` and a reason.
When checking an original step receipt fails, `receiptIssue` identifies the
declared save, load, restart or readback step by name and zero-based index.
It also gives the expected filename pattern and the number of matching files.
It distinguishes a missing or duplicate receipt from an incomplete, invalid or
unreadable record. A retained native load event can coexist with a missing
receipt. Consult the original run verdict and event journal for that history.

The native lifecycle events have no filename field. The proof links them by
their ordered interval and independently pins the request and pair.
The restart proof additionally checks the original reserved Bridge operation,
closure of the old game and loader, the replacement process certificate and
two advancing health samples for its listener. It reconciles the replacement's
event stream from zero and checks its startup before the owned load. SE also
requires the original temporary ESS mapping challenge in the archived saves.
The replacement process can use a different port or reuse a PID with a new
creation time. Its event cursor is independent of the old process.

Use subject-specific readback for the contents and effects of the save. Older
archives without the original markers cannot establish this proof.

Add `--readback-index <index>` to verify a later raw `inspect` step in the same
section whose provider is declared in `inspect_dependencies`. It links fresh
registry, probe and module evidence for that load's world to the original
request and accepted response. The verifier requires literal wire arguments
and verifies the guards around each archived polling response. A probe with
identical arguments is separate from the actual scenario read.
New recordings bind the registry, each probe and every accepted readback to
the DevBench port recorded by the original transport. A different port stops
the operation. Older archives retain their world and response checks with
`readback.devbenchEndpoint.status` set to `legacy-unrecorded`.

New recordings also recheck the requested provider's loaded module paths
and disk image fingerprints directly before and after each readback request.
The archive verifies those two samples against admission in
`readback.moduleContinuity`. The samples describe the two observed
boundaries. An unload and reload between samples can go unobserved.

The VR grip fixture starts its controlled transfer from the existing verified
world cursor. A retained probe reference has a separate creation and binding
record, and its guard advances the world cursor through the same original
event stream. Preserve those records with the physical test artifacts. For
an extension test selected in a VR `postSteps` continuation, the
[effect archive verifier](test-extension-abi.md#bind-a-mutation-to-an-independent-observation)
reconciles that stream from the probe's creation checkpoint through readback.

Both full scenarios require [original save custody evidence](run-review.md#original-saves)
with the verdict `unchanged` for the scoped original directories.
Preserve negative or partial results. An ACK confirms driver application, while
the independently observed game state establishes gameplay effects.

For the VR console close, qualification requires the owned `qqq` acknowledgement
and exact retained-handle exit code zero first observed during the original wait.
The durable wait must finish within its deadline. A later unavailable process
probe leaves the original exit evidence available. A forced close, an exit first
observed during fallback, and an unacknowledged command cannot qualify shutdown.
