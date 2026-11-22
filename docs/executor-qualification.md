# Executor qualification in Skyrim SE and VR

Use an authorized Polygon window and a disposable profile for the selected
edition. Bring the matching portable archive and pin the native binaries and
winning VFS inputs in the operator configuration. The [example provider
recipe](owned-snapshot-example.md) builds a standalone `AutotestExampleObserver`
and prepares its edition-specific ABI 1 manifest and staging entries. These
scenarios expect `example.owned-snapshot` version `1.0.0`.

## Skyrim SE

Use [the full SE scenario](../skyrim_autotest/examples/se-full-cycle.scenario.json)
with Skyrim SE 1.7.104.0 and the [combined DevBench recipe](devbench-136-se-combined.md).
Pin this same DevBench image for `se_look`, `se_motion` and `engine_hit_witness`.
Stage the independent aim and locomotion providers and the exact winning SkyUI
6.11 SE interface described in the [Inventory recipe](devbench-136-inventory-menu.md).
Select `se_new_game_ui: true`, `se_fixture_transition: "qasmoke-marker-moveto-v1"`,
`se_fixture_anchor: "qasmoke-west-navmesh-v1"`, `allow_owned_save_load: true`
and `se_shutdown: "window-close-v1"` on that profile. Native New Game and the
transfer are part of the executor's common preparation.

The scenario verifies forward travel and neutral input, off-axis targeting and
ordinary pickup of one dagger, equipment through Inventory, a weapon draw and
one native hit to an exact actor, and same-process save/load. Equipment is
changed between save and load, then observed restored. The independent ABI
observation runs on both world generations.

## Skyrim VR

Use [the physical VR scenario](../skyrim_autotest/examples/vr-physical-cycle.scenario.json)
with the [room-first startup and process custody configuration](vr-startup.md),
the [file adapter](driver-protocol.md), a Realm of Lorkhan profile, a pinned
World Observer with native player and crosshair observations, and the approved
VRIK and HIGGS files needed by the physical fixture. It checks both controllers
and motion in the Realm, ordinary inventory pickup, and exact HIGGS
hold/release in QASmoke. Jump is observed as a diagnostic. The regular state
read and the standalone ABI observation follow the physical probe.

The physical scenario ships without owned-save actions. A VR save/load check
also needs an authorized, pinned ESS/SKSE fixture or admitted native save
mapping capability. For fixture qualification, pin the pair to the actual
profile and confirm its initial world before adding `save_game` and `load_game`
to the continuation. The expected load cell belongs to the saved checkpoint,
which may be QASmoke after a probe that started in the Realm. Retain the complete
mapping and load evidence with the run. VR inventory pickup and HIGGS hold need
separate positive observations even when they use the same driver.

## Evidence and result

Run `config-check --scenario <file>` against the exact extracted package before
submitting through Polygon. It validates the scenario and declared contracts.
For live acceptance retain `result.json`, `steps.jsonl`, `run-review.json`, the
step receipts and raw replies, loaded module evidence, and profile restoration
evidence under the same run ID. Require actual gameplay readiness, each check
passing, controlled exit, and restored environment for each edition separately.
Preserve negative or partial results. An ACK confirms driver application, while
the independently observed game state establishes gameplay effects.
