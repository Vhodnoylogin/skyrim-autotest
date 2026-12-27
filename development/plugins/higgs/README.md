# HIGGS event observer for Skyrim VR

This optional test plugin reads the public HIGGS 001 API and Skyrim events.
It has no dependency on Body Slots, VRIF, a particular inventory mod or PLANCK.
It registers callbacks once per process and issues no grab, equip or input commands.
It is separate from the two Skyrim Autotest cores.

## Build and attach

Use a VS x64 developer shell at the repository root. Follow
[the plugin SDK instructions](../../docs/plugin-api.md) for the CommonLib and
DevBench toolchain. Append the following directories to the toolchain's
`includes` list.

1. The absolute path to `development/plugins/higgs/src/main/compat`.
2. A local include directory containing only the original
   `higgsinterface001.h` from HIGGS. The tested header SHA-256 is
   `badada73592dca2f1f339e0ea1c25a2e0618ffadafd8078c56290a75727e4158`.
   Other HIGGS source directories contain competing RE declarations.

Provide paths to your toolchain file, the HIGGS DLL selected by MO2 and two
new output directories. Use the release matching your edition and profile.

```powershell
$project = 'development/plugins/higgs'
$sdk = 'development/plugin-sdk/plugin.py'
python -IB $sdk build $project --toolchain $toolchain --output $build --test
python -IB $sdk prepare $project --edition vr --dll "$build/AutotestHiggs.dll" --module $higgsDll --output $fragment
```

Append the generated `test_extensions` and `staged_plugins` entries to your
VR test configuration. Alternatively install the observer as a separate
MO2 mod and use its pinned manifest without staging a second DLL. Confirm
the winners for both `SKSE/Plugins/higgs_vr.dll` and
`SKSE/Plugins/AutotestHiggs.dll`. Run `config-check`, then a managed
`run --requester NAME` through the shared Launch Queue. Use an isolated
test profile and a new world. The observer does not install HIGGS.

## Sample an interaction

Reuse the generated scenario's test-extension step with a different name
at each checkpoint. For one specific base form, use this request.

```json
{"targetFormId":20,"selection":{"baseFormId":256733}}
```

Send a baseline sample before moving either hand. Read again after grab,
movement and release. Start a new baseline after loading a save. With
`refFormId` the result also describes a particular world reference. A
failed lookup is inconclusive. No lookup proves that a world reference
still owns an item in the inventory.

- Use `result.lifecycleEpoch` and `result.producerFrame` for the sample.
  Require a nonzero frame, `result.higgs.coherent` and an unchanged epoch.
  An event carries its own engine frame and monotonic timestamp. These
  are callback observations, not physics substeps or GPU draw IDs.
- Both physical hands report `holding`, `held` and `identityKnown`.
  Compare the reference form, handle and base form as a tuple. A newly
  spawned item can legitimately have a new identity.
- The journal retains 64 events. `lastSeq` starts at zero for each epoch.
  Optional `afterSeq` is exclusive. Reject a cursor from another epoch,
  an uncovered cursor, invalid events or `complete=false`. `overflow`
  counts displaced events. Callbacks before the first sample are outside
  the observation window.
- `grabbed` and `dropped` identify a physical hand. `containerChanged`
  reports transfers involving the player when `containerEvents` is true.
  An event with `identityKnown=false` cannot identify a particular
  instance. The observer never infers a container event from a drop.
- Require `inventoryStatus=available` before using `count` or
  `countByBase` (decimal form ID keys). A base count is not an observed
  stack size in a hand. Match an exact transfer before claiming instance
  custody. Keep the result inconclusive when there is only a count delta.
  Equipment fields contain base IDs or zero for an empty slot.

A consumer mod owns its fixture layout, slot assignments and verdicts.
Check normal game exit and restoration separately from scenario assertions.
