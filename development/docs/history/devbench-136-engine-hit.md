> Historical reference. For current commands see the [native guide](../native-actions.md).

# Native engine hit witness

The SE attack candidate can require an engine hit that matches the player,
the disposable target and the observed right-hand weapon. The normal attack
still measures the target's health separately.

Add the exact built DevBench DLL hash to the operator's configuration:

```json
{"engine_hit_witness":{"devbenchSha256":"<sha256 of the selected DevBench DLL>"}}
```

Use an `input.perform` step with this semantic request:

```json
{
  "domain":"se-gameplay",
  "action":"attack",
  "actorTag":"practice-target",
  "durationSeconds":0.05,
  "requireEngineHit":true
}
```

Use the existing controlled attack fixture and equip and draw the exact weapon
first. Autotest verifies the actual DevBench registry, the unique loaded DLL
path, the pinned disk image and the runtime's hit capability before scenario
actions. The native capture arms once and matches incoming `TESHitEvent`
references against the retained player and target instances. Autotest compares
those native handles with its same-world observer evidence.

The hit path verifies fighting controls and an idle player before dispatch.
With `nativeAim:true`, the camera must be centered on the exact live combat
target at aim completion and before the click. The executor samples player
attack state around the one pulse. The journal and run review expose the
input receipt, sampled melee state, target health and validated capture
closure independently. A state that falls between samples remains unresolved.

The executor brackets the input request and capture close with the Windows
performance counter. It checks the process birth, native world epoch, capture
ID, lease, event order and reported losses. A matching event must be inside
that bracket and name the exact equipped source form. A fixture test may
inspect `combat.engineHit.event.projectileForm`, `flags`, `powerAttack`,
`sneakAttack`, `bashAttack` and `blocked`. Raw flags and projectile form
remain recorded. A zero projectile form is represented as `0x00000000`.

The engine event carries no input command ID or damage amount. The result
establishes a matching record in a controlled input window and a separate
target-health change. Loss, expiry or an unknown callback prevents acceptance.
An empty history cannot establish that no hit happened. The existing attack
still requires an observed health decrease. Non-damaging combat checks need a
separate action and outcome contract.

The native provider admits one active capture on a target in the player's
loaded cell. The capture accepts events for up to five seconds and keeps up to
32 records. It retains the two references until close or a world transition.
It accepts up to 64 distinct capture IDs per game process. An unresolved
attempt stops the scenario. Its ID and any available evidence stay in the run
ledger so a retry can be evaluated separately.

## Build the candidate

Follow [the pinned 1.36 acquisition recipe](devbench-136-arraydecode.md) in a
disposable external checkout. The hit staging recipe uses official DevBench
`cb0c0a9898f656e6df9697570026e7ef2705c44f` and its recorded CommonLib and
submodule commits. It requires stock `Tools.cpp` and `main.cpp` at their
reviewed preimages. The independent CommonLib decoder repair can be applied
in the same checkout. Use the [combined SE recipe](devbench-136-se-combined.md)
when the same provider also needs inventory and persistent NPC fixtures.

```powershell
python tools/apply_devbench_136_hit_witness.py --source '<build>/source'
python tools/apply_devbench_136_hit_witness.py --source '<build>/source' --apply
```

The first command reviews the patch. The second writes the new owned sources
and the two integration points with a staging receipt. Build using the pinned
x64 toolchain and DevBench target described in the acquisition recipe.
Record the source, native test receipts and final DLL/PDB hashes. Keep the
external dependencies and generated binaries outside Git.

This source candidate is available to ordinary SE scenarios. Live qualification
needs the exact host and World Observer composition, visible world readiness,
one controlled attack with matching raw flags, a separate health observation
and verified restoration. Neither compilation nor running the buffer tests
establishes SE or VR gameplay behavior.
