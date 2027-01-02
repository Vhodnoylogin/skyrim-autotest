> Historical reference. For current commands see the [native guide](../native-actions.md).

# DevBench 1.36 candidate for Skyrim SE

Use one `devbench.dll` to qualify common SE operations. The candidate combines
the CommonLib array decoder repair, native Inventory, `tapUi` and fenced hold input,
`npc_persistence` and the native `engine_hits` witness. It also preserves the
bounded UTF-8 handling for the scalar `Game.GetGameSettingString` call used
to recognize localized startup and load dialogs.

Obtain the official pinned sources and apply [the decoder recipe](devbench-136-arraydecode.md)
in a new external checkout. Close source editors and finish any build work in
that checkout before staging the combined files.

```powershell
python tools/apply_devbench_136_se_combined.py --source '<build>/source'
python tools/apply_devbench_136_se_combined.py --source '<build>/source' --apply
```

Review checks the checkout, the decoder inputs and the pristine DevBench
registration and input files. Apply records a `se-combined-staging.json`
receipt beside the source. It makes one plan for shared registration and
lifecycle hooks with the owned payloads. Begin with the decoder-only checkout.
The individual inventory and hit recipes edit those same files. Compile the
staged source with the pinned x64 Xmake commands and dependency lock from the
decoder recipe. Use the same source for `devbench-tests` and `devbench`. Record
the actual DLL, PDB, toolchain, source, lock and native test receipt hashes.

The fixture provider's source originates at Autotest revision `c83066881b8f256d268fbde8e187288362d2e0d3`.
The current source treats a failed SKSE load as unavailable and maintains the
guards on actual persistent actors and VM handles. It owns its own SKSE
co-save record. The controller-collision mutation still requires exact SE
1.7.104 and its checked runtime bindings. The hit and fixture providers are
registered only outside VR. The engine calendar and `gfx` startup tool are
from official DevBench 1.36.

## Qualify with Polygon

Stage the exact built DLL through the owned executor configuration for a new
qualified Polygon window. Set `engine_hit_witness.devbenchSha256` to the DLL's
hash for scenarios that require event confirmation. If the DLL is staged by
`staged_plugins`, the two hashes must match before startup. Pin World Observer and
the winning MO2 configuration separately. For SkyUI navigation, include the
exact winning Inventory movie and verify its live keyboard mode and focus.

Prove world readiness for the common executor first. A pinned disposable save
and its matching SKSE co-save provide one startup route. The New Game route
uses the actual Scaleform `gfx` contract in DevBench 1.36, followed by observed
character setup and settled gameplay. Run the startup route that the intended
operator configuration will use. Then verify ordinary inventory navigation,
one native attack with exact hit evidence, and a persistent NPC's identity
across an owned save and load. Record the real exit and independent restoration
with all tool and profile hashes. Mod-specific tests continue in each mod's
repository.

Use `nativeUi:true` and a distinct `actionId` on each Inventory transition for
the official base. A gameplay snapshot that includes Inventory uses its typed
native UI observation in the same cell. The [SE movement hold](se-locomotion.md#one-witnessed-native-movement-hold)
adds independent gameplay observations and requires this host's `input.fencedHold`
capability. The [SE gameplay aim](platform.md#aiming-the-se-gameplay-camera)
uses `se_look_input` and a separately pinned camera observer. For a generic two-actor persistence
case, declare `npcPersistence:true` and the exact `npcPersistenceRoster`
alongside `nativeBindings`. The ordinary `actor-fixture` creation takes
`maximumCreations:2`, an exact allowed tag and its plugin-local NPC base.
After a `save-state` load, `actor-fixture-identity` reads the current native
identity against the saved remap witness.

Separate SE and VR runtime qualification remains required. Rebuilding the
native source or changing the chosen DLL invalidates earlier exact host
qualification for a sealed subject run. A new host qualification and a new
subject preparation must bind to the new DLL before a case uses it.

## Compose a subject-owned reader for testing

Start from the completed generic source staging receipt. For the existing
Living Physique reader, use its own `src/test/devbench/stage.py` from the
Living Physique repository. Pass the exact reviewed `src/Tools.cpp` SHA-256
from the generic staging receipt as `--tools-sha256`. Review the changes, then
repeat with `--apply` in that same disposable DevBench working tree. The reader
recipe expects the pinned 1.36 checkout and preserves the generic engine-hit
registration. Build and verify the actual composed DLL before using its hash
for both `engine_hit_witness` and the [inspect prerequisite](test-extension-observations.md#prerequisites-for-an-existing-inspect-handler).

Keep the subject reader sources, test manifests and scenarios in their owning
repository. External overlays and DLLs belong in disposable build directories.
The stock DevBench C API also supports registering an independently built test
DLL, which can supply the full versioned observation envelope without a source
overlay.
